"""Paired ordinary-token NTFS acceptance in the packaged Windows interpreter."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing, ExitStack
import ctypes
from ctypes import wintypes
import json
import logging
import math
import os
from pathlib import Path
import runpy
import statistics
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace


class ProofDiagnostics(logging.Handler):
    """Collect only the product's path-free proof decisions; no ordinary log messages."""
    def __init__(self):
        super().__init__()
        self.codes = Counter()
        self.notifications = Counter()

    def emit(self, record):
        if record.msg == "aggregate_evidence %s %d":
            code, system_code = record.args
            self.codes[f"{code}/{system_code}"] += 1
        elif record.msg == "aggregate_notification_count %s %d":
            code, count = record.args
            if code == "peak_pending":
                self.notifications[code] = max(self.notifications[code], count)
            else:
                self.notifications[code] += count

    def snapshot(self, index, token):
        self.acquire()
        try:
            return dict(codes=dict(self.codes), notifications=dict(self.notifications),
                        watch=token in getattr(index, "authority_watches", {}),
                        certificate=token in getattr(index, "certifications", {}))
        finally:
            self.release()

    def reset(self):
        self.acquire()
        try:
            self.codes.clear()
            self.notifications.clear()
        finally:
            self.release()


proof_events = ProofDiagnostics()


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def percentile(values, quantile):
    return sorted(values)[math.ceil(quantile * len(values)) - 1]


def populate(root):
    """Record a ground truth from the construction recipe, without using the index."""
    root.mkdir()
    sizes, depths, children = {}, [], Counter()

    def directory(path):
        path.mkdir()
        depths.append(len(path.relative_to(root).parts))
        children[path] += 0
        children[path.parent] += 1

    def file(path, size):
        with path.open("xb") as stream:
            stream.write(bytes(size))
        sizes[path] = size
        children[path.parent] += 1

    for stem in range(24):
        top = root / f"group-{stem:02}"
        directory(top)
        if stem < 3:
            for i in (1, 2):
                file(top / f"rank-{i}.bin", (3 - stem) * 65536 + i)
        level = [top]
        for depth in range(2, 16):
            count = 2 if depth in (5, 8, 10) else 1
            level = [parent / f"n{i}" for parent in level for i in range(count)]
            for i, path in enumerate(level):
                directory(path)
                if depth in (4, 8, 12) or (depth == 15 and (i + stem) % 2):
                    file(path / "payload.bin", 11 + depth)
                if depth == 8:
                    # The physical snapshot's p95 was 20 immediate children.
                    # These branches also have one child directory and payload.bin.
                    for leaf in range(18):
                        file(path / f"entry-{leaf:02}.bin", 9 + leaf)
    edit = root / "group-00" / "active.bin"
    file(edit, 73)
    alias = root / "group-01" / "linked.bin"
    os.link(edit, alias)
    sizes[alias] = sizes[edit]
    children[alias.parent] += 1
    sizes0 = list(children.values())
    shape = dict(directories=len(depths), depth_p50=statistics.median(depths),
                 depth_p95=percentile(depths, .95), children_p50=statistics.median(sizes0),
                 children_p95=percentile(sizes0, .95), empty_directories=sizes0.count(0))
    require(shape["depth_p50"] == 11 and shape["depth_p95"] == 15 and shape["children_p50"] <= 2
            and shape["children_p95"] == 20, "fixture lost the migrated-volume tree shape")
    return sizes, shape, edit, alias


def totals(root, sizes):
    groups = Counter()
    for path, size in sizes.items():
        groups[path.relative_to(root).parts[0]] += size
    return groups


def owner(root, profile, peer=None):
    from marvin.mcp.access import LocalAccess
    from marvin.system.file_index import FileIndex
    from marvin.system.file_scope import FileScope

    scope = FileScope(profile, persist=True)
    token = scope.select(root)
    other = scope.select(peer) if peer else None
    access = LocalAccess()
    access.module("system", True)
    access.configure({"system_file_metadata"})
    module = SimpleNamespace(files=SimpleNamespace(scope=scope), jobs=SimpleNamespace(profile=profile),
                            probe=SimpleNamespace(access=access), state="running",
                            monitor=SimpleNamespace(hardware={}))
    return FileIndex(module), token, other


def read_only(path):
    import pysqlite3
    return closing(pysqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5))


def checkpoint(path, token):
    with read_only(path) as db:
        return db.execute("SELECT journal,position FROM roots WHERE scope=?", (token,)).fetchone()


def ranking(report, expected):
    if report["state"] == "ready":
        groups = {row["path"]: row["bytes"] for row in report["folders"] if row["path"] in expected}
        return "complete" if all(groups.get(path) == size for path, size in expected.most_common(3)) else None
    qualified = set()
    for row in report.get("live_folders", []):
        path = row["path"]
        if path not in expected or not row["logical_bytes"]:
            continue
        require(row["logical_bytes"] <= expected[path], "regional subtotal exceeds independently known bytes")
        if row["coverage"] == "complete":
            require(row["logical_bytes"] == expected[path], "folder marked complete with wrong total")
        if row["coverage"] == "complete" or (row["file_count"] >= 2 and row["logical_bytes"] >= expected[path] / 2):
            qualified.add(path)
    return "verified_subtotal" if len(qualified.intersection(dict(expected.most_common(3)))) >= 2 else None


def assert_native_loaded():
    target = Path(sys.modules["marvin.system.native_directory_scan"].__file__).with_name("MarvinDirectoryScan.dll")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    handle = kernel.GetModuleHandleW(target.name)
    require(handle, "product did not load the packaged ordinary directory DLL")
    name = ctypes.create_unicode_buffer(32768)
    kernel.GetModuleFileNameW.argtypes = (wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    require(0 < kernel.GetModuleFileNameW(handle, name, len(name)) < len(name), "could not identify loaded DLL")
    require(target.samefile(name.value), "ordinary backend loaded from another location")


def verify_phase_accounting(ordinary):
    require(ordinary and ordinary["backend"] == "native_directory", "packaged backend not observed")
    require(ordinary["enumerated"] > 0 and ordinary["committed"] > 0, "native work was not accounted")
    elapsed = ordinary["elapsed_seconds"]
    wall = ordinary["wall_seconds"]
    require(elapsed > 0 and abs(sum(wall.values()) - elapsed) < .01, "owner accounting does not close")
    traversal, durable = ordinary.get("traversal_seconds"), ordinary.get("durable_seconds")
    require(all(isinstance(value, (float, int)) and math.isfinite(value) for value in (traversal, durable))
            and 0 <= traversal <= durable <= elapsed + .001,
            "missing or unordered end-of-reading and durable-commit milestones")
    require(wall["unattributed"] <= max(.05, .05 * elapsed), "excess unattributed owner time")
    require(all(wall[stage] > 0 for stage in ("grant", "sql_state", "prune_check", "ticket_check",
                                              "publication_lock", "sql_apply", "sql_commit", "journal")),
            "ordinary owner stage was never measured")
    require(ordinary["worker_seconds"] > 0 and ordinary["reader_seconds"]["page"] > 0
            and ordinary["reader_counts"]["page_facts"] > 0, "native enumeration was never measured")


def diagnostics(report, db=None, index=None, token=None):
    data = {key: report.get(key) for key in ("state", "stage", "reason", "error", "skipped", "file_count",
                                               "directory_count", "processed", "logical_bytes", "work", "ordinary")}
    if db:
        data["stored"] = {k: v for k, v in db.items() if k not in ("journal", "position")}
    if index is not None:
        data["proof"] = proof_events.snapshot(index, token)
    print("INDEX_ORDINARY95_DIAGNOSTIC", json.dumps(data), flush=True)


def wait_report(index, token, condition, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = index.report(token, 24)
        if condition(value):
            return value
        time.sleep(.05)
    diagnostics(value, index=index, token=token)
    raise AssertionError(f"index timed out at {value['state']}/{value.get('stage')}")


def seed_paused_peer(peer, profile):
    (peer / "existing.bin").write_bytes(b"seed")
    index, token, _ = owner(peer, profile)
    try:
        index.start()
        ready = wait_report(index, token, lambda r: r["state"] == "ready" and r["file_count"] == 1)
        index.command(token, "pause")
        wait_report(index, token, lambda r: r["state"] == "paused")
        return ready["processed"], checkpoint(index.path, token)
    finally:
        asyncio.run(index.stop())


def paired_pass(root, peer, profile, candidate, requested=False):
    from marvin.system import ntfs_journal
    sizes, shape, edit, alias = populate(root)
    peer_processed, peer_cursor = seed_paused_peer(peer, profile)
    proof_events.reset()  # Keep the completed control-scope setup out of this scope's measurements.
    index, token, other = owner(root, profile, peer)
    edit_cut = None
    first = first_coverage = durable = comparable = None
    policies, workers = set(), set()
    expected = totals(root, sizes)
    probe = runpy.run_path(str(Path(__file__).with_name("index_restart_probe.py")))
    counters = ExitStack()
    visits = counters.enter_context(probe["observe"](token, count_directories=True))
    stable_unverified = None
    checked_turns = set()
    started = time.monotonic()
    try:
        if requested:
            # A pre-existing DB contains only the already paused second scope.
            index.command(token, "analyze")
        index.start()
        while time.monotonic() - started < 240:
            report = index.report(token, 24)
            if candidate and report["state"] == "indexing" and (activity := report.get("ordinary")):
                policies.add(activity["mode"])
                workers.add(activity["workers"])
            if first is None and (coverage := ranking(report, expected)):
                first, first_coverage = time.monotonic() - started, coverage
            if report["state"] == "indexing" and edit_cut is None and index.database_ready.is_set():
                with read_only(index.path) as db:
                    seen = db.execute("SELECT bytes FROM nodes WHERE scope=? AND path=?",
                                      (token, str(edit.relative_to(root)))).fetchone()
                    pending = db.execute("SELECT 1 FROM pending WHERE scope=? LIMIT 1", (token,)).fetchone()
                if seen and pending:
                    # Append only after this name is indexed, while initial work remains.
                    # Its second link must converge even though we write through the first.
                    with edit.open("ab") as stream:
                        stream.write(b"updated")
                    sizes[alias] = sizes[edit] = 80
                    expected = totals(root, sizes)
                    edit_cut = ntfs_journal.tail(root)
            if candidate and edit_cut and report["state"] == "ready" and report.get("file_count") is None:
                current = (checkpoint(index.path, token), report["processed"])
                if current != stable_unverified:
                    diagnostics(report, index=index, token=token)
                    stable_unverified = current
                    checked_turns.clear()
                if checked := index.checked.get(token):
                    checked_turns.add(checked)
                if len(checked_turns) >= 5:
                    diagnostics(report, index=index, token=token)
                    raise AssertionError("complete stable scan withheld results across five caught-up journal polls")
            if (report.get("file_count") == len(sizes) and report.get("directory_count") == shape["directories"]
                    and report.get("mechanism") == "usn"):
                work = report.get("work") or {}
                drained = all(work.get(k) == 0 for k in ("pending_deep", "pending_shallow", "sweeps_pending"))
                if comparable is None and drained:
                    comparable = time.monotonic() - started
                if (edit_cut and report["state"] == "ready" and report["logical_bytes"] == sum(sizes.values())
                        and ranking(report, expected)):
                    journal, position = checkpoint(index.path, token)
                    phase_ready = not candidate or (report.get("ordinary") or {}).get("durable_seconds") is not None
                    if str(edit_cut.journal) == journal and position >= edit_cut.position and phase_ready:
                        durable = time.monotonic() - started
                        break
            time.sleep(.05)
        if any(x is None for x in (first, comparable, durable)):
            diagnostics(report, index=index, token=token)
            print("INDEX_ORDINARY95_MILESTONES", json.dumps(dict(first=first, comparable=comparable, durable=durable,
                  edit_seen=edit_cut is not None, position_delta=(checkpoint(index.path, token)[1] - edit_cut.position)
                  if edit_cut else None)), flush=True)
            raise AssertionError("one of three acceptance milestones missing")
        paused = index.report(other, 24)
        require(paused["state"] == "paused" and paused["processed"] == peer_processed
                and checkpoint(index.path, other) == peer_cursor, "second volume advanced despite its manual pause")
        ordinary = report.get("ordinary")
        if candidate:
            verify_phase_accounting(ordinary)
            require(bool(workers) and (("requested" in policies) == requested),
                    "observed scan policy differs from the requested scenario")
            assert_native_loaded()
        with read_only(index.path) as db:
            rows = db.execute("SELECT fid,bytes FROM nodes WHERE scope=? AND path IN (?,?)",
                              (token, str(edit.relative_to(root)), str(alias.relative_to(root)))).fetchall()
            require(len(rows) == 2 and rows[0] == rows[1] and rows[0][1] == sizes[edit],
                    "persisted hard-link identities or updated sizes disagree")
        result = dict(shape=shape, files=len(sizes), logical_bytes=sum(sizes.values()),
                      actual_reads=dict(visits),
                      requested=requested, observed_policies=sorted(policies), worker_budgets=sorted(workers),
                      report_poll_sleep_seconds=.05, paused_peer_processed=peer_processed,
                      first_ranking_seconds=first, first_ranking_coverage=first_coverage,
                      comparable_seconds=comparable, durable_usn_seconds=durable,
                      reader_traversal_seconds=ordinary.get("traversal_seconds") if ordinary else None,
                      committed_durable_seconds=ordinary.get("durable_seconds") if ordinary else None,
                      stages=ordinary, work=report.get("work"))
        if candidate:
            result["proof"] = proof_events.snapshot(index, token)
            expected_directories = shape["directories"] + 1
            print("INDEX_ORDINARY95_READS", json.dumps(dict(expected=expected_directories, proof=result["proof"],
                                                             **visits)), flush=True)
            require(visits["distinct_directories"] == expected_directories
                    and visits["accepted_reads"] < 2 * expected_directories,
                    "one hard-link write caused a complete additional traversal")
    finally:
        try:
            asyncio.run(index.stop())
        finally:
            counters.close()

    # Reopen the same profile with a new product object and compare restored on-disk results.
    restored, same_token, same_other = owner(root, profile, peer)
    require((same_token, same_other) == (token, other), "saved scope identities changed on restart")
    try:
        before = probe["stored"](restored.path, token)
        began = time.monotonic()
        with probe["observe"](token) as visits:
            restored.start()
            again = wait_report(restored, token, lambda r: r["state"] == "ready" and r["mechanism"] == "usn"
                                and visits["caught_usn_polls"] > 0)
            warm = time.monotonic() - began
            after = probe["stored"](restored.path, token)
        require(after["files"] == len(sizes) and after["bytes"] == sum(sizes.values())
                and before["processed"] == after["processed"] and after["pending"] == after["sweeps"] == 0
                and not any(visits[k] for k in ("native_submits", "directory_calls", "apply_calls", "visited")),
                f"warm USN resume revisited an unchanged tree: {visits}")
        require(restored.report(other, 24)["state"] == "paused" and checkpoint(restored.path, other) == peer_cursor,
                "paused peer advanced after restart")
        new_journal, new_position = checkpoint(restored.path, token)
        require(new_journal == journal and new_position >= position, "journal reset after restart")
        result.update(reopened=True, warm_resume_seconds=warm, warm_reads_and_updates=visits,
                      warm_pending=after["pending"], warm_sweeps=after["sweeps"],
                      warm_position_delta=new_position - position, warm_public_reason=again.get("reason"))
        if candidate:
            require(again.get("file_count") is None and again.get("logical_bytes") is None
                    and not again.get("folders"), "fresh process trusted a large uncertified cached aggregate")
            auth_start = time.monotonic()
            restored.command(token, "analyze")
            again = wait_report(restored, token, lambda r: r["state"] == "ready" and r["file_count"] == len(sizes)
                                and r["logical_bytes"] == sum(sizes.values()) and ranking(r, expected) == "complete",
                                timeout=240)
            result["warm_authorization_seconds"] = time.monotonic() - auth_start
            result["warm_authorization_stages"] = again["ordinary"]
        else:
            require(again["file_count"] == len(sizes) and ranking(again, expected) == "complete",
                    "baseline cache result disagrees with the fixture")
        if requested:
            # Interrupt an explicit, real second traversal. The pending deep
            # tickets and both volumes' cursors must survive the next process.
            restored.command(token, "reconcile")
            wait_report(restored, token, lambda r: r["state"] == "indexing" and
                        (r.get("work") or {}).get("pending_deep", 0) > 0)
            restored.command(token, "pause")
            paused = wait_report(restored, token, lambda r: r["state"] == "paused")
            retained = (paused.get("work") or {}).get("pending_deep", 0)
            require(retained > 0, "pause did not retain any interrupted work")
            paused_position = checkpoint(restored.path, token)
    finally:
        asyncio.run(restored.stop())
    if requested:
        resumed, _, _ = owner(root, profile, peer)
        try:
            resumed.start()
            wait_report(resumed, token, lambda r: r["state"] == "paused")
            require(checkpoint(resumed.path, token) == paused_position, "paused cursor moved on warm restart")
            with probe["observe"](token) as continued:
                resumed.command(token, "resume")
                ready = wait_report(resumed, token, lambda r: r["state"] == "ready" and
                                    continued["caught_usn_polls"] and continued["apply_calls"], timeout=240)
                persisted = probe["stored"](resumed.path, token)
                require((persisted["files"], persisted["bytes"], persisted["pending"], persisted["sweeps"]) ==
                        (len(sizes), sum(sizes.values()), 0, 0), "resumed queue did not restore exact durable data")
            result["resumed_reads_and_updates"] = continued
            needs_proof = ready["logical_bytes"] is None
            if needs_proof:
                resumed.command(token, "analyze")
                ready = wait_report(resumed, token, lambda r: r["state"] == "ready" and
                                    r["logical_bytes"] == sum(sizes.values()), timeout=240)
            require(ready["file_count"] == len(sizes) and ranking(ready, expected) == "complete",
                    "resumed scope's public ranking disagrees with fixture")
            result["resume_required_explicit_authorization"] = needs_proof
            require(checkpoint(resumed.path, other) == peer_cursor, "resume affected the second volume")
            result["interrupted_deep_tickets_restored"] = retained
        finally:
            asyncio.run(resumed.stop())
    return result


def check_fresh_large_aggregate(scratch):
    """Exercise the Windows token, subtree notification, and publishing gate before the timed trial."""
    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=scratch))).resolve()
        profile = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
        total = 0
        for n in range(3):
            folder = root / str(n)
            folder.mkdir()
            for i in range(48):
                (folder / f"entry-{i}.dat").write_bytes(bytes(n + 1))
                total += n + 1
        index, token, _ = owner(root, profile)
        try:
            index.start()
            ready = wait_report(index, token, lambda r: r["state"] == "ready" and r["file_count"] == 144
                                and r["logical_bytes"] == total, timeout=25)
            require(ready["ordinary"]["backend"] == "native_directory", "small proof probe used fallback reader")
            require(len(ready["folders"]) == 3, "small proof probe did not return all three subtrees")
            for n in range(3):
                for i in range(48):
                    with (root / str(n) / f"entry-{i}.dat").open("ab") as stream:
                        stream.write(b"x")
            ready = wait_report(index, token, lambda r: r["state"] == "ready" and r["file_count"] == 144
                                and r["logical_bytes"] == total + 144, timeout=35)
            require([r["bytes"] for r in ready["folders"]] == [192, 144, 96],
                    "changed native subtree totals disagree with the independent fixture")
            evidence = proof_events.snapshot(index, token)
            require(evidence["notifications"].get("records", 0) and evidence["notifications"].get("drained", 0),
                    "real NTFS changes did not pass through the subtree notification reader and writer")
            print("INDEX_ORDINARY95_FRESH_PROOF", json.dumps(evidence), flush=True)
        finally:
            asyncio.run(index.stop())


def check_scope_lifecycle(scratch):
    """Ordinary NTFS listings, reparse filtering, persisted identity and live grant revocation."""
    import win32api
    import win32security as sec
    from marvin.system.file_index import FileIndex

    with ExitStack() as cleanup:
        lab = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=scratch)))
        profile = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
        root = lab / "permitted-tree"
        root.mkdir()
        visible = root / "visible.bin"
        visible.write_bytes(b"visible")
        protected = root / "private-profile"
        protected.mkdir()
        (protected / "core.sqlite").touch()
        (protected / "settings.json").touch()
        denied = root / "denied"
        denied.mkdir()
        (denied / "restricted.bin").touch()
        outside = lab / "outside"
        outside.mkdir()
        (outside / "outside.bin").touch()
        system32 = Path(os.environ["SystemRoot"]) / "System32"
        subprocess.run([str(system32 / "cmd.exe"), "/d", "/c", "mklink", "/J",
                        str(root / "junction"), str(outside)], check=True, stdout=subprocess.DEVNULL)
        token_handle = sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        try:
            sid = "*" + sec.ConvertSidToStringSid(sec.GetTokenInformation(token_handle, sec.TokenUser)[0])
        finally:
            token_handle.Close()
        acl = str(system32 / "icacls.exe")
        subprocess.run([acl, str(denied), "/deny", f"{sid}:(RD)"], check=True, stdout=subprocess.DEVNULL)
        try:
            index, token, _ = owner(root, profile)
            try:
                index.start()
                wait_report(index, token, lambda r: r["state"] == "partial" and r["stage"] == "idle")
                with read_only(index.path) as db:
                    paths = [Path(row[0]) for row in db.execute("SELECT path FROM nodes WHERE scope=?", (token,))]
                require(visible.relative_to(root) in paths, "accessible sibling missing from index")
                require(all("junction" not in p.parts and not (len(p.parts) > 1 and p.parts[0] in
                            ("private-profile", "denied")) for p in paths), "restricted branch was retained")
            finally:
                asyncio.run(index.stop())
        finally:
            subprocess.run([acl, str(denied), "/remove:d", sid], check=True, stdout=subprocess.DEVNULL)

        # End the old runtime, rename the selected directory and create a different
        # ordinary directory in its place. Reopen the saved grant unchanged.
        root.rename(lab / "previous")
        root.mkdir()
        (root / "replacement.bin").touch()
        restarted = FileIndex(index.module)
        try:
            restarted.start()
            report = wait_report(restarted, token, lambda r: r.get("reason") == "stale_volume")
            require(not any(report.get(k) for k in ("folders", "files", "live_folders", "preliminary")),
                    "replaced root yielded cached rows")
            fresh = restarted.scope.select(root)
            require(fresh != token, "independent directory reused the old grant")
            wait_report(restarted, fresh, lambda r: r["state"] == "ready" and r["file_count"] == 1)
            restarted.scope.revoke(fresh)
            try:
                restarted.report(fresh, 24)
            except ValueError as exc:
                require(str(exc) == "permission_denied", "unexpected revoked-grant response")
            else:
                raise AssertionError("revoked grant retained an accessible report")
        finally:
            asyncio.run(restarted.stop())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-source", type=Path)
    parser.add_argument("--requested", action="store_true")
    parser.add_argument("--paired", action="store_true")
    args = parser.parse_args()
    require(os.name == "nt" and not ctypes.windll.shell32.IsUserAnAdmin(),
            "ordinary Windows account required")
    import win32api
    scratch = Path(os.environ["MARVIN_TEST_NTFS_ROOT"]).resolve(strict=True)
    label, *_, fs = win32api.GetVolumeInformation(scratch.anchor)
    require(scratch.name == "permitted" and label == "Marvin journal QA" and fs == "NTFS",
            "disposable NTFS test volume required")
    if args.before_source:
        sys.path.insert(0, str(args.before_source.resolve(strict=True)))
        from marvin.system import file_index
        require(Path(file_index.__file__).resolve().is_relative_to(args.before_source.resolve()),
                "before process did not import the acceptance.429 source")
    else:
        logger = logging.getLogger("marvin.system.index_snapshot_visibility")
        logger.addHandler(proof_events)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        if not args.requested:
            check_fresh_large_aggregate(scratch)
    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=scratch))) / "scope"
        profile = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
        peer = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
        require(root.drive != peer.drive, "paused control scope must be on a second volume")
        result = paired_pass(root, peer, profile, not args.before_source, args.requested)
        if args.requested:
            check_scope_lifecycle(scratch)
            result["scope_lifecycle"] = "acl_reparse_identity_and_revoke_verified"
        print("INDEX_ORDINARY95", json.dumps(dict(revision="acceptance.429" if args.before_source else "candidate",
              standard_token=True, order="baseline_background_requested" if args.paired else "background_requested",
              os_cache="retained", **result)), flush=True)


if __name__ == "__main__":
    main()
