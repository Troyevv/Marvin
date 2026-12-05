"""Read the same bounded System projections as the local control centre."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.mcp.probe import READ, Result, result

from .index_status import IndexAnalytics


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
        preliminary is a bounded sample: current logical bytes per verified name, its largest files, and
        disjoint first-level directory sums within the sample. A dot groups files directly under the scope.
        An explicitly requested NTFS preview may contribute candidates, always rechecked as the current user.
        verified_folders contains complete live observations of selected leaf folders with at most 64 regular files.
        Each item has a scope-relative path, logical bytes and file_count. Empty means no folder was verified.
        volume_space (used/free/total bytes) is independently measured for a whole Windows volume only
        with the additional system_inventory grant; otherwise it is null. It is independent of index coverage.
        Revoked scope or metadata grant: permission_denied. Live listing is bounded and nonrecursive. File contents and cleanup actions are outside this report."""
        data = IndexAnalytics.model_validate(await asyncio.to_thread(module.index.report, scope_id, hours))
        observed = datetime.fromtimestamp(data.updated, UTC).isoformat() if data.updated is not None else None
        reply = result(data, "system_file_index", observed)
        if data.state != "ready" or data.withheld_paths or (data.physical and data.physical.unknown):
            reply.meta.completeness = "partial"
            if data.state != "ready":
                reply.meta.limitations.append("index_" + data.state)
            if data.withheld_paths:
                reply.meta.limitations.append("ranking_paths_withheld")
            if data.physical and data.physical.unknown:
                reply.meta.limitations.append("allocation_unknown")
        return reply
