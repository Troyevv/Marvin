"""Local panel adapter. System owns snapshots and exact scan selection; Core owns jobs."""

import asyncio
from datetime import UTC, datetime
import json
from pathlib import Path
from .contracts import EventFilter

from . import cleanup_batch, disk_scan, history
from .file_operations import Change
from .file_service import SCAN
from .module import KIND


def file_inspection(module, cmd, epoch, job_id):
    """Read the current task and the last published root report independently."""
    files = module.files
    selection = cmd.scope_id
    task = None
    try:
        plan = files.scan_plan(".", selection)
    except ValueError as exc:
        # A past report only needs metadata access. Do not reveal task state
        # if the separate jobs right was revoked while this panel was open.
        if str(exc) != "permission_denied":
            raise
    else:
        task = module.jobs.provider_status(SCAN, plan, job_id)

    def read(db):
        # scope_id can contain reports from MCP scans of individual subdirectories.
        # The panel explicitly requests the scope root, even for a nested grant.
        requested = cmd.snapshot if not cmd.known and (not task or task["state"] != "succeeded") else None
        scan = db.execute(
            """SELECT id, json_extract(summary,'$.published_at') FROM file_scans
               WHERE selection=? AND json_extract(summary,'$.directory')='.'
               AND (? IS NULL OR id=?) ORDER BY rowid DESC LIMIT 1""",
            (selection, requested, requested),
        ).fetchone()
        if scan is None:
            if requested:
                raise ValueError("source_unavailable")
            result = {"state": "empty", "items": [], "snapshot_id": None}
        elif cmd.known == scan[0]:
            result = {"state": "ready", "snapshot_id": scan[0], "report_unchanged": True}
        else:
            page = disk_scan.page(db, scan[0], selection, cmd.query, cmd.min_bytes,
                                  cmd.candidates, cmd.offset, 15)
            result = dict(page, state="ready", snapshot_id=scan[0], completed_at=scan[1])
            # Old snapshots predate the stored publication timestamp. The final
            # measured sample was written immediately before their publication.
            if not result["completed_at"]:
                sample = db.execute(
                    "SELECT observed FROM scan_measurements WHERE job=? AND scope=?",
                    (scan[0], selection),
                ).fetchone()
                if sample:
                    result["measured_at"] = datetime.fromtimestamp(sample[0], UTC).isoformat()
            # Bound IPC pages by encoded bytes as well as row count.
            while len(page["items"]) > 1 and len(json.dumps(result, ensure_ascii=False).encode()) > 90000:
                page["items"].pop()
                result["next_offset"] = cmd.offset + len(page["items"])
        if task and task["state"] != "succeeded":
            result.update(task)
            progress = db.execute(
                "SELECT entries FROM file_scan_progress WHERE id=? AND selection=?",
                (task["job"], selection),
            ).fetchone()
            result["progress_entries"] = progress[0] if progress else None
        return result

    with files.scope.pinned(".", selection, directory=True):
        value = module.store.run(read)
        files.scope.current(selection)
        files.check("system_file_metadata", epoch)
        if task:
            files.check("jobs", plan[0]["epoch"])
        return value


async def inspect(module, cmd):
    files = module.files
    if cmd.category == "files":
        epoch = files.check("system_file_metadata")
        root = files.scope.current(cmd.scope_id)[0] if cmd.scope_id else None
        if not root or not root.is_relative_to(Path(cmd.drive)):
            return {"state": "select_folder", "items": []}
        job_id = cmd.job
        if cmd.action == "collect":
            job_id = await files.submit(".", cmd.key, cmd.scope_id, reuse_active=True)
        return await asyncio.to_thread(file_inspection, module, cmd, epoch, job_id)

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
