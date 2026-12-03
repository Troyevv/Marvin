"""Interleave startup trials; sample both idle configurations from outside the processes."""
import argparse
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import psutil


def summary(samples):
    ordered = sorted(samples)
    return {"n": len(ordered), "p50": statistics.median(ordered),
            "p95": ordered[math.ceil(.95 * len(ordered)) - 1], "max": ordered[-1]}


def read(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError(f"actor closed output, status {proc.poll()}")
    return json.loads(line)


def request(proc, command):
    proc.stdin.write((json.dumps(command) + "\n").encode())
    proc.stdin.flush()
    return read(proc)


@contextmanager
def actor(root, mode):
    profile = root / mode
    profile.mkdir(exist_ok=True)
    start = time.perf_counter_ns()
    # Windows venv python.exe can be a redirector with a different PID.
    proc = subprocess.Popen([sys._base_executable, "-IB", str(root / "installed/actor.py"),
                             mode, str(profile), str(root / "source")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        ready = read(proc)
        ready["process_to_ready_ms"] = (time.perf_counter_ns() - start) / 1e6
        assert ready["records"] == 32 and ready["host_pid"] == proc.pid
        yield proc, ready
        assert request(proc, "stop") == {"stopped": True}
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            for child in psutil.Process(proc.pid).children(recursive=True):
                child.kill()
            proc.kill()
            proc.wait()


def cpu(proc):
    value = proc.cpu_times()
    return value.user + value.system


def idle(processes, seconds):
    rows = {k: [] for k in processes}
    initial = {k: cpu(p) for k, p in processes.items()}
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        for key, proc in processes.items():
            mem = proc.memory_full_info()
            rows[key].append({"rss": mem.rss, "uss": mem.uss})
        time.sleep(min(2, max(0, seconds - (time.monotonic() - t0))))
    elapsed = time.monotonic() - t0
    return {"window_s": elapsed, "processes": {
        k: {"samples": rows[k], "one_core_pct": (cpu(p) - initial[k]) * 100 / elapsed}
        for k, p in processes.items()}}


def main(root, seconds, repetitions):
    source = root / "source"
    source.mkdir()
    journal = source / "Journal.2026-01-01T120000.01.log"
    journal.write_text("".join(json.dumps({"timestamp": f"2026-01-01T12:00:{i:02}Z",
        "event": "Fileheader" if i == 0 else "FSDJump", "StarSystem": f"Test {i}",
        "StarPos": [i, 0, 0], "JumpDist": 1.0}) + "\n" for i in range(32)))
    modes = ("inproc", "split")
    results = {"platform": platform.platform(), "arch": platform.machine(), "python": sys.version,
               "logical_cpus": psutil.cpu_count(), "modes": {}, "runner": os.getenv("ImageVersion"),
               "package": json.loads((root / "package.json").read_text())}
    for mode in modes:
        with actor(root, mode) as (_, ready):
            results["modes"][mode] = {"first_open": ready, "starts": []}
    for i in range(repetitions):
        for mode in (modes if i % 2 == 0 else reversed(modes)):
            with actor(root, mode) as (_, ready):
                results["modes"][mode]["starts"].append(ready)
    with ExitStack() as stack:
        processes = {}
        for mode in modes:
            proc, ready = stack.enter_context(actor(root, mode))
            profiles = results["modes"][mode]
            profiles["latency"] = request(proc, "measure")
            processes[mode] = psutil.Process(proc.pid)
            if mode == "split":
                processes["worker"] = psutil.Process(ready["pid"])
        time.sleep(2)
        results["idle"] = idle(processes, seconds)
    result = root / "measurements.json"
    result.write_text(json.dumps(results, indent=2))
    brief = {"platform": results["platform"], "package": results["package"],
             "idle_window_s": results["idle"]["window_s"]}
    for mode, data in results["modes"].items():
        brief[mode] = {"enable_ms": summary([s["enable_ms"] for s in data["starts"]]),
                       "process_to_ready_ms": summary([s["process_to_ready_ms"] for s in data["starts"]]),
                       "first_open": data["first_open"],
                       "rtt": {k: summary(v["ms"]) | {"bytes": v["response_bytes"]}
                               for k, v in data["latency"].items()}}
    for key, measures in results["idle"]["processes"].items():
        brief["idle_" + key] = {"cpu_one_core_pct": measures["one_core_pct"],
            **{metric + "_mib_p50": statistics.median([s[metric] for s in measures["samples"]]) / 2**20
               for metric in ("rss", "uss")}}
    print(json.dumps(brief, indent=2))
    (root / "summary.json").write_text(json.dumps(brief, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--idle-seconds", type=int, default=300)
    parser.add_argument("--starts", type=int, default=11)
    args = parser.parse_args()
    main(args.root.resolve(), args.idle_seconds, args.starts)
