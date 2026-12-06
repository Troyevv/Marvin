"""Read the same bounded System projections as the local control centre."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal

from mcp.types import ToolAnnotations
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
