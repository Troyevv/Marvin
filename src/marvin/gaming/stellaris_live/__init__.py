"""Desktop adapter for the unmodified Yidhar v0.8.3 DLL. No MCP sidecar."""

import json
from pathlib import Path
import threading
import time
from uuid import uuid4

from jsonschema import Draft7Validator

from marvin.core.models import now
from marvin.core.operations import canonical
from ..protocol.live_tools import Page, origin
from ..protocol.stellaris import Balance, Detail, EmpireClock
from ..protocol.stream import Batch, Entity, current, ingest
from .pipe import Pipe
from . import perspective, targets

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
MENU = {"get_new_game_options", "set_galaxy_settings", "new_game", "load_game", "list_empire_designs",
        "get_empire_design", "delete_empire_design"}
COMMON = {"get_screen", "get_status"}


def validate(name, params, kind):
    spec = CATALOG.get(name)
    if (not spec or spec["kind"] != kind or len(canonical(params)) > 3800
            or not Draft7Validator(spec["schema"]).is_valid(params)):
        raise ValueError("invalid_argument")
    return spec.get("rpc", name)


def sample(pipe):
    status = pipe.call("get_status")
    if status.get("screen") == "main_menu" and not status.get("quick_start_pending"):
        return status, None, None
    if (not status.get("in_game") or status.get("observer")
            or status.get("screen") != "in_game" or not status.get("date", {}).get("formatted")):
        raise ValueError("source_unavailable")
    player = pipe.call("get_galaxy_overview").get("player")
    if not player or player.get("country_id") in (None, 4294967295):
        raise ValueError("source_unavailable")
    return status, player, status["date"]["formatted"]


def entities(status, date):
    stats = status.get("stats", {})
    navy, bases = stats.get("naval_capacity", {}), stats.get("starbases", {})
    yield "clock", EmpireClock(schema_id="stellaris.clock.v1", screen=status["screen"],
        date=date, paused=status.get("is_paused"), speed=status.get("speed"), pause_reason=status.get("pause_reason"),
        pending_events=len(status["pending_events"]) if "pending_events" in status else None,
        colonies=stats.get("colonies"), empire_size=stats.get("empire_size"),
        naval_used=navy.get("used"), naval_capacity=navy.get("capacity"),
        starbases=bases.get("used"), starbase_capacity=bases.get("capacity"))
    if date:
        for key, row in sorted(status.get("resources", {}).items()):
            yield "resource_" + key, Balance(schema_id="stellaris.balance.v1", resource=key, date=date,
                stockpile=row.get("stockpile"), income=row.get("income"), expense=row.get("expense"),
                net=row.get("net"), maximum=row.get("max"))


def resolve_pointer(data, path):
    if path and not path.startswith("/"):
        raise ValueError("invalid_argument")
    for item in path.split("/")[1:]:
        key = item.replace("~1", "/").replace("~0", "~")
        if isinstance(data, list) and key.isdecimal():
            data = data[int(key)]
        elif isinstance(data, dict):
            data = data[key]
        else:
            raise ValueError("invalid_argument")
    return data


def split(path, data):
    if len(canonical(data)) < 10000:
        yield {path: data}
        return
    if not isinstance(data, (list, dict)):
        raise ValueError("resource_limit")
    for key, value in (data.items() if isinstance(data, dict) else enumerate(data)):
        token = str(key).replace("~", "~0").replace("/", "~1")
        yield from split(path + "/" + token, value)


class Bridge:
    def __init__(self, registry, connect=Pipe):
        self.reg, self.connect = registry, connect
        self.lock = threading.Lock()
        self.identity = self.last = self.date = self.pid = None
        self.point = None
        self.pages = {}
        self.scopes = {}

    def observe(self, pipe, item):
        status, player, date = sample(pipe)
        # No save GUID is exposed by this DLL. Never use these local keys to join saves.
        signature = (item.epoch, pipe.identity, status["screen"], player and player["country_id"],
                     player and player.get("capital_system_id"), player and player.get("capital_system"))
        return status, player, date, signature

    def collect(self, item, generation):
        with self.lock:
            self.reg.authorize(item, "collect", generation)
            try:
                with self.connect() as pipe:
                    status, player, date, identity = self.observe(pipe, item)
            except Exception:
                self.identity = None
                raise
            old = current(self.reg, item)
            restart = (not old or self.identity != identity or bool(date and self.date and date < self.date))
            if restart:
                self.pages.clear()
            values = list(entities(status, date))
            changed = restart or self.last != values
            if changed:
                epoch = (old.stream_epoch if old else 0) + int(restart)
                start = 0 if restart else old.position
                world = uuid4().hex if restart else old.session
                stamp = int(time.time() * 1000)
                records = [Entity(version=1, position=n, occurred_ms=stamp, subject=key, kind="entity", data=data)
                           for n, (key, data) in enumerate(values, start + 1)]
                batch = Batch(version=1, game=item.game, producer=item.target.producer, stream=item.target.stream,
                    stream_epoch=epoch, campaign=world, branch=world, session=world,
                    revision=start + len(records), through=start + len(records), snapshot=True, complete=False, records=records)
                old = ingest(self.reg, item, generation, batch, actions=item.driver.actions, expected=old)
            self.reg.authorize(item, "collect", generation)
            self.point, self.identity, self.date, self.last, self.pid = old, identity, date, values, pipe.pid
            self.reg.offered[item.id] = (item.driver.actions, generation)
            return changed

    def check(self, item, point):
        if (not point or not self.identity or item.epoch != self.identity[0]
                or self.reg.freshness(item, point)[1] or point.world() != self.point.world()):
            raise ValueError("stale_target")

    def live(self, pipe, item, point, method):
        self.check(item, point)
        status, player, date, identity = self.observe(pipe, item)
        if identity != self.identity or date and self.date and date < self.date:
            self.identity = None
            self.reg.offered.pop(item.id, None)
            self.reg.health[item.id] = "waiting"
            raise ValueError("stale_target")
        if method not in COMMON and (method in MENU) != (player is None):
            raise ValueError("source_unavailable")
        return status, player, date

    def read(self, item, query, generation):
        spec = query.stellaris
        method = spec.method
        with self.lock:
            self.reg.authorize(item, "collect", generation)
            point = current(self.reg, item)
            scope = (item.epoch, generation, point and point.session, query.model_dump_json(exclude={"cursor"}))
            offset = 0
            if query.cursor:
                saved = self.pages.get(query.cursor)
                if not saved or saved[0] != scope or time.monotonic() >= saved[1]:
                    raise ValueError("cursor_expired")
                _, _, offset, parts, observed, date, initial = saved
            else:
                initial = origin(self.reg, item, point)
                date = None
                if method == "catalog" and not spec.params:
                    data = {k: [n for n, v in CATALOG.items() if v["kind"] == k] for k in ("read", "action")}
                elif method == "describe" and set(spec.params) == {"name"} and isinstance(spec.params["name"], str):
                    data = CATALOG.get(spec.params["name"])
                    if not data:
                        raise ValueError("invalid_argument")
                else:
                    rpc = validate(method, spec.params, "read")
                    with self.connect() as pipe:
                        status, player, date = self.live(pipe, item, point, method)
                        self.reg.authorize(item, "external", generation)
                        data = perspective.inspect(pipe, rpc, spec.params, player and player["country_id"], status)
                observed = now()
                try:
                    parts = list(split(spec.path, resolve_pointer(data, spec.path)))
                except (KeyError, IndexError):
                    raise ValueError("invalid_argument") from None
            selected, size = [], 0
            for part in parts[offset:offset+query.limit]:
                size += len(canonical(part))
                if size > 23000:
                    break
                selected.append(part)
            cursor = None
            if offset + len(selected) < len(parts):
                cursor = uuid4().hex
                if len(self.pages) >= 16:
                    self.pages.pop(next(iter(self.pages)))
                self.pages[cursor] = (scope, time.monotonic()+600, offset+len(selected), parts, observed, date, initial)
            detail = Detail(method=method, observed=observed, date=date, path=spec.path, offset=offset,
                            total=len(parts), parts=selected)
            return Page(view="state.v1", origin=initial, items=[], detail=detail, next_cursor=cursor)

    def validate(self, step):
        return validate(step.subject, step.arguments.params, "action")

    def intent(self, item, point, step, intent):
        with self.lock, self.connect() as pipe:
            status, _, _ = self.live(pipe, item, point, step.subject)
            proof, summary, _ = targets.resolve(pipe, status, point.session, intent, step)
        return intent.model_copy(update=dict(precondition=proof,
            caption=CATALOG[step.subject]["title"], summary=summary))

    def authorize(self, item, point, plan, step):
        self.check(item, point)
        if (point.world() != (plan.campaign, plan.branch, plan.session) or point.stream_epoch != plan.stream_epoch
                or point.revision < plan.revision or step.effect not in origin(self.reg, item, point).actions
                or not plan.steps[0].precondition):
            raise ValueError("stale_target")

    def apply(self, item, plan, step, authorize):
        rpc = self.validate(step)
        with self.lock, self.connect() as pipe:
            point = current(self.reg, item)
            status, _, _ = self.live(pipe, item, point, step.subject)
            intent = plan.steps[0]
            proof, _, params = targets.resolve(pipe, status, point.session, intent, step)
            if proof != intent.precondition:
                raise ValueError("stale_target")
            authorize()
            try:
                reply = pipe.call(rpc, **params)
                if rpc == "delete_empire_design" and reply.get("deleted") == params["key"]:
                    return "applied"
                if rpc == "set_galaxy_settings" and reply.get("changed") == len(params["settings"]):
                    return "applied"
                if reply.get("success") is True:
                    if rpc in ("set_paused", "set_speed"):
                        field, key = ("is_paused", "paused") if rpc == "set_paused" else ("speed", "speed")
                        if pipe.call("get_status").get(field) != params[key]:
                            raise ValueError("needs_review")
                    return "applied"  # The approved effect is submission of this order.
            except (ValueError, OSError, AttributeError) as exc:
                raise ValueError("needs_review") from exc
            raise ValueError("stale_target" if reply.get("success") is False else "needs_review")

    @staticmethod
    def receipt(op):
        from ..protocol.actions import Receipt
        if op.state == "succeeded":
            return Receipt(operation_id=op.plan.operation_id, digest=op.digest,
                status="applied" if op.plan.steps[0].subject in ("set_paused", "set_speed") else "accepted", revision=None)

    def assistant(self, pid, save):
        if not self.point or self.pid != pid:
            return None
        item = next((i for i in tuple(self.reg.items.values()) if i.adapter == "stellaris_live"), None)
        if not item or not item.permit.external or not item.permit.local or not item.permit.collect:
            return None
        point = self.point
        if not self.identity or self.reg.freshness(item, point)[1]:
            return None
        generation = self.reg.authorize(item, "external")

        def guard():
            self.reg.authorize(item, "external", generation)
            self.check(item, point)
            if save:
                save[2]()

        info = dict(game_id="stellaris", available=True, source_type="live", source_id=item.source,
                    scope=uuid4().hex, streams=[item.target.stream], source_time=point.observed, observed_at=point.observed,
                    campaign=point.campaign, branch=point.branch, session=point.session, freshness="live",
                    completeness="partial", views=["state.v1", "history.v1", "stellaris.method=catalog"],
                    tools=["marvin_gaming_query_state", "marvin_gaming_query_history"])
        if item.permit.allows("stellaris_command") and self.reg.actions:
            try:
                self.reg.access.require(self.reg.actions.operation_grant)
            except ValueError:
                pass  # The live data remains available without Operations.
            else:
                info["tools"] += ["marvin_gaming_list_actions", "marvin_gaming_prepare_action",
                                  "marvin_gaming_get_action"]
        if save:
            info["save"] = save[1]
            info["tools"] += save[1]["tools"]
        guard()
        return (generation, item.source, point.session, save and save[0]), info, guard
