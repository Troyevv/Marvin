"""Compare completed R3.2 and indexed reads on exactly the same private directory tree."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psutil
from marvin.system import disk_scan, index_store
from marvin.system.file_index import FileIndex
import test_system_files


class WindowRates:
    def __init__(self):
        self.started = self.at = time.perf_counter()
        self.last = 0
        self.rates = []

    def observe(self, count):
        if count - self.last >= 8192:
            stamp = time.perf_counter()
            self.rates.append(round((count - self.last) / (stamp - self.at)))
            self.last, self.at = count, stamp


def counters():
    proc = psutil.Process()
    cpu = proc.cpu_times()
    io = proc.io_counters()
    return dict(
        cpu_s=cpu.user + cpu.system,
        rss=proc.memory_info().rss,
        read_bytes=io.read_bytes,
        write_bytes=io.write_bytes,
    )


@unittest.skipUnless(
    os.getenv("MARVIN_TEST_NTFS_ROOT") or os.getenv("MARVIN_BENCH_SCANNER"),
    "Disposable filesystem benchmark",
)
class ScanCost(unittest.IsolatedAsyncioTestCase):
    async def test_same_files_per_eight_thousand_entries(self):
        fixture = test_system_files.FileTests()
        fixture.addCleanup = self.addCleanup
        root = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(dir=os.getenv("MARVIN_TEST_NTFS_ROOT"))
            )
        )
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture.bind_files(root, profile)
        module = SimpleNamespace(
            files=fixture.files,
            jobs=fixture.files.jobs,
            state="running",
            probe=SimpleNamespace(access=fixture.access),
            monitor=SimpleNamespace(hardware={}),
        )
        files = 98304

        def populate():
            for n in range(files // 128):
                folder = root / str(n % 4) / f"d{n:04}"
                folder.mkdir(parents=True)
                for k in range(128):
                    (folder / f"{k:03}.txt").write_bytes(b"x" * (1 + k))

        await asyncio.to_thread(populate)

        def finish(phase, start, before, **notes):
            print(
                "SCAN_COST "
                + json.dumps(
                    dict(
                        phase=phase,
                        files=files,
                        seconds=round(time.perf_counter() - start.started, 3),
                        window_8192_per_s=start.rates,
                        resources={
                            k: round(v - before[k], 3) for k, v in counters().items()
                        },
                        **notes,
                    )
                ),
                flush=True,
            )

        rates = WindowRates()
        before = counters()
        original = disk_scan.scan
        store = fixture.files.store
        store_calls = 0
        store_seconds = 0.0
        original_run = store.run

        def timed_store(*args):
            nonlocal store_calls, store_seconds
            start = time.perf_counter()
            try:
                return original_run(*args)
            finally:
                store_seconds += time.perf_counter() - start
                store_calls += 1

        def traced_scan(scope, token, start, authorize, progress, **kwargs):
            def tick(count):
                rates.observe(count)
                progress(count)

            return original(scope, token, start, authorize, tick, **kwargs)

        with (
            patch.object(disk_scan, "scan", traced_scan),
            patch.object(store, "run", timed_store),
        ):
            snapshot = await fixture.completed_scan()
        result = fixture.files.find(snapshot, "", 0, False, 0, 10)
        self.assertEqual(result["summary"]["entries"], files)
        finish(
            "r32",
            rates,
            before,
            system_store_calls=store_calls,
            store_lock_plus_write_s=round(store_seconds, 3),
        )

        token = fixture.files.scope.selection
        index = FileIndex(module)
        self.addAsyncCleanup(index.stop)
        writes = 0
        original_update = index_store.update
        rates = WindowRates()
        before = counters()

        def traced_update(*args):
            nonlocal writes
            original_update(*args)
            writes += len(args[3])
            rates.observe(writes)

        with patch.object(index_store, "update", traced_update):
            index.start()
            while True:
                result = await asyncio.to_thread(index.report, token, 24)
                if result["state"] in ("ready", "unavailable"):
                    break
                await asyncio.sleep(0.2)
        finish(
            "index",
            rates,
            before,
            mechanism=result.get("mechanism"),
            processed=result.get("processed"),
            state=result["state"],
            db_bytes=sum(p.stat().st_size for p in profile.glob("file-index.sqlite*")),
        )
        self.assertEqual(result["state"], "ready", result.get("error"))
        self.assertEqual(sum(r["count"] for r in result["categories"]), files)
        times = []
        for _ in range(50):
            start = time.perf_counter()
            await asyncio.to_thread(index.report, token, 24)
            times.append((time.perf_counter() - start) * 1000)
        print(
            "SCAN_QUERIES "
            + json.dumps(
                dict(count=50, median_ms=sorted(times)[25], p95_ms=sorted(times)[47])
            ),
            flush=True,
        )

        # Replay the same identifiers against the very same completed index.
        from contextlib import closing
        import pysqlite3 as sqlite
        with closing(sqlite.connect(index.path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            ids = [r[0] for r in reader.execute("SELECT fid FROM nodes WHERE scope=? AND directory=0 LIMIT 64", (token,))]
            queries = {
                "previous": lambda: reader.execute("""SELECT DISTINCT parent,path,directory FROM nodes
                        WHERE scope=? AND fid IN (SELECT value FROM json_each(?))""", (token,json.dumps(ids))),
                "identity": lambda: index_store.changed_nodes(reader,token,ids),
            }
            samples = {}
            rows = {}
            for name,query in queries.items():
                instructions = [0]
                def progress():
                    instructions[0] += 100
                    return 0
                reader.set_progress_handler(progress,100)
                start = time.perf_counter()
                for _ in range(5):
                    rows[name] = set(query())
                samples[name] = dict(ms_per_page=1000*(time.perf_counter()-start)/5, approx_vm_steps=instructions[0]//5)
                reader.set_progress_handler(None,0)
            self.assertEqual(rows["previous"],rows["identity"])
            self.assertEqual(len(rows["identity"]),64)
            print("JOURNAL_LOOKUP", json.dumps(samples), flush=True)
