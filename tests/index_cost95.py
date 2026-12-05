"""Paired benchmark on a disposable tree. Each revision gets a fresh Python process/profile."""

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
from functools import wraps
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import patch

import psutil


def populate(root, count):
    bulk = root / "bulk"
    for offset in range(0, count, 1000):
        n = offset // 1000
        folder = bulk / str(n % 8) / f"d{n:04d}"
        folder.mkdir(parents=True)
        for i in range(min(1000, count - offset)):
            # Mostly resident/empty files to fit the standard-account NTFS VHDX.
            with (folder / f"f{i:04d}.txt").open("wb") as stream:
                if i % 32 == 0:
                    stream.write(b"x" * (1 + i % 17))


def distribution(values):
    samples = sorted(values)
    return {
        "samples": len(values),
        "median_ms": round((samples[len(samples) // 2] + samples[(len(samples) - 1) // 2]) * 500, 3),
        "p95_ms": round(samples[math.ceil(len(samples) * 0.95) - 1] * 1000, 3),
        "max_ms": round(samples[-1] * 1000, 3),
    }


def count(report):
    return sum(row["count"] for row in report.get("categories", ()))


def wait_for(index, token, check, timeout=300, sample=None):
    start = perf_counter()
    while True:
        report = index.report(token, 24)
        if sample:
            sample()
        if check(report):
            return report
        if report.get("state") == "error" or perf_counter() - start > timeout:
            safe = {key: report.get(key) for key in ("state", "stage", "error", "reason", "processed",
                                                      "file_count", "directory_count", "work", "ordinary")}
            print("INDEX_COST95_DIAGNOSTIC", json.dumps(safe), flush=True)
            # Avoid including any paths or names from reports in logs.
            raise RuntimeError(f"index wait: {report.get('state')}, {report.get('error')}, {count(report)}")
        sleep(0.025)


def counters(process):
    cpu = process.cpu_times()
    io = process.io_counters()
    return dict(cpu_s=cpu.user + cpu.system, read_bytes=io.read_bytes, write_bytes=io.write_bytes)


@contextmanager
def stage_costs(index, store, scope):
    # These timers are nested. In particular enumeration and journal reads can include pinning.
    from marvin.system import directory_metadata, file_index
    costs = Counter()

    def timer(obj, name):
        original = getattr(obj, name)

        @wraps(original)
        def measure(*args, **kwargs):
            started = perf_counter()
            try:
                result = original(*args, **kwargs)
                if name == "islice":
                    # The worker immediately consumes the iterator into a list.
                    return list(result)
                return result
            finally:
                costs[name] += perf_counter() - started

        return patch.object(obj, name, measure)

    pin_method = "_pin" if hasattr(scope, "_pin") else "pinned"
    pinned = getattr(scope, pin_method)

    @contextmanager
    def timed_pin(*args, **kwargs):
        pin = pinned(*args, **kwargs)
        start = perf_counter()
        with pin as path:
            costs["pin_enter"] += perf_counter() - start
            yield path

    with ExitStack() as stack:
        for obj, name in ((index, "advance"), (index, "hints"), (store, "update"),
                          (file_index, "islice"), (store, "refresh_link_sizes"),
                          (directory_metadata, "allocated_special")):
            if name == "islice" and not hasattr(obj, name):
                # Current pipeline pages have their own native timing.
                continue
            costs[name] = 0.0
            stack.enter_context(timer(obj, name))
        stack.enter_context(patch.object(scope, pin_method, timed_pin))
        yield costs


def removals(index, primary, peer, root, peer_root, db_seed, trials):
    """Deliver pause during discovery of an absent indexed subtree, while a peer reconciles."""
    from marvin.system import index_store

    latencies, peer_latencies = [], []
    moved = root.parent / "moved-bulk"
    (root / "bulk").rename(moved)
    try:
        for trial in range(trials):
            # A closed, checkpointed seed of THIS revision keeps every trial identical.
            shutil.copyfile(db_seed, index.path)
            peer_file = peer_root / "signal.bin"
            peer_file.write_bytes(b"x")
            armed = threading.Event()
            # Both hooks are inside the real worker when it first finds the missing
            # immediate child. Old discard removes all descendants before returning.
            hook = "sweep" if hasattr(index_store, "sweep") else "discard"
            original = getattr(index_store, hook)

            def detect(db, token, path, *args, **kwargs):
                if token == primary and path == ("." if hook == "sweep" else "bulk"):
                    armed.set()
                return original(db, token, path, *args, **kwargs)

            with patch.object(index_store, hook, detect):
                index.start()
                try:
                    index.command(primary, "reconcile")
                    if not armed.wait(120):
                        raise RuntimeError("worker did not reach the missing subtree")
                    start = perf_counter()
                    index.command(primary, "pause")
                    # Observing the peer's new result requires a committed worker turn.
                    # A fresh marker is written after pause dispatch, never before timing.
                    peer_file.write_bytes(b"updated")
                    index.command(peer, "reconcile")
                    pause_time = peer_time = None
                    while pause_time is None or peer_time is None:
                        if pause_time is None and index.report(primary, 24).get("paused"):
                            pause_time = perf_counter() - start
                        if peer_time is None:
                            report = index.report(peer, 24)
                            if report.get("state") == "ready" and sum(r["bytes"] for r in report.get("categories", ())) == 7:
                                peer_time = perf_counter() - start
                        if perf_counter() - start > 120:
                            raise RuntimeError("pause or second scope did not commit")
                        if pause_time is None or peer_time is None:
                            sleep(0.01)
                    latencies.append(pause_time)
                    peer_latencies.append(peer_time)
                    # Test one actual interruption, restart and final aggregate reconciliation.
                    if trial == 0:
                        asyncio.run(index.stop())
                        index.start()
                        wait_for(index, primary, lambda r: r.get("paused"))
                        index.command(primary, "resume")
                        wait_for(index, primary, lambda r: r.get("state") == "ready"
                                 and count(r) == 0 and r["directory_count"] == 0)
                finally:
                    asyncio.run(index.stop())
                    peer_file.unlink(missing_ok=True)
            # Closing the last connection must checkpoint and release the database
            # before the benchmark installs another disposable seed.
            if Path(str(index.path) + "-wal").exists():
                raise RuntimeError("checkpoint did not release the trial database")
    finally:
        moved.rename(root / "bulk")
    return {"pause": distribution(latencies), "other_scope_update": distribution(peer_latencies)}


def measure(lab, size, trials, peer_root):
    import pysqlite3 as sqlite
    from marvin.mcp.access import LocalAccess
    from marvin.system import index_store
    from marvin.system.file_index import FileIndex
    from marvin.system.file_scope import FileScope

    root = lab / "scope"
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp).resolve()
        scope = FileScope(profile, persist=True)
        primary = scope.select(root)
        peer = scope.select(peer_root)
        access = LocalAccess()
        access.module("system", True)
        access.configure({"system_file_metadata"})
        service = SimpleNamespace(
            files=SimpleNamespace(scope=scope), jobs=SimpleNamespace(profile=profile),
            probe=SimpleNamespace(access=access), monitor=SimpleNamespace(hardware={}), state="running",
        )
        index = FileIndex(service)
        process = psutil.Process()
        before = counters(process)
        rss_start = peak_rss = process.memory_info().rss

        def sample():
            nonlocal peak_rss
            peak_rss = max(peak_rss, process.memory_info().rss)

        import runpy
        probe = runpy.run_path(str(Path(__file__).with_name("index_restart_probe.py")))

        def inventory_committed(report, expected):
            if report["state"] != "ready":
                return False
            if count(report) == expected:
                return True
            if not hasattr(index, "activity"):
                return False
            saved = probe["stored"](index.path, primary)
            return saved["files"] == expected and saved["pending"] == saved["sweeps"] == 0

        start = perf_counter()
        try:
            with stage_costs(index, index_store, scope) as stages:
                index.start()
                ready = wait_for(index, primary, lambda r: r["state"] == "ready" and count(r) == size,
                                 timeout=900 if size == 1000000 else 300, sample=sample)
            elapsed = perf_counter() - start
            if count(ready) != size or ready["skipped"] != 0:
                raise RuntimeError("incorrect index coverage")
            after = counters(process)
            result = {
                "os": platform.system(), "arch": platform.machine(), "python": platform.python_version(),
                "sqlite": sqlite.sqlite_version, "files": size, "directories": ready["directory_count"],
                "peer_on_separate_volume": root.stat().st_dev != peer_root.stat().st_dev,
                "mechanism": ready["mechanism"], "initial_s": round(elapsed, 3),
                "files_per_s": round(size / elapsed), "processed": ready["processed"],
                "resources": {**{k: round(after[k] - before[k], 3) for k in before},
                              "peak_sampled_rss_growth": peak_rss - rss_start},
                "db_wal_shm_bytes": sum(p.stat().st_size for p in profile.glob("file-index.sqlite*")),
                "stage_s_nested": {k: round(v, 3) for k, v in stages.items()},
            }
            wait_for(index, peer, lambda r: r["state"] == "ready")
            queries = []
            for _ in range(50):
                query = perf_counter()
                if count(index.report(primary, 24)) != size:
                    raise RuntimeError("inconsistent analytical snapshot")
                queries.append(perf_counter() - query)
            result["ready_query"] = distribution(queries)
            # Create a separate new directory so a USN/watch update need not rescan unchanged leaves.
            burst = root / "burst"
            began = perf_counter()
            burst.mkdir()
            for i in range(500):
                (burst / f"change{i}.bin").write_bytes(b"x")
            native = ready["mechanism"] != "reconcile"
            if not native:
                index.command(primary, "reconcile")
            after_burst = wait_for(index, primary, lambda r: inventory_committed(r, size + 500))
            result["burst_500_public_exact"] = count(after_burst) == size + 500
            result["burst_500_s"] = round(perf_counter() - began, 3)
            result["burst_mode"] = ready["mechanism"] if native else "explicit_full_reconciliation"
            shutil.rmtree(burst)
            if not native:
                index.command(primary, "reconcile")
            wait_for(index, primary, lambda r: inventory_committed(r, size))
        finally:
            asyncio.run(index.stop())
        # An unchanged USN journal with a retained checkpoint should need no replay
        # of the 1M filesystem records. Count actual input rows, independently of
        # cumulative status counters. Fallback has to reconcile after downtime.
        before = probe["stored"](index.path, primary)
        try:
            with probe["observe"](primary) as calls:
                began = perf_counter()
                index.start()
                restored = wait_for(index, primary, lambda r: r["state"] == "ready" and
                                    (r["mechanism"] != "usn" or calls["caught_usn_polls"] > 0))
                result["warm_restart_s"] = round(perf_counter() - began, 3)
                result["warm_restart_visited"] = calls["visited"]
                result["warm_reads_and_updates"] = calls
                saved = probe["stored"](index.path, primary)
                if (saved["files"], saved["bytes"], saved["pending"], saved["sweeps"]) != (
                        size, before["bytes"], 0, 0):
                    raise RuntimeError("warm snapshot lost persisted rows or retained unfinished work")
                if ready["mechanism"] == "usn" and (not calls["caught_usn_polls"]
                        or any(calls[k] for k in ("native_submits", "directory_calls", "apply_calls", "visited")) or
                        (saved["journal"], saved["processed"]) != (before["journal"], before["processed"]) or
                        saved["position"] < before["position"]):
                    raise RuntimeError(f"unchanged NTFS scope replayed its ordinary enumeration: {calls}")
                result["warm_public_reason"] = restored.get("reason")
            if os.name == "nt" and hasattr(index, "activity"):
                # A closed root watcher cannot vouch for historic scope-wide bytes.
                # Verify the public data by explicit local request, timed separately.
                began = perf_counter()
                index.command(primary, "analyze")
                verified = wait_for(index, primary, lambda r: r["state"] == "ready" and count(r) == size,
                                    timeout=900 if size == 1000000 else 300)
                result["warm_authorization_s"] = round(perf_counter() - began, 3)
                result["warm_authorization_stages"] = verified["ordinary"]
        finally:
            asyncio.run(index.stop())
        if trials:
            seed = profile / "seed.sqlite"
            with closing(sqlite.connect(index.path)) as src, closing(sqlite.connect(seed)) as dest:
                src.backup(dest)
            result["deleted_subtree"] = removals(index, primary, peer, root, peer_root, seed, trials)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--baseline-src", type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--lab", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--peer", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.files <= 1000000 or not 0 <= args.trials <= 100:
        parser.error("files must be 1..1000000, trials 0..100")
    if args.child:
        if args.lab is None or not (args.lab / ".index95-fixture").is_file():
            parser.error("child requires the disposable benchmark fixture")
        if args.source:
            sys.path.insert(0, str(args.source.resolve(strict=True)))
        peer = args.peer or args.lab / "peer"
        if not (peer.parent / ".index95-fixture").is_file():
            parser.error("peer requires the disposable benchmark fixture")
        print("INDEX_COST95 " + json.dumps(measure(args.lab, args.files, args.trials, peer)), flush=True)
        return
    with ExitStack() as cleanup:
        lab = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=os.getenv("MARVIN_TEST_NTFS_ROOT"))))
        lab = lab.resolve(strict=True)
        (lab / ".index95-fixture").touch()
        # The native CI puts the main scope on the VHDX and the independent peer
        # on RUNNER_TEMP. Both are accessible to the same standard OS account.
        peer_lab = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
        (peer_lab / ".index95-fixture").touch()
        peer = peer_lab / "peer"
        peer.mkdir()
        if os.name == "nt" and os.getenv("MARVIN_TEST_NTFS_ROOT") and lab.stat().st_dev == peer.stat().st_dev:
            raise RuntimeError("native fairness measurement requires two different volumes")
        populate(lab / "scope", args.files)
        for label, src in (("base", args.baseline_src), ("candidate", None)):
            if label == "base" and src is None:
                continue
            cmd = [sys.executable]
            if sys.flags.isolated:
                cmd.append("-I")
            cmd += [str(Path(__file__).resolve()), "--child", "--lab", str(lab),
                    "--peer", str(peer), "--files", str(args.files), "--trials", str(args.trials)]
            if src:
                cmd += ["--source", str(src.resolve(strict=True))]
            print("INDEX_COST95_REVISION", label, flush=True)
            subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
