"""One bounded addressed read at a time, independent of the visible X4 tab."""
import asyncio
import logging
import re
from threading import RLock
import time
from uuid import uuid4

from ..protocol.actions import Lookup, Prepare
from ..protocol.live_tools import StateQuery
from ..protocol.x4 import DetailQuery, Production
from . import delivery_store, recovery
from .deliveries import Delivery, Intent, Route, propose
from .recovery import WAITING
from .supply import stock

TRANSFER = "x4_queue_transfer"
LOG = logging.getLogger(__name__)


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
        self.scans = {}
        self.poll = {}
        self.polled = False
        try:
            self.jobs = delivery_store.load(self.path)
        except (ValueError, OSError):
            self.failure = "Не удалось открыть журнал снабжения. Подготовка приказов остановлена."

    def save(self):
        try:
            delivery_store.commit(self.path, self.jobs)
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
                 and not row.paused and row.cause not in ("hacked", "damaged", "storage", "mission")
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
        self.change(self.control(), action, cmd.snapshot_id, cmd.view_id, fields)
        return {}

    def change(self, item, action, session, job_id, fields, *, creation_key=None):
        """One queue mutation path for local commands and authorized Gateway calls."""
        if self.failure or not item or item is not self.control() or not self.readable():
            raise ValueError("permission_denied")
        with self.lock:
            if action == "create":
                stamp = self.authorized(item)
                point = self.manager.check_world(item)
                if point.session != session or not point.complete:
                    raise ValueError("x4_session")
                ships = fields.pop("ships", "")
                if not isinstance(ships, str):
                    raise ValueError("invalid_argument")
                priority = fields.pop("priority", 1)
                route = Route(ship_ids=ships.split(","), **fields)
                if route.module_id:
                    DetailQuery(kind="detail", station_id=route.destination_station_id,
                                module_id=route.module_id).selection("stations")
                    if route.module_id in (route.station_id, *route.ship_ids):
                        raise ValueError("invalid_argument")
                    self.station_stream(item, point, stamp[0])
                if len(set(route.ship_ids)) != len(route.ship_ids):
                    raise ValueError("invalid_argument")
                for ship in route.ship_ids:
                    route.detail(ship).selection("control")
                for old in self.jobs:
                    if old.source != item.source or old.campaign != point.campaign:
                        continue
                    if creation_key and old.creation_key == creation_key:
                        if old.route != route or old.initial_priority != priority:
                            raise ValueError("conflict")
                        return old
                    if old.closed:
                        continue
                    if (old.route.destination_station_id, old.route.ware_id) == (route.destination_station_id, route.ware_id):
                        raise ValueError("x4_duplicate")
                    if (old.route.station_id, old.route.ware_id) == (route.station_id, route.ware_id) and old.route.keep != route.keep:
                        raise ValueError("x4_floor")
                job = Delivery(route=route, source=item.source, permit=item.epoch, session=point.session,
                               branch=point.branch, campaign=point.campaign, epoch=point.stream_epoch,
                               priority=priority, names=self.names(route, point),
                               creation_key=creation_key, initial_priority=priority)
                job.record("Задание добавлено в очередь.")
                self.grants[job.id] = stamp
                self.jobs.append(job)
            else:
                job = next((j for j in self.jobs if j.id == job_id and j.source == item.source), None)
                if not job or job.closed or session != job.session:
                    raise ValueError("x4_session")
                if action == "priority" and type(fields.get("priority")) is int and fields["priority"] in range(3):
                    job.priority = fields["priority"]
                    job.record("Приоритет изменён.")
                elif action == "resume" and job.state in ("paused", "blocked"):
                    if job.recovering or not job.same_world(self.manager.check_world(item)) or item.epoch != job.permit:
                        raise ValueError("x4_session")
                    self.grants[job.id] = self.authorized(item)
                    job.state, job.reason = "active", ""
                    job.problems.clear()
                    job.record("Запрошен пересчёт по текущим данным.")
                elif action in ("pause", "stop"):
                    if action == "pause" and job.state != "active":
                        raise ValueError("invalid_argument")
                    try:
                        recovery.withdraw(self.manager.service.connections.actions.ops, job)
                    except ValueError:
                        job.halt("review", "Не удалось отозвать операцию. Проверьте её в Operations.")
                    if action == "stop":
                        job.halt("stopped", "Сопровождение завершено. Проверьте незавершённые операции в Marvin. "
                                 "Принятые приказы сохраняются в X4.")
                    elif job.state != "review":
                        job.halt("paused", "Новые приказы на паузе. Принятые приказы продолжаются в игре.")
                else:
                    raise ValueError("invalid_argument")
                for ship in job.route.ship_ids:
                    self.due.pop((job.id, ship), None)
                if job.closed:
                    self.scans.pop(job.id, None)
            self.changed += 1
            self.save()
        return job

    async def run(self):
        while self.manager.service.state == "running":
            await asyncio.sleep(0.8)
            if self.failure or not any(not job.closed and job.state != "review" for job in self.jobs):
                continue
            try:
                await asyncio.to_thread(self.step)
            except (OSError, ValueError) as exc:
                with self.lock:
                    self.disconnect(str(exc))
            except Exception:
                LOG.exception("X4 delivery worker stopped")
                self.failure = "Сопровождение остановлено. Проверьте состояние приказов в Marvin."
                return

    def select(self, now):
        candidates = []
        for job in self.jobs:
            if job.closed or job.state == "review" or job.recovering:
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

    def disconnect(self, error):
        self.blocked = "permission_denied" if error == "permission_denied" else "x4_disconnected"
        self.scans.clear()
        self.poll.clear()
        for job in self.jobs:
            if not job.closed and job.state != "review":
                job.recovering = True

    def recover_next(self, item, anchor, stamp):
        """Reconcile existing operations first. Never prepare from a restored projection."""
        scope = (*anchor.world(), anchor.stream_epoch, item.epoch, stamp)
        pending = candidate = None
        now = time.monotonic()
        waiting = set()
        dirty = False
        for job in self.jobs:
            if job.closed or job.state == "review" or job.source != item.source:
                continue
            changed = not job.same_world(anchor) or job.permit != item.epoch or self.grants.get(job.id) != stamp
            if changed:
                job.recovering = True
            scan = self.scans.get(job.id)
            if job.recovering and (not scan or scan[0] != scope):
                dirty = True
                try:
                    if changed:
                        recovery.withdraw(self.manager.service.connections.actions.ops, job)
                        if job.state == "active":
                            job.halt("paused", "Сменился сеанс или доступ. После сверки возобновите задание.")
                except ValueError:
                    job.halt("review", "Не удалось подтвердить связь с прежней операцией. Повтор исключён.")
                if job.state == "review":
                    continue
                # Check every outstanding shipment and at least one carrier for an idle route.
                scan = self.scans[job.id] = (scope, list(job.trips) or job.route.ship_ids.copy())
                job.problems.clear()
                job.shortfall = None
                job.record("Связь восстановлена. Начата сверка." if job.campaign == anchor.campaign
                           else "Загружена другая кампания. Ожидаем исходную.")
            if job.campaign != anchor.campaign:
                continue
            unresolved = [(key, trip) for key, trip in job.trips.items() if trip.stage in WAITING]
            for key, trip in unresolved:
                waiting.add(trip.operation)
                due = self.poll.get(trip.operation, 0)
                if due <= now and (not pending or due < self.poll.get(pending[2].operation, 0)):
                    pending = job, key, trip
            if (job.recovering and not unresolved and not candidate
                    and self.due.get((job.id, scan[1][0]), 0) <= now):
                candidate = job, scan[1][0]
        self.poll = {key: due for key, due in self.poll.items() if key in waiting}
        if dirty:
            self.save()
        return pending, candidate

    def checked(self, item, point, stamp, job, ship, rows):
        trip = job.trips.get(ship)
        if trip:
            try:
                op = recovery.linked(self.manager.service.connections.actions.ops, job, trip)
                if op.state != "succeeded":
                    raise ValueError("conflict")
            except ValueError:
                job.halt("review", "Исходная операция не подтверждена. Повтор исключён.", trip)
                return
        try:
            recovery.verify(job, ship, rows)
        except ValueError:
            job.halt("review", "Не удалось подтвердить собственность или остатки в X4.", trip)
        if job.closed or job.state == "review":
            self.scans.pop(job.id, None)
            return
        remaining = self.scans[job.id][1]
        remaining.remove(ship)
        if remaining and any(key in job.trips for key in remaining):
            return
        job.session, job.branch, job.epoch = point.session, point.branch, point.stream_epoch
        job.permit = item.epoch
        job.recovering = False
        self.grants[job.id] = stamp
        self.scans.pop(job.id)
        job.record("Склад, груз и очередь сверены с X4.")
        job.finish()
        if job.state == "paused":
            job.reason = "Сверка завершена. Для продолжения возобновите задание."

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
            pending, checking = self.recover_next(item, anchor, stamp)
            if not pending or self.polled:
                selected = checking or self.select(time.monotonic())
                if selected:
                    pending = None
                elif not pending:
                    return
            self.polled = bool(pending)
            if not pending:
                job, ship = selected
                request = StateQuery(source_id=item.source, stream="control", x4=job.route.detail(ship))
                trip = job.trips.get(ship)
                refresh = not checking and job.route.module_id and (not trip or trip.stage == "aboard")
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
                elif str(exc) in ("source_unavailable", "x4_world", "permission_denied"):
                    self.disconnect(str(exc))
                else:
                    self.due[job.id, ship] = time.monotonic() + 8
                    job.problems[ship] = {"x4_demand":"demand", "x4_station_access":"station_access"}.get(
                        str(exc), "unavailable")
                    if checking and not job.trips:
                        carriers = self.scans[job.id][1]
                        carriers.append(carriers.pop(0))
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
            if checking:
                job.problems.pop(ship, None)
                self.checked(item, point, stamp, job, ship, rows)
            elif trip and trip.stage != "aboard":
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
        job.intent = Intent(leg=leg, request_key=request.idempotency_key, cargo=cargo["quantity"],
                            station=inventory["quantity"], transport=cargo["transport"], volume=cargo["volume_m3"])
        self.save()
        try:
            status = self.manager.service.connections.actions.request(item, request)
        except ValueError as exc:
            # Even inspect() after prepare_provider can fail if the grant was revoked.
            recovery.attach(self.manager.service.connections.actions.ops, job, failed_prepare=True)
            self.save()
            if key in job.trips and job.trips[key].stage in WAITING:
                self.disconnect(str(exc))
                return
            if str(exc) in ("stale_target", "x4_capacity", "x4_exchange", "x4_stock"):
                # No operation was prepared. Re-read all preconditions on the next turn.
                job.problems[key] = "changed"
                return
            job.halt("blocked", str(exc) if str(exc) in ("permission_denied", "queue_full") else "x4_unavailable")
            return
        trip = job.bind(status.operation_id)
        phase = "погрузка" if trip.loading else "выгрузка"
        job.record(f"{job.names[key]} · {phase} {trip.amount} ед. Ожидается подтверждение.", trip)

    def reconcile(self, item, job, ship, trip):
        actions = self.manager.service.connections.actions
        status = None
        try:
            op = recovery.linked(actions.ops, job, trip)
            denied = op.state == "cancelled" and actions.ops.local_details(trip.operation).get("denied")
            if op.state == "succeeded":
                status = actions.request(item, Lookup(source_id=item.source, stream="control", operation_id=trip.operation))
        except ValueError:
            with self.lock:
                if not job.closed and job.trips.get(ship) is trip:
                    job.halt("review", "Не удалось проверить исходную операцию. Повтор исключён.", trip)
                    self.save()
            return
        with self.lock:
            if job.closed or job.trips.get(ship) is not trip:
                return
            self.poll[trip.operation] = time.monotonic() + 2.5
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
                job.rejected(ship)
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
                         self.blocked, self.path, point.campaign if not hint else None)
            if not view["hint"]:
                view["session"] = point.session
            return view
