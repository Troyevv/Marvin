"""Public System file tools. Paths are relative to the folder selected in local Access."""

import asyncio
from typing import Annotated, Literal

from pydantic import Field
from mcp.types import ToolAnnotations
from marvin.core.config import Model
from marvin.core.file_plan import FileAction, Identifier, ShortPath
from marvin.core.operations import Operation
from marvin.mcp.gateway import ArgumentIssue, PermissionIssue
from marvin.mcp.probe import Key, READ, WRITE, Result, TaskId, result
from . import cleanup_batch
from .analysis_contracts import AnalysisReceipt, AnalysisView
from .file_analytics import canonical
from .file_operations import Change
from .file_scope import FileTargetDenied
from .native_file_snapshot import SnapshotChanged


ANALYSIS = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

TARGET_DENIALS = {
    "add_file": "Windows запретила создание файла в этой папке (FILE_ADD_FILE, код 5). "
                "Выберите папку с правом записи. Разрешения Marvin не меняют права Windows.",
    "filesystem": "Операционная система запретила доступ к объекту. Проверьте права пользователя на файл и папку.",
    "protected": "Marvin защищает этот путь или элемент внутри папки от изменений. "
                 "Защита распространяется в том числе на системные пути и имена, начинающиеся с точки.",
    "hardlink": "У файла несколько жёстких ссылок. Marvin не изменяет такие файлы.",
    "link_or_special": "В цели обнаружена ссылка, переход на другой том или специальный объект.",
}

AnalysisScope = Annotated[Identifier | None, Field(description=(
    "Use the id returned by system_list_file_scopes for the desired drive or folder. "
    "Omit only to use the locally selected default scope."))]
AnalysisDirectory = Annotated[ShortPath, Field(description=(
    'Relative to scope_id from system_list_file_scopes. Use "." for its root or a subfolder '
    'such as "Downloads". Never pass a drive letter, an absolute path or a parent traversal.'),
    examples=[".", "Downloads"])]


def analysis_directory(directory):
    # Validate just the caller's path before queueing or waiting. An invalid
    # path encountered later inside a snapshot is not a caller error.
    try:
        return canonical(directory)
    except ValueError as exc:
        if str(exc) != "invalid_snapshot_path":
            raise
        raise ArgumentIssue("directory", 'нужен относительный путь. Выберите id диска или папки '
                            'из system_list_file_scopes и передайте его как scope_id. '
                            'Для корня укажите directory=".", для подпапки — directory="Downloads"') from None


class FileBytes(Model):
    path: str
    offset: int
    length: int
    size: int
    encoding: Literal["base64"]
    data: str


class StepResult(Model):
    method: FileAction
    destination: str | None
    ordinal: int
    path: str
    outcome: str
    reason: str | None
    estimated_removed_bytes: int
    measured_free_delta: int | None


class CleanupTarget(Model):
    ordinal: int
    path: str
    bytes: int
    provider: str
    outcome: str | None
    reason: str | None


class CleanupPage(Model):
    total: int
    manifest_hash: str
    counts: dict[str, int]
    items: list[CleanupTarget]
    next_offset: int | None


class ScopeInfo(Model):
    id: Identifier
    path: str
    default: bool


def register(gateway, files):
    gateway.errors.update(
        ordinary_token_required="Удалённый анализ требует обычного запуска Marvin. С правами администратора анализ NTFS доступен локально.",
        summary_expired="Проверка итогов устарела. Запросите view=summary с offset=0.",
        snapshot_expired="Снимок освобождён или принадлежит прошлому сеансу. Запустите новый анализ.",
        snapshot_visibility_unavailable="Не удалось подтвердить доступ к данным снимка. Проверьте область и разрешения в Marvin.",
        snapshot_revision_changed="Снимок изменился. Начните страницу с offset=0.",
        snapshot_revision_required="Для следующей страницы передайте revision предыдущего ответа.",
        analysis_incomplete="Для подготовки всей очистки требуется завершённый снимок.",
        analysis_busy="Снимок ещё используется. Отмените анализ перед освобождением.",
        resource_limit="Недостаточно свободной памяти для анализа.",
    )

    def wrap(value):
        from datetime import UTC, datetime
        data = AnalysisView.model_validate(value)
        observed = datetime.fromtimestamp(data.completed_at or data.created_at, UTC).isoformat() if data.created_at else None
        reply = result(data, "system_file_analysis", observed, str(data.revision))
        limitations = []
        if data.reason or data.state != "completed":
            limitations.append(data.reason or data.state)
        if data.state == "completed" and data.summary:
            if not data.fresh:
                limitations.append("changes_detected")
            if data.visibility != "verified" and not data.reason:
                limitations.append("partial_visibility")
            if data.summary.partial or not data.summary.complete:
                limitations.append("partial_coverage")
                limitations.extend(key for key, count in (data.coverage or {}).items() if count)
        if limitations:
            reply.meta.completeness = "partial"
            reply.meta.limitations.extend([*limitations, "point_in_time_observation"])
        return reply

    @gateway.guarded("system_file_metadata", annotations=ANALYSIS,
                     conditions=(("analysis task", "jobs", "additional"),
                                 ("admission is immediate", "system_file_analysis", "additional")))
    async def system_request_file_analysis(
        idempotency_key: Key,
        scope_id: AnalysisScope = None,
        directory: AnalysisDirectory = ".",
        admission: Literal["immediate", "when_idle"] = "immediate",
        refresh: Annotated[bool, Field(description=(
            "For a new scan use true with a NEW idempotency_key. Retry the same key only for "
            "the same request. False allows reuse. Active scans are shared."))] = False,
    ) -> Result[AnalysisReceipt]:
        """Request a complete ordinary-token native RAM analysis of an approved folder/drive.
        For a whole drive, get its id from system_list_file_scopes, pass it as scope_id
        and omit directory or use directory=".". Without scope_id the local default is used.
        directory must be relative to that scope. Never pass a drive letter or absolute path.
        Immediate admission requires system_file_analysis in addition to metadata and jobs;
        an effective standing grant requires no separate confirmation. when_idle waits for local
        inactivity, no fullscreen app and acceptable load. Client assertions of user origin are
        not accepted. For cleanup or a new analysis use refresh=true with a new idempotency_key.
        Repeating a key retrieves that request. Active scans are shared. With refresh=false an
        immediate request skips a known stale completed scan of the same root. A subfolder may
        reuse a historical parent. Check snapshot_reused and the scan interval. Results expire after
        30 idle minutes, eviction, release or session end. Elevated snapshots are local only.
        Read progress/results with system_get_file_analysis; cancel with system_cancel_file_analysis.
        This grants no permission to read content or change files."""
        identifier = await files.submit(analysis_directory(directory), idempotency_key, scope_id,
                                        admission=admission, force=refresh)
        return result(AnalysisReceipt(**await asyncio.to_thread(files.analysis.receipt, identifier, scope_id)),
                      "system_file_analysis")

    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_get_file_analysis(
        request_id: Identifier,
        scope_id: Identifier | None = None,
        directory: Annotated[ShortPath | None, Field(
            description='Relative to scope_id. Omit for the requested subtree. Use "." only for a root scan.',
            examples=[".", "Downloads"])] = None,
        view: Literal["children", "directories", "files", "summary"] = "directories",
        revision: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        offset: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        name_contains: Annotated[str, Field(max_length=128)] = "",
        min_bytes: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        candidates_only: bool = False,
        wait_seconds: Annotated[int, Field(ge=0, le=10)] = 0,
    ) -> Result[AnalysisView]:
        """Read a bounded v3 page and native subtree summary from the shared session snapshot.
        Requires system_file_metadata. Pass the request_id from a request, a Dot completion or
        system_get_file_index. This never scans. Omit directory to read the requested subtree.
        A supplied directory is relative to scope_id, never an absolute path, and must stay within
        the request. Use children for a tree, files for recursive search by name_contains,
        min_bytes or candidates_only, directories for folder sizes. Follow next_offset with the
        same filters and revision. Restart at zero on snapshot_revision_changed.
        After requesting a scan use view=summary and wait_seconds=8 to wait for the result.
        A ready snapshot returns immediately. On timeout read again with the same request_id.
        NTFS returns state only until completed. Values reflect the scan interval. Logical and
        allocated sizes count names, root allocated_unique_bytes deduplicates hard links.
        For a whole NTFS drive scan every page includes scan-time totals for the requested
        subtree. Use view=summary without filters to get them immediately with the largest
        immediate folders. Returned names are checked live. Totals can include entries
        no longer accessible or omitted from the page. For separate large folder scans,
        page_only counts just this page. Request view=summary for checked subtree totals.
        For summary_in_progress repeat with the same request, directory, view and limit,
        passing revision and opaque next_offset as offset within 60 seconds. Null means
        unavailable. Partial results cannot establish that a directory is empty.
        For cleanup use view=files with candidates_only=false for all accessible names and sizes.
        Summary lists only top folders. coverage counts exclusions and can overlap. A completed
        scan can have partial coverage. fresh=false means changes were detected even during a new
        scan. Check snapshot_reused and created_at before requesting another scan. Never infer
        current free space or permission to delete.
        Revocation, lost visibility evidence or elevation blocks publication."""
        if directory is not None:
            directory = analysis_directory(directory)
        if wait_seconds:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait_seconds
            while loop.time() < deadline:
                receipt = await asyncio.to_thread(files.analysis.receipt, request_id, scope_id)
                if receipt["state"] not in ("queued", "running"):
                    break
                await asyncio.sleep(min(.1, max(0, deadline - loop.time())))
        try:
            value = await asyncio.to_thread(files.analysis.external_report, request_id, scope_id,
                directory=directory, kind=view, revision=revision, offset=offset, limit=limit,
                name_contains=name_contains, min_bytes=min_bytes, candidates_only=candidates_only)
        except SnapshotChanged:
            raise ValueError("snapshot_revision_changed") from None
        return wrap(value)

    @gateway.guarded("system_file_metadata", annotations=ANALYSIS,
                     conditions=(("cancel task", "jobs", "additional"),))
    async def system_cancel_file_analysis(request_id: Identifier, scope_id: Identifier | None = None) -> Result[AnalysisReceipt]:
        """Cancel the shared traversal and its related requests. Cancelled NTFS trees are
        discarded. Other readers may retain verified partial data. Does not change files."""
        await files.analysis.cancel(request_id, scope_id)
        return result(AnalysisReceipt(**await asyncio.to_thread(files.analysis.receipt, request_id, scope_id)), "system_file_analysis")

    @gateway.guarded("system_file_metadata", annotations=ANALYSIS)
    async def system_release_file_analysis(request_id: Identifier, scope_id: Identifier | None = None) -> Result[AnalysisReceipt]:
        """Release a terminal shared RAM snapshot and its temporary notification handles.
        All related views expire; immutable file-operation plans remain independently valid."""
        value = await asyncio.to_thread(files.analysis.receipt, request_id, scope_id)
        await asyncio.to_thread(files.analysis.release, request_id, scope_id)
        return result(AnalysisReceipt(**(value | dict(state="expired", snapshot_id=None))), "system_file_analysis")

    @gateway.guarded("system_file_metadata", annotations=ANALYSIS,
                     conditions=(("analysis task", "jobs", "additional"),
                                 ("immediate admission", "system_file_analysis", "additional")))
    async def system_request_file_index_analysis(scope_id: Identifier) -> Result[AnalysisReceipt]:
        """Deprecated compatibility alias for an immediate RAM analysis; no persistent index exists.
        Requires metadata, jobs and system_file_analysis. Prefer system_request_file_analysis with
        an explicit idempotency key. Returns a v3 request identifier for the shared native snapshot."""
        from uuid import uuid4
        identifier = await files.submit(".", uuid4().hex, scope_id)
        return result(AnalysisReceipt(**await asyncio.to_thread(files.analysis.receipt, identifier, scope_id)), "system_file_analysis")

    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_get_file_index(scope_id: Identifier, hours: Annotated[int, Field(ge=1, le=720)] = 24) -> Result[AnalysisView]:
        """Read-only v3 compatibility lookup for a locally approved scope root. Requires
        system_file_metadata. Returns empty when no matching request exists. Never scans.
        Reuse request_id with system_get_file_analysis for pages and searches. For a subfolder
        use system_request_file_analysis with refresh=false to reuse a covering snapshot.
        hours is retained for signature compatibility only. Elevated sessions are excluded."""
        files.scope.current(scope_id)
        identifier = await asyncio.to_thread(files.analysis.latest, scope_id)
        if identifier is None:
            return wrap(dict(request_id="", scope_id=scope_id, directory=".", state="empty", items=[], next_offset=None))
        return wrap(await asyncio.to_thread(files.analysis.external_report, identifier, scope_id, kind="directories"))

    @gateway.guarded("system_inventory", annotations=READ,
                     conditions=(("selected scope", "system_file_metadata", "additional"),))
    async def system_get_volume_history(scope_id: Identifier,
            hours: Annotated[int, Field(ge=1, le=2160)] = 24) -> Result[dict]:
        """Read compact OS capacity/used/free observations for up to 90 days, at most one
        actual point per hour. This requires no filesystem traversal. change24h compares
        actual timestamps about a day apart; missing history and changed capacity remain
        explicit, never filled with zeros or invented observations. File logical bytes
        and historical legacy index measurements are not reported as disk usage."""
        return result(await asyncio.to_thread(files.volume_history, scope_id, hours), "system_volume_history")

    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_list_file_scopes() -> Result[list[ScopeInfo]]:
        """List only locally approved folder and drive roots with their exact scope_id (id).
        Use one returned ID with scan, find, read and prepare. New paths default to the
        selected root. Scan-based cleanup uses the scan's root. Revocation invalidates
        work bound to that ID, including nested roots' old approvals.
        Requires system_file_metadata. Does not grant or change access."""
        epoch = files.check("system_file_metadata")
        scopes = [ScopeInfo(**row) for row in files.scope.list()]
        files.check("system_file_metadata", epoch)
        return result(scopes, "system_files")

    @gateway.guarded(
        "system_file_metadata",
        annotations=ANALYSIS,
        conditions=(("scan task", "jobs", "additional"), ("immediate scan", "system_file_analysis", "additional")),
    )
    async def system_scan_disk(
        idempotency_key: Key, directory: AnalysisDirectory = ".", scope_id: AnalysisScope = None
    ) -> Result[TaskId]:
        """Compatibility name for immediate on-demand native analysis. Requires jobs and the separate
        system_file_analysis permission. No per-call dialog with an effective grant.
        Pick scope_id from system_list_file_scopes. Omit directory or use "." for the root.
        For a subfolder pass a relative directory, never a drive letter or absolute path.
        Use task_id as request_id in system_get_file_analysis or scan_id in system_find_files."""
        return result(
            TaskId(task_id=await files.submit(analysis_directory(directory), idempotency_key, scope_id)),
            "task_manager",
        )

    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_find_files(
        scan_id: Identifier,
        name_contains: Annotated[str, Field(max_length=128)] = "",
        min_bytes: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        candidates_only: bool = False,
        offset: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        scope_id: Identifier | None = None,
        revision: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
    ) -> Result[AnalysisView]:
        """Compatibility name for the v3 session RAM file page. No retained disk index.
        Use the returned revision for subsequent offsets; a changed revision requires restarting at zero.
        Pass request_id as scan_id. Returns checked matches. For page_only use system_get_file_analysis
        with view=summary for the subtree total. Requires system_file_metadata and never starts a scan."""
        try:
            page = await asyncio.to_thread(files.analysis.external_report, scan_id, scope_id,
                kind="files", name_contains=name_contains, min_bytes=min_bytes, candidates_only=candidates_only,
                offset=offset, limit=limit, revision=revision)
        except SnapshotChanged:
            raise ValueError("snapshot_revision_changed") from None
        return wrap(page)

    @gateway.guarded("system_file_read", annotations=READ)
    async def system_read_file(
        path: ShortPath,
        offset: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        length: Annotated[int, Field(ge=1, le=16384)] = 4096,
        scope_id: Identifier | None = None,
    ) -> Result[FileBytes]:
        """Read a byte range of one regular file under the local selection, returned as base64.
        Every call opens a fresh local decision naming the absolute file, offset and maximum length.
        Unavailable UI, revoked grants, timeout or target changes prevent transfer."""
        return result(
            FileBytes(**await files.read(path, offset, length, scope_id=scope_id)), "system_files"
        )

    async def prepare(key, changes, scan=None, empty=False, bin_paths=(), scope_id=None):
        epoch = files.check("system_file_changes")
        files.check("operations", epoch)
        try:
            operation = await asyncio.to_thread(
                files.operations.prepare,
                files.jobs.operations,
                key,
                changes,
                epoch,
                scan=scan,
                empty=empty,
                bin_paths=bin_paths, scope_id=scope_id,
            )
        except FileTargetDenied as exc:
            files.check("system_file_changes", epoch)
            files.check("operations", epoch)
            field = "paths" if scan else "changes"
            prefix = f"{field}[{exc.index}]. " if exc.index is not None else ""
            raise PermissionIssue(prefix + TARGET_DENIALS[exc.reason] + " План не создан.") from None
        return result(operation, "operations")

    conditions = (("immutable plan", "operations", "additional"),)

    @gateway.guarded("system_file_changes", annotations=WRITE, conditions=conditions)
    async def system_prepare_file_changes(
        idempotency_key: Annotated[Key, Field(examples=["recycle-1"])],
        changes: Annotated[list[Change], Field(min_length=1, max_length=32,
            examples=[[{"method": "recycle", "path": "Downloads/old.zip"}]])],
        scope_id: AnalysisScope = None,
    ) -> Result[Operation]:
        """Prepare one local approval for up to 32 steps including expanded directories.
        Requires system_file_changes and operations. Use the analysis scope_id and exact items[].path
        relative to that scope. Omission uses the local default, which may be a different drive.
        Seeing metadata does not grant write access. Protected paths, dot-prefixed names and
        links can block the whole plan. permission_denied may identify the zero-based changes
        index and a filesystem or policy restriction. Do not retry unchanged or bypass a denial.
        Destinations must be absent.
        create_text/replace_text require text (UTF-8, max 65536 bytes); copy/move require destination.
        recycle uses the Windows shell. delete permanently removes a file. Poll operations_get,
        then system_get_file_report with operation_id for details. Never replay needs_review."""
        return await prepare(idempotency_key, changes, scope_id=scope_id)

    @gateway.guarded("system_file_changes", annotations=WRITE, conditions=conditions)
    async def system_prepare_cleanup(
        idempotency_key: Key,
        mode: Literal["temporary", "empty_recycle", "all_scan_candidates"],
        paths: Annotated[list[ShortPath], Field(max_length=32)],
        scan_id: Identifier | None = None,
        scope_id: Identifier | None = None,
    ) -> Result[Operation]:
        """Prepare a local approval plan. Requires system_file_changes and operations.
        For temporary and all_scan_candidates pass the completed analysis request_id as scan_id.
        Both require system_file_metadata and use that scan's scope_id even when omitted.
        For temporary pass exact scope-relative items[].path values with temporary_candidate=true.
        For other files use system_prepare_file_changes. For empty_recycle omit scan_id.
        Use scope_id or the current default and list original relative names, or supply paths=[]
        for all eligible files originally inside that scope. More than 32 recycle entries use one paged manifest.
        For all_scan_candidates pass paths=[] and a completed scan_id. One approval binds the entire exact candidate manifest; page it with system_get_cleanup_targets. A later bin entry is outside that plan. No general undo. Poll operations_get and system_get_file_report."""
        if mode == "all_scan_candidates":
            if paths or not scan_id:
                raise ValueError("invalid_argument")
            epoch = files.check("system_file_changes")
            files.check("operations", epoch)
            files.check("system_file_metadata", epoch)
            scope_id = await asyncio.to_thread(files.analysis.external_access, scan_id, scope_id)
            return result(
                await asyncio.to_thread(
                    cleanup_batch.prepare,
                    files,
                    files.jobs.operations,
                    idempotency_key,
                    scan_id,
                    epoch, scope_id,
                ),
                "operations",
            )
        if mode == "empty_recycle":
            if scan_id:
                raise ValueError("invalid_argument")
            return await prepare(idempotency_key, [], empty=True, bin_paths=paths, scope_id=scope_id)
        if not paths or not scan_id:
            raise ValueError("invalid_argument")
        files.check("system_file_metadata")
        scope_id = await asyncio.to_thread(files.analysis.external_access, scan_id, scope_id)
        return await prepare(
            idempotency_key, [Change(method="delete", path=p) for p in paths], scan_id, scope_id=scope_id
        )

    @gateway.guarded("system_file_changes", annotations=READ, conditions=conditions)
    async def system_get_file_report(
        operation_id: Identifier,
    ) -> Result[list[StepResult]]:
        """Read per-target outcomes, skips, errors, estimated removed bytes and observed free-space change.
        Use after operations_get, including failed, partially_succeeded and needs_review.
        filesystem_access_denied means the OS denied access before a change. PermissionError:5
        means Windows denied access. For needs_review verify the actual state before any new plan.
        Recycle reports zero estimated removed bytes. Simultaneous disk activity can affect the measured delta."""
        epoch = files.check("system_file_changes")
        files.check("operations", epoch)
        op = await asyncio.to_thread(files.jobs.operations.get, operation_id, True)
        if op.plan.action != "file_changes":
            raise ValueError("invalid_argument")
        items = [
            StepResult(**row)
            for row in await asyncio.to_thread(files.operations.report, op)
        ]
        files.check("system_file_changes", epoch)
        files.operations.inspect(op.plan)
        return result(items, "system_files")

    @gateway.guarded("system_file_changes", annotations=READ, conditions=conditions)
    async def system_get_cleanup_targets(
        operation_id: Identifier,
        offset: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> Result[CleanupPage]:
        """Page the fixed targets and per-file outcomes of a batch cleanup plan. Reuse next_offset.
        Requires the current local folder selection and operations grant. Later scan results never add targets."""
        epoch = files.check("system_file_changes")
        files.check("operations", epoch)
        op = await asyncio.to_thread(files.jobs.operations.get, operation_id, True)
        page = await asyncio.to_thread(
            cleanup_batch.page, files.store, op.plan, offset, limit
        )
        files.check("system_file_changes", epoch)
        files.operations.inspect(op.plan)
        return result(CleanupPage(**page), "system_files")
