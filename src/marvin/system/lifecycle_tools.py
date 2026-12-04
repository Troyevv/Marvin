"""MCP adapters for the same inventory and plan service used by the local panel."""

import asyncio
from typing import Annotated

from pydantic import Field

from marvin.core.file_plan import Hash, Identifier
from marvin.core.lifecycle_plan import Kind, Method
from marvin.core.operations import Operation
from marvin.mcp.probe import Key, READ, WRITE, Result, result

from .lifecycle_inventory import Inventory


def register(gateway, lifecycle):
    @gateway.guarded("system_app_inventory", annotations=READ)
    async def system_list_control_targets(
        kind: Kind,
        query: Annotated[str, Field(max_length=128)] = "",
        snapshot: Identifier | None = None,
        offset: Annotated[int, Field(ge=0, le=100000)] = 0,
    ) -> Result[Inventory]:
        """Discover Windows processes or installed applications with their source, executable when known,
        and supported actions. Query matches name, PID or publisher. Omit snapshot to refresh. Reuse snapshot
        and next_offset for pages of 20 for five minutes. Refresh or grant changes can invalidate a snapshot.
        created_ticks is the decimal process creation FILETIME in 100 ns units. memory_bytes is working set.
        Empty actions indicate manual management or a protected target. No command lines. Requires system_app_inventory."""
        data = await lifecycle.page(kind, query, offset, snapshot)
        response = result(data, "system", data.observed_at, data.snapshot)
        if data.limitations:
            response.meta.completeness = "partial"
            response.meta.limitations = data.limitations
        return response

    @gateway.guarded(
        "system_app_control",
        annotations=WRITE,
        conditions=(
            ("always", "system_app_inventory", "additional"),
            ("always", "operations", "additional"),
        ),
    )
    async def system_prepare_lifecycle(
        target_id: Hash,
        method: Method,
        idempotency_key: Key,
    ) -> Result[Operation]:
        """Prepare one immutable plan for an action advertised by system_list_control_targets.
        Use its exact target_id. launch accepts no arguments. close requests graceful application shutdown;
        terminate can lose unsaved work. uninstall removes a verified current-user MSI registration.
        Requires system_app_inventory, system_app_control and operations plus a separate local decision. No general rollback.
        Repeat the identical key and input to retrieve the original plan; changed input returns conflict.
        Missing or replaced identity returns stale_target; unavailable action returns unsupported. Poll operations_get.
        needs_review requires local inspection; a timed-out installer may still be running. Never retry automatically."""
        operation = await asyncio.to_thread(
            lifecycle.prepare, idempotency_key, method, target_id
        )
        return result(operation, "operations")
