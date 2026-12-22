"""One bounded read on the next signed X4 poll, with an independent publication guard."""
from concurrent.futures import Future
from dataclasses import dataclass, field

from ..protocol.connections import Binding
from ..protocol.live_tools import StatePage, origin
from ..protocol.stream import Point
from ..protocol.x4 import Cargo, DetailQuery, Order, Production, Quote, Ship, Station, Stockpile, SupplyQuery, TradeRule
from .supply import Allocation, stock


@dataclass
class Probe:
    item: Binding
    generation: int
    point: Point
    detail: DetailQuery
    future: Future = field(default_factory=Future)


def validate(detail, stream, rows):
    ships = {v for v in (detail.ship_id, detail.commander_ship_id) if v}
    stations = {v for v in (detail.station_id, detail.destination_station_id) if v}
    seen = set()
    for row in rows:
        if isinstance(row, Ship):
            valid = (stream in ("control", "fleet") and row.ship_id in ships and row.owned
                     and all(d.station_id in stations for d in row.docking))
            seen.add(row.ship_id)
        elif isinstance(row, Station):
            valid = (stream in ("control", "stations") and row.station_id in stations and row.owned
                     and (stream == "stations" or getattr(row, "construction", None) is None))
            seen.add(row.station_id)
        elif isinstance(row, (Cargo, Order)):
            valid = stream in ("control", "fleet") and (
                row.container_id if isinstance(row, Cargo) else row.ship_id) in ships
        elif isinstance(row, (Stockpile, Production)):
            valid = stream in ("control", "stations") and (
                row.container_id if isinstance(row, Stockpile) else row.station_id) in stations
        elif isinstance(row, TradeRule):
            valid = stream in ("control", "stations")
        else:
            valid = (isinstance(row, Quote) and stream in ("control", "economy") and row.exchange
                     and row.ship_id == detail.ship_id and row.station_id in stations
                     and row.ware_id == detail.ware_id)
        if not valid:
            raise ValueError("x4_incomplete")
    if detail.module_id and not any(isinstance(r, Production) and r.module_id == detail.module_id
                                    and r.station_id == detail.station_id for r in rows):
        raise ValueError("x4_incomplete")
    if stream != "economy" and seen != ships | stations:
        raise ValueError("x4_incomplete")


def supply(manager, item, request, generation, anchor):
    goals = request.x4.goals
    if (item.target.stream != "control" or request.schema_id or request.cursor
            or sum(len(g.ship_ids) for g in goals) > 4
            or len({(g.destination_station_id, g.ware_id) for g in goals}) != len(goals)):
        raise ValueError("invalid_argument")
    # Validate the whole request before the first addressed poll.
    routes, floors = [], {}
    for goal in goals:
        floor = floors.setdefault((goal.station_id, goal.ware_id), goal.keep)
        if floor != goal.keep or len(set(goal.ship_ids)) != len(goal.ship_ids):
            raise ValueError("invalid_argument")
        route = {}
        for key in goal.ship_ids:
            detail = DetailQuery(kind="detail", ship_id=key, station_id=goal.station_id,
                                 destination_station_id=goal.destination_station_id, ware_id=goal.ware_id)
            detail.selection("control")
            route[key] = detail
        routes.append(route)

    allocation = Allocation()
    results = []
    for goal, route in zip(goals, routes):
        observations = {}
        counts = []
        for key, detail in route.items():
            manager.check_world(item, anchor)
            for right in ("collect", "local", "external"):
                manager.service.connections.authorize(item, right, generation)
            page = query(manager, item, request.model_copy(update={"x4": detail}), generation, anchor)
            rows = [r.model_dump() for r in page.x4_details]
            observations[key] = rows
            inventory = stock(rows, goal.destination_station_id, goal.ware_id)
            if inventory:
                counts.append(inventory["quantity"])
        # Sequential samples are not atomic. Never budget against a lower earlier balance.
        current = max(counts) if len(counts) == len(route) else None
        results.append(allocation.plan(goal, observations, current))
    # The last ship's revision cannot describe the whole plan.
    provenance = page.origin.model_copy(update={"view_revision": None, "actions": [], "complete": False})
    return StatePage(view="state.v1", origin=provenance, items=[], next_cursor=None, x4_supply=results)


def query(manager, item, query, generation, anchor):
    reg = manager.service.connections
    if query.subject or query.cursor and isinstance(query.x4, DetailQuery):
        raise ValueError("invalid_argument")
    if isinstance(query.x4, SupplyQuery):
        return supply(manager, item, query, generation, anchor)
    if not isinstance(query.x4, DetailQuery):
        if query.schema_id:
            raise ValueError("invalid_argument")
        page, cursor = manager.directory.catalog(reg, item, anchor, query, generation)
        return StatePage(view="state.v1", origin=origin(reg,item,anchor), items=[], next_cursor=cursor,
                         x4_catalog=page)

    stream = item.target.stream
    query.x4.selection(stream)
    if stream == "control" and reg.actions:
        # A read must not evict the dependencies of an outstanding local confirmation.
        ops = reg.actions.ops
        if ops.core.run(lambda db: db.execute("""SELECT 1 FROM operations
            WHERE owner=? AND kind='gaming_action' AND json_extract(manifest,'$.source_id')=?
            AND state IN ('awaiting_approval','approved','running') LIMIT 1""", (ops.profile,item.source)).fetchone()):
            raise ValueError("busy")
    probe = Probe(item, generation, anchor, query.x4)
    with reg.lock:
        if item.id in manager.probes:
            raise ValueError("busy")
        manager.probes[item.id] = probe
    try:
        # No DB, registry or UI lock is held while waiting for the normal reader.
        point, hello = probe.future.result(timeout=5)
    except TimeoutError:
        raise ValueError("source_unavailable") from None
    finally:
        with reg.lock:
            manager.probes.pop(item.id, None)
    if point.stream_epoch != anchor.stream_epoch or point.world() != anchor.world():
        raise ValueError("x4_world")
    if hello.x4_error or hello.x4_details is None:
        raise ValueError(hello.x4_error or "x4_incomplete")
    provenance = origin(reg,item,point)
    if stream == "control":
        if point.position != hello.last:
            raise ValueError("x4_incomplete")
        if "read_only" in hello.x4_issues:
            # Identity only. Never return an actionable revision of the unrelated overview.
            if (query.x4.ship_id or query.x4.module_id or len(hello.x4_details) != 1
                    or not isinstance(hello.x4_details[0], Station)):
                raise ValueError("x4_incomplete")
            provenance = provenance.model_copy(update={"view_revision": None, "actions": [], "complete": False})
        elif not point.complete:
            raise ValueError("x4_incomplete")
    validate(query.x4, stream, hello.x4_details)
    rows = [r for r in hello.x4_details if not query.schema_id or r.schema_id == query.schema_id]
    return StatePage(view="state.v1", origin=provenance, items=[], next_cursor=None,
                     x4_details=rows, x4_issues=hello.x4_issues)
