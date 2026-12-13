"""Isolate and bound each native source independently, including hung Windows APIs."""

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pydantic import TypeAdapter

from marvin.core.models import now
from marvin.core.ordinary import elevated, OrdinaryChild
from .contracts import Reason, Row, SourceReport

ROW = TypeAdapter(Row)
ISSUE = TypeAdapter(Reason)
MAX_ROWS = 1024
MAX_BYTES = 2 * 1024 * 1024
HERE = Path(__file__).parent


def command(source, options):
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    env = os.environ.copy()
    if source in {"resources", "nvml", "nvtemp", "dxgi"}:
        return [sys.executable, "-I", str(HERE / "counters.py"), source], env
    ps = system32 / "WindowsPowerShell" / "v1.0"
    # Exclude profile/user modules and never interpolate request data into the program.
    env.update(
        PSModulePath=str(ps / "Modules"),
        MARVIN_DIAGNOSTIC_SOURCE=source,
        MARVIN_DIAGNOSTIC_FILTER=json.dumps(options),
    )
    return [
        str(ps / "powershell.exe"),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        (HERE / "windows.ps1").read_text(encoding="utf-8"),
    ], env


async def read_lines(stream, source, rows, issues, codes=None):
    size = 0
    while line := await stream.readline():
        size += len(line)
        if size > MAX_BYTES or len(rows) == MAX_ROWS:
            issues.add("size_limit")
            return
        try:
            data = json.loads(line)
            if "issue" in data:
                issues.add(ISSUE.validate_python(data["issue"]))
                code = data.get("native_code")
                if codes is not None and isinstance(code, str) and len(codes) < 8 and re.fullmatch(r"0x[0-9A-F]{8}", code):
                    codes.add(code)
                continue
            row = ROW.validate_python({**data, "source": source})
        except (ValueError, TypeError):
            issues.add("invalid_source_data")
            continue
        rows.append(row)
        issues.update(metric.reason for metric in row.metrics if metric.reason)
        if getattr(row, "health_reason", None):
            issues.add(row.health_reason)


def cpu_reading(rows, issues):
    """LHM 0.9.6 exposes both Core (Tdie) and CCDn (Tdie) on AMD."""
    labels = ("core (tctl/tdie)", "cpu (tctl/tdie)", "tctl/tdie", "core (tdie)", "tdie",
              "core (tctl)", "tctl", "cpu package", "package", "cpu core average", "core average")
    best = len(labels)
    reading = dict(cpuTemp=None, cpuTempReason=next(iter(issues), "no_sensor"))
    for row in rows:
        if row.source != "lhm" or not re.fullmatch(r"/(?:amd|intel|generic)?cpu/[0-9]+",
                                                   row.sensor_group or "", re.I):
            continue
        name = row.name.casefold().strip()
        if name not in labels or labels.index(name) >= best:
            continue
        for metric in row.metrics:
            if metric.name == "temperature" and metric.unit == "celsius" and metric.value is not None:
                best = labels.index(name)
                reading = dict(cpuTemp=metric.value, cpuTempMeasuredAt=row.observed_at.timestamp(),
                               cpuTempSensor=row.name)
                break
    return reading


async def collect(source, options, timeout=None):
    rows, issues, codes = [], set(), set()
    key = source.key
    observed = None
    if sys.platform != "win32":
        issues.add("unsupported")
    elif key == "lhm":
        from .sensor_client import observe
        try:
            page = await asyncio.to_thread(observe)
            observed = page.get("observed_at")
            if page.get("issue"):
                issues.add(ISSUE.validate_python(page["issue"]))
            rows.extend(ROW.validate_python(dict(r, source="lhm")) for r in page.get("rows", []))
        except (OSError, ValueError, TypeError):
            issues.add("invalid_source_data")
    else:
        proc = None
        try:
            # The first CIM read can include starting WMI on a cold Windows session.
            budget = {"resources": 48, "os": 45}.get(key, 15)
            async with asyncio.timeout(timeout or budget):
                argv, env = await asyncio.to_thread(command, key, options)
                if elevated():
                    proc = OrdinaryChild(argv, env, Path(os.environ["SystemRoot"]) / "System32")
                    await read_lines(proc, key, rows, issues, codes)
                    if "size_limit" not in issues and await asyncio.to_thread(proc.wait):
                        issues.add("source_unavailable")
                else:
                    proc = await asyncio.create_subprocess_exec(
                        *argv,
                        env=env,
                        cwd=Path(os.environ["SystemRoot"]) / "System32",
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        limit=32768,
                    )
                    await read_lines(proc.stdout, key, rows, issues, codes)
                    if "size_limit" not in issues and await proc.wait():
                        issues.add("source_unavailable")
        except TimeoutError:
            issues.add("timeout")
        except PermissionError:
            issues.add("access_denied")
        except (KeyError, OSError):
            issues.add("source_unavailable")
        except ValueError:  # asyncio line limit
            issues.add("size_limit")
        finally:
            if isinstance(proc, OrdinaryChild):
                await asyncio.to_thread(proc.kill)
                proc.close()
            elif proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                # Drain the bounded pipe after killing, including on cancellation.
                await proc.communicate()
    observed = observed or now()
    count = len(rows)
    if (
        not rows
        and not issues
        and key
        in {
            "os",
            "computer",
            "processor",
            "resources",
            "volumes",
            "physical",
        }
    ):
        issues.add("not_reported")
    missing_fields = []
    optional = {
        "lhm": [("temperature", "celsius")],
        "nvtemp": [("temperature", "celsius")],
        "dxgi": [("vram_total", "bytes")],
        "gpu_memory": [("vram_used", "bytes")],
        "gpu_engine": [("gpu_load", "percent")],
        "nvml": [
            ("gpu_load", "percent"),
            ("vram_total", "bytes"),
            ("vram_used", "bytes"),
        ],
        "physical": [("health", None)],
        "reliability": [
            ("temperature", "celsius"),
            ("wear", "percent"),
            ("power_on", "hours"),
            ("read_uncorrected", "count"),
            ("write_uncorrected", "count"),
        ],
    }
    missing_cpu = key == "lhm" and cpu_reading(rows, issues)["cpuTemp"] is None
    if (not rows or missing_cpu) and key in optional:
        reason = (
            sorted(issues)[0]
            if issues
            else ("no_sensor" if key in {"nvtemp", "lhm"} else "not_reported")
        )
        issues.add(reason)
        missing_fields = [
            {"field": field, "value": None, "unit": unit, "reason": reason}
            for field, unit in optional[key]
        ]
    return SourceReport(
        source=key,
        coverage=source.coverage,
        native_codes=sorted(codes),
        observed_at=observed,
        rows=count,
        issues=sorted(issues),
        unavailable_fields=missing_fields,
    ), rows
