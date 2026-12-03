"""MCP entry points for local read-only Windows diagnostics."""
from typing import Annotated
from pydantic import Field

from marvin.mcp.probe import READ, Key, TaskId
from . import history
from .contracts import Category, EventFilter, EvidencePage, HistoryPage, Id, Page

Offset = Annotated[int, Field(ge=0, le=100000)]
Limit = Annotated[int, Field(ge=1, le=20)]
SCOPES = (("network categories", "system_network", "additional"),
          ("events", "system_event_metadata", "additional"))

def register(mcp, system):
    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES+(("always", "jobs", "additional"),))
    async def system_collect_snapshot(category: Category, idempotency_key: Key,
                                      event_filter: EventFilter | None = None) -> TaskId:
        """Queue a read-only Windows diagnostic. Poll marvin_get_task(task_id), cancel with
        marvin_cancel_task. On success read system_get_snapshot using result.snapshot_id.
        Requires system_inventory and jobs, plus system_network for network data or
        system_event_metadata for events. Persisted locally, bounded to 1024 rows/2 MiB per
        source. Repeat the same key and request in the same grant session to reuse the task.
        Each native source has 15 s (48 s for six CPU intervals). Event filters apply only
        to System log headers. Reachability sends at most two local ICMP echoes, no user target.
        Errors include permission_denied, invalid_argument, queue_full and conflict."""
        return TaskId(task_id=await system.submit(category, idempotency_key, event_filter))

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_get_snapshot(category: Category, snapshot_id: Id, name_contains: Annotated[
            str, Field(max_length=128)] = "", offset: Offset = 0, limit: Limit = 20) -> Page:
        """Read immutable diagnostic rows and per-source coverage/errors. Use the category
        and ID from collection/history. Reuse name_contains (case-insensitive literal) and
        next_offset to page. Items include measurement units, null reasons and original UTC
        observation times. No command lines or event message payloads. Requires the same
        data grants as collection. Expired or mismatched ID returns source_unavailable."""
        return await system.read(category, history.page, snapshot_id, category, offset, limit, name_contains)

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_list_snapshots(category: Category, before: Annotated[int, Field(ge=1)] | None = None,
                                    limit: Limit = 10) -> HistoryPage:
        """List the last 32 retained snapshots per category, newest first. Pass returned
        before unchanged for older snapshots. Polls do not refresh observed times.
        Requires system_inventory and the category's network/event grant when applicable."""
        return await system.read(category, history.history, category, before, limit)

    @mcp.guarded("system_inventory", annotations=READ, conditions=SCOPES)
    async def system_get_observations(category: Category, snapshot_id: Id, offset: Offset = 0,
                                      limit: Limit = 20) -> EvidencePage:
        """Read local evidence from this snapshot for a proactive consumer. Volume space
        reports measured bytes. CPU evidence requires six consecutive five-second intervals
        at or above 90 percent. Critical/error event headers and storage warnings are
        observations, not causal diagnoses. IDs and expiration survive retries. No notification
        or action is triggered. Same category grants and paging as system_get_snapshot."""
        return await system.read(category, history.observations, snapshot_id, category, offset, limit)
