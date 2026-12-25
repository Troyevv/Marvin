"""Read the same bounded System projections as the local control centre."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field
from marvin.core.config import Model
from marvin.core.link import Measurement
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


def device_measurement(module, due):
    epoch = module.check("resources")
    monitor = module.monitor
    if not monitor.settings.get("resources", True):
        raise ValueError("permission_denied")
    if not due:
        return None
    data = monitor.reading()
    if data.get("sampleStale") or not data.get("measuredAt"):
        return None
    network = (monitor.network_epoch is not None and monitor.settings.get("network", True)
               and monitor.network_epoch == monitor.permission("system_network"))
    sample = Measurement(observed=data["measuredAt"], cpu=data.get("cpu"), ram=data.get("ram"),
                         gpu=data.get("gpu") if monitor.settings.get("gpu", True) else None,
                         gpu_c=data.get("gpuTemp"), cpu_c=data.get("cpuTemp"),
                         cpu_c_observed=data.get("cpuTempMeasuredAt"),
                         disk_read_bps=data.get("diskRead"), disk_write_bps=data.get("diskWrite"),
                         rx_bps=data.get("netRx") if network else None,
                         tx_bps=data.get("netTx") if network else None)
    module.check("resources", epoch)
    return sample


def register(gateway, module):
    gateway.device_measurement = lambda due: device_measurement(module, due)

    @gateway.guarded("system_inventory", annotations=READ)
    async def system_get_current_load() -> Result[CounterReading]:
        """Read the latest locally sampled CPU, RAM and supported GPU utilization in percent,
        temperatures in Celsius, memory in bytes and disk throughput in bytes/s. measuredAt is
        Unix seconds for base counters (meta.observed_at and source_time in UTC). Null means
        no measurement. Check meta.completeness and limitations for field:reason, sample:stale
        and cpuTemp:independent_at=<UTC ISO 8601>. CCD readings are separate in temperatures
        snapshots. Repeated reads preserve observation times. Requires system_inventory. Does not
        launch a diagnostic, wake sensors or include process names or network addresses."""
        epoch = module.check("resources")
        hardware = module.monitor.reading()
        reading = CounterReading.model_validate(
            {k: hardware[k] for k in CounterReading.model_fields if k in hardware}
        )
        module.check("resources", epoch)
        at = reading.measuredAt
        stamp = datetime.fromtimestamp(at, UTC).isoformat() if at is not None else None
        response = result(reading, "system_monitor", stamp)
        limits = response.meta.limitations
        if hardware.get("sampleStale"):
            limits.append("sample:stale")
        for name, value in reading.model_dump().items():
            if name != "measuredAt" and value is None:
                reason = hardware.get(name + "Reason", "not_reported")
                limits.append(f"{name}:{reason}")
        sensor_at = hardware.get("cpuTempMeasuredAt")
        if reading.cpuTemp is not None and sensor_at is None:
            limits.append("cpuTemp:source_time_unavailable")
        if limits:
            response.meta.completeness = "partial"
        if sensor_at is not None and sensor_at != at:
            limits.append("cpuTemp:independent_at=" + datetime.fromtimestamp(sensor_at, UTC).isoformat())
        return response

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
