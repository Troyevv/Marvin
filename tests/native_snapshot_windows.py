"""Early ordinary-user NTFS probe for the native RAM snapshot, not physical-C acceptance.

The controller constructs two known disposable trees. Each paired measurement
uses a fresh packaged Python process and the same unchanged tree. The reference
is the existing ordinary native directory reader without SQLite, not WinDirStat.
No product profile, user file, privileged reader or filesystem journal is used.
"""

import argparse
from collections import Counter, deque
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import gc
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

import psutil


PREFIX = "NATIVE_SNAPSHOT109 "
MIB = 1024 * 1024
MEMORY_LIMIT = 256 * MIB
TIMEOUT_SECONDS = 180
WORKERS = 4
CATEGORIES = ("other", "documents", "images", "video", "audio", "archives", "applications", "temporary")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def emit(value):
    print(PREFIX + json.dumps(value, sort_keys=True, ensure_ascii=True), flush=True)


def ordinary():
    require(os.name == "nt", "this probe requires native Windows")
    from marvin.system.native_directory_scan import require_ordinary_token

    require_ordinary_token()


def packaged_reader():
    target = Path(sys.modules["marvin.system.native_directory_scan"].__file__).with_name("MarvinDirectoryScan.dll")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    handle = kernel.GetModuleHandleW(target.name)
    require(handle, "probe did not load the packaged native reader")
    kernel.GetModuleFileNameW.argtypes = (wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    kernel.GetModuleFileNameW.restype = wintypes.DWORD
    name = ctypes.create_unicode_buffer(32768)
    require(kernel.GetModuleFileNameW(handle, name, len(name)), "native module path unavailable")
    require(Path(name.value).resolve() == target.resolve(), "probe loaded a different native reader")


def allocation(path):
    """Independent NTFS size oracle: FILE_STANDARD_INFO on an ordinary handle."""
    import win32file

    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    query = kernel.GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    query.restype = wintypes.BOOL
    data = ctypes.create_string_buffer(24)
    handle = win32file.CreateFile(str(path), 0x80, 7, None, 3, 0x00200000, None)
    try:
        require(query(int(handle), 1, data, len(data)), "oracle could not read allocation")
        return ctypes.c_int64.from_buffer(data).value
    finally:
        handle.Close()


class Recipe:
    def __init__(self, root):
        self.root = root
        self.directories = {"."}
        self.files = {}
        self.categories = {}
        root.mkdir()

    def directory(self, relative):
        (self.root / relative).mkdir()
        self.directories.add(str(Path(relative)))

    def file(self, relative, size, category="other"):
        path = self.root / relative
        with path.open("xb") as stream:
            stream.write(bytes(size))
        self.files[str(Path(relative))] = size
        self.categories[str(Path(relative))] = category

    def link(self, existing, alias):
        os.link(self.root / existing, self.root / alias)
        self.files[str(Path(alias))] = self.files[str(Path(existing))]
        self.categories[str(Path(alias))] = self.categories[str(Path(existing))]

    def truth(self):
        # Measured independently before any benchmark. These are synthetic names,
        # never a persisted product snapshot or a scan of the user's filesystem.
        files = {}
        physical = {}
        folders = {name: [0, 0, 1, 0] for name in self.directories}
        for relative, size in self.files.items():
            path = self.root / relative
            fid = str(path.stat().st_ino)
            allocated = physical.get(fid)
            if allocated is None:
                allocated = physical[fid] = allocation(path)
            files[relative] = [size, allocated, fid]
            for parent in Path(relative).parents:
                row = folders[str(parent)]
                row[0] += size
                row[1] += 1
                row[3] += allocated
        for relative in self.directories - {"."}:
            for parent in Path(relative).parents:
                folders[str(parent)][2] += 1
        category_bytes = dict.fromkeys(CATEGORIES, 0)
        category_files = dict.fromkeys(CATEGORIES, 0)
        for relative, size in self.files.items():
            category_bytes[self.categories[relative]] += size
            category_files[self.categories[relative]] += 1
        return dict(files=files, folders=folders, categories=self.categories,
                    category_bytes=category_bytes, category_files=category_files,
                    logical_bytes=sum(self.files.values()),
                    allocated_unique_bytes=sum(physical.values()),
                    hardlink_names=len(files) - len(physical),
                    file_count=len(files), directory_count=len(folders))


def populate_wide(root, count):
    recipe = Recipe(root)
    recipe.directory("bulk")
    for number in range(count):
        recipe.file(f"bulk/f{number:06}.bin", number % 31)
    # Large non-resident files make allocation and parent totals meaningful.
    # They also ensure a useful initial ranking is more than ten selected files.
    for number in range(6):
        name = f"group-{number}"
        recipe.directory(name)
        recipe.file(f"{name}/payload.bin", (6 - number) * 256 * 1024 + 13)
        recipe.directory(f"{name}/empty")
    recipe.link("group-0/payload.bin", "group-1/alias.bin")
    for number, (category, suffix) in enumerate((("documents", "md"), ("images", "RAW"),
                                                ("video", "m4v"), ("audio", "flac"),
                                                ("archives", "zip"), ("applications", "appx"))):
        recipe.file(f"group-5/category-{number}.{suffix}", 101 + number, category)
    return recipe.truth()


def populate_deep(root):
    recipe = Recipe(root)
    for stem in range(24):
        top = f"group-{stem:02}"
        recipe.directory(top)
        if stem < 3:
            for number in (1, 2):
                recipe.file(f"{top}/rank-{number}.bin", (3 - stem) * 65536 + number)
        level = [top]
        for depth in range(2, 16):
            count = 2 if depth in (5, 8, 10) else 1
            level = [f"{parent}/n{number}" for parent in level for number in range(count)]
            for number, relative in enumerate(level):
                recipe.directory(relative)
                if depth in (4, 8, 12) or (depth == 15 and (number + stem) % 2):
                    recipe.file(f"{relative}/payload.bin", 11 + depth)
                if depth == 8:
                    for leaf in range(18):
                        recipe.file(f"{relative}/entry-{leaf:02}.bin", 9 + leaf)
    recipe.file("group-00/active.bin", 73)
    recipe.link("group-00/active.bin", "group-01/linked.bin")
    truth = recipe.truth()
    require(truth["directory_count"] == 1585, "deep fixture changed its known shape")
    return truth


class Resources:
    """Sample current working set/private bytes; report lifetime peaks separately."""
    def __init__(self):
        gc.collect()
        self.process = psutil.Process()
        self.before = self.counters()
        self.peak_rss = self.before["rss_bytes"]
        self.peak_private = self.before["private_bytes"]
        self.peak_handles = self.before["handles"]
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._sample, name="snapshot-qa-memory", daemon=True)
        self.started = time.perf_counter()
        self.thread.start()

    def counters(self):
        memory = self.process.memory_info()
        cpu = self.process.cpu_times()
        io = self.process.io_counters()
        return dict(rss_bytes=memory.rss, private_bytes=memory.private, handles=self.process.num_handles(),
                    process_peak_rss_bytes=memory.peak_wset,
                    process_peak_pagefile_bytes=memory.peak_pagefile,
                    cpu_seconds=cpu.user + cpu.system,
                    read_bytes=io.read_bytes, write_bytes=io.write_bytes,
                    other_bytes=io.other_bytes, read_count=io.read_count,
                    write_count=io.write_count, other_count=io.other_count)

    def _sample(self):
        while not self.stopped.wait(.01):
            memory = self.process.memory_info()
            self.peak_rss = max(self.peak_rss, memory.rss)
            self.peak_private = max(self.peak_private, memory.private)
            self.peak_handles = max(self.peak_handles, self.process.num_handles())

    def snapshot(self):
        current = self.counters()
        elapsed = time.perf_counter() - self.started
        self.peak_rss = max(self.peak_rss, current["rss_bytes"])
        self.peak_private = max(self.peak_private, current["private_bytes"])
        delta = {name: current[name] - self.before[name] for name in (
            "cpu_seconds", "read_bytes", "write_bytes", "other_bytes",
            "read_count", "write_count", "other_count")}
        return dict(**delta, elapsed_seconds=elapsed,
                    average_cpu_one_core_percent=100 * delta["cpu_seconds"] / elapsed,
                    average_cpu_machine_percent=100 * delta["cpu_seconds"] / elapsed / (os.cpu_count() or 1),
                    handles_before=self.before["handles"], handles_now=current["handles"],
                    sampled_peak_handles=max(self.peak_handles, current["handles"]),
                    sampled_peak_rss_bytes=self.peak_rss,
                    sampled_peak_private_bytes=self.peak_private,
                    sampled_rss_growth_bytes=max(0, self.peak_rss - self.before["rss_bytes"]),
                    sampled_private_growth_bytes=max(0, self.peak_private - self.before["private_bytes"]),
                    process_peak_rss_bytes=current["process_peak_rss_bytes"],
                    process_peak_pagefile_bytes=current["process_peak_pagefile_bytes"])

    def close(self):
        self.stopped.set()
        self.thread.join()


def owner(root):
    from marvin.system.file_scope import FileScope

    scope = FileScope(root.parent / "outside-profile", persist=False)
    token = scope.select(root)
    return scope, token


def useful(groups, files, truth):
    """Known fixture criterion, applied identically to both measured backends.

    At least 1,024 files (or a quarter of the smaller fixture) have contributed
    to the full running totals, and at least two of the true top-three root
    branches have reached half of their known byte total. This is a partial
    tree ranking, not a sample of individually selected large files.
    """
    threshold = min(1024, max(1, truth["file_count"] // 4))
    top = sorted(((name, values[0]) for name, values in truth["folders"].items()
                  if name != "." and str(Path(name).parent) == "."),
                 key=lambda value: value[1], reverse=True)[:3]
    return files >= threshold and sum(groups.get(name, 0) >= total / 2 for name, total in top) >= 2


def reader_reference(root, truth):
    from marvin.system.native_directory_scan import NativeDirectoryScan

    scope, token = owner(root)
    pending = deque([(".", root.stat().st_ino)])
    active, seen = {}, set()
    groups, phases = Counter(), Counter()
    physical, files, directories, logical = {}, 0, 1, 0
    first = None
    resource = Resources()
    started = time.perf_counter()
    scanner = NativeDirectoryScan(scope, token, workers=WORKERS)
    job = 0
    try:
        while pending or active:
            require(time.perf_counter() - started < TIMEOUT_SECONDS, "reference directory reader timed out")
            while pending and len(active) < 32:
                relative, fid = pending[0]
                if not scanner.submit(job + 1, relative, fid):
                    break
                pending.popleft()
                job += 1
                active[job] = relative
            page = scanner.poll(10)
            if page is None:
                continue
            require(not page.error and not page.skipped,
                    f"reference lost coverage on the known static tree: error={page.error}, skipped={page.skipped}")
            phases.update(page.worker_timing_ns)
            parent = active[page.job]
            for name, fid, directory, size, allocated, *_ in page.rows:
                relative = str(Path(parent) / name)
                require(relative not in seen, "reference enumerated a namespace entry twice")
                seen.add(relative)
                if directory:
                    require(relative in truth["folders"], "reference invented a directory")
                    directories += 1
                    pending.append((relative, fid))
                else:
                    require([size, allocated, fid] == truth["files"].get(relative), "reference file metadata differs from independent truth")
                    files += 1
                    logical += size
                    groups[Path(relative).parts[0]] += size
                    physical[fid] = allocated
            if first is None and useful(groups, files, truth):
                first = time.perf_counter() - started
            if page.done:
                active.pop(page.job)
        complete = time.perf_counter() - started
        resources = resource.snapshot()
        packaged_reader()
        require(files == truth["file_count"] and directories == truth["directory_count"], "reference counts differ from recipe")
        require(logical == truth["logical_bytes"] and sum(physical.values()) == truth["allocated_unique_bytes"], "reference size totals differ")
        require(first is not None, "reference never published a useful partial ranking")
        return dict(backend="legacy_native_reader", first_useful_seconds=first,
                    complete_seconds=complete, full_query_seconds=None, files=files, directories=directories,
                    logical_bytes=logical, allocated_unique_bytes=sum(physical.values()),
                    reader_phase_ns=dict(phases), resources=resources,
                    reference_limit="Python schedules directory tickets and totals; it does not retain the product tree")
    finally:
        scanner.close()
        resource.close()


def all_rows(snapshot, *, kind="children", parent_id=0, revision=0, timings=None):
    offset = 0
    while True:
        started = time.perf_counter()
        page = snapshot.query(kind=kind, parent_id=parent_id, revision=revision, offset=offset, limit=256)
        if timings is not None:
            timings.append(time.perf_counter() - started)
        revision = page["revision"]
        yield from page["items"]
        if page["next_offset"] is None:
            break
        require(page["next_offset"] > offset, "snapshot pagination did not advance")
        offset = page["next_offset"]


def verify_tree(snapshot, truth, status, query_times):
    """Visit every retained node through child queries; never reread source dirs."""
    pending = deque([0])
    seen, ids = set(), {0}
    files = directories = 0
    while pending:
        parent = pending.popleft()
        for row in all_rows(snapshot, parent_id=parent, revision=status["revision"], timings=query_times):
            path = row["path"]
            require(row["parent_id"] == parent and row["node_id"] not in ids and path not in seen,
                    "snapshot contains a duplicated node or incorrect parent")
            seen.add(path)
            ids.add(row["node_id"])
            require(row["complete"] and not row["partial"], "static accessible entry lacks complete coverage")
            if row["directory"]:
                directories += 1
                expected = truth["folders"].get(path)
                actual = [row["logical_bytes"], row["file_count"], row["directory_count"], row["allocated_bytes"]]
                require(actual == expected, "recursive directory totals differ from the complete recipe")
                pending.append(row["node_id"])
            else:
                files += 1
                expected = truth["files"].get(path)
                actual = [row["logical_bytes"], row["allocated_bytes"], row["file_id"]]
                require(actual == expected, "snapshot file size or identity differs from independent truth")
                require(row["category"] == truth["categories"][path], "snapshot changed the known file category")
                require(not row["temporary_candidate"], "fresh fixture file became a cleanup candidate")
    require(files == truth["file_count"] and directories + 1 == truth["directory_count"], "drilldown lost retained files or directories")
    require(seen == (set(truth["files"]) | (set(truth["folders"]) - {"."})), "drilldown does not cover the full tree")
    expected_files = sorted(truth["files"].values(), key=lambda row: row[0], reverse=True)
    ranked = snapshot.query(kind="files", limit=100, revision=status["revision"])
    require([row["logical_bytes"] for row in ranked["items"]] == [row[0] for row in expected_files[:100]],
            "full-snapshot file ranking is incorrect")
    expected_folders = sorted((row[0] for name, row in truth["folders"].items() if name != "."), reverse=True)
    ranked = snapshot.query(kind="directories", limit=100, revision=status["revision"])
    require([row["logical_bytes"] for row in ranked["items"]] == expected_folders[:100], "full-snapshot directory ranking is incorrect")
    after = snapshot.status()
    require(after["reader_page_ns"] == status["reader_page_ns"] and after["entries"] == status["entries"],
            "drilldown performed another filesystem traversal")
    return dict(files=files, directories=directories + 1, every_child_verified=True)


def snapshot_measurement(root, truth, launched=None):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    scope, token = owner(root)
    resource = Resources()
    started = time.perf_counter()
    snapshot = NativeFileSnapshot(scope, token, workers=WORKERS, memory_limit_bytes=MEMORY_LIMIT, requested=True)
    first = None
    branch_counts_ready = None
    status = None
    try:
        while True:
            status = snapshot.status()
            elapsed = time.perf_counter() - started
            require(elapsed < TIMEOUT_SECONDS, "native RAM snapshot timed out")
            require(status["state"] not in {"resource_limit", "failed", "cancelled"}, "native RAM snapshot stopped before complete coverage")
            page = snapshot.view(kind="children", parent_id=0, limit=256)
            summary = page["summary"]
            require(summary["revision"] == page["revision"] and summary["node_id"] == 0,
                    "running view mixed page and summary revisions")
            require(sum(row["logical_bytes"] for row in page["items"]) <= summary["logical_bytes"]
                    and sum(row["file_count"] for row in page["items"]) <= summary["file_count"],
                    "running child contributions exceeded their atomic parent summary")
            groups = {row["path"]: row["logical_bytes"] for row in page["items"] if row["directory"]}
            if launched is not None and branch_counts_ready is None and len(groups) == 8 and all(
                    row["file_count"] == truth["folders"][row["path"]][1] for row in page["items"]):
                branch_counts_ready = time.perf_counter() - launched
            if first is None and useful(groups, summary["file_count"], truth):
                first = time.perf_counter() - started
            if status["state"] == "completed":
                complete = time.perf_counter() - started
                resources = resource.snapshot()
                break
            time.sleep(.01)
        packaged_reader()
        require(first is not None, "native full running tree never produced a useful ranking")
        for key, expected in (("files", truth["file_count"]), ("directories", truth["directory_count"]),
                              ("entries", truth["file_count"] + truth["directory_count"] - 1),
                              ("logical_bytes", truth["logical_bytes"]),
                              ("allocated_unique_bytes", truth["allocated_unique_bytes"]),
                              ("hardlink_names", truth["hardlink_names"])):
            require(status[key] == expected, f"native snapshot summary differs: {key}={status[key]}, expected={expected}")
        for key in ("allocated_unknown_files", "inaccessible_directories", "inaccessible_files",
                    "policy_excluded", "reparse_excluded", "changed_entries", "io_errors", "directories_pending"):
            require(status[key] == 0, "known accessible fixture has incomplete coverage: " + key)
        require(status["memory_peak_bytes"] <= MEMORY_LIMIT, "native accounted memory exceeded its cap")
        require(status["category_bytes"] == truth["category_bytes"]
                and status["category_files"] == truth["category_files"], "category accounting lost or reclassified files")
        query_times = []
        for _ in range(20):
            before = time.perf_counter()
            page = snapshot.view(kind="children", parent_id=0, revision=status["revision"], limit=256)
            query_times.append(time.perf_counter() - before)
        verification = verify_tree(snapshot, truth, status, query_times)
        end_resources = resource.snapshot()
        require(end_resources["sampled_private_growth_bytes"] <= MEMORY_LIMIT + 64 * MIB,
                "host private memory grew beyond native cap plus bounded runtime allowance")
        return dict(backend="native_ram_snapshot", first_useful_seconds=first,
                    launch_to_branch_counts_s=branch_counts_ready,
                    complete_seconds=complete, full_analytics_seconds=complete,
                    traversal_seconds=status["traversal_ns"] / 1e9,
                    full_query_seconds=statistics.median(query_times),
                    query_p95_seconds=sorted(query_times)[math.ceil(.95 * len(query_times)) - 1],
                    query_max_seconds=max(query_times), query_count=len(query_times),
                    all_child_queries_seconds=sum(query_times),
                    files=status["files"], directories=status["directories"],
                    logical_bytes=status["logical_bytes"], allocated_unique_bytes=status["allocated_unique_bytes"],
                    native=status, resources=resources, probe_resources=end_resources, verification=verification)
    except Exception as exc:
        emit(dict(backend="native_ram_snapshot", failure=str(exc), last_status=status))
        raise
    finally:
        snapshot.close()
        resource.close()


def wait_terminal(snapshot, timeout=30):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        status = snapshot.status()
        if status["state"] not in {"running", "paused"}:
            return status
        time.sleep(.005)
    raise AssertionError("native lifecycle did not reach a terminal state")


def wait_running_visibility_pause(snapshot, started, evidence):
    while True:
        # One observation owns both the exit condition and the assertion: a
        # correct RUNNING -> PAUSED transition between two reads is not a failure.
        status = snapshot.status()
        evidence["pause_last_status"] = status
        if status["state"] == "paused":
            return
        require(status["state"] == "running" and time.perf_counter() - started < 3,
                "running visibility fixture did not pause before completion")
        time.sleep(.001)


@contextmanager
def denied(path, mask):
    import win32api
    import win32con
    import win32file
    import win32security as security

    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()
    # Retain only READ_CONTROL | WRITE_DAC before denial. Restoring this fixture
    # must not depend on opening another synchronous handle after SYNCHRONIZE is
    # denied. This handle grants no read/list access to the scanner's new opens.
    handle = win32file.CreateFile(str(path), 0x60000, 7, None, 3, 0x02200000, None)
    try:
        previous = security.GetSecurityInfo(handle, security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
        original = previous.GetSecurityDescriptorDacl()
        acl = security.ACL()
        acl.AddAccessDeniedAceEx(security.ACL_REVISION, 0, mask, sid)
        # These objects belong to the disposable account. A protected DACL keeps
        # inherited allow entries from preceding this deliberate current-user deny.
        acl.AddAccessAllowedAceEx(security.ACL_REVISION, 0, 0x1F01FF, sid)
        try:
            security.SetSecurityInfo(handle, security.SE_FILE_OBJECT,
                                     security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                     None, None, acl, None)
            applied = security.GetSecurityInfo(handle, security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
            actual = applied.GetSecurityDescriptorDacl()
            aces = [actual.GetAce(number) for number in range(actual.GetAceCount())]
            principal = security.ConvertSidToStringSid(sid)
            facts = dict(protected=bool(applied.GetSecurityDescriptorControl()[0] & 0x1000),
                         aces=[dict(type=ace[0][0], flags=ace[0][1], mask=ace[1],
                                    principal_matches=security.ConvertSidToStringSid(ace[-1]) == principal)
                               for ace in aces])
            facts["matches"] = facts["protected"] and facts["aces"] == [
                dict(type=security.ACCESS_DENIED_ACE_TYPE, flags=0, mask=mask, principal_matches=True),
                dict(type=security.ACCESS_ALLOWED_ACE_TYPE, flags=0, mask=0x1F01FF, principal_matches=True)]
            yield facts
        finally:
            control = previous.GetSecurityDescriptorControl()[0]
            flag = security.PROTECTED_DACL_SECURITY_INFORMATION if control & 0x1000 else security.UNPROTECTED_DACL_SECURITY_INFORMATION
            security.SetSecurityInfo(handle, security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION | flag,
                                     None, None, original, None)
    finally:
        handle.Close()


def ordinary_access(path, directory, volume_guid):
    """Independent CreateFile oracle using exactly the production access/flags."""
    import pywintypes
    import win32file

    ordinary()
    access = 0x80 | (1 if directory else 0)  # READ_ATTRIBUTES, plus LIST_DIRECTORY
    dos = str(path)
    require(len(dos) > 3 and dos[1:3] == ":\\" and volume_guid, "ACL oracle needs its known NTFS root")
    result = dict(desired_access=access, share_mode=3, flags=0x02200000)
    for kind, name in (("dos_error", dos), ("volume_guid_error", volume_guid + dos[3:])):
        try:
            handle = win32file.CreateFile(name, access, 3, None, 3, 0x02200000, None)
        except pywintypes.error as exc:
            result[kind] = exc.winerror
        else:
            handle.Close()
            result[kind] = 0
    return result


def snapshot_security_facts(snapshot):
    """Only the disposable synthetic fixture may call this bounded diagnostic."""
    facts = {}
    try:
        facts["status"] = snapshot.status()
        for kind in ("children", "files", "directories"):
            page = snapshot.query(kind=kind, limit=16)
            facts[kind] = dict(total=page["total"], truncated=page["next_offset"] is not None,
                               rows=[{key: row[key] for key in ("path", "directory", "logical_bytes",
                                      "allocated_bytes", "complete", "partial", "error")}
                                     for row in page["items"]])
    except Exception as exc:
        facts["diagnostic_error"] = dict(kind=type(exc).__name__, message=str(exc))
    return facts


def legacy_security_facts(scope, token):
    """One bounded root listing separates a shared reader failure from Session."""
    from marvin.system.native_directory_scan import NativeDirectoryScan

    scanner = None
    result = dict(rows=[], done=False, skipped=0)
    try:
        scanner = NativeDirectoryScan(scope, token, workers=1)
        require(scanner.submit(1, "."), "empty diagnostic reader rejected its root")
        started = time.perf_counter()
        while time.perf_counter() - started < 5:
            page = scanner.poll(20)
            if page is None:
                continue
            result["skipped"] += page.skipped
            for name, _, directory, logical, allocated, *_ in page.rows:
                if len(result["rows"]) == 16:
                    result["truncated"] = True
                    return result
                result["rows"].append(dict(path=name, directory=directory,
                                           logical_bytes=logical, allocated_bytes=allocated))
            if page.done:
                result.update(done=True, error=page.error)
                return result
        result["timeout"] = True
    except Exception as exc:
        result["diagnostic_error"] = dict(kind=type(exc).__name__, message=str(exc))
    finally:
        if scanner is not None:
            scanner.close()
    return result


def security_cases(parent, wide, evidence):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    root = parent / "security-tree"
    root.mkdir()
    (root / "allowed.bin").write_bytes(b"abc")
    (root / "denied.bin").write_bytes(b"not visible")
    (root / "restricted").mkdir()
    (root / "restricted/secret.bin").write_bytes(b"not counted")
    (root / ".private").mkdir()
    (root / ".private/not-counted.bin").write_bytes(b"policy exclusion")
    outside = parent / "outside-grant"
    outside.mkdir()
    (outside / "outside.bin").write_bytes(b"must not escape")
    junction = root / "linked-outside"
    made = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
                          capture_output=True, text=True, check=False)
    require(made.returncode == 0, "disposable directory junction could not be constructed")
    scope, token = owner(root)
    scope.private_roots.add(root / ".private")
    evidence.update(stage="initial_acl_and_scope", scenarios={})
    try:
        # MS-FSA 2.1.5.1.2.1 grants READ_ATTRIBUTES through parent LIST_DIRECTORY,
        # so a child deny0x80 alone was an invalid metadata-denial fixture:
        # https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/82b364ce-6d7b-422f-8d88-4db32eea809a
        # Synchronous file opens additionally require SYNCHRONIZE. Deny that in
        # the second case; the ordinary DOS/GUID oracle must prove the refusal.
        # https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntcreatefile
        # Run both cases on the SAME files, restoring ACLs and closing the first
        # snapshot before the second. Production requested access is unchanged.
        for scenario, mask, file_error in (("parent_list_metadata", 0x80, 0), ("denied_sync_metadata", 0x100080, 5)):
            case = evidence["scenarios"][scenario] = {}
            with denied(root / "denied.bin", mask) as file_acl, denied(root / "restricted", 1) as directory_acl:
                snapshot = None
                case["acl"] = dict(file=file_acl, directory=directory_acl)
                try:
                    guid = scope.volumes[token]
                    access = {name: ordinary_access(root / name, directory, guid)
                              for name, directory in (("allowed.bin", False), ("denied.bin", False), ("restricted", True))}
                    case["ordinary_create_file"] = access
                    require(file_acl["matches"] and directory_acl["matches"], "fixture ACL readback differs from the intended current-user deny")
                    expected_errors = {"allowed.bin": 0, "denied.bin": file_error, "restricted": 5}
                    require(all(access[name][kind] == error for name, error in expected_errors.items()
                                for kind in ("dos_error", "volume_guid_error")),
                            "fixture ordinary CreateFile does not match the required metadata access: " + scenario)
                    snapshot = NativeFileSnapshot(scope, token, workers=2, memory_limit_bytes=32 * MIB, requested=True)
                    status = wait_terminal(snapshot)
                    case["native"] = snapshot_security_facts(snapshot)
                    paths = [row["path"] for row in all_rows(snapshot)]
                    if file_error:
                        require(status["state"] == "completed" and status["logical_bytes"] == 3 and status["files"] == 1,
                                "denied or out-of-scope contents contaminated accessible totals")
                        require(paths == ["allowed.bin"], "snapshot exposed a denied or policy-excluded name")
                        require(status["inaccessible_files"] == 1 and status["inaccessible_directories"] == 1,
                                "native coverage failed to distinguish inaccessible file/directory")
                    else:
                        require(status["state"] == "completed" and status["logical_bytes"] == 14 and status["files"] == 2,
                                "snapshot disagrees with the independently readable parent-list metadata")
                        require(set(paths) == {"allowed.bin", "denied.bin"} and len(paths) == 2,
                                "parent-list metadata case lost readable files or exposed excluded names")
                        require(status["inaccessible_files"] == 0 and status["inaccessible_directories"] == 1,
                                "parent-list metadata was falsely counted as inaccessible")
                    require(status["policy_excluded"] >= 1 and status["reparse_excluded"] == 1,
                            "native coverage hid deliberate exclusions")
                    if file_error:
                        scope.revoke(token)
                        try:
                            snapshot.query(kind="children")
                        except (ValueError, PermissionError):
                            pass
                        else:
                            raise AssertionError("revoked local scope still returned cached names")
                        snapshot.cancel()
                    case["passed"] = True
                except Exception as exc:
                    case["failure"] = dict(kind=type(exc).__name__, message=str(exc))
                    if snapshot is not None:
                        case["native"] = snapshot_security_facts(snapshot)
                        case["legacy_native_reader"] = legacy_security_facts(scope, token)
                    emit(dict(security_failure=evidence))
                    raise
                finally:
                    if snapshot is not None:
                        snapshot.close()
    finally:
        # Remove only the junction itself, never recurse into its destination.
        junction.rmdir()
    scope, token = owner(wide)
    budget = NativeFileSnapshot(scope, token, workers=WORKERS, memory_limit_bytes=8 * MIB, requested=True)
    try:
        limited = wait_terminal(budget)
        require(limited["state"] == "resource_limit", "bounded large tree did not stop at the RAM cap")
        require(limited["memory_peak_bytes"] <= 8 * MIB, "resource-limited scan exceeded accounted RAM")
        page = budget.query(kind="children", limit=100)
        require(page["items"], "resource-limited scan discarded its useful partial tree")
    finally:
        budget.close()
    cancelled = NativeFileSnapshot(scope, token, workers=1, memory_limit_bytes=MEMORY_LIMIT, requested=False)
    try:
        cancelled.pause()
        pause_started = time.perf_counter()
        while True:
            paused = cancelled.status()
            if paused["state"] == "paused":
                break
            require(paused["state"] == "running", "background scan finished before pause was acknowledged")
            require(time.perf_counter() - pause_started < 1, "pause did not reach a safe point within one second")
            time.sleep(.005)
        pause_seconds = time.perf_counter() - pause_started
        time.sleep(.1)
        settled = cancelled.status()
        require(settled["state"] == "paused" and settled["entries"] == paused["entries"]
                and settled["reader_page_ns"] == paused["reader_page_ns"] and not settled["active_workers"],
                "paused snapshot continued to enumerate the filesystem")
        cancelled.set_requested(True)
        require(cancelled.status()["mode"] == "requested", "explicit user mode did not replace background mode")
        cancelled.resume()
        resume_started = time.perf_counter()
        while cancelled.status()["entries"] == paused["entries"]:
            require(time.perf_counter() - resume_started < 2, "resumed analysis made no progress")
            time.sleep(.005)
        started = time.perf_counter()
        cancelled.cancel()
        terminal = wait_terminal(cancelled)
        cancel_seconds = time.perf_counter() - started
        require(terminal["state"] == "cancelled", "cancelled analysis continued or published completed")
        require(cancel_seconds <= 1.0, "native cancellation exceeded the one-second responsiveness bound")
        require(cancelled.query(kind="children")["items"], "cancellation discarded the retained partial tree")
    finally:
        cancelled.close()
    return dict(initial_acl_and_scope="passed", reparse_escape="passed", resource_limit="passed",
                acl_scenarios=evidence["scenarios"],
                pause_seconds=pause_seconds, resume="passed", cancellation_seconds=cancel_seconds,
                post_scan_acl_publication="separate mandatory test_snapshot_visibility_windows suite")


def query_and_visibility_cases(parent, wide, truth, evidence):
    """ABI2 consumers use RAM pages/summary, including irreversible withholding."""
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    recipe = Recipe(parent / "query-tree")
    for directory in (".cache", "WinSxS", "Startup", "peer"):
        recipe.directory(directory)
    recipe.file(".cache/old.tmp", 7000, "temporary")
    recipe.file(".cache/ВИДЕО.MKV", 8000, "video")
    recipe.file("WinSxS/library.dll", 9000, "applications")
    recipe.file("Startup/launch.txt", 100, "documents")
    recipe.file("shared.bin", 4096)
    recipe.link("shared.bin", "peer/shared.alias")
    os.utime(recipe.root / ".cache/old.tmp", (time.time() - 9 * 86400,) * 2)
    expected = recipe.truth()
    previous = {key: os.environ.get(key) for key in ("TEMP", "TMP")}
    try:
        # Only this disposable fixture is the native cleanup provider directory.
        for key in previous:
            os.environ[key] = str(recipe.root / ".cache")
        scope, token = owner(recipe.root)
        with NativeFileSnapshot(scope, token, workers=2, memory_limit_bytes=32 * MIB) as scan:
            before = wait_terminal(scan)
            require(before["state"] == "completed" and before["files"] == expected["file_count"],
                    "metadata read policy lost ordinary hidden or OS-named directories")
            require(before["logical_bytes"] == expected["logical_bytes"] and before["policy_excluded"] == 0,
                    "read policy retained mutation-only name exclusions")
            root_row = scan.query(kind="node", parent_id=0)["items"]
            require(len(root_row) == 1 and root_row[0]["path"] == "." and root_row[0]["parent_id"] is None,
                    "root node lookup changed its explicit root representation")
            cache, revision = scan.resolve(".cache")
            summary = scan.summary(cache, revision)
            require(summary["logical_bytes"] == 15000 and summary["file_count"] == 2
                    and summary["category_bytes"]["temporary"] == 7000 and summary["category_bytes"]["video"] == 8000,
                    "scoped category/size summary differs from the complete fixture")
            page = scan.query(kind="files", name_contains="видео", min_bytes=8000)
            require([row["path"] for row in page["items"]] == [str(Path(".cache/ВИДЕО.MKV"))],
                    "Unicode ordinal basename search failed")
            page = scan.query(kind="files", parent_id=cache, candidates_only=True)
            require(page["total"] == 1 and [row["path"] for row in page["items"]] == [str(Path(".cache/old.tmp"))],
                    "native cleanup filtering did not reuse the scoped snapshot")
            primary, revision = scan.resolve("shared.bin")
            row = scan.query(kind="node", parent_id=primary, revision=revision)["items"][0]
            require(row["file_id"] == expected["files"]["shared.bin"][2], "direct lookup lost the verified identity")
            scan.hide(primary, revision)
            require(scan.status()["allocated_unique_bytes"] == before["allocated_unique_bytes"],
                    "hiding the primary hard link removed allocation still visible through its alias")
            peer, _ = scan.resolve("peer")
            scan.hide(peer)
            after_alias = scan.status()
            require(after_alias["allocated_unique_bytes"] == before["allocated_unique_bytes"] - expected["files"]["shared.bin"][1],
                    "hiding the final visible alias retained unique allocation")
            scan.hide(cache)
            remaining = scan.summary()
            require(remaining["logical_bytes"] == 9100 and remaining["file_count"] == 2
                    and remaining["partial"] and not remaining["complete"], "hidden branch contributions survived in summary")
            require(not scan.query(kind="files", candidates_only=True)["items"], "hidden cleanup candidate survived filtering")
            require({row["path"] for row in all_rows(scan, kind="files")} == {str(Path("WinSxS/library.dll")), str(Path("Startup/launch.txt"))},
                    "hidden names survived the full-file ranking")
            try:
                scan.resolve(".cache/old.tmp")
            except OSError as exc:
                require(getattr(exc, "winerror", exc.errno) == 2, "hidden lookup did not report unavailable")
            else:
                raise AssertionError("direct lookup disclosed a hidden node")
            after = scan.status()
            require(after["reader_page_ns"] == before["reader_page_ns"] and after["memory_bytes"] == before["memory_bytes"],
                    "queries or withholding performed another traversal or unaccounted allocation")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    evidence.update(metadata_read_names="passed", scoped_categories="passed", unicode_search="passed",
                    direct_identity="passed", candidates="passed", hardlink_withholding="passed")
    scope, token = owner(wide)
    with NativeFileSnapshot(scope, token, workers=1, memory_limit_bytes=MEMORY_LIMIT, requested=False) as scan:
        started = time.perf_counter()
        while True:
            try:
                bulk, _ = scan.resolve("bulk")
                break
            except OSError as exc:
                require(getattr(exc, "winerror", exc.errno) == 2 and time.perf_counter() - started < 2,
                        "running scan never published its root directory")
                time.sleep(.001)
        scan.pause()
        wait_running_visibility_pause(scan, started, evidence)
        scan.hide(bulk)
        scan.resume()
        complete = wait_terminal(scan)
        available = {name: record for name, record in truth["files"].items() if not name.startswith("bulk\\")}
        require(complete["state"] == "completed" and complete["files"] == len(available)
                and complete["logical_bytes"] == sum(record[0] for record in available.values()),
                "queued/replayed records resurrected a hidden running subtree")
        require({row["path"] for row in all_rows(scan, kind="files")} == set(available),
                "running subtree exclusion hid peers or disclosed revoked descendants")
    evidence["running_subtree_withholding"] = "passed"
    return evidence


def local_filesystem_case(root, evidence):
    """Compare non-NTFS behavior to actual ordinary Win32 identity capabilities."""
    import win32api
    import win32file
    from marvin.system.native_directory_scan import NativeUnavailable
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    unsupported = {1, 50, 87}
    query = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800).GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    query.restype = wintypes.BOOL
    recipe = Recipe(root / "localfs")
    for directory in ("folder", ".cache"):
        recipe.directory(directory)
    recipe.file("document.txt", 8193, "documents")
    recipe.file("folder/child.bin", 13)
    recipe.file(".cache/small.tmp", 7, "temporary")
    filesystem = win32api.GetVolumeInformation(str(root.anchor))[4]
    require(filesystem.casefold() != "ntfs", "non-NTFS capability fixture was formatted as NTFS")
    facts = {}
    evidence.update(filesystem=filesystem, ordinary_capabilities=facts, native=None,
                    verified_public_visibility=False,
                    note="engine capability only; public visibility guard remains mandatory")
    paths = list(recipe.root.parents) + [recipe.root / item for item in sorted(recipe.directories)]
    paths += [recipe.root / item for item in sorted(recipe.files)]
    for path in dict.fromkeys(paths):
        directory = path.is_dir()
        handle = win32file.CreateFile(str(path), 0x81 if directory else 0x80, 3, None, 3, 0x02200000, None)
        try:
            data = ctypes.create_string_buffer(24)
            ok = query(int(handle), 18, data, len(data))
            item = dict(identity_error=0 if ok else ctypes.get_last_error(),
                        volume=int.from_bytes(data.raw[:8], "little") if ok else None,
                        file_id=int.from_bytes(data.raw[8:], "little") if ok else None,
                        stat_id=path.stat().st_ino)
            require(item["identity_error"] in unsupported | {0}, "unexpected ordinary FileIdInfo error")
            if directory and path.is_relative_to(recipe.root):
                page = ctypes.create_string_buffer(65536)
                ok = query(int(handle), 20, page, len(page))
                item["enumeration_error"] = 0 if ok else ctypes.get_last_error()
                require(item["enumeration_error"] in unsupported | {0}, "unexpected ordinary extended-directory error")
                item["zero_entry_identity"] = False
                if ok:
                    at = 0
                    while True:
                        length = int.from_bytes(page.raw[at + 60:at + 64], "little")
                        require(0 < length <= 510 and not length % 2 and at + 88 + length <= len(page), "malformed oracle directory record")
                        name = page.raw[at + 88:at + 88 + length].decode("utf-16-le")
                        if name not in {".", ".."} and not int.from_bytes(page.raw[at + 72:at + 88], "little"):
                            item["zero_entry_identity"] = True
                        following = int.from_bytes(page.raw[at:at + 4], "little")
                        if not following:
                            break
                        require(following >= 88 + length and not following % 8 and at + following + 88 <= len(page), "malformed oracle directory offset")
                        at += following
            facts[str(path.relative_to(Path(path.anchor)))] = item
        finally:
            handle.Close()
    capable = all(not row["identity_error"] and row["volume"] and row["file_id"]
                  and not row.get("enumeration_error") and not row.get("zero_entry_identity") for row in facts.values())
    scope, token = owner(recipe.root)
    try:
        scan = NativeFileSnapshot(scope, token, workers=2, memory_limit_bytes=32 * MIB)
    except NativeUnavailable as exc:
        evidence["native"] = dict(availability="unavailable", reason=str(exc))
        require(not capable and str(exc) == "unsupported_native_snapshot", "native rejected independently supported local provider")
        result = dict(availability="unsupported", reason=str(exc))
    except ValueError as exc:
        evidence["native"] = dict(availability="unavailable", reason=str(exc))
        require(not capable and str(exc) == "invalid_file_id" and not recipe.root.stat().st_ino,
                "native rejected a non-NTFS scope for a reason unrelated to its identity capability")
        result = dict(availability="unsupported", reason="provider returned no file identity")
    except OSError as exc:
        code = getattr(exc, "winerror", exc.errno)
        evidence["native"] = dict(availability="unavailable", error=code)
        require(not capable and code == 1006 and any(row["file_id"] == 0 for row in facts.values()),
                "non-NTFS native open failed without independently proven unsupported identity")
        result = dict(availability="unsupported", reason="provider returned an empty identity", error=code)
    else:
        try:
            status = wait_terminal(scan)
            evidence["native"] = status
            if capable:
                require(status["state"] == "completed" and status["files"] == 3 and status["directories"] == 3
                        and status["logical_bytes"] == 8213, "supported non-NTFS provider lost full accessible analytics")
                rows = all_rows(scan, kind="files")
                require({row["path"]: row["logical_bytes"] for row in rows} == recipe.files, "non-NTFS filenames or sizes differ")
                for row in rows:
                    expected = facts[str((recipe.root / row["path"]).relative_to(Path(root.anchor)))]
                    require(int(row["file_id"]) == expected["file_id"], "non-NTFS scan fabricated a file identity")
                result = dict(availability="supported", files=3, directories=3, logical_bytes=8213)
            else:
                require(status["state"] == "failed" and status["error"] in unsupported | {1006},
                        "unsupported provider was silently accepted or failed for an unrelated reason")
                result = dict(availability="unsupported", error=status["error"])
        finally:
            scan.close()
    evidence["native"] = result
    return evidence


def special_allocation_case(parent, evidence):
    """Real sparse/compressed NTFS sizes with a static independent path oracle."""
    import win32file
    import winioctlcon
    from marvin.system.native_directory_scan import NativeDirectoryScan
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    root = parent / "special-allocation"
    root.mkdir()
    logical = {"sparse.bin": 64 * MIB, "compressed.bin": 2 * MIB}
    for name, size in logical.items():
        handle = win32file.CreateFile(str(root / name), 0xC0000000, 3, None, 1, 0x80, None)
        try:
            if name == "sparse.bin":
                win32file.DeviceIoControl(handle, winioctlcon.FSCTL_SET_SPARSE, None, 0)
                win32file.WriteFile(handle, b"x" * 4096)
                win32file.SetFilePointer(handle, size - 4096, 0)
                win32file.WriteFile(handle, b"y" * 4096)
            else:
                win32file.DeviceIoControl(handle, winioctlcon.FSCTL_SET_COMPRESSION, (2).to_bytes(2, "little"), 0)
                win32file.WriteFile(handle, b"z" * size)
            win32file.FlushFileBuffers(handle)
        finally:
            handle.Close()
    os.link(root / "sparse.bin", root / "sparse-alias.bin")
    logical["sparse-alias.bin"] = logical["sparse.bin"]
    query = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800).GetCompressedFileSizeW
    query.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    query.restype = wintypes.DWORD
    expected = {}
    evidence.update(oracle=expected, native=None, legacy=None)
    for name, size in logical.items():
        path = root / name
        attribute = 0x800 if name == "compressed.bin" else 0x200
        require(win32file.GetFileAttributes(str(path)) & attribute, "fixture did not become sparse/compressed")
        high = wintypes.DWORD()
        ctypes.set_last_error(0)
        low = query(str(path), ctypes.byref(high))
        require(low != 0xffffffff or not ctypes.get_last_error(), "static independent allocation query failed")
        allocated = (high.value << 32) | low
        require(0 < allocated < size, "fixture has no measurable sparse/compressed allocation saving")
        require(path.stat().st_size == size, "special-file logical size differs from fixture")
        expected[name] = [size, allocated, str(path.stat().st_ino)]
    scope, token = owner(root)
    with NativeFileSnapshot(scope, token, workers=2, memory_limit_bytes=32 * MIB) as scan:
        status = wait_terminal(scan)
        view = scan.view(kind="children", limit=256)
        evidence["native"] = dict(status=status, page=view)
        require(status["state"] == "completed" and status["files"] == 3
                and not status["allocated_unknown_files"], "NTFS special allocation was lost or left unknown")
        actual = {row["path"]: [row["logical_bytes"], row["allocated_bytes"], row["file_id"]] for row in view["items"]}
        require(actual == expected, "handle-bound sparse/compressed sizes differ from the independent oracle")
        require(view["summary"]["allocated_bytes"] == sum(row[1] for row in expected.values()),
                "special-file directory allocation lost per-entry semantics")
        require(status["allocated_unique_bytes"] == expected["sparse.bin"][1] + expected["compressed.bin"][1]
                and status["hardlink_names"] == 1, "special-file hardlink allocation was counted twice")
    reader = NativeDirectoryScan(scope, token, workers=1)
    try:
        require(reader.submit(1, ".", root.stat().st_ino), "legacy reference could not accept the special-file fixture")
        actual = {}
        evidence["legacy"] = actual
        started = time.perf_counter()
        while True:
            require(time.perf_counter() - started < 10, "legacy special allocation fixture timed out")
            page = reader.poll(10)
            if page is None:
                continue
            require(not page.error and not page.skipped, "legacy reference lost special-file coverage")
            for name, fid, directory, size, allocated, *_ in page.rows:
                require(not directory and name not in actual, "legacy special-file fixture returned an unexpected object")
                actual[name] = [size, allocated, fid]
            if page.done:
                break
        require(actual == expected, "legacy reference did not use the same handle-safe special-file reader")
    finally:
        reader.close()
    evidence["passed"] = True
    return evidence


def mit_fixture(root):
    """New immutable recipe. Generate expectations before opening any scanner."""
    tree = Recipe(root)
    for branch in range(8):
        directory = f"branch-{branch}"
        tree.directory(directory)
        tree.file(f"{directory}/anchor.bin", (9 - branch) * 65536 + 31)
        for i in range(1536):
            tree.file(f"{directory}/sample-{i:04}.bin", i % 53)
        for _ in range(12):
            directory += "/segment"
            tree.directory(directory)
        tree.file(f"{directory}/\u0434\u0430\u043d\u043d\u044b\u0435.bin", 5123)
    tree.link("branch-0/anchor.bin", "branch-7/alias.bin")
    truth = tree.truth()
    # Independent FileIdInfo checks on the static fixture, outside all timers.
    import win32file

    query = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800).GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    query.restype = wintypes.BOOL
    volume = root.stat().st_dev
    for name, (_, _, identity) in truth["files"].items():
        handle = win32file.CreateFile(str(root / name), 0x80, 7, None, 3, 0x00200000, None)
        try:
            data = ctypes.create_string_buffer(24)
            require(query(int(handle), 18, data, len(data)), "FileIdInfo unavailable on fixture")
            require(int.from_bytes(data.raw[:8], "little") == volume
                    and int.from_bytes(data.raw[8:], "little") == int(identity) != 0, "NTFS identity mismatch")
        finally:
            handle.Close()
    return truth


def select_probe(backend):
    """Fresh QA process only. Neither DLL can substitute for the other."""
    from marvin.system import native_file_snapshot as api

    packaged = api._snapshot_library()
    require(not hasattr(packaged, "marvin_snapshot_probe_open"), "probe leaked into runtime DLL")
    probe = ctypes.WinDLL(str(Path(__file__).with_name("MarvinSnapshotProbe.dll")), winmode=0x800)
    require(not hasattr(probe, "marvin_snapshot_open"), "probe accepts product opens")
    probe.marvin_snapshot_open = probe.marvin_snapshot_probe_open
    api._snapshot_library.cache_clear()
    api._library = lambda: probe
    api._snapshot_library()
    if backend in ("blocks", "blocks_fifo"):
        start = probe.marvin_snapshot_probe_open

        def open_blocks(*args):
            return start(*args[:-2], args[-2] | (2 if backend == "blocks" else 4), args[-1])

        probe.marvin_snapshot_open = open_blocks


def mit_special(parent, oracle):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    scope, token = owner(parent / "special-allocation")
    with NativeFileSnapshot(scope, token) as scan:
        status = wait_terminal(scan)
        require(status["state"] == "completed" and not status["live_size_reads"], "special file fallback")
        rows = list(all_rows(scan, kind="files"))
        require({row["path"] for row in rows} == set(oracle), "missing sparse or compressed name")
        for row in rows:
            size, _, identity = oracle[row["path"]]
            require((row["logical_bytes"], row["file_id"]) == (size, identity), "special EOF/ID mismatch")
        observed = {row["path"]: row["allocated_bytes"] for row in rows}
        require(all(observed[name] == values[1] for name, values in oracle.items()),
                "block AllocationSize differs from the independent sparse/compressed oracle")
        require(status["hardlink_names"] == 1 and not status["allocated_unknown_files"]
                and status["allocated_unique_bytes"] == observed["sparse.bin"] + observed["compressed.bin"]
                and scan.summary()["allocated_bytes"] == sum(observed.values()),
                "special allocation aliases changed per-entry or unique totals")
        return dict(allocation_size=observed, matches_compressed_size=True)


def check_withheld(status):
    require(not any(status[key] for key in ("revision", "entries", "files", "directories", "directories_pending",
                                            "logical_bytes", "allocated_unique_bytes", "allocated_unknown_files",
                                            "hardlink_names", "queue_depth"))
            and not any(status["category_files"].values()) and not any(status["category_bytes"].values()),
            "cancelled or failed historical status disclosed aggregates")


def mit_cycles(root):
    """Observe process handles after the same four-worker sessions, outside timing."""
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    scope, token = owner(root)
    process = psutil.Process()
    after_close, cancelled_at = [], []
    for i in range(24):
        with NativeFileSnapshot(scope, token, workers=WORKERS, memory_limit_bytes=MEMORY_LIMIT) as scan:
            if i % 2:
                deadline = time.monotonic() + 30
                while True:
                    status = scan.status()
                    if status["files"]:
                        break
                    require(status["state"] == "running" and time.monotonic() < deadline, "no committed prefix")
                    time.sleep(.001)
                cancelled_at.append(status["files"])
                scan.cancel()
                final = wait_terminal(scan)
                require(final["state"] == "cancelled", "cancelled prefix remained live")
                check_withheld(final)
                for read in (scan.view, scan.query, scan.summary, lambda: scan.resolve(".")):
                    try:
                        read()
                    except OSError as exc:
                        require(exc.winerror == 1223, "unexpected error after cancellation")
                    else:
                        raise AssertionError("read accepted after cancellation")
            else:
                status = wait_terminal(scan)
                require(status["state"] == "completed" and status["files"] == 12305
                        and scan.view()["summary"]["complete"], "repeated scan lost coverage")
        after_close.append(process.num_handles())
    require(any(0 < count < 12305 for count in cancelled_at), "no cancellation during traversal")
    require(statistics.median(after_close[-6:]) <= statistics.median(after_close[:6]) + 4,
            f"process handles grew across repeated closes: {after_close}")
    return dict(handles_after_close=after_close, observed_files_before_cancel=cancelled_at)


def mit_links(parent):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    root = parent / "links"
    root.mkdir()
    aliases = [root / f"alias{i}.bin" for i in range(4)]
    aliases[0].write_bytes(bytes(12345))
    for alias in aliases[1:]:
        os.link(aliases[0], alias)
    unique = allocation(aliases[0])
    identity = str(aliases[0].stat().st_ino)
    while aliases:
        scope, token = owner(root)
        with NativeFileSnapshot(scope, token) as scan:
            status = wait_terminal(scan)
            count = len(aliases)
            expected = {alias.name for alias in aliases}
            require(status["state"] == "completed" and status["files"] == count
                    and status["hardlink_names"] == count - 1 and status["allocated_unique_bytes"] == unique
                    and not status["allocated_unknown_files"] and not status["changed_entries"]
                    and not status["live_size_reads"] and status["logical_bytes"] == count * 12345
                    and scan.summary()["allocated_bytes"] == count * unique, "NTFS alias totals")
            aliases.pop(0 if count % 2 == 0 else -1).unlink()
            rows = list(all_rows(scan, kind="files", revision=status["revision"]))
            require({row["path"] for row in rows} == expected and all(row["file_id"] == identity for row in rows),
                    "deletion rewrote an existing historical snapshot")
    scope, token = owner(root)
    with NativeFileSnapshot(scope, token) as scan:
        status = wait_terminal(scan)
        require(status["state"] == "completed" and not status["entries"] and not status["allocated_unique_bytes"]
                and not status["allocated_unknown_files"] and not status["hardlink_names"], "last alias survived deletion")
    return dict(names_per_scan=[4, 3, 2, 1, 0], unique_bytes=unique)


def mit_partial(parent):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    root = parent / "partial"
    root.mkdir()
    (root / "held.bin").write_bytes(bytes(12345))
    os.link(root / "held.bin", parent / "external.bin")
    for folder in ("blocked", "policy"):
        (root / folder).mkdir()
        (root / folder / "unused.bin").write_bytes(bytes(80))
    junction = root / "link"
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(root / "policy")],
                   capture_output=True, check=True)
    scope, token = owner(root)
    scope.private_roots.add(root / "policy")
    try:
        with denied(root / "blocked", 1), denied(root / "held.bin", 0x100080):
            access = ordinary_access(root / "held.bin", False, scope.volumes[token])
            require(access["volume_guid_error"] == 5, "ordinary leaf open unexpectedly succeeded")
            with NativeFileSnapshot(scope, token) as scan:
                status = wait_terminal(scan)
                require(status["state"] == "completed" and status["inaccessible_directories"] == 1
                        and status["policy_excluded"] == 1 and status["reparse_excluded"] == 1
                        and status["directories"] == 1 and status["files"] == 1
                        and status["page_facts"] == 1 and status["live_size_reads"] == 0
                        and status["logical_bytes"] == 12345 and scan.summary()["partial"],
                        "historical coverage or exclusion accounting changed")
                require(scan.query(kind="files", name_contains="HELD", min_bytes=12345)["total"] == 1,
                        "block-only file observation missing")
                scan.cancel()
                check_withheld(scan.status())
                try:
                    scan.query()
                except OSError as exc:
                    require(exc.winerror == 1223, "unexpected cancelled read error")
                else:
                    raise AssertionError("cancelled snapshot remained queryable")
    finally:
        junction.rmdir()

    # The bulk directory alone cannot fit in the remaining four MiB.
    scope, token = owner(parent / "wide")
    with NativeFileSnapshot(scope, token, workers=4, memory_limit_bytes=8 * MIB) as scan:
        limited = wait_terminal(scan)
        require(limited["state"] == "resource_limit" and limited["memory_peak_bytes"] <= 8 * MIB,
                "unfinished directory was outside Budget")
        check_withheld(limited)
        try:
            scan.summary()
        except OSError as exc:
            require(exc.winerror == 1223, "unexpected resource-limited read error")
        else:
            raise AssertionError("resource-limited historical snapshot remained readable")
    with NativeFileSnapshot(scope, token, workers=1, requested=False) as scan:
        scan.pause()
        until = time.monotonic() + 10
        while scan.status()["state"] != "paused":
            require(time.monotonic() < until, "historical cursor did not pause")
            time.sleep(.005)
        scan.resume()
        scan.cancel()
        require(wait_terminal(scan)["state"] == "cancelled", "historical cancellation failed")
        check_withheld(scan.status())


def reference_exe(directory):
    """Only for the isolated comparison after the package has been built."""
    import hashlib
    import io
    import urllib.request
    import zipfile

    if not os.environ.get("MARVIN_QA_COMPARE_WDS"):
        return None
    ordinary()
    archive = "https://github.com/windirstat/windirstat/releases/download/release/v2.2.2/WinDirStat.zip"
    with urllib.request.urlopen(archive, timeout=30) as response:
        payload = response.read(64 * MIB)
    require(hashlib.sha256(payload).hexdigest() == "8161876730eb80e56b34331bda633db83e44aec9897713a48713633cd6d672e5",
            "reference archive checksum")
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        name, = [name for name in bundle.namelist() if name.replace("\\", "/").lower() == "x64/windirstat.exe"]
        binary = bundle.read(name)
    require(hashlib.sha256(binary).hexdigest() == "f33a85271b7ced0a191bc6edbd93db7235bd1150dee386c7db6ae102637c32d9",
            "reference executable checksum")
    path = Path(directory) / "WinDirStat.exe"
    with path.open("xb") as stream:
        stream.write(binary)
    return path


def reference_image(hwnd):
    """Render only the benchmark list control on the disposable VM, never the desktop."""
    from PySide6.QtGui import QImage
    import win32gui

    user = ctypes.WinDLL("user32")
    gdi = ctypes.WinDLL("gdi32")
    handle = wintypes.HANDLE
    for func, args, result in (
        (gdi.CreateCompatibleDC, [handle], handle),
        (gdi.CreateDIBSection, [handle, ctypes.c_void_p, wintypes.UINT,
                                ctypes.POINTER(ctypes.c_void_p), handle, wintypes.DWORD], handle),
        (gdi.SelectObject, [handle, handle], handle),
        (gdi.DeleteObject, [handle], wintypes.BOOL),
        (gdi.DeleteDC, [handle], wintypes.BOOL),
        (user.PrintWindow, [wintypes.HWND, handle, wintypes.UINT], wintypes.BOOL),
    ):
        func.argtypes, func.restype = args, result
    _, _, width, height = win32gui.GetClientRect(hwnd)
    width, height = min(2048, width), min(300, height)
    if not width or not height:
        return
    dc = gdi.CreateCompatibleDC(None)
    bits = ctypes.c_void_p()
    # BITMAPINFOHEADER: top-down, uncompressed 32-bit image.
    info = (ctypes.c_int32 * 10)(40, width, -height, (32 << 16) | 1)
    bitmap = gdi.CreateDIBSection(dc, info, 0, ctypes.byref(bits), None, 0)
    old = gdi.SelectObject(dc, bitmap)
    try:
        if bitmap and bits.value and user.PrintWindow(hwnd, dc, 1):
            pixels = ctypes.string_at(bits.value, width * height * 4)
            return QImage(pixels, width, height, QImage.Format.Format_RGB32).copy()
    finally:
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def reference_totals(tree, trial):
    # After timing, widen the tree itself (the parent has a splitter).
    import win32gui

    win32gui.MoveWindow(tree, 0, 0, 2000, 450, True)
    image = reference_image(tree)
    if image is not None:
        image.save(str(Path(__file__).with_name(f"reference-{trial}-totals.png")))


def reference_window(exe, root, trial=0):
    """Black-box UI milestone only. Counts of displayed rows cannot prove coverage."""
    import win32gui
    import win32process

    ordinary()
    require(root.name == "mit" and root.parent.parent == Path(os.environ["MARVIN_TEST_NTFS_ROOT"]),
            "reference needs the generated NTFS fixture")
    started = time.perf_counter()
    process = subprocess.Popen([str(exe), str(root)], cwd=exe.parent)
    previous = None
    changed = started
    samples = []
    try:
        target = psutil.Process(process.pid)
        while time.perf_counter() - started < 20:
            require(process.poll() is None, "reference exited before displaying results")
            windows = []

            def collect(hwnd, _):
                if win32process.GetWindowThreadProcessId(hwnd)[1] == process.pid and win32gui.IsWindowVisible(hwnd):
                    windows.append(hwnd)
                return True

            win32gui.EnumWindows(collect, None)
            sizes = []
            trees = []
            progress = False
            for window in windows:
                progress |= "%" in win32gui.GetWindowText(window)

                def count(hwnd, _):
                    if win32gui.GetClassName(hwnd).lower() == "syslistview32" and win32gui.IsWindowVisible(hwnd):
                        # LVM_GETITEMCOUNT is a scalar query, with no cross-process pointers.
                        result = ctypes.c_size_t()
                        if ctypes.windll.user32.SendMessageTimeoutW(wintypes.HWND(hwnd), 0x1004, 0, 0,
                                                                  2, 200, ctypes.byref(result)):
                            sizes.append(result.value)
                            if result.value == 9:
                                trees.append(hwnd)
                    return True

                win32gui.EnumChildWindows(window, count, None)
            if trees and trial and len(samples) < 24:
                # Include the Files column in the first observable frame too.
                if not samples:
                    win32gui.MoveWindow(trees[0], 0, 0, 2000, 450, True)
                image = reference_image(trees[0])
                if image is not None and (not samples or image != samples[-1][1]):
                    samples.append((time.perf_counter() - started, image))
            now = time.perf_counter()
            observation = (sorted(sizes), progress)
            if observation != previous:
                changed, previous = now, observation
            if sizes and max(sizes) >= 9 and not progress and now - changed >= .5:
                cpu = target.cpu_times()
                result = dict(backend="windirstat", version="2.2.2", coverage="unverified",
                              stable_lists_s=changed - started, displayed_counts=sorted(sizes),
                              cpu_s=cpu.user + cpu.system, peak_ws=target.memory_info().peak_wset)
                if trial and trees:
                    result["frame_seconds"] = [t for t, _ in samples]
                    for i, (_, image) in enumerate(samples):
                        image.save(str(Path(__file__).with_name(f"reference-{trial}-{i}.png")))
                    reference_totals(trees[0], trial)
                return result
            time.sleep(.01)
        return dict(backend="windirstat", version="2.2.2", coverage="unverified",
                    stable_lists_s=None, displayed_counts=previous[0] if previous else [])
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)


def mit_series(parent, trials, reference_dir):
    root = parent / "mit"
    truth = mit_fixture(root)
    oracle = parent / "mit-truth.json"
    oracle.write_text(json.dumps(truth), encoding="utf-8")
    variants = ("snapshot", "lifo", "blocks", "blocks_fifo")
    reference = []
    exe = reference_exe(reference_dir)
    if exe:
        warmup = reference_window(exe, root)
        emit(dict(mit_reference_warmup=warmup))
        require(warmup["stable_lists_s"] is not None, "no stable reference list during warmup")
        variants += ("windirstat",)
    for backend in variants:
        if backend != "windirstat":
            execute_child(backend, root, oracle)
    runs = []
    for trial in range(trials):
        for order, backend in enumerate(variants if trial % 2 == 0 else reversed(variants), 1):
            if backend == "windirstat":
                sample = reference_window(exe, root, trial + 1)
                require(sample["stable_lists_s"] is not None, "no stable reference list during trial")
                sample.update(trial=trial + 1, order=order)
                reference.append(sample)
                emit(dict(mit_reference=sample))
                continue
            run = execute_child(backend, root, oracle)
            run.update(variant=backend, trial=trial + 1, order=order)
            runs.append(run)
            emit(dict(mit_trial={key: run[key] for key in (
                "variant", "trial", "order", "files", "directories", "logical_bytes",
                "allocated_unique_bytes", "first_useful_seconds", "traversal_seconds", "complete_seconds")}))
    medians = {backend: {key: statistics.median(run[key] for run in runs if run["variant"] == backend)
                         for key in ("first_useful_seconds", "traversal_seconds", "complete_seconds")}
               for backend in variants if backend != "windirstat"}
    emit(dict(mit_warm_medians=medians))
    # The GUI frame must be checked against these counts independently.
    # A stable list alone cannot establish an exact byte/identity match.
    comparison = dict(verdict="incomplete", ratio=None, threshold=1.25,
                      diagnostic="process launch to first observed root view with all eight final file counts",
                      expected_counts={k: v[1] for k, v in truth["folders"].items()
                                       if k != "." and str(Path(k).parent) == "."},
                      unverified=["GUI exact bytes and directory coverage", "equivalent ready event",
                                  "cold runs", "secure publication"])
    return dict(cache="warm", runs=runs, medians=medians, reference=reference, comparison=comparison,
                per_name_allocated=truth["folders"]["."][3])


def run_million(parent, output):
    """The caller owns and dismounts a fresh VHDX. Never reuse a directory."""
    import win32file

    require(parent.is_absolute() and parent.name == "permitted"
            and parent.drive.upper() not in {"C:", "D:"} and parent.parent == Path(parent.anchor)
            and not parent.is_symlink() and not parent.is_junction(), "expected disposable NTFS partition")
    root = parent / "million"
    root.mkdir()
    started = time.perf_counter()
    anchors = {}
    names = [f"f{i:03}.bin" for i in range(999)]
    for index in range(1000):
        folder = root / f"d{index:03}"
        folder.mkdir()
        anchor = folder / "anchor.bin"
        size = 8192 + index
        anchor.write_bytes(bytes(size))
        anchors[folder.name] = [size, allocation(anchor), str(anchor.stat().st_ino)]
        prefix = str(folder) + os.sep
        for name in names:
            # CREATE_NEW, GENERIC_WRITE, ordinary token. Close before the next file.
            win32file.CreateFile(prefix + name, 0x40000000, 7, None, 1, 0x80, None).Close()
        if (index + 1) % 100 == 0:
            emit(dict(created_files=(index + 1) * 1000, fixture_seconds=time.perf_counter() - started))
    truth = parent / "million-truth.json"
    truth.write_text(json.dumps(anchors), encoding="utf-8")
    setup = time.perf_counter() - started
    result = execute_child("million", root, truth)
    result.update(fixture_seconds=setup, cache="after creation", ordinary_token=True, filesystem="NTFS VHDX")
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    emit(dict(million=result))


def measure_million(root, anchors):
    from marvin.system.native_file_snapshot import NativeFileSnapshot

    require(len(anchors) == 1000 and root == Path(os.environ["MARVIN_TEST_NTFS_ROOT"]) / "million",
            "unexpected scale fixture")
    scope, token = owner(root)
    logical = sum(a[0] for a in anchors.values())
    allocated = sum(a[1] for a in anchors.values())
    resource = Resources()
    try:
        started = time.perf_counter()
        with NativeFileSnapshot(scope, token, workers=WORKERS, memory_limit_bytes=MEMORY_LIMIT) as scan:
            status = wait_terminal(scan, TIMEOUT_SECONDS)
            require(status["state"] == "completed", "million scan failed: " + str(status))
            page = scan.view(kind="children", revision=status["revision"], limit=100)
            ready = time.perf_counter() - started
            resources = resource.snapshot()
            resource.close()
            summary = page["summary"]
            require(summary["complete"] and not summary["partial"] and summary["allocated_bytes"] == allocated
                    and summary["logical_bytes"] == logical and summary["file_count"] == 1000000
                    and page["total"] == 1000 and [r["logical_bytes"] for r in page["items"]]
                    == list(range(9191, 9091, -1)), "million root coverage or ranking")
            for key, expected in dict(files=1000000, directories=1001, directories_done=1001,
                                      entries=1001000, page_facts=1000000, logical_bytes=logical,
                                      allocated_unique_bytes=allocated).items():
                require(status[key] == expected, "million count mismatch: " + key)
            for key in ("allocated_unknown_files", "hardlink_names", "inaccessible_files",
                        "inaccessible_directories", "changed_entries", "io_errors", "reparse_excluded",
                        "policy_excluded", "visibility_excluded", "directories_pending", "queue_depth", "live_size_reads"):
                require(status[key] == 0, "million unexpected counter: " + key)
            require(status["memory_peak_bytes"] <= MEMORY_LIMIT, "million Budget exceeded")
            # Outside both clocks, verify every name without a second in-memory tree.
            folders = list(all_rows(scan, revision=status["revision"]))
            require(len(folders) == len(anchors) and {d["path"] for d in folders} == set(anchors), "million folders")
            expected_names = {f"f{i:03}.bin" for i in range(999)} | {"anchor.bin"}
            for folder in folders:
                name = folder["path"]
                size, space, identity = anchors[name]
                require(folder["directory"] and folder["complete"] and not folder["partial"]
                        and folder["file_count"] == 1000 and folder["logical_bytes"] == size
                        and folder["allocated_bytes"] == space, "million directory totals")
                missing = expected_names.copy()
                for row in all_rows(scan, parent_id=folder["node_id"], revision=status["revision"]):
                    parent, leaf = os.path.split(row["path"])
                    require(parent == name and leaf in missing and row["parent_id"] == folder["node_id"]
                            and row["complete"] and not row["partial"] and not row["directory"]
                            and int(row["file_id"]) != 0, "million child membership")
                    missing.remove(leaf)
                    if leaf == "anchor.bin":
                        require([row["logical_bytes"], row["allocated_bytes"], row["file_id"]] == anchors[name],
                                "million anchor mismatch")
                    else:
                        require(row["logical_bytes"] == row["allocated_bytes"] == 0, "million empty file")
                require(not missing, "million missing children")
            require(scan.status()["reader_page_ns"] == status["reader_page_ns"], "million reread during verification")
    finally:
        resource.close()
    return dict(backend="blocks", workers=WORKERS, ready_seconds=ready,
                traversal_seconds=status["traversal_ns"] / 1e9, native=status, resources=resources,
                handles_after_close=resource.process.num_handles(), every_child_verified=True,
                clock="before native open to completed and top 100 root view; 5 ms status polling",
                sampling="process working set, private commit and handles every 10 ms through ready")


def child(backend, root, truth_path, launched):
    ordinary()
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    if backend == "million":
        select_probe("blocks")
        emit(measure_million(root, truth))
        return
    if backend in ("lifo", "blocks", "blocks_fifo"):
        select_probe(backend)
    elif backend == "snapshot" and launched is not None:
        from marvin.system import native_file_snapshot as api

        api._snapshot_library()
    result = reader_reference(root, truth) if backend == "reference" else snapshot_measurement(root, truth, launched)
    if backend in ("blocks", "blocks_fifo"):
        require(result["native"]["page_facts"] == truth["file_count"]
                and not result["native"]["live_size_reads"], "unexpected per-file size lookup")
    emit(result)


def execute_child(backend, root, truth_path):
    args = [sys.executable, "-I", str(Path(__file__).resolve()),
            "--worker", backend, "--fixture", str(root), "--truth", str(truth_path)]
    if root.name == "mit":
        # Python 3.10+ Windows perf_counter uses a common process-independent clock.
        args.extend(["--launched", str(time.perf_counter())])
    completed = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT_SECONDS + 120)
    if completed.returncode:
        print(completed.stdout, end="")
        print(completed.stderr, end="", file=sys.stderr)
        raise AssertionError("fresh-process native snapshot probe failed: " + backend)
    results = [json.loads(line[len(PREFIX):]) for line in completed.stdout.splitlines() if line.startswith(PREFIX)]
    require(len(results) == 1, "child probe did not return exactly one measurement")
    return results[0]


def paired(root, truth_path, trials):
    results = []
    for number in range(trials):
        order = ("reference", "snapshot") if number % 2 == 0 else ("snapshot", "reference")
        for backend in order:
            result = execute_child(backend, root, truth_path)
            result.update(pair=number + 1, order=order.index(backend) + 1)
            results.append(result)
            emit(dict(shape=root.name, measurement=result))
    baseline = [row for row in results if row["backend"] == "legacy_native_reader"]
    native = [row for row in results if row["backend"] == "native_ram_snapshot"]
    summary = {}
    for field in ("first_useful_seconds", "complete_seconds"):
        old = statistics.median(row[field] for row in baseline)
        new = statistics.median(row[field] for row in native)
        ratio = new / old
        # The 150 ms floor rejects real regressions without failing on sub-tick
        # changes in a tiny fixture. This is an engineering stop gate against
        # the existing reader, not a relaxation of physical WinDirStat <=1.25.
        passed = new <= old * 1.25 or new - old <= .150
        summary[field] = dict(legacy_native_reader_median=old, snapshot_median=new,
                              delta_seconds=new - old, ratio=ratio, passed=passed,
                              rule="snapshot <= legacy_native_reader * 1.25 OR absolute delta <= 0.150 s")
    summary["drilldown_p95_seconds"] = max(row["query_p95_seconds"] for row in native)
    summary["drilldown_passed"] = summary["drilldown_p95_seconds"] <= .100
    summary["passed"] = all(summary[field]["passed"] for field in ("first_useful_seconds", "complete_seconds")) and summary["drilldown_passed"]
    return dict(shape=root.name, pairs=results, summary=summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=("reference", "snapshot", "lifo", "blocks", "blocks_fifo", "million"))
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--truth", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mit-probe", action="store_true")
    parser.add_argument("--launched", type=float)
    parser.add_argument("--mit-million", action="store_true")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--wide-files", type=int, default=65536)
    args = parser.parse_args()
    if args.worker:
        require(args.fixture is not None and args.truth is not None, "child probe requires the known fixture")
        child(args.worker, args.fixture, args.truth, args.launched)
        return
    ordinary()
    require(3 <= args.trials <= 5, "paired probe requires three to five trials")
    require(args.wide_files >= 65536, "wide fixture must cover allocation and RAM-budget boundaries")
    ntfs = os.environ.get("MARVIN_TEST_NTFS_ROOT")
    require(ntfs is not None, "select only the disposable ordinary-user NTFS fixture")
    output = args.output
    require(output is not None, "probe output path is required")
    if args.mit_million:
        run_million(Path(ntfs), output)
        return
    report = dict(stage="early_native_ram_snapshot_probe", schema_version=1,
                  acceptance_on_user_c=False, permission_context="ordinary user",
                  conditions="interleaved fresh-process, warm filesystem-cache runs on identical NTFS trees",
                  io_definition="per-process Windows IO transfer counters, not physical device traffic",
                  native_counter_definition="per-phase elapsed worker clocks; not CPU time and not additive wall latency",
                  windirstat=dict(measured=False, executable_on_path=bool(shutil.which("windirstat.exe")),
                                  reason="external GUI comparison disabled"),
                  shapes=[], security=None, query_visibility=None, local_filesystem=None, special_allocation=None, passed=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="ram-snapshot109-", dir=ntfs) as temp:
            parent = Path(temp)
            for shape, build in (("wide", lambda root: populate_wide(root, args.wide_files)), ("deep", populate_deep)):
                root = parent / shape
                truth = build(root)
                truth_path = parent / (shape + "-truth.json")
                truth_path.write_text(json.dumps(truth), encoding="utf-8")
                report["shapes"].append(paired(root, truth_path, args.trials))
                output.write_text(json.dumps(report, indent=2), encoding="utf-8")
            report["security"] = {}
            report["security"] = security_cases(parent, parent / "wide", report["security"])
            wide_truth = json.loads((parent / "wide-truth.json").read_text(encoding="utf-8"))
            report["query_visibility"] = {}
            query_and_visibility_cases(parent, parent / "wide", wide_truth, report["query_visibility"])
            report["special_allocation"] = {}
            special_allocation_case(parent, report["special_allocation"])
            local_root = os.environ.get("MARVIN_TEST_LOCAL_FS_ROOT")
            require(bool(local_root), "select the isolated non-NTFS capability fixture")
            report["local_filesystem"] = {}
            local_filesystem_case(Path(local_root), report["local_filesystem"])
            if args.mit_probe:
                with tempfile.TemporaryDirectory(prefix="wds-qa-") as reference_dir:
                    report["mit"] = mit_series(parent, args.trials, reference_dir)
                if report["mit"]["reference"]:
                    report["windirstat"].update(measured=True, reason="diagnostic GUI frames only, coverage incomplete")
                select_probe("blocks")
                report["mit"]["cycles"] = mit_cycles(parent / "mit")
                mit_partial(parent)
                report["mit"]["links"] = mit_links(parent)
                report["mit"]["special"] = mit_special(parent, report["special_allocation"]["oracle"])
                report["mit"]["partial"] = "passed"
            report["passed"] = all(shape["summary"]["passed"] for shape in report["shapes"])
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        emit(dict(stage=report["stage"], passed=report["passed"],
                  shapes=[dict(shape=shape["shape"], **shape["summary"]) for shape in report["shapes"]],
                  security=report["security"], acceptance_on_user_c=False))
        require(report["passed"], "early native performance gate failed; stop UI/migration/integration expansion")
    except Exception as exc:
        report["error"] = dict(kind=type(exc).__name__, message=str(exc))
        raise
    finally:
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
