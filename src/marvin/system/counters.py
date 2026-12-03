"""Isolated worker for psutil and NVML; stdout contains only typed observations."""

import json
import sys
import time
from datetime import UTC, datetime


def emit(row):
    row["observed_at"] = datetime.now(UTC).isoformat()
    print(json.dumps(row), flush=True)


def metric(name, unit, read):
    import pynvml as nv

    try:
        return {"name": name, "unit": unit, "value": read()}
    except nv.NVMLError as exc:
        reason = (
            "access_denied"
            if isinstance(exc, nv.NVMLError_NoPermission)
            else "not_reported"
        )
        return {"name": name, "unit": unit, "value": None, "reason": reason}


def resources():
    import psutil

    start = time.monotonic()
    samples = [psutil.cpu_percent(interval=5) for _ in range(6)]
    duration = time.monotonic() - start
    emit(
        {
            "kind": "cpu",
            "name": "total",
            "metrics": [
                {
                    "name": "cpu_load",
                    "unit": "percent",
                    "value": sum(samples) / len(samples),
                },
                {
                    "name": "cpu_min_interval_load",
                    "unit": "percent",
                    "value": min(samples),
                },
                {"name": "cpu_sample_duration", "unit": "seconds", "value": duration},
            ],
        }
    )
    ram = psutil.virtual_memory()
    emit(
        {
            "kind": "memory",
            "name": "physical",
            "metrics": [
                {"name": "ram_total", "unit": "bytes", "value": ram.total},
                {"name": "ram_available", "unit": "bytes", "value": ram.available},
            ],
        }
    )


def gpu(thermal):
    import pynvml as nv

    nv.nvmlInit()
    try:
        for index in range(nv.nvmlDeviceGetCount()):
            try:
                device = nv.nvmlDeviceGetHandleByIndex(index)
                name = nv.nvmlDeviceGetName(device)
                readings = (
                    [
                        metric(
                            "temperature",
                            "celsius",
                            lambda: nv.nvmlDeviceGetTemperature(
                                device, nv.NVML_TEMPERATURE_GPU
                            ),
                        )
                    ]
                    if thermal
                    else [
                        metric(
                            "gpu_load",
                            "percent",
                            lambda: nv.nvmlDeviceGetUtilizationRates(device).gpu,
                        ),
                        metric(
                            "vram_total",
                            "bytes",
                            lambda: nv.nvmlDeviceGetMemoryInfo(device).total,
                        ),
                        metric(
                            "vram_used",
                            "bytes",
                            lambda: nv.nvmlDeviceGetMemoryInfo(device).used,
                        ),
                    ]
                )
                emit(
                    {
                        "kind": "sensor" if thermal else "graphics",
                        "name": f"{index}: {name}",
                        "metrics": readings,
                    }
                )
            except nv.NVMLError:
                print('{"issue":"source_unavailable"}', flush=True)
    finally:
        nv.nvmlShutdown()


if __name__ == "__main__":
    if sys.argv[1] == "resources":
        resources()
    elif sys.argv[1] == "dxgi":
        from marvin.system.dxgi import capacities

        for name, capacity in capacities():
            emit(
                {
                    "kind": "graphics",
                    "name": name,
                    "metrics": [
                        {"name": "vram_total", "value": capacity, "unit": "bytes"}
                    ],
                }
            )
    elif sys.argv[1] in {"nvml", "nvtemp"}:
        gpu(sys.argv[1] == "nvtemp")
