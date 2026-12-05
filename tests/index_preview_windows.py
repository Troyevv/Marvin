"""Native accelerator acceptance. All files belong to the one disposable NTFS VHDX."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

SCENARIOS = ("complete", "resume", "pause", "revoke", "wrong_root")
FIXTURE = "index-preview-qa"
VISIBLE_BYTES = 6 * 1024 * 1024 + 117
HIDDEN = {"denied-ancestor", "private-profile", "blocked-by-grant", "winsxs"}
CLEAN_FILES = {"one.bin": b"one", "two.bin": b"more", "empty.bin": b""}
DENIED_LEAF = "restricted-leaf.bin"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def original_user(root):
    import ctypes
    import win32api
    import win32security as sec

    require(not ctypes.windll.shell32.IsUserAnAdmin(), "fixture account must be unprivileged")
    require(len(root) == 2 and root[1] == ":", "drive letter required")
    root = Path(root + os.sep).resolve(strict=True)
    require(root.parent == root and root.drive.casefold() != os.environ["SystemDrive"].casefold(),
            "disposable data volume required")
    label, *_, filesystem = win32api.GetVolumeInformation(str(root))
    require(label == "Marvin journal QA" and filesystem == "NTFS", "unexpected fixture volume")
    token = sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        sid = sec.GetTokenInformation(token, sec.TokenUser)[0]
        require(not sec.GetTokenInformation(token, sec.TokenElevation), "fixture client token elevated")
        return root, "*" + sec.ConvertSidToStringSid(sid)
    finally:
        token.Close()


def prepare_fixture(root, sid):
    import pywintypes
    import win32file

    lab = root / "permitted" / FIXTURE
    lab.mkdir(exist_ok=False)
    allowed = lab / "visible"
    allowed.mkdir()
    (lab / "empty-directory").mkdir()
    (allowed / "largest.bin").write_bytes(b"v" * VISIBLE_BYTES)
    os.link(allowed / "largest.bin", allowed / "alias.bin")
    for i in range(20):
        (allowed / f"sample-{i}.bin").write_bytes(bytes(i + 1))
    flat = lab / "ordinary-files"
    flat.mkdir()
    for name, data in CLEAN_FILES.items():
        (flat / name).write_bytes(data)
    mixed = lab / "mixed-access"
    mixed.mkdir()
    (mixed / "public.bin").write_bytes(b"public")
    (mixed / DENIED_LEAF).write_bytes(b"redacted")
    subprocess.run(["icacls", str(mixed / DENIED_LEAF), "/deny", f"{sid}:(RA)"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
    try:
        probe = win32file.CreateFile(str(mixed / DENIED_LEAF), 0x80, 3, None, 3, 0, None)
    except pywintypes.error as exc:
        require(exc.winerror == 5, "restricted leaf did not fail its metadata ACL check")
    else:
        probe.Close()
        raise RuntimeError("fixture still allowed file-attribute access")
    for i, name in enumerate(sorted(HIDDEN)):
        folder = lab / name
        folder.mkdir()
        # Make every excluded candidate larger than any authorized marker.
        with (folder / "not-public.bin").open("wb") as out:
            out.truncate(VISIBLE_BYTES + 1000000 + i)
    private = lab / "private-profile"
    (private / "core.sqlite").touch()
    (private / "settings.json").write_text("{}")
    denied = lab / "denied-ancestor"
    os.link(allowed / "largest.bin", denied / "hidden-alias.bin")
    # Deny LIST_DIRECTORY only on the parent. The child still has its own inherited
    # read permission. A file-attributes-only check would incorrectly disclose it.
    subprocess.run(["icacls", str(denied), "/deny", f"{sid}:(RD)"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
    try:
        tuple(denied.iterdir())
    except PermissionError:
        pass
    else:
        raise RuntimeError("fixture did not deny directory listing")
    require((denied / "not-public.bin").stat().st_size > VISIBLE_BYTES,
            "child-attribute probe failed to distinguish ancestor denial")


def wait_handoff(control, name):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if (control / name).is_file():
            return json.loads((control / name).read_text(encoding="ascii"))
        time.sleep(.05)
    raise RuntimeError("timed out waiting for the fixture broker handle")


def index_owner(grants, profile):
    from marvin.mcp.access import LocalAccess
    from marvin.system.file_index import FileIndex

    access = LocalAccess()
    access.module("system", True)
    access.configure({"system_file_metadata"})
    module = SimpleNamespace(files=SimpleNamespace(scope=grants), jobs=SimpleNamespace(profile=profile),
                             probe=SimpleNamespace(access=access), monitor=SimpleNamespace(hardware={}),
                             state="running")
    return FileIndex(module)


def stable_report(index, token):
    start = time.perf_counter()
    while time.perf_counter() - start < 90:
        report = index.report(token, 24)
        if report["state"] in ("ready", "partial") and report["stage"] == "idle":
            require(report["state"] == "partial" and report["skipped"] > 0,
                    "normal enumeration did not register the denied directory")
            require(any(Path(f["path"]).name.casefold() in ("alias.bin", "largest.bin") for f in report["files"]),
                    "normal read-only report omitted both authorized markers")
            return
        require(report["state"] not in ("error", "unavailable"), "ordinary baseline failed")
        time.sleep(.02)
    raise RuntimeError("ordinary baseline did not converge")


def normal_report(grants, token, profile):
    index = index_owner(grants, profile)
    start = time.perf_counter()
    try:
        index.start()
        stable_report(index, token)
        return round(time.perf_counter() - start, 4)
    finally:
        asyncio.run(index.stop())


def resume_existing(grants, token, profile, launch, certificate):
    import pysqlite3 as sql
    from marvin.system import index_helper

    index = index_owner(grants, profile)

    def saved_checkpoint():
        # This is the CI-owned database on the local test host.
        with contextlib.closing(sql.connect(index.path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT journal,position FROM roots WHERE scope=? AND mechanism='usn'", (token,)).fetchone()
        require(row is not None and row[0] is not None and row[1] >= 0, "USN checkpoint missing")
        return row

    saved_journal, saved_position = saved_checkpoint()
    with patch.object(index_helper, "read_preview", launch):
        try:
            index.start()
            stable_report(index, token)
            index.accelerator.start(token)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                report = index.report(token, 24)
                status = report.get("acceleration") or {}
                require(status.get("state") not in ("declined", "unavailable"), "native preview failed after reopen")
                if status.get("state") == "finished" and status.get("first_report_seconds") is not None:
                    break
                time.sleep(.03)
            else:
                raise RuntimeError("no report contained a native, revalidated hint after reopen")
            sample = report.get("preliminary") or {}
            require(any(Path(row["path"]).name in ("alias.bin", "largest.bin") and row["bytes"] == VISIBLE_BYTES
                        for row in sample.get("files", [])), "reopened report omitted the verified size marker")
            require(all(isinstance(status.get(k), (float, int)) and status[k] >= 0
                        for k in ("enumerate_seconds", "verify_seconds", "size_seconds", "aggregate_seconds")),
                    "reopened report did not expose measured stages")
            journal, position = saved_checkpoint()
            require(journal == saved_journal and position >= saved_position, "saved USN identity or cursor regressed")
            require(len(certificate) == 2 and certificate[0] == journal and certificate[1] >= 0,
                    "native certificate did not identify the saved fixture journal")
            # Generate a real change after the bounded verification. Only the
            # SQLite-backed primary ranking can demonstrate the normal USN update.
            leaf = grants.current(token)[0] / "permitted" / FIXTURE / "ordinary-files" / "one.bin"
            changed_size = 2 * VISIBLE_BYTES
            with leaf.open("wb") as output:
                output.truncate(changed_size)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                updated = index.report(token, 24)
                require(updated["state"] != "ready", "preview falsely completed the restricted fixture")
                if updated["state"] == "partial" and updated["stage"] == "idle" and any(
                        Path(row["path"]).name == "one.bin" and row["bytes"] == changed_size for row in updated["files"]):
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("ordinary USN did not update the certified file in the persisted ranking")
            journal, new_position = saved_checkpoint()
            require(journal == saved_journal and new_position > max(position, certificate[1]),
                    "post-certificate edit did not advance the original USN cursor")
            timings = {k: status[k] for k in ("first_report_seconds", "enumerate_seconds", "verify_seconds",
                                              "size_seconds", "aggregate_seconds")}
            print("INDEX_PREVIEW95", json.dumps(dict(timings, reopened=True, checkpoint_retained=True,
                                                     usn_edit_verified=True)), flush=True)
        finally:
            asyncio.run(index.stop())


def client(root, control, ready, nonce, mode):
    import win32api
    from marvin.system import index_helper
    from marvin.system.file_scope import FileScope
    from marvin.system.index_helper_target import verified_helper

    root, sid = original_user(root)
    with verified_helper():
        pass  # Use the installed-runtime trust checks as the real requester.
    if mode == "complete":
        prepare_fixture(root, sid)
    lab = root / "permitted" / FIXTURE
    with contextlib.ExitStack() as stack:
        if mode in ("complete", "resume"):
            profile = ready.parent / "index-preview-saved"
            if mode == "complete":
                profile.mkdir(exist_ok=False)
        else:
            profile = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=ready.parent)))
        grants = FileScope(profile, persist=True)
        grants.protected.add(lab / "blocked-by-grant")
        if mode == "resume":
            selected, token = grants.current()
            require(selected == root, "stored grant missing after reopen")
            certificate = []

            def connect_test_broker(target, deny, authorize, receive, started):
                ready.touch(exist_ok=False)
                pair = wait_handoff(control, "resume.json")
                handle = int(pair["handle"])
                try:
                    with index_helper.connect_pipe(nonce, handle, authorize) as pipe:
                        def deliver(relative, *fields):
                            if len(fields) == 7 and Path(relative).name == "ordinary-files":
                                certificate[:] = fields[-1]
                            receive(relative, *fields)
                        return index_helper.exchange(pipe, pair["pid"], target, deny, authorize, deliver, started)
                finally:
                    win32api.CloseHandle(handle)

            resume_existing(grants, token, profile, connect_test_broker, certificate)
            print("INDEX_PREVIEW_CASE", mode, "pass", flush=True)
            return
        token = grants.select(root)
        device, identity = grants.identity_for(token)
        target = (root.drive[0].upper(), device, identity + int(mode == "wrong_root"))
        deny = [str(lab / "blocked-by-grant")]
        ready.touch(exist_ok=False)
        pair = wait_handoff(control, mode + ".json")
        handle = int(pair["handle"])
        paused = False
        received = 0
        visible = set()
        first = None
        connected = False
        seen_empty = False
        seen_certified = False
        started = time.perf_counter()

        def authorize():
            grants.current(token)
            if paused:
                raise ValueError("preview_paused")

        def accept(relative, file_id, logical, allocated, directory, empty=False, children=None, journal_cut=None):
            nonlocal paused, first, received, seen_empty, seen_certified
            received += 1
            require(mode == "complete" or received == 1, "another frame reached consumer after invalidation")
            parts = [part.casefold() for part in Path(relative).parts]
            require(not HIDDEN.intersection(parts) and DENIED_LEAF not in parts, "native frame exposed excluded metadata")
            require(int(file_id) > 0, "invalid file identity")
            if parts[-1] == "empty-directory":
                seen_empty |= directory and empty
            if children is not None:
                require(directory and not empty and parts[-1] not in ("visible", "mixed-access", FIXTURE),
                        "native helper certified a directory with hardlinks, a restricted child or subdirectories")
                require(all(child[0].casefold() not in HIDDEN | {DENIED_LEAF} for child in children),
                        "native whole-directory frame exposed an excluded child")
                if parts[-1] == "ordinary-files":
                    require(journal_cut and isinstance(journal_cut[0], str) and isinstance(journal_cut[1], int)
                            and journal_cut[1] >= 0, "certificate did not carry the user's journal boundary")
                    require(len(children) == len(CLEAN_FILES) and {child[0] for child in children} == CLEAN_FILES.keys(),
                            "whole-directory frame did not contain the exact authorized children")
                    for name, fid, size, physical, modified, created in children:
                        info = (lab / "ordinary-files" / name).stat()
                        require((int(fid), size, modified, created) ==
                                (info.st_ino, info.st_size, info.st_mtime_ns, info.st_birthtime_ns)
                                and isinstance(physical, int) and physical >= 0,
                                "whole-directory certificate disagrees with original-user file metadata")
                    seen_certified = True
            if not directory and len(parts) >= 4 and parts[-2] == "visible" and parts[-1] in ("alias.bin", "largest.bin"):
                require(logical == VISIBLE_BYTES, "verified logical length mismatch")
                if first is None:
                    first = time.perf_counter() - started
                visible.add(parts[-1])
            if mode == "revoke":
                grants.revoke(token)
            elif mode == "pause":
                paused = True

        try:
            with index_helper.connect_pipe(nonce, handle, authorize) as pipe:
                connected = True
                result = index_helper.exchange(pipe, pair["pid"], target, deny, authorize, accept)
        except (OSError, ValueError) as exc:
            require(connected, "failed to open the authenticated pipe")
            if mode in ("revoke", "pause"):
                require(received == 1, "authorization loss did not stop delivery at its first row")
                expected = "permission_denied" if mode == "revoke" else "preview_paused"
                require(str(exc) == expected, "unexpected reason for preview cancellation")
            elif mode == "wrong_root":
                require(received == 0 and isinstance(exc, OSError) and exc.errno == 13
                        and exc.strerror == "helper_reported_error",
                        "broker did not reject the mismatched root with ERROR_INVALID_DATA")
            else:
                raise
        else:
            require(mode == "complete", "negative fixture unexpectedly completed")
            require(bool(visible), "large authorized file missing from preview")
            require(seen_empty, "ordinary token never verified the intentionally empty directory")
            require(seen_certified, "complete small directory never received a verified certificate")
            require(result["exhausted"] and first is not None, "fixture was incomplete")
            for field in ("enumerate_seconds", "verify_seconds", "size_seconds"):
                require(isinstance(result[field], (int, float)) and result[field] >= 0, "missing stage measurement")
            wall_seconds = round(time.perf_counter() - started, 4)
            metrics = {field: result[field] for field in ("enumerate_seconds", "verify_seconds", "size_seconds", "exhausted")}
            metrics.update(first_visible_seconds=round(first, 4), wall_seconds=wall_seconds, wire_rows=received,
                           ordinary_user=True, denied_rows=0,
                           ordinary_full_report_seconds=normal_report(grants, token, profile))
            print("INDEX_PREVIEW95", json.dumps(metrics), flush=True)
        finally:
            win32api.CloseHandle(handle)
    print("INDEX_PREVIEW_CASE", mode, "pass", flush=True)


def launch_fixture(nonce, client_pid, control, mode):
    """CI administrator starts exactly the protected binary, with fixed argument types.

    Hand the standard client only query/synchronization access to the launched
    process, as ShellExecuteEx would. No volume handle is shared with the client.
    """
    import _winapi
    import ctypes
    import win32api
    import win32con
    import win32process
    from win32com.shell import shell, shellcon
    from marvin.core.component import check_protection

    require(os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
            and ctypes.windll.shell32.IsUserAnAdmin(),
            "privileged harness permitted only on the disposable CI runner")
    require(len(nonce) == 32 and all(c in "0123456789abcdef" for c in nonce), "invalid fixture nonce")
    program_files = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, None, 0))
    require(control.parent.samefile(program_files), "protected handoff directory required")
    check_protection(control, directory=True)
    exe = program_files / "MarvinFileIndex" / "MarvinFileIndex.exe"
    for directory in (program_files, exe.parent):
        check_protection(directory, directory=True)
    check_protection(exe, directory=False)
    with contextlib.ExitStack() as handles:
        peer = win32api.OpenProcess(win32con.PROCESS_DUP_HANDLE | 0x1000, False, client_pid)
        handles.callback(peer.Close)
        broker = handles.enter_context(subprocess.Popen([str(exe), nonce, str(client_pid)],
                                       cwd=str(exe.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, close_fds=True))
        try:
            # The child is started by the test orchestrator, not looked up by name.
            require(win32process.GetProcessId(peer) == client_pid, "fixture peer PID changed")
            src = win32api.OpenProcess(win32con.SYNCHRONIZE | 0x1000, False, broker.pid)
            handles.callback(src.Close)
            dup = _winapi.DuplicateHandle(_winapi.GetCurrentProcess(), int(src), int(peer),
                                          0x1000 | win32con.SYNCHRONIZE, False, 0)
            handoff = control / (mode + ".tmp")
            handoff.write_text(json.dumps({"pid": broker.pid, "handle": int(dup)}), encoding="ascii")
            handoff.replace(control / (mode + ".json"))
            rc = broker.wait(timeout=120)
            if mode in ("complete", "resume"):
                require(rc == 0, "broker failed during authorized enumeration")
        except BaseException:
            broker.kill()
            broker.wait()
            raise


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Requires the disposable Windows NTFS acceptance runner")
    if len(sys.argv) == 7 and sys.argv[1] == "client" and sys.argv[6] in SCENARIOS:
        client(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5], sys.argv[6])
    elif len(sys.argv) == 6 and sys.argv[1] == "broker" and sys.argv[5] in SCENARIOS:
        launch_fixture(sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]), sys.argv[5])
    elif len(sys.argv) == 3 and sys.argv[1] == "cleanup":
        root, sid = original_user(sys.argv[2])
        lab = root / "permitted" / FIXTURE
        subprocess.run(["icacls", str(lab / "denied-ancestor"), "/remove:d", sid], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        subprocess.run(["icacls", str(lab / "mixed-access" / DENIED_LEAF), "/remove:d", sid], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        shutil.rmtree(lab)
    else:
        raise SystemExit("Expected a fixed native acceptance scenario")
