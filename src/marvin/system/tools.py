"""MCP entry points for local read-only Windows diagnostics."""

from typing import Annotated, Literal
from pydantic import Field
from mcp.types import ToolAnnotations

from marvin.mcp.probe import READ, Key, Result, TaskId, result
from . import history
from .contracts import Category, EventFilter, EvidencePage, HistoryPage, Id, Page

Offset = Annotated[int, Field(ge=0, le=100000)]
Limit = Annotated[int, Field(ge=1, le=20)]
SCOPES = (
    ("network categories", "system_network", "additional"),
    ("events", "system_event_metadata", "additional"),
)


class DiagnosticResult[T](Result[T]):
    status: Literal["ok", "partial"] = "ok"


def response(data, snapshots):
    sources = [source for snapshot in snapshots for source in snapshot.sources]
    at = max((source.observed_at for source in sources), default=None)
    base = result(
        data,
        "system.sqlite",
        at.isoformat() if at else None,
        snapshots[0].snapshot_id if len(snapshots) == 1 else None,
    )
    issues = sorted(
        {f"{source.source}:{issue}" for source in sources for issue in source.issues}
    )
    if issues:
        base.meta.completeness = "partial"
        base.meta.limitations = issues
    return DiagnosticResult(
        data=data,
        meta=base.meta,
        request_id=base.request_id,
        status="partial" if issues else "ok",
    )


def register(mcp, system):
    @mcp.guarded(
        "system_inventory",
        annotations=ToolAnnotations(
            readOnlyHint=True, idempotentHint=True, openWorldHint=True
        ),
        conditions=SCOPES + (("always", "jobs", "additional"),),
    )
    async def system_collect_snapshot(
        category: Category,
        idempotency_key: Key,
        event_filter: EventFilter | None = None,
    ) -> Result[TaskId]:
        """Queue a read-only Windows diagnostic. Poll marvin_get_task(task_id), cancel with
        marvin_cancel_task. On success read system_get_snapshot using result.snapshot_id.
        Requires system_inventory and jobs, plus system_network for network data or
        system_event_metadata for events. Persisted locally, bounded to 1024 rows/2 MiB per
        source. Repeat the same key and request in the same grant session to reuse the task.
        Use hardware for board, BIOS, CPU, DIMMs, active monitors and present non-Net PnP
        devices with drivers. Use gpu, storage and adapters for their respective inventories.
        Native sources have 15 s, the initial Windows OS query 45 s, and the six CPU intervals 48 s. Event filters apply only
        to System log headers. Reachability sends at most two local ICMP echoes, no user target.
        Errors include permission_denied, invalid_argument, queue_full and conflict."""
        return result(
            TaskId(
                task_id=await system.submit(category, idempotency_key, event_filter)
            ),
            "task_manager",
        )

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_get_snapshot(
        category: Category,
        snapshot_id: Id,
        name_contains: Annotated[str, Field(max_length=128)] = "",
        offset: Offset = 0,
        limit: Limit = 20,
    ) -> DiagnosticResult[Page]:
        """Read immutable diagnostic rows and per-source coverage/errors. Use the category
        and ID from collection/history. Reuse name_contains (case-insensitive literal) and
        next_offset to page. Items include measurement units, null reasons and original UTC
        observation times. For hardware use [board], [bios], [processor], [dimm], [monitor]
        or [pnp] in name_contains, or search a slot, model, class or driver provider. DIMM
        rates are in MT/s. PnP version is the driver version. Missing characteristics mean
        not_reported unless a more specific reason is given. Match storage physical and
        reliability only on a unique non-empty opaque device_id.
        No command lines or event message payloads. Requires the same
        data grants as collection. Expired or mismatched ID returns source_unavailable."""
        data = await system.read(
            category, history.page, snapshot_id, category, offset, limit, name_contains
        )
        return response(data, [data.snapshot])

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_list_snapshots(
        category: Category,
        before: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None,
        limit: Limit = 10,
    ) -> DiagnosticResult[HistoryPage]:
        """List the last 32 retained snapshots per category, newest first. Pass returned
        before unchanged for older snapshots. Polls do not refresh observed times.
        Requires system_inventory and the category's network/event grant when applicable."""
        data = await system.read(category, history.history, category, before, limit)
        return response(data, data.items)

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_get_observations(
        category: Category, snapshot_id: Id, offset: Offset = 0, limit: Limit = 20
    ) -> DiagnosticResult[EvidencePage]:
        """Read local evidence from this snapshot for a proactive consumer. Volume space
        reports measured bytes. CPU evidence includes the minimum of six consecutive five-second intervals.
        The consumer applies its own load threshold. Critical/error event headers and storage warnings are
        observations, not causal diagnoses. IDs and expiration survive retries. No notification
        or action is triggered. Same category grants and paging as system_get_snapshot."""
        data = await system.read(
            category, history.observations, snapshot_id, category, offset, limit
        )
        return response(data, [data.snapshot])
