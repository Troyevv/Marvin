"""Real ordinary-token RAM analysis through Core Jobs and the shared service.

The native early gate owns larger paired fixtures. This bounded integration
checks full coverage, consumer reuse and absence of file-record persistence.
"""

import asyncio
import json
import os
from pathlib import Path
import statistics
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psutil


class ProbePauseBoundary(unittest.TestCase):
    def test_running_to_paused_between_observations_is_acknowledged(self):
        import native_snapshot_windows as probe

        scan, evidence = Mock(), {}
        scan.status.side_effect = [{"state": "running"}, {"state": "paused"}]
        with patch.object(probe.time, "perf_counter", return_value=.1), patch.object(probe.time, "sleep"):
            probe.wait_running_visibility_pause(scan, 0, evidence)
        self.assertEqual(scan.status.call_count, 2)
        self.assertEqual(evidence["pause_last_status"], {"state": "paused"})

    def test_terminal_states_still_fail_and_preserve_the_last_observation(self):
        import native_snapshot_windows as probe

        for state in ("completed", "cancelled", "failed", "resource_limit"):
            with self.subTest(state=state):
                scan, evidence = Mock(), {}
                scan.status.return_value = {"state": state}
                with patch.object(probe.time, "perf_counter", return_value=.1), self.assertRaises(AssertionError):
                    probe.wait_running_visibility_pause(scan, 0, evidence)
                self.assertEqual(evidence["pause_last_status"], {"state": state})

    def test_original_three_second_deadline_still_fails_while_running(self):
        import native_snapshot_windows as probe

        scan, evidence = Mock(), {}
        scan.status.return_value = {"state": "running"}
        with patch.object(probe.time, "perf_counter", return_value=3), self.assertRaises(AssertionError):
            probe.wait_running_visibility_pause(scan, 0, evidence)
        self.assertEqual(evidence["pause_last_status"], {"state": "running"})


def counters():
    process = psutil.Process()
    with process.oneshot():
        cpu, memory, io = process.cpu_times(), process.memory_info(), process.io_counters()
    return dict(cpu_seconds=cpu.user + cpu.system, rss_bytes=memory.rss,
                private_bytes=getattr(memory, "private", memory.vms),
                process_read_bytes=io.read_bytes, process_write_bytes=io.write_bytes)


class ServiceFixture:
    def __init__(self, root, profile):
        from marvin.core.jobs import Jobs
        from marvin.core.storage import Store
        from marvin.mcp.access import LocalAccess
        from marvin.system.file_service import Files
        from marvin.system.native_directory_scan import require_ordinary_token

        require_ordinary_token()
        self.stores = {name: Store(profile, name) for name in ("core", "system")}
        self.access = LocalAccess()
        self.access.configure({"jobs", "system_file_metadata", "system_file_analysis"})
        self.jobs = Jobs(self.stores, profile)
        module = SimpleNamespace(store=self.stores["system"], jobs=self.jobs, state="running",
                                 probe=SimpleNamespace(check=self.access.require, access=self.access))
        self.files = module.files = Files(module)
        self.token = self.files.scope.select(root)
        self.tasks = []

    async def start(self, directory=".", key="measurement", force=False):
        identifier = await self.files.submit(directory, key, self.token, local=True, force=force)
        claimed = self.stores["core"].run(self.jobs.claim)
        if claimed is not None:
            task = asyncio.create_task(self.jobs.run_provider(claimed[0], claimed[1], claimed[3]))
            self.tasks.append(task)
        return identifier

    async def report(self, identifier, **kwargs):
        return await asyncio.to_thread(self.files.analysis.report, identifier, self.token, **kwargs)

    async def complete(self, identifier, *, timeout=60):
        started = time.perf_counter()
        while time.perf_counter() - started < timeout:
            value = await self.report(identifier)
            if value["state"] == "completed" and value.get("summary") is not None:
                return value
            if value["state"] in {"failed", "cancelled", "resource_limit", "expired", "unverified"}:
                raise AssertionError((value["state"], value.get("reason")))
            await asyncio.sleep(.01)
        raise AssertionError("shared file analysis did not publish its full available snapshot")

    async def close(self):
        await self.files.analysis.stop()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        for store in self.stores.values():
            store.close()


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_TEST_NTFS_ROOT"), "Disposable ordinary NTFS integration")
class ScanCost(unittest.IsolatedAsyncioTestCase):
    async def test_full_shared_snapshot_without_record_persistence(self):
        with tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"]) as tree, tempfile.TemporaryDirectory() as profile:
            root = Path(tree)
            files, logical = 8192, 0
            for group in range(4):
                for folder in range(16):
                    directory = root / f"g{group}" / f"d{folder:02}"
                    directory.mkdir(parents=True)
                    for number in range(128):
                        size = number + 1
                        (directory / f"f{number:03}.txt").write_bytes(b"x" * size)
                        logical += size
            fixture = ServiceFixture(root, Path(profile))
            try:
                before = counters()
                started = time.perf_counter()
                identifier = await fixture.start()
                first = None
                while True:
                    report = await fixture.report(identifier, kind="children", limit=256)
                    elapsed = time.perf_counter() - started
                    self.assertLess(elapsed, 60)
                    self.assertNotIn(report["state"], {"failed", "cancelled", "resource_limit", "expired", "unverified"}, report.get("reason"))
                    summary = report.get("summary")
                    groups = {row["path"]: row["logical_bytes"] for row in report["items"] if row["directory"]}
                    if first is None and summary and summary["file_count"] >= 1024 and sum(value >= logical / 8 for value in groups.values()) >= 2:
                        first = elapsed
                    if report["state"] == "completed" and summary:
                        complete = elapsed
                        break
                    await asyncio.sleep(.01)
                scan_resources = counters()
                self.assertIsNotNone(first)
                self.assertEqual((summary["file_count"], summary["directory_count"], summary["logical_bytes"]), (files, 69, logical))
                self.assertEqual(summary["category_files"]["documents"], files)
                self.assertTrue(summary["complete"])
                self.assertFalse(summary["partial"])
                self.assertFalse(any(report["coverage"].values()))
                self.assertIsNone(report["progress"]["total_entries"])
                self.assertEqual(report["progress"]["mode"], "requested")

                # Both related requests attach to the same completed native tree.
                related = await fixture.start("g1", "related")
                scoped = await fixture.complete(related)
                self.assertEqual(scoped["snapshot_id"], report["snapshot_id"])
                self.assertEqual(scoped["summary"]["file_count"], files // 4)
                original = fixture.files.analysis.snapshots[report["snapshot_id"]].native.status()
                drilldown = []
                observed = set()
                pending = ["."]
                while pending:
                    directory = pending.pop()
                    offset, revision = 0, 0
                    while True:
                        query_start = time.perf_counter()
                        page = await fixture.report(identifier, directory=directory, kind="children", offset=offset,
                                                    revision=revision, limit=256)
                        drilldown.append(time.perf_counter() - query_start)
                        self.assertIsNotNone(page.get("summary"))
                        revision = page["revision"]
                        for row in page["items"]:
                            self.assertNotIn(row["path"], observed)
                            observed.add(row["path"])
                            if row["directory"]:
                                pending.append(row["path"])
                        if page["next_offset"] is None:
                            break
                        offset = page["next_offset"]
                self.assertEqual(len(observed), files + 68)
                after = fixture.files.analysis.snapshots[report["snapshot_id"]].native.status()
                self.assertEqual(after["reader_page_ns"], original["reader_page_ns"])
                self.assertEqual(after["entries"], original["entries"])
                tables = fixture.stores["system"].run(lambda db: {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")})
                self.assertFalse(tables & {"file_entries", "file_scans", "file_scan_progress", "nodes", "pending"})
                self.assertFalse(Path(profile, "file-index.sqlite").exists())
                measured = counters()
                print("FILE_ANALYSIS_COST " + json.dumps(dict(
                    permission_context="ordinary user", fixture="8192 files / 69 directories", shared_snapshot=True,
                    first_useful_seconds=first, full_publication_seconds=complete,
                    traversal_seconds=report["timings"]["traversal_seconds"],
                    drilldown_median_ms=1000 * statistics.median(drilldown),
                    drilldown_p95_ms=1000 * sorted(drilldown)[int(.95 * (len(drilldown) - 1))],
                    files=files, directories=69, logical_bytes=logical, coverage=report["coverage"],
                    accounted_memory=report["memory"],
                    scan_resource_delta={key: scan_resources[key] - value for key, value in before.items()},
                    query_resource_delta={key: measured[key] - value for key, value in scan_resources.items()},
                    physical_user_acceptance=False, io_definition="per-process IO, not device traffic")), flush=True)
            finally:
                await fixture.close()
