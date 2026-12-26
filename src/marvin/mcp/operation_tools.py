"""Thin runtime adapters. The native approval capability has no MCP adapter."""

import json
from hashlib import sha256
from typing import Annotated, Literal

import anyio
from pydantic import Field

from marvin.core.config import Model
from marvin.core.markers import Scope, Slot, Value
from marvin.core.operations import Id, Operation

from .probe import READ, WRITE, Key, Result, result


class Page(Model):
    items: list[Operation]
    next_cursor: int | None


class SourceHealth(Model):
    source_time: str | None
    observed_at: str | None
    processed_at: str | None
    source_available: bool | None
    revision: int | None


class ConditionalPermission(Model):
    when: str
    grant: str
    mode: Literal["additional", "instead_of_primary"]
    module_enabled: bool


class Capabilities(Model):
    modules: dict[str, str]
    tools: dict[str, str]
    conditional_permissions: dict[str, list[ConditionalPermission]]
    catalogue_revision: str


class TaskSummary(Model):
    id: Id
    kind: str
    state: str
    checkpoint: int
    updated: str


class TaskPage(Model):
    items: list[TaskSummary]
    next_cursor: int | None


def register(gateway, ops, registry, probe, jobs):
    async def share_tasks():
        epoch = probe.check("jobs")
        try:
            probe.check("operations", epoch)
            include_operations = True
        except ValueError:
            include_operations = False
        lines = await anyio.to_thread.run_sync(jobs.profile_tasks, include_operations)
        probe.check("jobs", epoch)
        if include_operations:
            probe.check("operations", epoch)
        return lines

    gateway.share_tasks = share_tasks

    @gateway.guarded("jobs", annotations=READ, conditions=(('include linked operations', 'operations', 'additional'),))
    async def marvin_list_tasks(
        cursor: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Field(ge=1, le=25)] = 10,
    ) -> Result[TaskPage]:
        """List remote jobs and accessible operation tasks within this local profile."""
        try:
            probe.check("operations")
            show_operations = True
        except ValueError:
            show_operations = False
        page = await anyio.to_thread.run_sync(
            jobs.remote_page, cursor, limit, show_operations
        )
        return result(TaskPage(**page), "task_manager")

    @gateway.guarded("read", annotations=READ)
    def marvin_get_status() -> Result[dict[str, str]]:
        """Read the runtime module lifecycle states."""
        return result({n: m.state for n, m in registry.modules.items()}, "runtime")

    @gateway.guarded("read", annotations=READ)
    async def marvin_get_capabilities() -> Result[Capabilities]:
        """List module states and available tools with their required local grants."""
        tools = await gateway.list_tools()
        variants = {}
        for tool in tools:
            rules = gateway.conditions[tool.name]
            if rules:
                variants[tool.name] = [
                    ConditionalPermission(when=when, grant=grant, mode=mode,
                        module_enabled=probe.access.enabled(probe.access.catalog.owners.get(grant)))
                    for when, grant, mode in rules
                ]
        schemas = [(tool.name, tool.inputSchema, tool.outputSchema, gateway.grants[tool.name],
                    gateway.conditions[tool.name]) for tool in sorted(tools, key=lambda tool: tool.name)]
        return result(
            Capabilities(
                conditional_permissions=variants,
                catalogue_revision=sha256(json.dumps(schemas, sort_keys=True).encode()).hexdigest(),
                modules={n: m.state for n, m in registry.modules.items()},
                tools={t.name: gateway.grants[t.name] for t in tools},
            ),
            "gateway",
        )

    @gateway.guarded("operations", annotations=WRITE)
    async def system_prepare_probe_markers(
        idempotency_key: Key,
        scope: Scope,
        slots: Annotated[list[Slot], Field(min_length=1, max_length=2)],
        value: Value,
    ) -> Result[Operation]:
        """Plan a reversible change to fixed Windows acceptance DWORDs A/B. Machine scope accepts one slot."""
        epoch = probe.check("operations")
        return result(
            await anyio.to_thread.run_sync(
                ops.prepare, idempotency_key, scope, slots, value, epoch
            ),
            "operations",
        )

    @gateway.guarded("operations", annotations=READ)
    async def operations_get(operation_id: Id) -> Result[Operation]:
        """Read the plan, step outcomes and linked task within this profile."""
        return result(
            await anyio.to_thread.run_sync(ops.get, operation_id, True), "operations"
        )

    @gateway.guarded("operations", annotations=READ)
    async def operations_list(
        cursor: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Field(ge=1, le=25)] = 10,
    ) -> Result[Page]:
        """Read a bounded page of operations. Continue using next_cursor."""
        return result(
            Page(**await anyio.to_thread.run_sync(ops.page, cursor, limit, True)),
            "operations",
        )

    @gateway.guarded("operations", annotations=WRITE)
    async def operations_cancel(operation_id: Id) -> Result[Operation]:
        """Stop future steps. Already applied effects remain visible."""
        epoch = probe.check("operations")
        return result(
            await anyio.to_thread.run_sync(
                ops.cancel, operation_id, lambda: probe.check("operations", epoch), True
            ),
            "operations",
        )

    @gateway.guarded("operations", annotations=WRITE)
    async def operations_prepare_rollback(
        operation_id: Id, idempotency_key: Key
    ) -> Result[Operation]:
        """Prepare a separate compensating plan for applied steps. Requires new local approval."""
        epoch = probe.check("operations")
        await anyio.to_thread.run_sync(ops.get, operation_id, True)
        return result(
            await anyio.to_thread.run_sync(
                ops.rollback, operation_id, idempotency_key, epoch
            ),
            "operations",
        )


def register_edgpt(gateway, module):
    @gateway.guarded("edgpt_read", annotations=READ)
    def edgpt_get_source_health() -> Result[SourceHealth]:
        """Read the collector's last observation of the Status.json source."""
        health = SourceHealth(source_available=module.available, revision=module.revision, **module.telemetry())
        response = result(health, "edgpt", health.observed_at, str(health.revision) if health.revision is not None else None)
        response.meta.source_time = health.source_time
        if not health.source_time:
            response.meta.completeness = "partial"
            response.meta.limitations = ["source_time_unavailable"]
        return response
