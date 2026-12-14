"""Local panel adapter. System owns snapshots and exact scan selection; Core owns jobs."""

from marvin.core.language import tr

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from .contracts import EventFilter

from . import cleanup_batch, history
from .file_operations import Change
from .module import KIND


async def analysis_view(module, cmd):
    files = module.files
    files.check("system_file_metadata")
    files.scope.current(cmd.scope_id)
    identifier = cmd.request_id or files.analysis.latest(cmd.scope_id, cmd.directory)
    if cmd.action == "analyze":
        identifier = await files.submit(cmd.directory, cmd.key, cmd.scope_id,
                                        local=True, force=cmd.refresh)
    elif cmd.action == "cancel" and identifier:
        await files.analysis.cancel(identifier, cmd.scope_id)
    elif cmd.action == "release" and identifier:
        await asyncio.to_thread(files.analysis.release, identifier, cmd.scope_id)
        identifier = None
    if identifier is None:
        return dict(schema_version=3, state="empty", scope_id=cmd.scope_id,
                    directory=cmd.directory, items=[], summary=None, next_offset=None)
    value = await asyncio.to_thread(files.analysis.report, identifier, cmd.scope_id,
        directory=cmd.directory, kind=cmd.view, revision=cmd.revision, offset=cmd.offset,
        name_contains=cmd.query, candidates_only=cmd.candidates, limit=50)
    value["volume_space"] = await asyncio.to_thread(files.volume_space, cmd.scope_id)
    return value


def temperature_page(db, identifier, category, offset, limit, name, level):
    """Keep the summary tied to the selected snapshot even on filtered pages."""
    from .collect import cpu_reading

    result = history.page(db, identifier, category, offset, limit, name, level)
    rows = result.items
    if name or offset or result.next_offset is not None:
        # LHM publishes one metric per row, at most 192 rows. Keep the normal UI page bounded.
        records = db.execute(
            """SELECT payload FROM diagnostic_rows WHERE snapshot=?
               AND json_extract(payload,'$.metrics[0].name')='temperature'
               ORDER BY ordinal LIMIT 1024""", (identifier,))
        rows = [history.ROW.validate_json(payload) for (payload,) in records]
    issues = next((r.issues for r in result.snapshot.sources if r.source == "lhm"), [])
    gpu = next((dict(gpuTemp=m.value, gpuTempMeasuredAt=r.observed_at.timestamp())
                for r in rows if r.source == "nvtemp" for m in r.metrics
                if m.name == "temperature" and m.value is not None), {})
    return dict(result.model_dump(mode="json"), cpuReading=cpu_reading(rows, issues), gpuReading=gpu)


async def inspect(module, cmd):
    files = module.files
    if cmd.category == "files":
        files.check("system_file_metadata")
        if not cmd.scope_id:
            return {"state": "select_folder", "items": []}
        root = files.scope.current(cmd.scope_id)[0]
        if cmd.drive and not root.is_relative_to(Path(cmd.drive)):
            return {"state": "select_folder", "items": []}
        identifier = cmd.job or files.analysis.latest(cmd.scope_id)
        if cmd.action == "collect":
            identifier = await files.submit(".", cmd.key, cmd.scope_id, local=True, force=True)
        if not identifier:
            return {"state": "empty", "items": []}
        return await asyncio.to_thread(files.analysis.report, identifier, cmd.scope_id, kind="files",
            name_contains=cmd.query, min_bytes=cmd.min_bytes, candidates_only=cmd.candidates,
            offset=cmd.offset, limit=15)

    epoch = module.check(cmd.category)
    if cmd.action == "collect":
        job = await module.submit(
            cmd.category, cmd.key,
            EventFilter.model_validate(cmd.events) if cmd.events is not None else None,
        )
        return {"state": "queued", "job": job, "items": []}

    def latest(db):
        page = history.history(db, cmd.category, None, 1)
        if not page.items:
            return None, None
        newest = page.items[0]
        if newest.status == "unavailable":
            older = history.history(db, cmd.category, page.before, history.RETAIN_PER_CATEGORY) if page.before else None
            prior = next((s for s in older.items if s.rows and s.status != "unavailable"), None) if older else None
            if prior:
                return prior, newest
        return newest, None

    from .slow_monitor import INTERVALS, SETTINGS
    enabled = module.monitor.settings.get(SETTINGS.get(cmd.category, cmd.category), True)
    if not cmd.job and not cmd.snapshot:
        module.monitor.observe_page(cmd.category)
        if cmd.category == "connections" and enabled:
            cached = module.monitor.connections
            if cached and cached[0] == module.generation(cmd.category):
                page = cached[2]
                if cmd.known == page["snapshot_id"]:
                    return {"unchanged": True}
                query = cmd.query.casefold()
                rows = [r for r in page["items"] if query in " ".join(str(v) for v in r.values() if v is not None).casefold()]
                return dict(page, state="ready", items=rows[cmd.offset:cmd.offset+15],
                            next_offset=cmd.offset+15 if cmd.offset+15 < len(rows) else None)
    identifier = cmd.snapshot
    if cmd.job:
        files.check("jobs", epoch)
        task = await asyncio.to_thread(module.jobs.get, cmd.job)
        if task["kind"] != KIND:
            raise ValueError("invalid_argument")
        if task["state"] != "succeeded":
            return dict(
                state=task["state"],
                job=cmd.job,
                current=task["checkpoint"],
                total=task["total"],
                error=task["error"],
                items=[],
            )
        identifier = task["result"]["snapshot_id"]
    stale = False
    failure = None
    if not identifier:
        current, failure = await asyncio.to_thread(module.store.run, latest)
        if current:
            age = (datetime.now(UTC) - current.completed_at).total_seconds()
            stale = cmd.category in INTERVALS and age > INTERVALS[cmd.category] * 2 + 60
            identifier = current.snapshot_id
        else:
            identifier = current
    module.check(cmd.category, epoch)
    revision = failure.snapshot_id if failure else identifier
    if cmd.known and revision == cmd.known:
        return {"unchanged": True, "monitoring": enabled, "stale": stale or bool(failure)}
    if not identifier:
        return {"state": "empty", "items": [], "monitoring": enabled}
    result = await module.read(
        cmd.category,
        temperature_page if cmd.category == "temperatures" else history.page,
        identifier,
        cmd.category,
        cmd.offset,
        15,
        cmd.query,
        cmd.events.get("level") if cmd.events else None,
    )
    page = result if cmd.category == "temperatures" else result.model_dump(mode="json")
    return dict(page, state="ready", snapshot_id=revision, monitoring=enabled,
                stale=stale or bool(failure), failed_attempt=failure.model_dump(mode="json") if failure else None)


async def file_action(module, cmd):
    files = module.files
    root, token = files.scope.current(cmd.scope_id)
    if not cmd.root or Path(cmd.root) != root:
        raise ValueError("stale_target")
    if cmd.method == "read":
        return await files.read(
            cmd.path,
            cmd.offset,
            cmd.length,
            recipient=tr("system.panel", "Preview in local Marvin panel"),
            scope_id=token,
        )
    epoch = files.check("system_file_changes")
    files.check("operations", epoch)
    if cmd.method == "cleanup":
        files.check("system_file_metadata", epoch)
        plan = await asyncio.to_thread(
            cleanup_batch.prepare,
            files,
            module.jobs.operations,
            cmd.key,
            cmd.scan,
            epoch,
            token,
        )
    else:
        empty = cmd.method == "empty_recycle"
        changes = (
            []
            if empty
            else [
                Change(
                    method=cmd.method,
                    path=cmd.path,
                    destination=cmd.destination,
                    text=cmd.text,
                )
            ]
        )
        plan = await asyncio.to_thread(
            files.operations.prepare,
            module.jobs.operations,
            cmd.key,
            changes,
            epoch,
            empty=empty,
            scan=cmd.scan,
            scope_id=token,
        )
    return {"operation": plan.plan.operation_id}
