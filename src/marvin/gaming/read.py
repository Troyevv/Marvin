"""Queries on immutable, bounded projections only. No path or expression language."""

import json
import time
from uuid import uuid4

from marvin.core.models import now
from marvin.mcp.dependencies import before_publication
from marvin.mcp.results import Result
from . import models as m
from .imports import FORMAT_DETAILS


def capabilities(allowed, supported=True):
    return [
        dict(
            kind=kind,
            state="available" if allowed and kind == "snapshots" else "unavailable",
            reason=None
            if allowed and kind == "snapshots"
            else "needs_access"
            if kind == "snapshots" and supported
            else "unsupported",
        )
        for kind in ("snapshots", "live_telemetry", "commands")
    ]


def state(source):
    ref = source.latest or {}
    return dict(
        game_id=source.profile.game_id,
        source_id=source.id,
        label="Сохранения " + source.profile.title,
        state=source.state,
        saved_at=ref.get("saved_at"),
        latest_snapshot_id=ref.get("snapshot_id"),
        capabilities=capabilities(True),
    )


def status(source):
    ready = bool(
        source.latest and not source.pending and not source.failure and not source.task and source.observed
    )
    return dict(
        source=state(source),
        latest_snapshot=source.latest,
        last_observed_at=source.observed,
        newer_completed_save=True if source.verified else False if ready else None,
        freshness="newer_available" if source.verified else "latest_known" if ready else "unknown",
        **{
            "import": dict(
                state=source.state,
                progress_percent=source.progress,
                reason=source.failure,
                task_id=source.task,
            )
        },
    )


def games(service):
    result = []
    for key, game in service.games.items():
        sources = [state(s) for s in service.sources.values() if s.profile.game_id == key]
        allowed = bool(sources)
        if not allowed and key in service.profiles:
            sources.append(
                dict(
                    source_id="pending." + key,
                    game_id=key,
                    label="Сохранения",
                    state="needs_access",
                    latest_snapshot_id=None,
                    saved_at=None,
                    capabilities=capabilities(False),
                )
            )
        result.append(
            dict(
                **game,
                profile_state="available" if key in service.profiles else "missing",
                capabilities=capabilities(allowed, key in service.profiles),
                sources=sources,
            )
        )
    return sorted(result, key=lambda g: (not g["running"], g["profile_state"] != "available", g["game_id"]))


def row(number, columns, values):
    return dict(
        row_id=str(number),
        cells=[
            dict(field_id=key, value=value, unknown_reason="not_recorded" if value is None else None)
            for key, value in zip(columns, values, strict=True)
        ],
    )


def sections(projection):
    result = []
    for section in projection["sections"]:
        view = section["view"]
        fields = view["fields"]
        columns = [f["field_id"] for f in fields]
        rows = [row(i, columns, values) for i, values in enumerate(section["rows"])]
        result.append(
            dict(
                section_id=view["view_id"],
                title=view["title"],
                fields=fields,
                rows=rows,
                total_rows=section["total"],
                truncated=len(rows) < section["total"],
            )
        )
    return result


def filtered(view, values, query, search=""):
    from .projection import typed

    fields = {f.field_id: (idx, f) for idx, f in enumerate(view.fields)}
    keys = query.columns or list(fields)
    if (
        len({s.field for s in query.sort}) != len(query.sort)
        or len(set(keys)) != len(keys)
        or set(keys) - fields.keys()
    ):
        raise ValueError("invalid_argument")
    selected = list(enumerate(values))
    if search:
        selected = [
            (i, r)
            for i, r in selected
            if any(search.casefold() in str(v).casefold() for v in r if v is not None)
        ]
    for filt in query.filters:
        idx, f = fields.get(filt.field, (None, None))
        if not f or filt.op not in f.filter_ops or isinstance(filt.value, list) != (filt.op == "in"):
            raise ValueError("invalid_argument")
        args = filt.value if filt.op == "in" else [filt.value]
        if len({type(v) for v in args}) != 1 or None in args and filt.op not in ("eq", "in"):
            raise ValueError("invalid_argument")
        target = [typed(f, value) for value in args]

        def matches(value):
            if filt.op in ("eq", "in"):
                return typed(f, value) in target
            if value is None:
                return False
            if filt.op == "contains":
                return target[0].casefold() in value.casefold()
            number = typed(f, value)
            return number >= target[0] if filt.op == "gte" else number <= target[0]

        selected = [(i, r) for i, r in selected if matches(r[idx])]
    for sort in reversed(query.sort or view.default_sort):
        idx, f = fields.get(sort.field, (None, None))
        if not f or not f.sortable:
            raise ValueError("invalid_argument")
        # Unknown values never outrank measured values, even in a top-N query.
        descending = sort.direction == "desc"
        selected.sort(
            key=lambda pair: ((pair[1][idx] is None) != descending, typed(f, pair[1][idx])),
            reverse=descending,
        )
    return keys, selected, [fields[k][0] for k in keys]


def page(service, data, query, revision, generation, offset, total):
    public = []
    size = 1600
    for item in data[: query.limit]:
        cost = len(json.dumps(item, ensure_ascii=False).encode()) + 1
        if size + cost > 32768:
            if not public:
                raise ValueError("resource_limit")
            break
        public.append(item)
        size += cost
    cursor = None
    if offset + len(public) < total:
        cursor = uuid4().hex
        with service.lock:
            if len(service.cursors) >= 512:
                service.cursors.pop(next(iter(service.cursors)))
            service.cursors[cursor] = (
                time.monotonic() + 600,
                generation,
                query.model_dump(exclude={"cursor", "snapshot_id"}),
                revision,
                offset + len(public),
            )
    return dict(items=public, next_cursor=cursor)


def read(service, name, query, output, *, delivery=True):
    source = service.get(query.source_id) if isinstance(query, m.Source) else None
    remote = isinstance(query, m.Refresh)
    generation = service.authorize(source, remote=remote)
    revision = service.revision
    remote_epoch = source.remote_epoch if remote else None

    def guard():
        service.authorize(source, generation, remote)
        if (not source and revision != service.revision) or (remote and source.remote_epoch != remote_epoch):
            raise ValueError("permission_denied")
        if source:
            with source.scope.pinned(".", source.token, directory=True):
                pass

    if delivery:
        before_publication(guard)
    guard()
    ref = (source.latest if source else None) or {}
    snap = getattr(query, "snapshot_id", None) or ref.get("snapshot_id")
    offset = 0
    if getattr(query, "cursor", None):
        entry = service.cursors.get(query.cursor)
        if (
            not entry
            or entry[0] < time.monotonic()
            or entry[2] != query.model_dump(exclude={"cursor", "snapshot_id"})
        ):
            raise ValueError("cursor_expired")
        if entry[1] != generation:
            raise ValueError("permission_denied")
        if getattr(query, "snapshot_id", None) not in (None, entry[3]):
            raise ValueError("cursor_expired")
        snap, offset = entry[3:]
    if isinstance(query, m.Games):
        with service.lock:
            items = [
                g
                for g in games(service)
                if (not query.running_only or g["running"])
                and (not query.game_id or g["game_id"] == query.game_id)
            ]
        keys = tuple(g["game_id"] for g in items)
        if query.cursor and snap != (keys, revision):
            raise ValueError("cursor_expired")
        data = page(
            service,
            items[offset : offset + query.limit],
            query,
            (keys, revision),
            generation,
            offset,
            len(items),
        )
    elif remote:
        data = service.refresh(source, query.idempotency_key)
    elif name == "gaming_get_source_status":
        data = status(source)
    else:
        if not snap and source.failure in ("unsupported_format", "unsupported_version", "resource_limit"):
            raise ValueError(source.failure)
        ref, projection = service.repo.projection(source.id, snap, getattr(query, "cursor", None))
        if name == "gaming_get_overview":
            data = dict(snapshot=ref, sections=sections(projection))
            while len(json.dumps(data, ensure_ascii=False).encode()) > 7450:
                largest = max(reversed(data["sections"]), key=lambda s: len(s["rows"]))
                if not largest["rows"]:
                    raise ValueError("resource_limit")
                largest["rows"].pop()
                largest["truncated"] = True
        elif name == "gaming_list_views":
            data = dict(snapshot=ref, views=projection["views"])
        else:
            view = next((v for v in projection["views"] if v["view_id"] == query.view_id), None)
            if not view:
                raise ValueError("invalid_argument")
            columns, selected, indexes = filtered(
                m.View.model_validate(view), projection["rows"][query.view_id], query
            )
            # Build cells only for the requested window.
            items = [
                row(i, columns, [r[idx] for idx in indexes])
                for i, r in selected[offset : offset + query.limit]
            ]
            data = page(service, items, query, snap, generation, offset, len(selected))
            data.update(
                snapshot_id=snap, view_id=query.view_id, view_schema_version=view["view_schema_version"]
            )
    limits = list(ref.get("limitations", []))
    if (
        name == "gaming_get_source_status"
        and source.failure == "unsupported_format"
        and source.detail in FORMAT_DETAILS
    ):
        limits.append(source.detail)
    if source and (not ref or status(source)["freshness"] != "latest_known" or ref != source.latest):
        limits.append("last_known" if ref else "snapshot_unavailable")
    result = Result[output](
        data=data,
        meta=dict(
            source="gaming",
            source_time=ref.get("saved_at"),
            observed_at=ref.get("observed_at") or (source.observed if source else None),
            generated_at=now(),
            revision=ref.get("snapshot_id"),
            completeness="partial" if limits else "complete",
            limitations=limits,
        ),
    )
    if len(result.model_dump_json(by_alias=True).encode()) > 32768:
        raise ValueError("resource_limit")
    guard()
    return result


def assistant_context(service, process):
    """Only discovery metadata. The recipient chooses fields, rows and filters via MCP."""
    with service.lock:
        matches = [s for s in service.sources.values()
                   if process in {b.casefold() for b in s.profile.binaries}]
        if len(matches) != 1 or not matches[0].latest:
            return None
        source = matches[0]
        generation = service.authorize(source)
        snapshot = source.latest["snapshot_id"]
        freshness = status(source)["freshness"]

    def guard():
        service.authorize(source, generation)
        if not source.latest or source.latest["snapshot_id"] != snapshot:
            raise ValueError("permission_denied")

    selector = m.Snapshot(source_id=source.id, snapshot_id=snapshot)
    available = read(service, "gaming_list_views", selector, m.Views, delivery=False)
    ref = available.data.snapshot
    info = dict(game_id=source.profile.game_id, available=True, source_type="save",
                source_id=source.id, snapshot_id=snapshot, source_time=ref.saved_at,
                observed_at=ref.observed_at, freshness=freshness, completeness=ref.completeness,
                views=[v.view_id for v in available.data.views],
                tools=["gaming_get_source_status", "gaming_list_views", "gaming_query_view", "gaming_get_overview"])
    guard()
    return (generation, source.id, snapshot), info, guard
