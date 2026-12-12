"""Opt-in ordinary-token system-volume observation on a disposable CI host.

This is neither the owner's physical C: acceptance nor a WinDirStat comparison.
Only compact counters are printed; no filenames/tree are persisted.
"""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from test_system_scan_cost import ServiceFixture, counters


@unittest.skipUnless(os.name == "nt" and os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS") == "1",
                     "Disposable standard Windows account required")
class VolumeBenchmark(unittest.IsolatedAsyncioTestCase):
    async def test_available_system_volume(self):
        with tempfile.TemporaryDirectory() as profile:
            fixture = ServiceFixture(Path(os.environ["SystemRoot"]).anchor, Path(profile))
            try:
                before = counters()
                started = time.perf_counter()
                identifier = await fixture.start()
                result = await fixture.complete(identifier, timeout=3600, local_panel=True)
                summary = result["summary"]
                self.assertGreater(summary["file_count"], 1000)
                self.assertGreater(summary["logical_bytes"], 0)
                print("VOLUME_RESULT " + json.dumps(dict(
                    phase="on_demand_ram_snapshot", physical_user_acceptance=False,
                    permission_context="ordinary user", full_publication_seconds=time.perf_counter() - started,
                    timings=result["timings"], coverage=result["coverage"], memory=result["memory"],
                    files=summary["file_count"], directories=summary["directory_count"],
                    logical_bytes=summary["logical_bytes"], allocated_unique_bytes=summary["allocated_unique_bytes"],
                    complete=summary["complete"], partial=summary["partial"],
                    resource_delta={key: value - before[key] for key, value in counters().items()})), flush=True)
            finally:
                await fixture.close()
