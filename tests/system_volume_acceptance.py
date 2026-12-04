"""Opt-in read-only benchmark on the disposable Windows runner. Print aggregate counts only."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
import unittest
from types import SimpleNamespace
import psutil
from marvin.system.file_index import FileIndex


def resources():
    proc = psutil.Process()
    cpu = proc.cpu_times()
    io = proc.io_counters()
    return dict(
        cpu_seconds=cpu.user + cpu.system,
        rss=proc.memory_info().rss,
        read_bytes=io.read_bytes,
        write_bytes=io.write_bytes,
    )


import test_system_files


class VolumeBenchmark(unittest.IsolatedAsyncioTestCase):
    async def test_complete_system_volume(self):
        self.assertEqual(os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "1")
        fixture = test_system_files.FileTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        fixture.files.scope.select(Path(os.environ["SystemRoot"]).anchor)
        start = perf_counter()
        baseline = resources()
        identifier = await fixture.completed_scan()
        result = await asyncio.to_thread(
            fixture.files.find, identifier, "", 0, False, 0, 1
        )
        summary = result["summary"]
        print(
            "VOLUME_RESULT "
            + json.dumps(
                {
                    "phase": "r32_scan",
                    "resource_delta": {
                        k: v - baseline[k] for k, v in resources().items()
                    },
                    "seconds": round(perf_counter() - start, 2),
                    **{
                        k: summary[k]
                        for k in (
                            "observed_entries",
                            "entries",
                            "directories",
                            "logical_bytes",
                            "partial",
                            "skipped",
                        )
                    },
                }
            ),
            flush=True,
        )
        self.assertGreater(summary["observed_entries"], 50000)
        self.assertGreater(summary["logical_bytes"], 0)

        module = SimpleNamespace(
            files=fixture.files,
            jobs=fixture.files.jobs,
            state="running",
            probe=SimpleNamespace(access=fixture.access),
            monitor=SimpleNamespace(hardware={}),
        )
        index = FileIndex(module)
        start = perf_counter()
        baseline = resources()
        index.start()
        self.addAsyncCleanup(index.stop)
        token = fixture.files.scope.selection
        while True:
            result = await asyncio.to_thread(index.report, token, 24)
            if result["state"] in ("ready", "unavailable"):
                break
            await asyncio.sleep(0.8)
        elapsed = perf_counter() - start
        self.assertEqual(result["state"], "ready", result.get("error"))
        queries = []
        for _ in range(25):
            before = perf_counter()
            await asyncio.to_thread(index.report, token, 24)
            queries.append((perf_counter() - before) * 1000)
        print(
            "VOLUME_RESULT "
            + json.dumps(
                dict(
                    phase="continuous_index",
                    seconds=elapsed,
                    mechanism=result["mechanism"],
                    files=sum(r["count"] for r in result["categories"]),
                    processed=result["processed"],
                    excluded_or_inaccessible=result["skipped"],
                    allocated=result["physical"],
                    db_bytes=sum(
                        p.stat().st_size
                        for p in index.path.parent.glob(index.path.name + "*")
                    ),
                    query_median_ms=sorted(queries)[12],
                    query_max_ms=max(queries),
                    resource_delta={k: v - baseline[k] for k, v in resources().items()},
                )
            ),
            flush=True,
        )
        self.assertTrue(result["categories"])
