"""Public System file tools. Paths are relative to the folder selected in local Access."""

import asyncio
from typing import Annotated, Literal

from pydantic import Field
from marvin.core.config import Model
from marvin.core.file_plan import FileAction, Identifier, ShortPath
from marvin.core.operations import Operation
from marvin.mcp.probe import Key, READ, WRITE, Result, TaskId, result
from . import cleanup_batch
from .file_operations import Change


class Skip(Model):
    path: str
    reason: str


class Summary(Model):
    directory: str
    entries: int
    directories: int
    logical_bytes: int
    observed_entries: int
    size_model: Literal["logical_per_entry"]
    skipped: dict[str, int]
    examples: list[Skip]
    partial: bool
    groups: dict[str, int]


class Entry(Model):
    path: str
    bytes: int
    provider: str | None
    reason: str | None
    method: Literal["delete"] | None


class Page(Model):
    summary: Summary | None
    items: list[Entry]
    next_offset: int | None
    progress_entries: int | None = None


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
    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_list_file_scopes() -> Result[list[ScopeInfo]]:
        """List only locally approved folder and drive roots with their exact scope_id (id).
        Use one returned ID with scan, find, read and prepare. Omitting scope_id uses the
        default root. Revocation invalidates work bound to that ID, including nested roots'
        old approvals. Requires system_file_metadata. Does not grant or change access."""
        epoch = files.check("system_file_metadata")
        scopes = [ScopeInfo(**row) for row in files.scope.list()]
        files.check("system_file_metadata", epoch)
        return result(scopes, "system_files")

    @gateway.guarded(
        "system_file_metadata",
        annotations=READ,
        conditions=(("scan task", "jobs", "additional"),),
    )
    async def system_scan_disk(
        idempotency_key: Key, directory: ShortPath = ".", scope_id: Identifier | None = None
    ) -> Result[TaskId]:
        """Queue a logical-byte scan beneath the locally selected folder or drive. Paths are relative.
        Poll marvin_get_task, cancel with marvin_cancel_task. Use task_id as scan_id in system_find_files."""
        return result(
            TaskId(task_id=await files.submit(directory, idempotency_key, scope_id)),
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
    ) -> Result[Page]:
        """Page the four retained scan results, largest first. Shows logical distribution, exclusions,
        partial coverage and provider-attributed cleanup candidates. During traversal progress_entries counts inspected names."""
        page = Page(
            **await asyncio.to_thread(
                files.find,
                scan_id,
                name_contains,
                min_bytes,
                candidates_only,
                offset,
                limit, scope_id=scope_id,
            )
        )
        return result(page, "system_files")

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
        return result(
            await asyncio.to_thread(
                files.operations.prepare,
                files.jobs.operations,
                key,
                changes,
                epoch,
                scan=scan,
                empty=empty,
                bin_paths=bin_paths, scope_id=scope_id,
            ),
            "operations",
        )

    conditions = (("immutable plan", "operations", "additional"),)

    @gateway.guarded("system_file_changes", annotations=WRITE, conditions=conditions)
    async def system_prepare_file_changes(
        idempotency_key: Key,
        changes: Annotated[list[Change], Field(min_length=1, max_length=32)],
        scope_id: Identifier | None = None,
    ) -> Result[Operation]:
        """Prepare local approval for explicit files or a directory expanded to 32 individual steps. Paths are relative; destinations must be absent.
        create_text/replace_text require text (UTF-8, max 65536 bytes); copy/move require destination.
        recycle uses the Windows shell; delete permanently removes a file. Poll operations_get; request a fresh rollback where available."""
        return await prepare(idempotency_key, changes, scope_id=scope_id)

    @gateway.guarded("system_file_changes", annotations=WRITE, conditions=conditions)
    async def system_prepare_cleanup(
        idempotency_key: Key,
        mode: Literal["temporary", "empty_recycle", "all_scan_candidates"],
        paths: Annotated[list[ShortPath], Field(max_length=32)],
        scan_id: Identifier | None = None,
        scope_id: Identifier | None = None,
    ) -> Result[Operation]:
        """Prepare permanent removal of named temporary candidates from the referenced scan. For empty_recycle
        omit scan_id and list original relative names, or supply paths=[] for all eligible files originally inside the local selection. More than 32 recycle entries use one paged manifest.
        For all_scan_candidates pass paths=[] and a completed scan_id. One approval binds the entire exact candidate manifest; page it with system_get_cleanup_targets. A later bin entry is outside that plan. No general undo. Poll operations_get and system_get_file_report."""
        if mode == "all_scan_candidates":
            if paths or not scan_id:
                raise ValueError("invalid_argument")
            epoch = files.check("system_file_changes")
            files.check("operations", epoch)
            files.check("system_file_metadata", epoch)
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
        return await prepare(
            idempotency_key, [Change(method="delete", path=p) for p in paths], scan_id, scope_id=scope_id
        )

    @gateway.guarded("system_file_changes", annotations=READ, conditions=conditions)
    async def system_get_file_report(
        operation_id: Identifier,
    ) -> Result[list[StepResult]]:
        """Read per-target outcomes, skips, errors, estimated removed bytes and observed free-space change.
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
