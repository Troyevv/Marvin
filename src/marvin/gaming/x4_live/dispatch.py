"""One bounded addressed read at a time, independent of the visible X4 tab."""
import asyncio
import logging
import re
from threading import RLock
import time
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from ..protocol.actions import Lookup, Prepare
from ..protocol.live_tools import StateQuery
from ..protocol.x4 import DetailQuery, Production
from .deliveries import Delivery, Journey, Route, propose
from .install import regular, write_json
from .supply import stock

TRANSFER = "x4_queue_transfer"
WAITING = ("approval", "sending")
LOG = logging.getLogger(__name__)


class Ledger(Model):
    version: int = 1
    jobs: list[Delivery] = Field(default_factory=list)


class Dispatch:
    def __init__(self, manager):
        self.manager = manager
        self.lock = RLock()
        self.path = manager.deploy.path.with_name(manager.deploy.path.stem + "-deliveries.json")
        self.jobs = []
        self.failure = ""
        self.due = {}
        self.turn = 0
        self.changed = 0
        self.blocked = ""
        self.grants = {}
        try:
            if self.path.exists():
                regular(self.path)
                self.jobs = Ledger.model_validate_json(self.path.read_bytes()).jobs
                # A profile copy or restart must never restore permission to prepare orders.
                for job in self.jobs:
                    if not job.closed:
                        job.halt("interrupted", "Предыдущий сеанс завершён. Проверьте незавершённые приказы в X4.")
        except (ValueError, OSError):
            self.failure = "Не удалось открыть журнал снабжения. Подготовка приказов остановлена."

    def save(self):
        try:
            closed = [job for job in self.jobs if job.closed]
            if len(closed) > 128:
                expired = {job.id for job in closed[:-128]}
                self.jobs = [job for job in self.jobs if job.id not in expired]
                self.due = {k:v for k,v in self.due.items() if k[0] not in expired}
                for key in expired:
                    self.grants.pop(key, None)
            write_json(self.path, Ledger(jobs=self.jobs).model_dump())
        except OSError:
            self.failure = "Не удалось сохранить задание. Проверьте диск и журнал Operations."
            raise

    def control(self):
        return next((i for i in self.manager.bindings() if i.target.stream == "control"), None)

    def authorized(self, item):
        service = self.manager.service
        reg = service.connections
        generation = service.authorize()
        if not item or TRANSFER not in self.manager.allowed() or not reg.actions or not self.readable():
            raise ValueError("permission_denied")
        for right in ("collect", "local", "external", TRANSFER):
            reg.authorize(item, right, generation)
        return generation, reg.access.generation(reg.actions.operation_grant)

    def station_stream(self, item, point, generation):
        reg = self.manager.service.connections
        sites = reg.resolve(item.source, "stations")
        if not sites or not sites.permit.external:
            raise ValueError("x4_station_access")
        for right in ("collect", "local", "external"):
            reg.authorize(sites, right, generation)
        return sites, self.manager.check_world(sites, point)

    def demand(self, item, point, generation, goal):
        sites, anchor = self.station_stream(item, point, generation)
        request = StateQuery(source_id=item.source, stream="stations", x4=DetailQuery(
            kind="detail", station_id=goal.destination_station_id, module_id=goal.module_id,
            ware_id=goal.ware_id))
        page = self.manager.query(sites, request, generation, anchor)
        if self.station_stream(item, point, generation)[0] is not sites or page.origin.stale:
            raise ValueError("x4_session")
        parts = [part for row in page.x4_details if isinstance(row, Production)
                 and row.station_id == goal.destination_station_id and row.module_id == goal.module_id
                 and not row.paused and row.cause not in ("hacked", "damaged", "storage")
                 for part in row.inputs if part.ware_id == goal.ware_id and part.available is not None]
        if len(parts) != 1:
            raise ValueError("x4_demand")
        return max(0, parts[0].quantity - parts[0].available)

    def names(self, route, point):
        directory = self.manager.directory
        names = {}
        groups = {"ships": route.ship_ids, "stations": [route.station_id, route.destination_station_id],
                  "ware": [route.ware_id]}
        with directory.lock:
            if (directory.meta.get("session") != point.session or directory.meta.get("epoch") != point.stream_epoch
                    or time.monotonic() - directory.updated > 5 or directory.meta.get("failure")):
                raise ValueError("x4_session")
            for kind, keys in groups.items():
                rows = directory.pages.get(kind, (0, {}))[1]
                for chunk in rows.values():
                    for row in chunk:
                        if row["key"] in keys:
                            names[row["key"]] = " · ".join(filter(None, (row["name"], row["code"])))
                if not set(keys) <= names.keys():
                    raise ValueError("x4_selection")
        return names

    def readable(self):
        return {i.target.stream for i in self.manager.bindings() if i.permit.collect and i.permit.local} >= {
            "control", "fleet", "stations", "economy"}

    def command(self, cmd):
        fields = dict(cmd.condition or {})
        action = fields.pop("verb", None)
        item = self.control()
        if self.failure or not item or not self.readable():
            raise ValueError("permission_denied")
        with self.lock:
            if action == "create":
                stamp = self.authorized(item)
                point = self.manager.check_world(item)
                if point.session != cmd.snapshot_id or not point.complete:
                    raise ValueError("x4_session")
                ships = fields.pop("ships", "")
                if not isinstance(ships, str):
                    raise ValueError("invalid_argument")
                priority = fields.pop("priority", 1)
                route = Route(ship_ids=ships.split(","), **fields)
                if route.module_id:
                    self.station_stream(item, point, stamp[0])
                if len(set(route.ship_ids)) != len(route.ship_ids):
                    raise ValueError("invalid_argument")
                for ship in route.ship_ids:
                    route.detail(ship).selection("control")
                for old in self.jobs:
                    if old.closed or old.source != item.source or not old.same_world(point):
                        continue
                    if (old.route.destination_station_id, old.route.ware_id) == (route.destination_station_id, route.ware_id):
                        raise ValueError("x4_duplicate")
                    if (old.route.station_id, old.route.ware_id) == (route.station_id, route.ware_id) and old.route.keep != route.keep:
                        raise ValueError("x4_floor")
                job = Delivery(route=route, source=item.source, permit=item.epoch, session=point.session,
                               branch=point.branch, campaign=point.campaign, epoch=point.stream_epoch,
                               priority=priority, names=self.names(route, point))
                job.record("Задание добавлено в очередь.")
                self.grants[job.id] = stamp
                self.jobs.append(job)
            else:
                job = next((j for j in self.jobs if j.id == cmd.view_id and j.source == item.source), None)
                if not job or job.closed or cmd.snapshot_id != job.session:
                    raise ValueError("x4_session")
                if action == "priority" and type(fields.get("priority")) is int and fields["priority"] in range(3):
                    job.priority = fields["priority"]
                    job.record("Приоритет изменён.")
                elif action == "resume" and job.state in ("paused", "blocked"):
                    if not job.same_world(self.manager.check_world(item)) or item.epoch != job.permit:
                        raise ValueError("x4_session")
                    self.grants[job.id] = self.authorized(item)
                    job.state, job.reason = "active", ""
                    job.problems.clear()
                    job.record("Запрошен пересчёт по текущим данным.")
                elif action in ("pause", "stop"):
                    if job.state != "review" and any(t.stage in WAITING for t in job.trips.values()):
                        raise ValueError("x4_pending")
                    if action == "pause" and job.state == "active":
                        job.halt("paused", "Новые приказы на паузе. Принятые приказы продолжаются в игре.")
                    elif action == "stop":
                        job.halt("stopped", "Сопровождение завершено. Приказы и груз в X4 сохранены.")
                    else:
                        raise ValueError("invalid_argument")
                else:
                    raise ValueError("invalid_argument")
                for ship in job.route.ship_ids:
                    self.due.pop((job.id, ship), None)
            self.changed += 1
            self.save()
        return {}

    async def run(self):
        while self.manager.service.state == "running":
            await asyncio.sleep(0.8)
            if self.failure or not any(not job.closed and job.state != "review" for job in self.jobs):
                continue
            try:
                await asyncio.to_thread(self.step)
            except (OSError, ValueError) as exc:
                self.blocked = "permission_denied" if str(exc) == "permission_denied" else "x4_disconnected"
            except Exception:
                LOG.exception("X4 delivery worker stopped")
                self.failure = "Сопровождение остановлено. Проверьте состояние приказов в Marvin."
                return

    def select(self, now):
        candidates = []
        for job in self.jobs:
            if job.closed or job.state == "review":
                continue
            for key in job.route.ship_ids:
                trip = job.trips.get(key)
                observe = trip and trip.stage not in (*WAITING, "aboard")
                if not observe and job.state != "active":
                    continue
                due = self.due.setdefault((job.id, key), now)
                if due <= now:
                    # Alternate tracking and new work. Aging bounds starvation of normal routes.
                    rank = 0 if bool(observe) == bool(self.turn % 2) else 1
                    candidates.append(((rank, due - 6 * job.priority, 0 if trip else 1), job, key))
        if candidates:
            self.turn += 1
            _, job, key = min(candidates, key=lambda row: row[0])
            return job, key
        return None

    def step(self):
        with self.lock:
            if self.failure or not any(not j.closed and j.state != "review" for j in self.jobs):
                return
            item = self.control()
            stamp = self.authorized(item)
            anchor = self.manager.check_world(item)
            if not anchor.complete:
                raise ValueError("x4_incomplete")
            self.blocked = ""
            pending = None
            for job in self.jobs:
                if job.closed or job.state == "review":
                    continue
                if (job.source != item.source or job.permit != item.epoch or not job.same_world(anchor)
                        or self.grants.get(job.id) != stamp):
                    job.halt("interrupted", "Сеанс или доступ изменился. Новые приказы остановлены.")
                    self.save()
                    continue
                for ship, trip in job.trips.items():
                    if trip.stage in WAITING:
                        pending = job, ship, trip
            if not pending:
                selected = self.select(time.monotonic())
                if not selected:
                    return
                job, ship = selected
                request = StateQuery(source_id=item.source, stream="control", x4=job.route.detail(ship))
                trip = job.trips.get(ship)
                refresh = job.route.module_id and (not trip or trip.stage == "aboard")
            version = self.changed

        # No panel, DB or registry lock during the signed probe or receipt lookup.
        if pending:
            self.reconcile(item, *pending)
            return
        try:
            shortfall = self.demand(item, anchor, stamp[0], job.route) if refresh else None
            if version != self.changed or stamp != self.authorized(item):
                return
            page = self.manager.query(item, request, stamp[0], anchor)
        except ValueError as exc:
            with self.lock:
                if version != self.changed:
                    return
                if str(exc) == "busy":
                    self.blocked = "busy"
                else:
                    self.due[job.id, ship] = time.monotonic() + 8
                    job.problems[ship] = {"x4_demand":"demand", "x4_station_access":"station_access"}.get(
                        str(exc), "unavailable")
            return
        with self.lock:
            if version != self.changed or stamp != self.authorized(item):
                return
            point = self.manager.check_world(item, anchor)
            if point.view_revision != page.origin.view_revision or page.origin.stale:
                return
            rows = [r.model_dump() for r in page.x4_details]
            before = job.model_dump()
            self.due[job.id, ship] = time.monotonic() + 3
            trip = job.trips.get(ship)
            if trip and trip.stage != "aboard":
                job.problems.pop(ship, None)
                job.observe(ship, rows)
            elif job.state == "active":
                if refresh:
                    self.station_stream(item, anchor, stamp[0])
                    job.shortfall = shortfall
                leg = propose(self.jobs, job, ship, rows)
                if leg and TRANSFER in page.origin.actions:
                    self.prepare(item, job, leg, rows, page.origin.view_revision)
                elif leg:
                    job.problems[ship] = "unavailable"
                elif ship in job.problems:
                    self.due[job.id, ship] = time.monotonic() + 12
            if job.model_dump() != before:
                self.save()

    def prepare(self, item, job, leg, rows, revision):
        key, args = leg.subject, leg.arguments
        station = args.from_id if key == args.to_id else args.to_id
        cargo = stock(rows, key, args.ware_id)
        inventory = stock(rows, station, args.ware_id)
        if not inventory or not cargo or not cargo["volume_m3"]:
            job.problems[key] = "stock"
            return
        request = Prepare(source_id=item.source, stream="control", effect=TRANSFER, subject=key,
                          arguments=args, view_revision=revision, idempotency_key="supply_" + uuid4().hex)
        try:
            status = self.manager.service.connections.actions.request(item, request)
        except ValueError as exc:
            if str(exc) in ("stale_target", "x4_capacity", "x4_exchange", "x4_stock"):
                # No operation was prepared. Re-read all preconditions on the next turn.
                job.problems[key] = "changed"
                return
            job.halt("blocked", str(exc) if str(exc) in ("permission_denied", "queue_full") else "x4_unavailable")
            return
        trip = Journey(leg=leg, stage="approval", operation=status.operation_id, cargo=cargo["quantity"],
                       station=inventory["quantity"], transport=cargo["transport"], volume=cargo["volume_m3"])
        job.trips[key] = trip
        phase = "погрузка" if trip.loading else "выгрузка"
        job.record(f"{job.names[key]} · {phase} {trip.amount} ед. Ожидается подтверждение.", trip)

    def reconcile(self, item, job, ship, trip):
        actions = self.manager.service.connections.actions
        op = actions.ops.get(trip.operation)
        status = None
        denied = op.state == "cancelled" and actions.ops.local_details(trip.operation).get("denied")
        if op.state == "succeeded":
            status = actions.request(item, Lookup(source_id=item.source, stream="control", operation_id=trip.operation))
        with self.lock:
            if job.closed or job.trips.get(ship) is not trip:
                return
            if op.state == "awaiting_approval":
                return
            if op.state in ("approved", "running"):
                if trip.stage == "sending":
                    return
                trip.stage = "sending"
            elif status and not status.receipt and trip.missing < 2:
                # Retry only the idempotent receipt lookup after a transport failure.
                trip.stage = "sending"
                trip.missing += 1
            elif (status and status.receipt and status.receipt.status == "applied" and status.effect == trip.leg
                  and re.fullmatch(r"[1-9][0-9]{0,19}", status.receipt.evidence or "")):
                trip.order = status.receipt.evidence
                trip.missing = 0
                trip.stage = "loading" if trip.loading else "transit"
                job.record(f"{job.names[ship]} · приказ принят X4, ожидаем изменения груза.", trip)
                self.due[job.id, ship] = 0
            elif op.state in ("cancelled", "expired") or op.state == "failed" and op.error not in (None, "needs_review"):
                del job.trips[ship]
                job.halt("blocked", "denied" if denied else op.error or "cancelled", trip)
            else:
                job.halt("review", "Нет однозначной квитанции. Проверьте приказ в X4. Повтор исключён.", trip)
            self.save()

    def view(self, fields):
        from .delivery_view import board
        item = self.control()
        if not item or not self.readable():
            return dict(hint="Для заданий нужен локальный просмотр кораблей, станций, экономики и управления.")
        hint = ""
        try:
            self.authorized(item)
            point = self.manager.check_world(item)
            if not point.complete:
                raise ValueError("x4_incomplete")
        except ValueError as exc:
            hint = ("В PR Testing разрешите Operations, передачу данных управления и перевозку ресурсов."
                    if str(exc) == "permission_denied" else "Для расчёта нужны свежие данные X4.")
        with self.lock:
            view = board([j for j in self.jobs if j.source == item.source], fields, self.failure or hint,
                         self.blocked)
            if not view["hint"]:
                view["session"] = point.session
            return view
