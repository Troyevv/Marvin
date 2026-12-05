"""Read the same bounded System projections as the local control centre."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal

from mcp.types import ToolAnnotations
from pydantic import Field
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.mcp.probe import READ, Result, result

from .index_status import IndexAnalytics


class IndexAnalysisRequest(Model):
    scope_id: Identifier
    status: Literal["requested"] = "requested"


class Peak(Model):
    name: str
    pid: int
    born: float
    cpu: float | None
    ram: int
    io: float | None
    observed: float


class ProcessChange(Model):
    observed: float
    pid: int
    born: float
    name: str
    kind: Literal["started", "ended"]


class ProcessHistory(Model):
    peaks: list[Peak]
    events: list[ProcessChange]


class CounterReading(Model):
    measuredAt: float | None = None
    cpu: float | None = None
    ram: float | None = None
    ramUsed: int | None = None
    ramTotal: int | None = None
    gpu: float | None = None
    gpuTemp: float | None = None
    cpuTemp: float | None = None
    vramUsed: int | None = None
    vramTotal: int | None = None
    diskRead: float | None = None
    diskWrite: float | None = None


def register(gateway, module):
    @gateway.guarded("system_inventory", annotations=READ)
    async def system_get_current_load() -> Result[CounterReading]:
        """Read the latest locally sampled CPU, RAM and supported GPU utilization in percent,
        temperatures in Celsius, memory in bytes and disk throughput in bytes/s. measuredAt is
        Unix time in seconds. Null means no measurement. Requires system_inventory. Does not
        launch a diagnostic, wake sensors or include process names or network addresses."""
        epoch = module.check("resources")
        hardware = module.monitor.hardware
        reading = CounterReading.model_validate(
            {k: hardware[k] for k in CounterReading.model_fields if k in hardware}
        )
        module.check("resources", epoch)
        return result(reading, "system_monitor")

    @gateway.guarded("system_app_inventory", annotations=READ)
    async def system_get_process_history(
        period_seconds: Annotated[int, Field(ge=60, le=604800)] = 3600,
        name_contains: Annotated[str, Field(max_length=128)] = "",
    ) -> Result[ProcessHistory]:
        """Read retained CPU (% of computer), resident RAM (bytes) and I/O peaks
        (bytes/s), retained per minute for 24 hours and per hour for seven days, including exited processes, plus their observed start/end transitions.
        Unix timestamps are seconds. Top 20 instances and up to 20 changes, newest first for
        changes. Requires system_app_inventory. No process control or fresh collection."""
        return result(
            ProcessHistory.model_validate(
                await module.monitor.history(period_seconds, name_contains)
            ),
            "system_monitor",
        )

    gateway.errors["ordinary_token_required"] = "Запустите Marvin без повышения прав, чтобы использовать файловый индекс."
    gateway.errors["index_paused"] = "Индекс на ручной паузе. Продолжение доступно в локальной панели."

    @gateway.guarded("system_file_metadata", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    async def system_request_file_index_analysis(scope_id: Identifier) -> Result[IndexAnalysisRequest]:
        """Request ordinary user-priority metadata analysis for a locally authorized scope.
        Requires system_file_metadata. Poll system_get_file_index for results and coverage.
        Repeating an active request shares the current analysis. A current committed index is reused
        with ordinary.origin=cached; traversal and durable build timings stay null for a cache hit.
        A manually paused scope returns index_paused. The request never resumes it or changes the background
        policy, grants, or files. An elevated Windows session returns ordinary_token_required."""
        await asyncio.to_thread(module.index.command, scope_id, "analyze")
        return result(IndexAnalysisRequest(scope_id=scope_id), "system_file_index")

    @gateway.guarded("system_file_metadata", annotations=READ)
    async def system_get_file_index(
        scope_id: Identifier, hours: Annotated[int, Field(ge=1, le=720)] = 24
    ) -> Result[IndexAnalytics]:
        """Read the cached index for one scope_id from system_list_file_scopes. Requires system_file_metadata.
        hours is the growth/history lookback (1–720, default 24). The call is read-only and repeatable.
        data.schema_version=2. Only ready indicates full directory coverage. Paused preserves user intent.
        Check stage, reason, system_code and retry_at for progress or recovery. updated is the last successful
        reconciliation in Unix seconds. processed counts visits, file_count and directory_count count names.
        work contains committed queue sizes, new/changed/unchanged visits and stage times since work.since.
        Whole-volume scopes may report checkpoint advances and whether the last sample reached the USN tail.
        Categories count logical bytes per name; physical.bytes counts known allocations once per identity
        within this scope, physical.unknown counts identities without an allocation reading. Nested scopes overlap.
        Up to 10 scope-relative paths per ranking (largest files/folders, growth, age-eligible temporary files).
        Identity and current metadata access are rechecked for ranked names. Withheld rows suppress historical
        series; a changed current object also suppresses directory, category and scope totals until verified.
        aggregate_visibility_unverified suppresses unproven totals; history_visibility_unverified limits history alone.
        preliminary is a bounded sample: current logical bytes per verified name, its largest files, and
        disjoint first-level directory sums within the sample. A dot groups files directly under the scope.
        live_folders ranks distinct first-level folders by their independently checked logical subtotals.
        Check each row's coverage (verified_subtotal or complete); these branches can materialize before a full scan.
        ordinary reports effective load policy, ordinary reader budget and current-process timings; null timings were
        not measured. first_ranking_seconds records the first authorized usable ranking; traversal_seconds is
        the last valid reader terminal page, confirmed after draining the queue and change fence. durable_seconds
        includes the subsequent SQLite writes. These milestones use the same monotonic clock.
        wall_seconds accounts for the owner timeline including unattributed time; worker_seconds adds overlapping
        reader service times and is separate. A warm analysis may return ordinary.origin=cached, with no new
        traversal. Reading status does not request higher priority or start an analysis.
        verified_folders contains complete live observations of selected leaf folders with at most 64 regular files.
        Each item has a scope-relative path, logical bytes and file_count. Empty means no folder was verified.
        volume_space (used/free/total bytes) is independently measured for a whole Windows volume only
        with the additional system_inventory grant; otherwise it is null. It is independent of index coverage.
        Elevated Windows session: ordinary_token_required. Revoked scope or metadata grant: permission_denied. Live listing is bounded and nonrecursive. File contents and cleanup actions are outside this report."""
        data = IndexAnalytics.model_validate(await asyncio.to_thread(module.index.report, scope_id, hours))
        observed = datetime.fromtimestamp(data.updated, UTC).isoformat() if data.updated is not None else None
        reply = result(data, "system_file_index", observed)
        visibility_limited = data.reason in ("aggregate_visibility_unverified", "history_visibility_unverified")
        if data.state != "ready" or visibility_limited or data.withheld_paths or (data.physical and data.physical.unknown):
            reply.meta.completeness = "partial"
            if data.state != "ready":
                reply.meta.limitations.append("index_" + data.state)
            if visibility_limited:
                reply.meta.limitations.append(data.reason)
            if data.withheld_paths:
                reply.meta.limitations.append("ranking_paths_withheld")
            if data.physical and data.physical.unknown:
                reply.meta.limitations.append("allocation_unknown")
        return reply
