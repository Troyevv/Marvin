"""Local panel adapter. System owns snapshots and exact scan selection; Core owns jobs."""

import asyncio
from pathlib import Path
from .contracts import EventFilter

from . import cleanup_batch, history
from .file_operations import Change
from .file_service import SCAN
from .module import KIND


async def inspect(module, cmd):
    files = module.files
    disk = cmd.category == "files"
    epoch = files.check("system_file_metadata") if disk else module.check(cmd.category)
    root = files.scope.current(cmd.scope_id)[0] if disk and cmd.scope_id else None
    if disk and (not root or not root.is_relative_to(Path(cmd.drive))):
        return {"state": "select_folder", "items": []}
    selection = cmd.scope_id
    if cmd.action == "collect":
        job = (
            await files.submit(".", cmd.key, selection)
            if disk
            else await module.submit(
                cmd.category,
                cmd.key,
                EventFilter.model_validate(cmd.events)
                if cmd.events is not None
                else None,
            )
        )
        return {"state": "queued", "job": job, "items": []}

    def latest(db):
        if disk:
            entry = db.execute(
                "SELECT id FROM file_scans WHERE selection=? ORDER BY rowid DESC LIMIT 1",
                (selection,),
            ).fetchone()
            return entry[0] if entry else None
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
    enabled = disk or module.monitor.settings.get(SETTINGS.get(cmd.category, cmd.category), True)
    if not disk and not cmd.job and not cmd.snapshot:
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
        if task["kind"] != (SCAN if disk else KIND):
            raise ValueError("invalid_argument")
        if task["state"] != "succeeded":
            progress = None
            if disk and task["state"] == "running":
                try:
                    page = await asyncio.to_thread(
                        files.find, cmd.job, "", 0, False, 0, 1, scope_id=selection
                    )
                    progress = page.get("progress_entries")
                except ValueError as exc:
                    if str(exc) != "source_unavailable":
                        raise
            return dict(
                state=task["state"],
                job=cmd.job,
                current=task["checkpoint"],
                total=task["total"],
                progress_entries=progress,
                error=task["error"],
                items=[],
            )
        identifier = task["result"]["scan_id" if disk else "snapshot_id"]
    stale = False
    failure = None
    if not identifier:
        current = await asyncio.to_thread(module.store.run, latest)
        if not disk:
            current, failure = current
        if not disk and current:
            from datetime import UTC, datetime
            age = (datetime.now(UTC) - current.completed_at).total_seconds()
            stale = cmd.category in INTERVALS and age > INTERVALS[cmd.category] * 2 + 60
            identifier = current.snapshot_id
        else:
            identifier = current
    if disk:
        files.check("system_file_metadata", epoch)
        files.scope.current(selection)
    else:
        module.check(cmd.category, epoch)
    revision = failure.snapshot_id if failure else identifier
    if not disk and cmd.known and revision == cmd.known:
        return {"unchanged": True, "monitoring": enabled, "stale": stale or bool(failure)}
    if not identifier:
        return {"state": "empty", "items": [], "monitoring": True if disk else enabled}
    if disk:
        result = await asyncio.to_thread(
            files.find,
            identifier,
            cmd.query,
            cmd.min_bytes,
            cmd.candidates,
            cmd.offset,
            15,
            scope_id=selection,
        )
        # A legal Windows filename can be long. Bound IPC pages by bytes as well as rows.
        import json

        while (
            len(result["items"]) > 1
            and len(json.dumps(result, ensure_ascii=False).encode()) > 90000
        ):
            result["items"].pop()
            result["next_offset"] = cmd.offset + len(result["items"])
        return dict(result, state="ready", snapshot_id=identifier)
    result = await module.read(
        cmd.category,
        history.page,
        identifier,
        cmd.category,
        cmd.offset,
        15,
        cmd.query,
        cmd.events.get("level") if cmd.events else None,
    )
    return dict(result.model_dump(mode="json"), state="ready", snapshot_id=revision, monitoring=enabled,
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
            recipient="Предпросмотр в локальной панели Marvin",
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
            scope_id=token,
        )
    return {"operation": plan.plan.operation_id}
