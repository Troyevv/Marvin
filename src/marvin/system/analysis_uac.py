"""One panel, one approved NTFS root, one in-memory tree owned by the UAC child."""

import asyncio
from concurrent.futures import Future
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import re
import secrets
import sys
import threading
import time
from uuid import uuid4

from marvin.core import ipc
from marvin.core.elevation import wait_for_launch
from . import command_uac as uac
from .file_analytics import FileAnalytics, Snapshot, TERMINAL
from .file_scope import FileScope
from .native_directory_scan import require_ordinary_token
from .native_file_snapshot import NativeFileSnapshot, SnapshotChanged
from .snapshot_visibility import SnapshotVisibility


def _empty(cmd, state):
    return dict(schema_version=3, scope_id=cmd.scope_id, directory=cmd.directory, state=state,
                items=[], summary=None, next_offset=None, elevated=True)


async def local_view(files, cmd, windows):
    # Only Management.dispatch can supply the live panel, never a Jobs plan.
    if not windows.is_alive() or not secrets.compare_digest(windows.panel_token, cmd.panel_token):
        raise ValueError("permission_denied")
    analysis = files.analysis
    session = analysis.local_admin
    if cmd.action == "analyze":
        if cmd.directory != "." or cmd.request_id or session and not session.task.done():
            raise ValueError("analysis_busy")
        session = Session(files, cmd, windows)
        analysis.local_admin = session
        return dict(_empty(cmd, "running"), request_id=session.identifier, prompting=True)
    if not session or session.identifier != cmd.request_id or session.selection != cmd.scope_id:
        raise ValueError("snapshot_expired")
    if cmd.action in {"cancel", "release"}:
        await session.close()
        if analysis.local_admin is session:
            analysis.local_admin = None
        return _empty(cmd, "cancelled" if cmd.action == "cancel" else "empty")
    page = await session.read(cmd)
    if page.get("state") == "completed":
        page["volume_space"] = await asyncio.to_thread(files.volume_space, session.selection)
    session.check()
    return page


class Session:
    def __init__(self, files, cmd, windows):
        self.files, self.windows, self.owner = files, windows, cmd.panel_token
        self.selection, self.identifier = cmd.scope_id, cmd.key
        self.plan = files.analysis.plan(".", self.selection, "immediate", True, True, "panel")[0]
        self.policy = files.scope.private_roots.generation
        self.stop = threading.Event()
        self.pages = queue.Queue(maxsize=1)
        self.ready = threading.Event()
        self.check()
        self.task = asyncio.create_task(asyncio.to_thread(self._host))

    def check(self):
        if (self.stop.is_set() or not self.windows.is_alive()
                or not secrets.compare_digest(self.owner, self.windows.panel_token)
                or self.policy != self.files.scope.private_roots.generation):
            raise ValueError("snapshot_expired")
        self.files.analysis.authorize(self.plan, work=True)

    async def close(self):
        self.stop.set()
        if await asyncio.shield(self.task) == "analysis_shutdown":
            raise ValueError("analysis_shutdown")

    async def read(self, cmd):
        if self.task.done():
            raise ValueError(self.task.result())
        self.check()
        if not self.ready.is_set():
            return dict(_empty(cmd, "running"), request_id=self.identifier, prompting=True)
        future = Future()
        try:
            self.pages.put_nowait((cmd, future))
        except queue.Full as exc:
            raise ValueError("analysis_busy") from exc
        answer = asyncio.wrap_future(future)
        await asyncio.wait((answer, self.task), return_when=asyncio.FIRST_COMPLETED)
        if not answer.done():
            raise ValueError(self.task.result())
        return answer.result()

    def _host(self):
        try:
            require_ordinary_token()
            scope = self.files.scope
            with scope.metadata_pinned(".", self.selection, directory=True, listing=True) as root:
                import win32api
                if win32api.GetVolumeInformation(root.anchor)[4].upper() != "NTFS":
                    return "unsupported"
                wire = json.dumps(dict(
                    profile=str(self.files.jobs.profile), root=str(root),
                    selection=self.selection, identifier=self.identifier,
                    identity=scope.identity_for(self.selection), volume=scope.volumes.get(self.selection),
                    private=sorted(map(str, scope.private_roots)), expires=int(time.time()) + 120,
                )).encode()
            self._exchange(wire)
        except ValueError as exc:
            if str(exc) in {"busy", "uac_cancelled", "snapshot_expired", "permission_denied",
                            "snapshot_visibility_unavailable", "resource_limit", "unsupported"}:
                return str(exc)
        except PermissionError:
            return "permission_denied"
        except TimeoutError as exc:
            return "analysis_shutdown" if str(exc) == "analysis_shutdown" else "source_unavailable"
        except Exception:
            # No privileged names, OS messages, paths or query text in diagnostics.
            return "source_unavailable"
        return "snapshot_expired"

    def _exchange(self, wire):
        import win32event
        import win32process

        if len(wire) > ipc.LIMIT:
            raise ValueError("resource_limit")
        with closing(uac._token()) as token:
            sid, session = uac._identity(token)
        name = uuid4().hex
        exe = Path(sys.executable).with_name("pythonw.exe")
        args = ["-I", "-m", "marvin.system.analysis_uac", name, str(os.getpid()),
                sid, str(session), sha256(wire).hexdigest()]
        self.check()
        with closing(wait_for_launch(lambda: uac._runas(exe, args), self.check)) as process:
            try:
                with uac._channel(name, win32process.GetProcessId(process), server=True, check=self.check) as pipe:
                    if not pipe.poll(5) or pipe.recv_bytes(1) != b"R":
                        raise PermissionError
                    self.check()
                    pipe.send_bytes(wire)
                    self._serve(pipe)
            finally:
                # The worker treats EOF as cancellation and joins native threads.
                if win32event.WaitForSingleObject(process, 5000) == win32event.WAIT_TIMEOUT:
                    raise TimeoutError("analysis_shutdown")

    def _serve(self, pipe):
        def receive():
            deadline = time.monotonic() + 10
            while not pipe.poll(.15):
                self.check()
                if time.monotonic() >= deadline:
                    raise TimeoutError
            result = json.loads(pipe.recv_bytes(ipc.REPLY_LIMIT))
            self.check()
            return result

        status = receive()
        if status != "ready":
            raise ValueError(status)
        self.ready.set()
        while True:
            self.check()
            try:
                cmd, reply = self.pages.get(timeout=.25)
            except queue.Empty:
                if pipe.poll():
                    return
                continue
            self.check()
            page = ipc.AnalysisPage(**cmd.model_dump(include=set(ipc.AnalysisPage.model_fields)))
            pipe.send_bytes(page.model_dump_json().encode())
            result = receive()
            if not isinstance(result, dict):
                raise ValueError("snapshot_visibility_unavailable")
            if "error" in result:
                reply.set_exception(ValueError(result["error"]))
            else:
                reply.set_result(result)


def _worker(pipe, digest):
    import win32api

    pipe.send_bytes(b"R")
    if not pipe.poll(5):
        return
    wire = pipe.recv_bytes(ipc.LIMIT)
    if not secrets.compare_digest(sha256(wire).hexdigest(), digest):
        raise PermissionError
    plan = json.loads(wire)
    if not time.time() < plan["expires"] <= time.time() + 120:
        raise PermissionError
    scope = FileScope(plan["profile"])  # Never persist selections or load a profile DB.
    for path in plan["private"]:
        scope.private_roots.add(Path(path))
    token = scope.select(plan["root"])
    if (list(scope.identity_for(token)) != plan["identity"] or scope.volumes.get(token) != plan["volume"]
            or win32api.GetVolumeInformation(Path(plan["root"]).anchor)[4].upper() != "NTFS"):
        raise PermissionError
    with closing(SnapshotVisibility(scope, token)) as guard:
        if not guard.binding:
            raise ValueError("snapshot_visibility_unavailable")
        roots = guard.prepare_historical()
        from .scan_admission import Admission
        with NativeFileSnapshot(scope, token, workers=min(16, os.cpu_count() or 2), protected_roots=roots,
                                memory_limit_bytes=Admission.budget()) as native:
            guard.verify_node, guard.private_reader = native.verify, native
            snapshot = Snapshot(uuid4().hex, plan["selection"], ".", 0, time.time(), native, guard)
            pipe.send_bytes(b'"ready"')
            while True:
                # Only reads on this tree. No reopen, path mutation, file contents or commands.
                page = ipc.AnalysisPage.model_validate_json(pipe.recv_bytes(ipc.LIMIT))
                try:
                    value = _page(snapshot, plan, page)
                except SnapshotChanged:
                    value = dict(error="snapshot_revision_changed")
                except (OSError, ValueError):
                    value = dict(error="snapshot_visibility_unavailable")
                out = json.dumps(value, ensure_ascii=False).encode()
                if len(out) > ipc.REPLY_LIMIT:
                    out = b'{"error":"size_limit"}'
                pipe.send_bytes(out)


def _page(snapshot, plan, page):
    status = snapshot.native.status()
    if status["state"] in TERMINAL and snapshot.completed is None:
        snapshot.completed = snapshot.created + status["elapsed_ns"] / 1e9
    result = FileAnalytics.snapshot_page(
        snapshot, status, plan["identifier"], dict(directory=".", selection=plan["selection"]),
        lambda: None, lambda: False, directory=page.directory, kind=page.view,
        revision=page.revision, offset=page.offset, name_contains=page.query, candidates_only=page.candidates)
    if status["state"] == "failed":
        result["diagnostic"] = f"native/{status['error']}"
    if result["state"] == "running":
        result["progress"] = {name: status[name] for name in ("entries", "files", "directories", "directories_done",
                                                               "directories_pending", "active_workers")}
    result["elevated"] = True
    return result


def _main(name, parent, sid, session, digest):
    if not re.fullmatch("[a-f0-9]{32}", name) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError
    with uac._channel(name, int(parent), server=False, check=lambda: None) as pipe:
        with closing(uac._token()) as token:
            if uac._identity(token) != (sid, int(session)):
                pipe.send_bytes(b"D")
                return
        uac.require_admin()
        try:
            _worker(pipe, digest)
        except (EOFError, BrokenPipeError):
            return
        except (OSError, ValueError):
            pipe.send_bytes(b'"snapshot_visibility_unavailable"')


if __name__ == "__main__":
    _main(*sys.argv[1:])
