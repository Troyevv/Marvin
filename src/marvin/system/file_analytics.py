"""One on-demand native RAM snapshot shared by System, the panel and MCP.

Core Jobs persists only the bounded request and its terminal receipt. Traversal,
file records, aggregation and ranking never enter a Python or SQL index.
"""

import asyncio
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import os
import logging
from pathlib import PureWindowsPath
import threading
import time
from uuid import uuid4

from marvin.core.jobs import ProviderDeferred
from .analysis_diagnostics import evidence, failure_code, record
from .native_file_snapshot import NativeFileSnapshot, SnapshotChanged
from .native_directory_scan import NativeUnavailable, require_ordinary_token
from .scan_admission import Admission

KIND = "system_file_analysis"
TERMINAL = {"completed", "cancelled", "resource_limit", "failed"}


def canonical(directory):
    value = directory.replace("/", "\\")
    from .native_file_snapshot import _relative
    return _relative(value)


def inside(child, parent):
    return parent == "." or child == parent or child.startswith(parent + "\\")


def within(child, parent):
    if child == parent:
        return "."
    return child if parent == "." else child[len(parent) + 1:]


def joined(parent, child):
    return child if parent == "." else parent if child == "." else parent + "\\" + child


def _file_not_found(error):
    # An errno-constructed OSError can have winerror=None on Windows.
    native = getattr(error, "winerror", None)
    return (error.errno if native is None else native) == 2


@dataclass
class Snapshot:
    identifier: str
    selection: str
    directory: str
    epoch: int
    created: float
    native: object
    guard: object
    started: float = field(default_factory=time.monotonic)
    requested_epoch: int | None = None
    local_requested: bool = False
    completed: float | None = None
    accessed: float = field(default_factory=time.monotonic)
    requests: set = field(default_factory=set)
    pins: int = 0
    first_ranking: float | None = None
    publication_seconds: float | None = None
    stop_reason: str | None = None
    owner: str | None = None
    origin: str | None = None
    published_revision: int | None = None
    retired: bool = False


class FileAnalytics:
    TARGET_BYTES = 1024**3
    RETAINED = 2
    IDLE_SECONDS = 30 * 60

    def __init__(self, files, *, native_factory=NativeFileSnapshot, guard_factory=None):
        self.files, self.module, self.jobs = files, files.module, files.jobs
        self.scope = files.scope
        self.native_factory, self.guard_factory = native_factory, guard_factory
        self.snapshots = {}
        self.requests = {}
        self.pending = {}
        self.lock = threading.RLock()
        self.submit_lock = asyncio.Lock()
        self.activity = Admission()
        self.changed = asyncio.Event()
        self.stopping = False
        self.completed_callback = None
        self.jobs.register_handler(KIND, self.execute, inspect=self.inspect,
                                   admit=self.admit, file_analysis=True)

    def start(self):
        self.stopping = False

    def inspect(self, plan):
        request = plan[0]
        self.files.check("system_file_metadata")
        self.scope.current(request["selection"])

    def authorize(self, request, *, work=False):
        if self.stopping or request["session"] != self.module.probe.access.session_id:
            raise ValueError("snapshot_expired")
        self.files.check("system_file_metadata", request["epoch"])
        self.scope.current(request["selection"])
        if work:
            self.files.check("jobs", request["epoch"])
            if request.get("origin") == "dot":
                self.files.check("dot_proactive", request["epoch"])
            if request["admission"] == "immediate" and not request["local"]:
                self.files.check("system_file_analysis", request["epoch"])

    def plan(self, directory, selection, admission, local, force, origin):
        grants = ["system_file_metadata", "jobs"]
        if admission == "immediate" and not local:
            grants.append("system_file_analysis")
        if origin == "dot":
            grants.append("dot_proactive")
        return [dict(directory=canonical(directory), selection=selection,
                     epoch=self.module.probe.access.generation(*grants),
                     session=self.module.probe.access.session_id, admission=admission,
                     local=bool(local), force=bool(force), origin=origin)]

    async def submit(self, directory, key, selection=None, *, admission="immediate", local=False, force=False, origin="mcp"):
        if origin not in {"mcp", "dot"} or (origin == "dot" and local):
            raise ValueError("invalid_argument")
        if origin == "dot":
            admission = "when_idle"
        if admission not in ("immediate", "when_idle"):
            raise ValueError("invalid_argument")
        from marvin.mcp.gateway import call_id

        transport = call_id.get()
        source = "panel" if local else origin
        phase = "scope"
        try:
            _, selection = self.scope.current(selection)
            phase = "generation"
            plan = self.plan(directory, selection, admission, local, force, origin)
            request = plan[0]

            def verify():
                nonlocal phase
                phase = "authorize"
                try:
                    require_ordinary_token()
                except PermissionError as exc:
                    raise ValueError("ordinary_token_required") from exc
                self.authorize(request, work=True)
                phase = "pin"
                with self.scope.metadata_pinned(request["directory"], selection, directory=True, listing=True):
                    self.authorize(request, work=True)

            await asyncio.to_thread(verify)
        except (ValueError, OSError) as exc:
            record(phase, failure_code(exc), transport=transport, selection=selection, origin=source,
                   error=evidence(phase, exc), target="root")
            raise
        async with self.submit_lock:
            try:
                identifier = await asyncio.to_thread(self.jobs.submit_provider, KIND, "mcp-analysis-" + key,
                                                     plan, lambda: self.authorize(request, work=True), reuse_active=True)
            except (ValueError, OSError) as exc:
                record("admission", failure_code(exc), transport=transport, selection=selection, origin=source)
                raise
            record("admission", "accepted", transport=transport, selection=selection, origin=source, job=identifier)

            def attach():
                with self.lock:
                    # Core may return an old idempotency key, including failures.
                    # It must never acquire the data of a later successful job.
                    job = self.jobs.provider_request(KIND, identifier)
                    if job["state"] != "queued" or identifier in self.requests:
                        return
                    self.pending[identifier] = request
                    snapshot = self._find(request)
                    if snapshot:
                        self._attach(identifier, request, snapshot)
            await asyncio.to_thread(attach)
            self.changed.set()
            self.jobs.wake.set()
            if hasattr(self.module, "monitor"):
                self.module.monitor.wake.set()
            return identifier

    def _find(self, request):
        for snapshot in reversed(tuple(self.snapshots.values())):
            if (snapshot.retired or snapshot.selection != request["selection"] or not inside(request["directory"], snapshot.directory)
                    or snapshot.epoch != self.module.probe.access.generation("system_file_metadata")):
                continue
            try:
                state = snapshot.native.status()["state"]
                visibility = snapshot.guard.check()
            except (OSError, ValueError):
                continue
            if visibility["visibility"] not in {"verified", "partial"}:
                continue
            if state not in TERMINAL or (state == "completed" and not request["force"]):
                return snapshot
        return None

    def _attach(self, identifier, request, snapshot):
        if request["admission"] == "immediate":
            snapshot.native.set_requested(True)
            snapshot.local_requested = snapshot.local_requested or request["local"]
            if not request["local"]:
                snapshot.requested_epoch = request["epoch"]
        if identifier != snapshot.owner and identifier not in snapshot.requests:
            record("attach", "reused", job=identifier, snapshot=snapshot.identifier,
                   origin="panel" if request["local"] else request["origin"], selection=snapshot.selection)
        self.requests[identifier] = snapshot.identifier
        snapshot.requests.add(identifier)
        snapshot.accessed = time.monotonic()

    def _requested(self, snapshot):
        if snapshot.local_requested:
            return True
        if snapshot.requested_epoch is not None:
            try:
                self.files.check("system_file_analysis", snapshot.requested_epoch)
                return True
            except ValueError:
                snapshot.requested_epoch = None
                snapshot.native.set_requested(False)
        return False

    def admit(self, identifier, plan):
        request = plan[0]
        if request["session"] != self.module.probe.access.session_id:
            return True  # Execute records expiry, without starting a scan.
        if request["admission"] == "immediate":
            return True
        with self.lock:
            snapshot = self.snapshots.get(self.requests.get(identifier))
            if snapshot and (self._requested(snapshot) or snapshot.native.status()["state"] in TERMINAL):
                return True
            if any(r["admission"] == "immediate" for key, r in self.pending.items() if key != identifier):
                return False
        return self.activity.current() is None

    def needs_signals(self):
        with self.lock:
            return bool(self.pending or any(s.native.status()["state"] not in TERMINAL for s in self.snapshots.values()))

    def observe_load(self, hardware):
        """Called by the existing System monitor, never by a Dot polling task."""
        with self.lock:
            pending_ids = tuple(self.pending)
        for identifier in pending_ids:
            request = self.jobs.provider_request(KIND, identifier)
            if request["state"] not in {"queued", "running"}:
                with self.lock:
                    self.pending.pop(identifier, None)
        if self.needs_signals():
            self.activity.sample(hardware)
            if self.activity.available < 128 * 1024**2:
                with self.lock:
                    for snapshot in self.snapshots.values():
                        if snapshot.native.status()["state"] not in TERMINAL:
                            snapshot.stop_reason = "memory_pressure"
                            snapshot.native.cancel()
            loop = getattr(self.module, "loop", None)
            if loop and not loop.is_closed():
                loop.call_soon_threadsafe(self.changed.set)
                loop.call_soon_threadsafe(self.jobs.wake.set)
        self.expire()

    def _transition(self, snapshot, phase, reason, *, status=None, release=None, exc=None):
        # Another guard poll here could consume a different notification.
        if status is None:
            with suppress(Exception):
                status = snapshot.native.status()
        target = None
        if status and status["state"] == "failed" and phase == "worker":
            # Only a failed directory enumeration sets the node error. Never
            # guess a child path or attribute a worker exception to the root.
            with suppress(Exception):
                if snapshot.native.summary()["error"]:
                    target = "root"
                    phase = "enumerate"
        record(phase, reason, job=snapshot.owner, snapshot=snapshot.identifier, target=target,
               selection=snapshot.selection, origin=snapshot.origin, status=status,
               published_revision=snapshot.published_revision, release=release,
               guard=snapshot.guard,
               error=evidence(reason, exc) if exc else None)

    @staticmethod
    def _cleanup(target, method, identifier):
        try:
            getattr(target, method)()
        except Exception as exc:
            record("release", method + "_failed", job=identifier, error=evidence(method, exc))

    def _close(self, snapshot):
        self._cleanup(snapshot.native, "close", snapshot.owner)
        self._cleanup(snapshot.guard, "close", snapshot.owner)
        self.snapshots.pop(snapshot.identifier, None)

    def _drop(self, snapshot, reason, *, phase="release", exc=None, status=None):
        if snapshot.retired:
            return
        self._transition(snapshot, phase, reason, release=reason, exc=exc, status=status)
        snapshot.retired = True
        for identifier in snapshot.requests:
            self.requests.pop(identifier, None)
        if phase != "release" or snapshot.pins:
            self._cleanup(snapshot.native, "cancel", snapshot.owner)
        # A pinned reader must finish its native call and reject publication.
        # Charge the store against the budget until the final pin closes it.
        if not snapshot.pins:
            self._close(snapshot)

    def _discard(self, snapshot, reason, phase, exc, status):
        with self.lock:
            self._drop(snapshot, reason, phase=phase, exc=exc, status=status)

    def expire(self):
        with self.lock:
            for snapshot in tuple(self.snapshots.values()):
                revoked = False
                try:
                    self.files.check("system_file_metadata", snapshot.epoch)
                    self.scope.current(snapshot.selection)
                except ValueError:
                    revoked = True
                if not snapshot.pins and (revoked or (
                    snapshot.native.status()["state"] in TERMINAL
                    and not snapshot.requests.intersection(self.pending)
                    and (time.monotonic() - snapshot.accessed >= self.IDLE_SECONDS
                         or 0 < self.activity.available < 256 * 1024**2)
                )):
                    self._drop(snapshot, "revoked" if revoked else
                               "idle" if time.monotonic() - snapshot.accessed >= self.IDLE_SECONDS else "memory_pressure")

    def _open(self, identifier, request, abandoned=None):
        with self.lock:
            if abandoned is not None and abandoned.is_set():
                raise ValueError("cancelled")
            self.authorize(request, work=True)
            snapshot = self.snapshots.get(self.requests.get(identifier)) or self._find(request)
            if snapshot:
                self._attach(identifier, request, snapshot)
                return snapshot
            # Eviction is explicit and bounded; no tree is serialized to disk.
            completed = sorted((s for s in self.snapshots.values() if not s.pins and
                                s.native.status()["state"] in TERMINAL), key=lambda s: s.accessed)
            for old in completed:
                if len(self.snapshots) >= self.RETAINED or sum(s.native.status()["memory_bytes"] for s in self.snapshots.values()) > self.TARGET_BYTES // 2:
                    self._drop(old, "eviction")
            retained = sum(s.native.status()["memory_bytes"] for s in self.snapshots.values())
            try:
                if len(self.snapshots) >= self.RETAINED:
                    raise ValueError("resource_limit")
                budget = self.activity.budget(retained, self.TARGET_BYTES)
            except ValueError as exc:
                record("open", failure_code(exc), job=identifier, selection=request["selection"],
                       origin="panel" if request["local"] else request["origin"], retained_bytes=retained)
                raise
            from .snapshot_visibility import SnapshotVisibility
            factory = self.guard_factory or SnapshotVisibility
            native = None

            def invalidate(relative):
                if native is None:
                    return False
                try:
                    node, _ = native.resolve(relative)
                    native.hide(node)
                    return True
                except OSError as exc:
                    if _file_not_found(exc):
                        return False
                    raise

            metadata_epoch = self.module.probe.access.generation("system_file_metadata")
            def authority():
                self.files.check("system_file_metadata", metadata_epoch)
                return metadata_epoch

            snapshot_id = uuid4().hex
            origin = "panel" if request["local"] else request["origin"]
            guard = None
            try:
                guard = factory(self.scope, request["selection"], directory=request["directory"],
                                invalidate=invalidate, authorize=authority)
                started = time.monotonic()
                if guard.check()["visibility"] == "unverified":
                    raise ValueError("snapshot_visibility_unavailable")
                requested = request["admission"] == "immediate"
                created = time.time()
                native = self.native_factory(self.scope, request["selection"], directory=request["directory"],
                                             workers=min(4, os.cpu_count() or 2),
                                             memory_limit_bytes=budget, requested=requested)
                if self.stopping or (abandoned is not None and abandoned.is_set()):
                    raise ValueError("cancelled")
                self.authorize(request, work=True)
                snapshot = Snapshot(snapshot_id, request["selection"], request["directory"],
                                    metadata_epoch, created, native, guard, started=started,
                                    owner=identifier, origin=origin)
                self._attach(identifier, request, snapshot)
                self.snapshots[snapshot.identifier] = snapshot
                return snapshot
            except BaseException as exc:
                reason = "unsupported" if isinstance(exc, NativeUnavailable) else failure_code(exc)
                record("open", reason, job=identifier, snapshot=snapshot_id, origin=origin,
                       selection=request["selection"], guard=guard, release="open_failed",
                       error=evidence(reason, exc), target="root")
                if native:
                    self._cleanup(native, "close", identifier)
                if guard is not None:
                    self._cleanup(guard, "close", identifier)
                if isinstance(exc, NativeUnavailable):
                    raise ValueError("unsupported") from exc
                raise

    def _status(self, snapshot):
        status = snapshot.native.status()
        if status["state"] in TERMINAL:
            with self.lock:
                if snapshot.completed is None:
                    # Native elapsed freezes at termination. Use the native-open
                    # wall anchor, never the time of a late read or Core callback.
                    snapshot.completed = snapshot.created + status["elapsed_ns"] / 1e9
        return status

    async def execute(self, identifier, plan, progress):
        request = plan[0]
        snapshot = None
        deferred = False
        status = None
        phase = "authorize"
        try:
            self.authorize(request, work=True)
            phase = "open"
            abandoned = threading.Event()
            opening = asyncio.create_task(asyncio.to_thread(self._open, identifier, request, abandoned))
            try:
                snapshot = await asyncio.shield(opening)
            except asyncio.CancelledError:
                abandoned.set()
                with suppress(ValueError, OSError):
                    snapshot = await opening
                raise
            while True:
                self.changed.clear()
                phase = "authorize"
                self.authorize(request, work=True)
                phase = "worker"
                status = await asyncio.to_thread(self._status, snapshot)
                phase = "guard"
                visibility = await asyncio.to_thread(snapshot.guard.check)
                if visibility["visibility"] == "unverified" and visibility["reason"] != "namespace_pending":
                    raise ValueError("snapshot_visibility_unavailable")
                phase = "worker"
                if status["state"] in TERMINAL:
                    if visibility["visibility"] == "unverified":
                        with suppress(TimeoutError):
                            await asyncio.wait_for(self.changed.wait(), .25)
                        continue
                    break
                with self.lock:
                    requested = self._requested(snapshot)
                    preempt = not requested and any(r["admission"] == "immediate" for key, r in self.pending.items() if key != identifier)
                if not requested and (preempt or self.activity.current() is not None):
                    await asyncio.to_thread(snapshot.native.pause)
                    # The lane is not released until native ancestor handles
                    # and in-flight batches have reached a pause boundary.
                    while (await asyncio.to_thread(snapshot.native.status))["active_workers"]:
                        await asyncio.sleep(.01)
                    deferred = True
                    raise ProviderDeferred()
                if status["state"] == "paused":
                    await asyncio.to_thread(snapshot.native.resume)
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.changed.wait(), .25)
            if status["state"] == "cancelled" and not snapshot.stop_reason:
                raise asyncio.CancelledError()
            if status["state"] == "failed":
                raise ValueError("source_unavailable")
            phase = "publish"
            if status["state"] == "resource_limit" or snapshot.stop_reason:
                self._transition(snapshot, "worker", snapshot.stop_reason or "resource_limit", status=status)
            await progress(1)
            receipt = dict(request_id=identifier, snapshot_id=snapshot.identifier,
                           state="resource_limit" if snapshot.stop_reason == "memory_pressure" else status["state"], completed_at=snapshot.completed)
            if visibility["reason"] == "security_changed":
                self._transition(snapshot, "publish", "security_changed", status=status)
            if self.completed_callback:
                try:
                    await self.completed_callback(identifier, receipt)
                except Exception as exc:
                    # Core's terminal commit wakes the existing event engine,
                    # which reconciles its durable pending delivery by request ID.
                    logging.getLogger(__name__).warning("Analysis completion delivery: %s", type(exc).__name__)
            return receipt
        except asyncio.CancelledError:
            if snapshot:
                try:
                    await asyncio.to_thread(snapshot.native.cancel)
                    while (status := await asyncio.to_thread(snapshot.native.status))["active_workers"]:
                        await asyncio.sleep(.01)
                    visibility = await asyncio.to_thread(snapshot.guard.check)
                    if visibility["visibility"] == "unverified" and visibility["reason"] != "namespace_pending":
                        raise ValueError("snapshot_visibility_unavailable")
                    self._transition(snapshot, "worker", "cancelled", status=status)
                except (ValueError, OSError, RuntimeError) as exc:
                    await asyncio.to_thread(self._discard, snapshot, failure_code(exc), "guard", exc, status)
            raise
        except ProviderDeferred:
            raise
        except BaseException as exc:
            if snapshot:
                await asyncio.to_thread(self._discard, snapshot, failure_code(exc), phase, exc, status)
            elif phase == "authorize":
                record(phase, failure_code(exc), job=identifier, selection=request["selection"],
                       origin="panel" if request["local"] else request["origin"])
            raise
        finally:
            if not deferred:
                with self.lock:
                    self.pending.pop(identifier, None)

    def _request(self, identifier, selection):
        request = self.jobs.provider_request(KIND, identifier)
        plan = request["plan"][0]
        self.authorize(plan)
        if selection and selection != plan["selection"]:
            raise ValueError("permission_denied")
        return request, plan

    def receipt(self, identifier, selection=None):
        request, plan = self._request(identifier, selection)
        with self.lock:
            snapshot = self.snapshots.get(self.requests.get(identifier))
            state = self._status(snapshot)["state"] if snapshot else request["state"]
            reason = snapshot.stop_reason if snapshot else request["error"]
            if state == "succeeded":
                state, reason = "expired", "snapshot_expired"
            if state == "failed" and snapshot:
                reason = "source_unavailable"
            if reason == "memory_pressure" and state in TERMINAL and state != "failed":
                state = "resource_limit"
            if state == "resource_limit" and not reason:
                reason = "resource_limit"
            if state == "queued" and plan["admission"] == "when_idle":
                state, reason = "deferred", self.activity.current()
            return dict(request_id=identifier, snapshot_id=snapshot.identifier if snapshot else None,
                        state=state, scope_id=plan["selection"], directory=plan["directory"], reason=reason)

    def completion_receipt(self, identifier):
        """A durable request may acknowledge expiry without reopening old data."""
        request = self.jobs.provider_request(KIND, identifier)
        plan = request["plan"][0]
        self.files.check("system_file_metadata")
        self.scope.current(plan["selection"])
        if plan["session"] != self.module.probe.access.session_id:
            return dict(request_id=identifier, snapshot_id=None, state="expired", completed_at=None)
        value = self.receipt(identifier)
        state = value["state"]
        if state in {"queued", "deferred", "running", "paused"}:
            return None
        with self.lock:
            snapshot = self.snapshots.get(value["snapshot_id"])
            return dict(request_id=identifier, snapshot_id=snapshot.identifier if snapshot else None,
                        state=state,
                        completed_at=snapshot.completed if snapshot else None)

    @contextmanager
    def pin(self, identifier, selection=None, *, completed=False):
        request, plan = self._request(identifier, selection)
        with self.lock:
            snapshot = self.snapshots.get(self.requests.get(identifier))
            if snapshot is None:
                raise ValueError("snapshot_expired")
            if completed and snapshot.native.status()["state"] != "completed":
                raise ValueError("analysis_incomplete")
            snapshot.pins += 1
            snapshot.accessed = time.monotonic()
        try:
            yield snapshot, plan
            self.authorize(plan)
            with self.lock:
                if snapshot.retired:
                    raise ValueError("snapshot_expired")
        finally:
            with self.lock:
                snapshot.pins -= 1
                if not snapshot.pins and snapshot.retired:
                    self._close(snapshot)
                elif (not snapshot.retired and not snapshot.requests.intersection(self.pending)
                      and snapshot.guard.visibility == "unverified"
                      and snapshot.guard.reason != "namespace_pending"):
                    # The worker has already committed. Revoke this RAM binding
                    # after the rejecting read; the Core receipt remains historical.
                    self._drop(snapshot, "snapshot_visibility_unavailable", phase="publish")

    @staticmethod
    def _withhold(result, state, reason):
        result.update(state=state, reason=reason, progress=None, coverage=None,
                      visibility="unverified", fresh=False)
        return result

    def _blocked_page(self, result, snapshot, status, request):
        if status["state"] == "failed":
            return self._withhold(result, "failed", "source_unavailable")
        if status["active_workers"] and (request["cancel_requested"] or snapshot.stop_reason
                                         or status.get("error") or status["state"] in TERMINAL):
            return self._withhold(result, "running", snapshot.stop_reason or "stopping")
        return None

    @staticmethod
    def _restricted_files(snapshot, node, revision, offset, limit, filters):
        # A match outside this page may no longer be accessible. Verify one
        # extra row in the same ranked query before advertising another page.
        try:
            page = snapshot.native.query("files", node, revision, offset, min(limit + 1, 256), **filters)
        except OSError as exc:
            # Do not expose the unverified match count by probing offsets.
            # Store::query rejects offsets past the end with ERROR_INVALID_PARAMETER.
            if not offset or getattr(exc, "winerror", None) != 87:
                raise
            page = dict(items=[], revision=revision, next_offset=None)
        if len(page["items"]) <= limit and page["next_offset"] is not None:
            # The native byte buffer can fill before the row limit.
            following = snapshot.native.query("files", node, page["revision"], page["next_offset"], 1, **filters)
            if not snapshot.guard.revalidate_rows(following)["items"]:
                return None
        page = snapshot.guard.revalidate_rows(page)
        if len(page["items"]) > limit:
            page["items"].pop()
            page["next_offset"] = offset + limit
        return page

    def report(self, identifier, selection=None, *, local_panel=False, directory=None, kind="children", revision=0,
               offset=0, limit=50, name_contains="", min_bytes=0, candidates_only=False):
        request, plan = self._request(identifier, selection)
        with self.lock:
            snapshot = self.snapshots.get(self.requests.get(identifier))
            if snapshot is None:
                state = ("deferred" if request["state"] == "queued" and plan["admission"] == "when_idle"
                         else "expired" if request["state"] == "succeeded" else request["state"])
                return dict(schema_version=3, request_id=identifier, snapshot_id=None,
                            state=state,
                            reason=self.activity.current() if state == "deferred" else request["error"] or ("snapshot_expired" if state == "expired" else None),
                            scope_id=plan["selection"],
                            directory=plan["directory"], items=[], summary=None, next_offset=None, revision=0)
        with self.pin(identifier, selection) as (snapshot, plan):
            requested_directory = canonical(directory) if directory is not None else plan["directory"]
            if not inside(requested_directory, plan["directory"]):
                raise ValueError("permission_denied")
            status = self._status(snapshot)
            result = dict(schema_version=3, request_id=identifier, snapshot_id=snapshot.identifier,
                          scope_id=plan["selection"], directory=requested_directory,
                          state="resource_limit" if snapshot.stop_reason == "memory_pressure" else status["state"], reason=snapshot.stop_reason, created_at=snapshot.created,
                          completed_at=snapshot.completed, revision=status["revision"],
                          progress={k: status[k] for k in ("entries", "files", "directories", "directories_done", "directories_pending", "active_workers")},
                          coverage={k: status[k] for k in ("inaccessible_directories", "inaccessible_files", "policy_excluded", "reparse_excluded", "changed_entries", "io_errors", "visibility_excluded")},
                          memory={k: status[k] for k in ("memory_bytes", "memory_peak_bytes", "memory_limit_bytes")},
                          timings=dict(first_ranking_seconds=snapshot.first_ranking, traversal_seconds=(status["traversal_ns"] / 1e9 if status["traversal_ns"] else None),
                                       publication_seconds=snapshot.publication_seconds, elapsed_seconds=status["elapsed_ns"] / 1e9),
                          items=[], summary=None, next_offset=None, total_matches=None)
            if blocked := self._blocked_page(result, snapshot, status, request):
                return blocked
            result["progress"]["total_entries"] = None
            result["progress"]["mode"] = status["mode"]
            visibility = snapshot.guard.check()
            result.update(fresh=visibility["fresh"], visibility=visibility["visibility"])
            if visibility["visibility"] not in {"verified", "partial"}:
                return self._withhold(result, "unverified", visibility["reason"])
            for attempt in range(2):
                ticket = snapshot.guard.begin()
                if ticket is None:
                    break
                try:
                    # Reader identity is set only by the internal panel adapter.
                    # A panel-owned job can be read by MCP and vice versa.
                    restricted = not local_panel and snapshot.guard.reason == "security_changed"
                    if restricted and kind != "files":
                        # Both sorting and individual directory entries expose totals.
                        if snapshot.guard.publication_state(ticket) is None:
                            continue
                        return self._withhold(result, result["state"], "security_changed")
                    node, _ = snapshot.native.resolve(within(requested_directory, snapshot.directory))
                    filters = dict(name_contains=name_contains, min_bytes=min_bytes, candidates_only=candidates_only)
                    if restricted:
                        page = self._restricted_files(snapshot, node, revision, offset, limit, filters)
                        if page is None:
                            continue
                    else:
                        page = snapshot.native.view(kind, node, revision, offset, limit, **filters)
                        summary = page.pop("summary")
                    if node:
                        directory_page = snapshot.native.query("node", node, page["revision"], limit=1)
                        if not snapshot.guard.revalidate_rows(directory_page)["items"]:
                            continue
                    if not restricted:
                        page = snapshot.guard.revalidate_rows(page)
                    current = snapshot.native.status()
                    publication = snapshot.guard.publication_state(ticket)
                    if blocked := self._blocked_page(result, snapshot, current, request):
                        return blocked
                    if publication is None:
                        continue
                    if not local_panel and publication["reason"] == "security_changed" and not restricted:
                        continue
                    for row in page["items"]:
                        row["path"] = joined(snapshot.directory, row["path"])
                    if restricted:
                        result.update(items=page["items"], revision=page["revision"], next_offset=page["next_offset"],
                                      fresh=False, visibility="partial", reason="security_changed",
                                      progress=None, coverage=None)
                        return result
                    result.update(items=page["items"], revision=page["revision"], next_offset=page["next_offset"],
                                  total_matches=page["total"], summary=summary)
                    result.update(fresh=publication["fresh"], visibility=publication["visibility"],
                                  reason=snapshot.stop_reason or publication["reason"])
                    if result["state"] in {"cancelled", "resource_limit"}:
                        summary.update(partial=True, complete=False)
                        if result["state"] == "resource_limit":
                            result["reason"] = snapshot.stop_reason or "resource_limit"
                    if snapshot.first_ranking is None and (status["state"] == "completed" or (
                        current["files"] >= 1024 and sum(row["directory"] and row["logical_bytes"] > 0 for row in page["items"]) >= 2
                    )):
                        snapshot.first_ranking = time.monotonic() - snapshot.started
                        result["timings"]["first_ranking_seconds"] = snapshot.first_ranking
                    if status["state"] == "completed" and snapshot.publication_seconds is None:
                        snapshot.publication_seconds = time.monotonic() - snapshot.started
                    result["timings"]["publication_seconds"] = snapshot.publication_seconds
                    for key in result["coverage"]:
                        result["coverage"][key] = current[key]
                    for key in ("entries", "files", "directories"):
                        result["progress"][key] = current[key]
                    result["progress"]["revision"] = current["revision"]
                    same_root_revision = node == 0 and current["revision"] == page["revision"]
                    summary.update(size_model="logical_per_entry", allocation_model="per_entry",
                                   allocated_unique_bytes=current["allocated_unique_bytes"] if same_root_revision else None,
                                   allocated_unknown_files=current["allocated_unknown_files"] if same_root_revision else None)
                    self.authorize(plan)
                    with self.lock:
                        snapshot.published_revision = page["revision"]
                    return result
                except SnapshotChanged:
                    if revision or attempt:
                        raise
                except OSError as exc:
                    if not _file_not_found(exc):
                        raise
                    publication = snapshot.guard.publication_state(ticket)
                    if publication is None:
                        break
                    result.update(reason="directory_not_observed", progress=None, coverage=None,
                                  fresh=publication["fresh"], visibility=publication["visibility"])
                    return result
            final = snapshot.guard.check()
            reason = final["reason"] if final["visibility"] == "unverified" else "visibility_changed"
            return self._withhold(result, "unverified", reason)

    def latest(self, selection, directory="."):
        with self.lock:
            for identifier, request in reversed(tuple(self.pending.items())):
                if request["selection"] == selection and request["directory"] == canonical(directory):
                    return identifier
            for identifier in reversed(tuple(self.requests)):
                snapshot = self.snapshots.get(self.requests[identifier])
                if snapshot and snapshot.selection == selection and inside(canonical(directory), snapshot.directory):
                    return identifier
        return None

    def candidate(self, identifier, selection, relative, before):
        """Bind a freshly prepared mutation to an observed candidate, not vice versa."""
        with self.pin(identifier, selection, completed=True) as (snapshot, plan):
            path = canonical(relative)
            if not inside(path, plan["directory"]):
                raise ValueError("stale_target")
            ticket = snapshot.guard.begin()
            node, revision = snapshot.native.resolve(within(path, snapshot.directory))
            page = snapshot.native.query("node", node, revision, limit=1)
            page = snapshot.guard.revalidate_rows(page)
            if not page["items"] or not snapshot.guard.end(ticket):
                raise ValueError("stale_target")
            row = page["items"][0]
            if (not row["temporary_candidate"] or row["directory"] or row["logical_bytes"] != before.size
                    or row["modified_ns"] != before.modified_ns
                    or int(row["file_id"]) & ((1 << 64) - 1) != before.inode):
                raise ValueError("stale_target")
            return row

    def candidate_rows(self, identifier, selection, epoch):
        """Stream only the selected immutable cleanup manifest into Operations."""
        from .file_scope import file_info, temp_provider
        with self.pin(identifier, selection, completed=True) as (snapshot, plan):
            ticket = snapshot.guard.begin()
            node, revision = snapshot.native.resolve(within(plan["directory"], snapshot.directory))
            offset = 0
            while True:
                page = snapshot.native.query("files", node, revision, offset, 256, candidates_only=True)
                if snapshot.guard.reason == "security_changed":
                    checked = snapshot.guard.revalidate_rows(page)
                    if len(checked["items"]) != len(page["items"]) or not snapshot.guard.end(ticket):
                        raise ValueError("stale_target")
                for row in page["items"]:
                    self.files.check("system_file_changes", epoch)
                    self.files.check("system_file_metadata", epoch)
                    path = joined(snapshot.directory, row["path"])
                    with self.scope.pinned(path, selection) as actual:
                        current = file_info(actual)
                        if (current.size != row["logical_bytes"] or current.modified_ns != row["modified_ns"]
                                or current.inode != int(row["file_id"]) & ((1 << 64) - 1)):
                            raise ValueError("stale_target")
                        provider = temp_provider(actual, current.modified_ns / 1e9, time.time())
                        if not provider:
                            raise ValueError("stale_target")
                        yield path, current.size, provider, current.model_dump_json(), None
                if not snapshot.guard.end(ticket):
                    raise ValueError("stale_target")
                if page["next_offset"] is None:
                    break
                offset = page["next_offset"]

    async def cancel(self, identifier, selection=None):
        # Record cancellation before waiting for a slow native open to release
        # the snapshot lock. Core Jobs can then abandon that unpublished session.
        await asyncio.to_thread(self._request, identifier, selection)
        await asyncio.to_thread(self.jobs.cancel, identifier, False, lambda: self.files.check("jobs"))
        def targets():
            with self.lock:
                snapshot = self.snapshots.get(self.requests.get(identifier))
                identifiers = tuple(snapshot.requests) if snapshot else (identifier,)
                for related in identifiers:
                    self.pending.pop(related, None)
                return snapshot, identifiers
        snapshot, identifiers = await asyncio.to_thread(targets)
        for related in identifiers:
            if related != identifier:
                await asyncio.to_thread(self.jobs.cancel, related, False, lambda: self.files.check("jobs"))
        if snapshot:
            await asyncio.to_thread(snapshot.native.cancel)
        self.changed.set()
        self.jobs.wake.set()

    def release(self, identifier, selection=None):
        self._request(identifier, selection)
        with self.lock:
            snapshot = self.snapshots.get(self.requests.get(identifier))
            if snapshot is None:
                return
            if snapshot.pins or snapshot.native.status()["state"] not in TERMINAL:
                raise ValueError("analysis_busy")
            self._drop(snapshot, "explicit")

    async def stop(self):
        self.stopping = True
        self.changed.set()
        await asyncio.to_thread(self.jobs.cancel_provider, KIND)
        def close():
            with self.lock:
                for snapshot in tuple(self.snapshots.values()):
                    self._drop(snapshot, "shutdown")
                self.pending.clear()
        await asyncio.to_thread(close)
