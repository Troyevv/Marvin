"""Opt-in read-only benchmark on the disposable Windows runner. Print aggregate counts only."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
import unittest

import test_system_files


class VolumeBenchmark(unittest.IsolatedAsyncioTestCase):
    async def test_complete_system_volume(self):
        self.assertEqual(os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "1")
        fixture = test_system_files.FileTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.files.scope.select(Path(os.environ["SystemRoot"]).anchor)
        start = perf_counter()
        identifier = await fixture.completed_scan()
        result = await asyncio.to_thread(
            fixture.files.find, identifier, "", 0, False, 0, 1
        )
        summary = result["summary"]
        print(
            "VOLUME_RESULT "
            + json.dumps(
                {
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
