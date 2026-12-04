"""Read the same bounded System projections as the local control centre."""

import asyncio
from typing import Annotated, Literal

from pydantic import Field
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.mcp.probe import READ, Result, result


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


class RankedPath(Model):
    path: str
    bytes: int
    allocated: int | None = None


class Category(Model):
    category: str
    bytes: int
    count: int


class Space(Model):
    bytes: int
    unknown: int


class Hour(Model):
    hour: int
    used: int
    free: int


class SpaceSample(Model):
    observed: float
    used: int
    free: int


class IndexAnalytics(Model):
    latest: SpaceSample | None = None
    state: str
    mechanism: str | None = None
    updated: float | None = None
    error: str | None = None
    processed: int | None = None
    skipped: int | None = None
    physical: Space | None = None
    categories: list[Category] = Field(default_factory=list)
    folders: list[RankedPath] = Field(default_factory=list)
    files: list[RankedPath] = Field(default_factory=list)
    temporary_files: list[RankedPath] = Field(default_factory=list)
    growth: list[RankedPath] = Field(default_factory=list)
    history: list[Hour] = Field(default_factory=list)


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
        """Read cached aggregates for exactly one ID from system_list_file_scopes, without initiating a scan.
        Logical bytes are counted per name, physical bytes once per known identity in this scope;
        unknown is the number without an allocation reading. Hours are Unix hours, updated is Unix seconds.
        Returns up to 10 largest files, directories and growing directories at any depth, plus the largest age-eligible temporary files. Only ready indicates a
        completed pass. skipped indicates incomplete directory coverage. Revoked scope: permission_denied.
        Requires system_file_metadata. No contents, cleanup authorization or changes to the index."""
        data = await asyncio.to_thread(module.index.report, scope_id, hours)
        fields = {k: v for k, v in data.items() if k in IndexAnalytics.model_fields}
        fields["categories"] = [
            {k: v for k, v in row.items() if k in Category.model_fields}
            for row in data.get("categories", [])
        ]
        return result(IndexAnalytics.model_validate(fields), "system_file_index")
