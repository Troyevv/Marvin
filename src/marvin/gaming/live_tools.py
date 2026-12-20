"""Public live surface. All fields are allow-listed. Never expose the private checkpoint."""

import asyncio
from datetime import datetime, UTC
import inspect
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from marvin.core.models import now
from marvin.mcp.dependencies import before_publication
from marvin.mcp.results import Result
from .models import Id, Key
from .stream import Action, Fact, Position, World, checkpoint


class Catalogue(Model):
    game_id: Id | None = None
    kind: Literal["journal", "telemetry", "api", "producer"] | None = None
    campaign: Key | None = None
    branch: Key | None = None


class Select(Model):
    source_id: Key


class Refresh(Select):
    pass


class Requested(Model):
    source_id: Key
    state: Literal["requested"] = "requested"


class Query(Select):
    subject: Key | None = None
    direction: Literal["asc", "desc"] = "asc"
    limit: int = Field(20, ge=1, le=40)
    cursor: Key | None = None


class History(Query):
    branch: Key | None = None
    stream_epoch: Position | None = None
    after_position: Position | None = None
    kind: Literal["measurement", "transition"] | None = None
    since_ms: Position | None = None
    until_ms: Position | None = None


class Origin(World):
    device_id: str
    game_id: Id
    source_id: Key
    kind: str
    producer: Key
    stream: Key
    view_revision: Key | None
    revision: Position | None
    stream_epoch: Position | None
    position: Position | None
    earliest: Position | None
    observed: str | None
    committed: str | None
    status: str
    gap: bool
    stale: bool
    complete: bool
    actions: list[Action]
    views: list[Literal["state.v1", "history.v1"]]


class Sources(Model):
    items: list[Origin]


class Record(Fact):
    campaign: Key | None
    branch: Key | None
    session: Key | None
    stream_epoch: Position


class Page(Model):
    view: Literal["state.v1", "history.v1"]
    origin: Origin
    items: list[Record]
    next_cursor: Key | None


def origin(registry, item, point):
    status = registry.health.get(item.id, "waiting") if item.permit.collect else "paused"
    stale = (not point or status != "ready" or
             (datetime.now(UTC) - datetime.fromisoformat(point.observed)).total_seconds()
             > (7200 if item.adapter == "api" else 60))
    return Origin(device_id=registry.device, game_id=item.game, source_id=item.id, kind=item.adapter,
                  producer=item.target.producer, stream=item.target.stream,
                  status=status, gap=status == "gap" or bool(point and point.gap), stale=stale,
                  complete=bool(point and point.complete), views=["state.v1", "history.v1"],
                  actions=[action for action in (point.actions if point and not stale else [])
                           if getattr(item.permit, action)],
                  **{field:getattr(point, field, None) for field in
                     ("campaign", "branch", "session", "view_revision", "revision", "stream_epoch",
                      "position", "earliest", "observed", "committed")})


def page(registry, item, point, query, generation, db):
    history = isinstance(query, History)
    view = "history.v1" if history else "state.v1"
    scope = (view, query.model_dump_json(exclude={"cursor"}), generation, item.epoch,
             point.view_revision if point else None)
    offset = 0
    if query.cursor:
        saved = registry.cursors.get(query.cursor)
        if not saved or saved[0] != scope or time.monotonic() >= saved[2]:
            raise ValueError("cursor_expired")
        offset = saved[1]
    sql = ("SELECT body,campaign,branch,session,stream_epoch FROM live_facts"
           if history else "SELECT body FROM live_state") + " WHERE source=?"
    params = [item.id]
    for key, clause in (("subject","subject=?"), ("branch","branch=?"), ("stream_epoch","stream_epoch=?"),
                        ("after_position","position>?"), ("kind","kind=?"),
                        ("since_ms","occurred>=?"), ("until_ms","occurred<?")):
        value = getattr(query, key, None)
        if value is not None:
            sql += " AND " + clause
            params.append(value)
    sql += " ORDER BY " + ("rowid " if history else "subject ") + query.direction + " LIMIT ? OFFSET ?"
    rows = db.execute(sql, (*params, query.limit+1, offset)).fetchall()
    cursor = None
    if len(rows) > query.limit:
        cursor = uuid4().hex
        if len(registry.cursors) >= 512:
            del registry.cursors[next(iter(registry.cursors))]
        registry.cursors[cursor] = (scope, offset+query.limit, time.monotonic()+600)
    records = []
    for row in rows[:query.limit]:
        world = row[1:] if history else (*point.world(), point.stream_epoch)
        records.append(Record(**Fact.model_validate_json(row[0]).model_dump(), campaign=world[0],
                              branch=world[1], session=world[2], stream_epoch=int(world[3])))
    return Page(view=view, origin=origin(registry, item, point), items=records, next_cursor=cursor)


def execute(registry, query, *, delivery=True):
    generation = registry.access.generation(registry.grant)
    with registry.lock:
        items = tuple(item for item in registry.items.values() if item.permit.external
                      and (isinstance(query, Catalogue) or item.id == query.source_id))
    if not items and not isinstance(query, Catalogue):
        raise ValueError("permission_denied")

    def guard():
        if not registry.active or registry.access.generation(registry.grant) != generation:
            raise ValueError("permission_denied")
        for item in items:
            registry.authorize(item, "external", generation)

    guard()
    if delivery:
        before_publication(guard)

    def select(db):
        if isinstance(query, Catalogue):
            sources = [origin(registry, i, checkpoint(db, i)) for i in items]
            return Sources(items=[src for src in sources if all(getattr(src, k) == v
                            for k, v in query.model_dump(exclude_none=True).items())])
        item = items[0]
        return page(registry, item, checkpoint(db, item), query, generation, db)

    if isinstance(query, Refresh):
        registry.refresh(items[0])
        data = Requested(source_id=items[0].id)
    elif isinstance(query, (Catalogue, Query)):
        with registry.lock:
            data = registry.store.run(select)
    else:
        if not registry.actions:
            raise ValueError("source_unavailable")
        data = registry.actions.request(items[0], query)
    guard()
    return data


SPECS = {
    "request_refresh": (Refresh, Requested, "Wake an enabled collector subject to rate limits. Requires refresh permit. Calls may coalesce."),
    "list_sources": (Catalogue, Sources, "List up to 16 explicitly shared streams. Filters use exact IDs. "
                     "Compare sources only with proven common world keys. Positions are local to stream epochs."),
    "query_state": (Query, Page, "Latest numeric value and unit per subject in the active world, sorted by subject."),
    "query_history": (History, Page, "Retained facts in ingestion order. Filter positions within stream_epoch, "
                      "UTC milliseconds since inclusive and until exclusive. Check gap and earliest before inferring absence."),
}
HELP = (" Requires gaming_read and local external permission. Reads use committed projections. Times UTC, occurred_ms "
        "is Unix milliseconds or null if unknown. For pages repeat the same query with next_cursor within 600 s. "
        "Restart on cursor_expired. Errors include permission_denied, invalid_argument, source_unavailable, resource_limit.")


def register_live(gateway, service):
    from marvin.mcp.probe import READ, WRITE

    def install(name, model, output, description):
        async def handler(**kwargs):
            data = await asyncio.to_thread(execute, service.connections, model.model_validate(kwargs))
            point = getattr(data, "origin", None)
            limits = [k for k in ("stale", "gap") if point and getattr(point, k)]
            if point and not point.complete:
                limits.append("partial")
            result = Result[output](data=data, meta=dict(source="gaming", source_time=None,
                observed_at=point.observed if point else None, generated_at=now(),
                revision=point.view_revision if point else None, completeness="partial" if limits else "complete",
                limitations=limits))
            if len(result.model_dump_json().encode()) > 32768:
                raise ValueError("resource_limit")
            return result

        handler.__name__ = "marvin_gaming_" + name
        handler.__signature__ = inspect.Signature([
            inspect.Parameter(k, inspect.Parameter.KEYWORD_ONLY, annotation=f.rebuild_annotation(),
                              default=inspect.Parameter.empty if f.is_required() else f.get_default())
            for k, f in model.model_fields.items()], return_annotation=Result[output])
        gateway.guarded("gaming_read", annotations=WRITE if name.startswith(("prepare", "request")) else READ,
                        description=description + HELP)(handler)

    from .actions import ACTIONS
    for name, spec in (SPECS | ACTIONS).items():
        install(name, *spec)
