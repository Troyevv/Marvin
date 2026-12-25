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
from .native_file_snapshot import NativeFileSnapshot, SnapshotChanged
from .native_directory_scan import NativeUnavailable, require_ordinary_token
from .scan_admission import Admission
from .snapshot_publication import expire_summary, page_totals, summary_page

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
    ordinary: bool = False  # Only the Jobs owner may attest an ordinary open.
    requested_epoch: int | None = None
    local_requested: bool = False
    completed: float | None = None
    accessed: float = field(default_factory=time.monotonic)
    requests: dict = field(default_factory=dict)
    pins: int = 0
    first_ranking: float | None = None
    publication_seconds: float | None = None
    stop_reason: str | None = None
    publication_lock: object = field(default_factory=threading.Lock)
    cursors: dict = field(default_factory=dict)
    summary_job: object = None


class FileAnalytics:
    TARGET_BYTES = 1024**3
    RETAINED = 2
    IDLE_SECONDS = 30 * 60

    def __init__(self, files, *, native_factory=NativeFileSnapshot, guard_factory=None):
        self.files, self.module, self.jobs = files, files.module, files.jobs
        self.scope = files.scope
        self.native_factory, self.guard_factory = native_factory, guard_factory
        self.snapshots = {}
        self.growth_baseline = None
        self.requests = {}
        self.pending = {}
        self.lock = threading.RLock()
        self.submit_lock = asyncio.Lock()
        self.activity = Admission()
        self.changed = asyncio.Event()
        self.stopping = False
        self.local_admin = None
        self.completed_callback = None
        self.last_failure = (None, None)  # Only the last local diagnostic survives tree disposal.

        self.jobs.register_handler(KIND, self.execute, inspect=self.inspect,
                                   admit=self.admit, file_analysis=True)

    def _failure(self, identifier, request, stage, code):
        if request["local"]:
            # No exception text, path, object ID or file metadata in logs.
            diagnostic = f"{stage}/{code}"
            self.last_failure = identifier, diagnostic
            logging.getLogger(__name__).warning("File analysis failed [%s]", diagnostic)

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
        _, selection = self.scope.current(selection)
        plan = self.plan(directory, selection, admission, local, force, origin)
        request = plan[0]

        def verify():
            try:
                require_ordinary_token(local_snapshot=request["local"])
            except PermissionError as exc:
                raise ValueError("ordinary_token_required") from exc
            self.authorize(request, work=True)
            with self.scope.metadata_pinned(request["directory"], selection, directory=True, listing=True):
                self.authorize(request, work=True)

        await asyncio.to_thread(verify)
        async with self.submit_lock:
            identifier = await asyncio.to_thread(self.jobs.submit_provider, KIND, "mcp-analysis-" + key,
                                                 plan, lambda: self.authorize(request, work=True), reuse_active=True)
            def attach():
                with self.lock:
                    # An idempotency hit must never rebind a terminal/expired receipt
                    # to a different generation, or interfere with a running owner.
                    job = self.jobs.provider_request(KIND, identifier)
                    if job["state"] != "queued" or job["cancel_requested"] or identifier in self.pending:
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

    def _external_authority(self, plan, snapshot=None):
        self.authorize(plan)
        if plan.get("origin") == "dot":
            self.files.check("dot_proactive", plan["epoch"])
        try:
            require_ordinary_token()
        except PermissionError:
            raise ValueError("snapshot_visibility_unavailable") from None
        if snapshot is not None:
            self.files.check("system_file_metadata", snapshot.epoch)
            if (not snapshot.ordinary or snapshot.selection != plan["selection"]
                    or not inside(plan["directory"], snapshot.directory)):
                raise ValueError("snapshot_visibility_unavailable")

    def external_access(self, identifier, selection):
        """Validate before an idempotency hit and bind cleanup to the scan's exact scope."""
        with self.pin(identifier, selection, completed=True) as (snapshot, plan):
            self._external_authority(plan, snapshot)
            ticket = snapshot.guard.begin()
            if ticket is None:
                raise ValueError("snapshot_visibility_unavailable")
            if getattr(snapshot.native, "historical", False):
                try:
                    node, _ = snapshot.native.resolve(within(plan["directory"], snapshot.directory))
                    snapshot.native.verify(node)
                except OSError:
                    raise ValueError("snapshot_visibility_unavailable") from None
            if not snapshot.guard.end(ticket):
                raise ValueError("snapshot_visibility_unavailable")
            return plan["selection"]

    def _idle_expired(self, snapshot):
        return (time.monotonic() - snapshot.accessed >= self.IDLE_SECONDS
                and not snapshot.pins and self.pending.keys().isdisjoint(snapshot.requests))

    def _live(self, identifier):
        # The monitor is periodic. A late read must not revive an idle tree
        # in the interval before the next monitor pass. Caller holds self.lock.
        snapshot = self.snapshots.get(self.requests.get(identifier))
        if snapshot and self._idle_expired(snapshot) and snapshot.native.status()["state"] in TERMINAL:
            self._drop(snapshot)
            return None
        return snapshot

    def _find(self, request):
        for snapshot in reversed(tuple(self.snapshots.values())):
            if (snapshot.selection != request["selection"] or not inside(request["directory"], snapshot.directory)
                    or snapshot.epoch != self.module.probe.access.generation("system_file_metadata")):
                continue
            try:
                state = snapshot.native.status()["state"]
                visibility = snapshot.guard.check()
            except (OSError, ValueError):
                continue
            if visibility["visibility"] not in {"verified", "partial"}:
                continue
            if not request["local"] and not snapshot.ordinary:
                continue
            if state == "completed" and self._idle_expired(snapshot):
                continue
            # A new immediate MCP scan of this root must not silently return
            # known stale data. Keep navigation into an existing tree cheap.
            if (state == "completed" and not visibility["fresh"] and not request["local"]
                    and request["admission"] == "immediate" and request["directory"] == snapshot.directory):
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
        self.requests[identifier] = snapshot.identifier
        snapshot.requests[identifier] = request["directory"]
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

    def _drop(self, snapshot):
        expire_summary(snapshot, closing=True)
        snapshot.native.close()
        snapshot.guard.close()
        self.snapshots.pop(snapshot.identifier, None)
        for identifier in snapshot.requests:
            self.requests.pop(identifier, None)

    def _discard(self, snapshot):
        with self.lock:
            self._drop(snapshot)

    def expire(self):
        with self.lock:
            for snapshot in tuple(self.snapshots.values()):
                revoked = False
                try:
                    self.files.check("system_file_metadata", snapshot.epoch)
                    self.scope.current(snapshot.selection)
                except ValueError:
                    revoked = True
                if (not revoked and not snapshot.pins and getattr(snapshot.native, "historical", False)
                        and snapshot.native.status()["state"] == "completed"):
                    evidence = snapshot.guard.check()
                    revoked = evidence["visibility"] == "unverified" and evidence["reason"] != "namespace_pending"
                expire_summary(snapshot)
                if not snapshot.pins and (revoked or (
                    snapshot.native.status()["state"] in TERMINAL
                    and self.pending.keys().isdisjoint(snapshot.requests)
                    and (time.monotonic() - snapshot.accessed >= self.IDLE_SECONDS
                         or 0 < self.activity.available < 256 * 1024**2)
                )):
                    self._drop(snapshot)

    def _open(self, identifier, request, abandoned=None):
        with self.lock:
            if abandoned is not None and abandoned.is_set():
                raise ValueError("cancelled")
            self.authorize(request, work=True)
            snapshot = self.snapshots.get(self.requests.get(identifier)) or self._find(request)
            if snapshot:
                self._attach(identifier, request, snapshot)
                return snapshot
            for old in tuple(self.snapshots.values()):
                if isinstance(old.native, NativeFileSnapshot) or getattr(old.native, "historical", False):
                    state = old.native.status()
                    # A sealed volume on another scope needs no traversal slot.
                    # The normal retention and remaining RAM limits below apply.
                    if (state["state"] == "completed" and getattr(old.native, "volume_snapshot", False)
                            and old.selection != request["selection"]):
                        continue
                    paused = state["state"] == "paused" and not state["active_workers"]
                    if old.pins or not (paused or state["state"] in TERMINAL):
                        raise ValueError("analysis_busy")
                    self._drop(old)
            # Eviction is explicit and bounded; no tree is serialized to disk.
            completed = sorted((s for s in self.snapshots.values() if not s.pins and
                                s.native.status()["state"] in TERMINAL), key=lambda s: s.accessed)
            for old in completed:
                if len(self.snapshots) >= self.RETAINED or sum(s.native.status()["memory_bytes"] for s in self.snapshots.values()) > self.TARGET_BYTES // 2:
                    self._drop(old)
            retained = sum(s.native.status()["memory_bytes"] for s in self.snapshots.values())
            if len(self.snapshots) >= self.RETAINED:
                raise ValueError("resource_limit")
            budget = self.activity.budget(retained, self.TARGET_BYTES)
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

            guard = factory(self.scope, request["selection"], directory=request["directory"],
                            invalidate=invalidate, authorize=authority)
            try:
                started = time.monotonic()
                requested = request["admission"] == "immediate"
                options = {}
                if isinstance(guard, SnapshotVisibility) and guard.binding is not None:
                    import win32api
                    if win32api.GetVolumeInformation(guard.binding.root.anchor)[4].upper() == "NTFS":
                        options["protected_roots"] = guard.prepare_historical()
                initial = guard.check()
                if initial["visibility"] == "unverified" and initial.get("reason") != "namespace_pending":
                    raise ValueError("snapshot_visibility_unavailable")
                # historical describes the block reader, not the token that opened it.
                ordinary = True
                try:
                    require_ordinary_token()
                except PermissionError:
                    if not request["local"]:
                        raise ValueError("ordinary_token_required") from None
                    ordinary = False
                created = time.time()
                native = self.native_factory(self.scope, request["selection"], directory=request["directory"],
                                             workers=min(16 if requested and options else 4, os.cpu_count() or 2),
                                             memory_limit_bytes=budget, requested=requested, **options)
                if options:
                    guard.verify_node = native.verify
                    guard.private_reader = native
                if self.stopping or (abandoned is not None and abandoned.is_set()):
                    raise ValueError("cancelled")
                self.authorize(request, work=True)
                snapshot = Snapshot(uuid4().hex, request["selection"], request["directory"],
                                    metadata_epoch, created, native, guard, started=started, ordinary=ordinary)
                self._attach(identifier, request, snapshot)
                self.snapshots[snapshot.identifier] = snapshot
                return snapshot
            except BaseException as exc:
                if native:
                    native.close()
                reason = getattr(guard, "reason", None)
                guard.close()
                if reason:
                    self._failure(identifier, request, "guard", reason)
                elif isinstance(exc, OSError):
                    self._failure(identifier, request, "open", getattr(exc, "winerror", None) or exc.errno or 0)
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

    def _growth(self, snapshot, status, identifier, request):
        """Keep only one comparable root total, never paths or file rows on disk."""
        from datetime import UTC, datetime
        from marvin.core.observations import enqueue
        from .transitions import signal

        if request["directory"] != "." or snapshot.directory != ".":
            return False
        page = self.snapshot_page(snapshot, status, identifier, request, lambda: self.authorize(request),
                                  lambda: False, limit=1)
        summary = page.get("summary")
        if (page["visibility"] != "verified" or not page["fresh"] or not summary
                or not summary["complete"] or summary["partial"] or any(page["coverage"].values())):
            self.growth_baseline = None
            return False
        key = snapshot.selection, snapshot.epoch, self.scope.identity_for(snapshot.selection)
        previous = self.growth_baseline
        size = summary["logical_bytes"]
        self.growth_baseline = key, snapshot.completed, size
        if not previous or previous[0] != key or request.get("origin") == "dot":
            return False
        delta, duration = size - previous[2], snapshot.completed - previous[1]
        if duration <= 0 or delta < max(1024**3, previous[2] // 10):
            return False
        item = signal("system.folder_growth", "snapshot." + snapshot.identifier, datetime.fromtimestamp(snapshot.completed, UTC),
                      dict(scope_id=snapshot.selection, logical_growth_bytes=delta, interval_seconds=duration))

        def save(db):
            self.authorize(request)
            db.execute("BEGIN IMMEDIATE")
            enqueue(db, item)

        self.files.store.run(save)
        return True

    def authorize_growth(self, subject):
        with self.lock:
            snapshot = self.snapshots.get(subject)
            if snapshot is None or snapshot.directory != ".":
                raise ValueError("permission_denied")
            self.files.check("system_file_metadata", snapshot.epoch)
            self.scope.current(snapshot.selection)
            visibility = snapshot.guard.check()
            if visibility["visibility"] != "verified" or not visibility["fresh"]:
                raise ValueError("permission_denied")

    async def execute(self, identifier, plan, progress):
        request = plan[0]
        snapshot = None
        deferred = False
        try:
            self.authorize(request, work=True)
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
                self.authorize(request, work=True)
                status = await asyncio.to_thread(self._status, snapshot)
                visibility = await asyncio.to_thread(snapshot.guard.check)
                if status["state"] == "failed":
                    self._failure(identifier, request, "native", status.get("error", 0))
                    raise ValueError("source_unavailable")
                if visibility["visibility"] == "unverified" and visibility["reason"] != "namespace_pending":
                    self._failure(identifier, request, "guard", visibility["reason"])
                    raise ValueError("snapshot_visibility_unavailable")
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
            await progress(1)
            receipt = dict(request_id=identifier, snapshot_id=snapshot.identifier,
                           state="resource_limit" if snapshot.stop_reason == "memory_pressure" else status["state"], completed_at=snapshot.completed)
            if receipt["state"] == "resource_limit" and getattr(snapshot.native, "historical", False):
                await asyncio.to_thread(self._discard, snapshot)
            if receipt["state"] == "completed" and isinstance(snapshot.native, NativeFileSnapshot):
                try:
                    if await asyncio.to_thread(self._growth, snapshot, status, identifier, request):
                        self.module.changed.set()
                except Exception as exc:
                    self.growth_baseline = None
                    logging.getLogger(__name__).warning("Folder comparison unavailable: %s", type(exc).__name__)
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
                await asyncio.to_thread(snapshot.native.cancel)
                try:
                    while (await asyncio.to_thread(snapshot.native.status))["active_workers"]:
                        await asyncio.sleep(.01)
                    if getattr(snapshot.native, "historical", False):
                        await asyncio.to_thread(self._discard, snapshot)
                except (ValueError, OSError):
                    # Revocation cannot strand workers or block lane teardown.
                    await asyncio.to_thread(self._discard, snapshot)
            raise
        except ProviderDeferred:
            raise
        except BaseException:
            if snapshot:
                await asyncio.to_thread(snapshot.native.cancel)
                await asyncio.to_thread(self._discard, snapshot)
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
            snapshot = self._live(identifier)
            state = self._status(snapshot)["state"] if snapshot else request["state"]
            reason = snapshot.stop_reason if snapshot else None
            if state == "succeeded" and not snapshot:
                state = "resource_limit" if (request.get("result") or {}).get("state") == "resource_limit" else "expired"
            if reason == "memory_pressure":
                state = "resource_limit"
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
                        state="completed" if state == "succeeded" and snapshot else "expired" if state == "succeeded" else state,
                        completed_at=snapshot.completed if snapshot else None)

    @contextmanager
    def pin(self, identifier, selection=None, *, completed=False):
        request, plan = self._request(identifier, selection)
        with self.lock:
            snapshot = self._live(identifier)
            if snapshot is None:
                raise ValueError("snapshot_expired")
            if completed and snapshot.native.status()["state"] != "completed":
                raise ValueError("analysis_incomplete")
            snapshot.pins += 1
            snapshot.accessed = time.monotonic()
        try:
            yield snapshot, plan
            self.authorize(plan)
        finally:
            with self.lock:
                snapshot.pins -= 1
                if (not snapshot.pins and getattr(snapshot.native, "historical", False)
                        and snapshot.guard.visibility == "unverified" and snapshot.completed is not None):
                    self._drop(snapshot)

    @staticmethod
    def _visible_page(snapshot, kind, node, revision, offset, limit, filters, *, external=False, continuation=None):
        # Expose only visible ordinals. Keep the native cursor local, including
        # when all matches in an intermediate page fail current authorization.
        # The caller holds a pin and checks its publication ticket after this.
        if offset and not revision:
            raise ValueError("snapshot_revision_required")
        if type(offset) is not int or not 0 <= offset < 2**64 - 1 or type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("invalid_snapshot_query")
        guard = snapshot.guard
        filtered = any(filters.values())
        # Preserve indexed seeks for unfiltered pages before any access loss.
        # Filtered counts require a checked prefix, even on a direct seek.
        start = 0 if external or filtered or guard.visibility == "partial" else offset
        # A continuation is only a seek hint. Never reuse rows or permission
        # decisions, and never expose the native ordinal to the caller.
        resume = None
        if continuation and offset:
            with snapshot.publication_lock:
                resume = snapshot.cursors.get((continuation, revision, offset))
        deadline = time.monotonic() + 15
        while True:
            cursor, skip = (resume, 0) if resume is not None else (start, offset - start)
            rows = []
            summary = None
            while True:
                if external and time.monotonic() >= deadline:
                    raise ValueError("timeout")
                count = min(256, max(1 if external else 32, limit + 1 - len(rows) + skip))
                raw = snapshot.native.view(kind, node, revision, cursor, count, **filters)
                revision = raw["revision"]
                if summary is None:
                    summary = raw["summary"]
                following = raw["next_offset"]
                ordinals = {row["node_id"]: cursor + i for i, row in enumerate(raw["items"])} if continuation else {}
                checked = guard.revalidate_rows(raw)
                if guard.visibility == "unverified" or checked["revision"] is None:
                    return None
                if start and guard.visibility == "partial":
                    # A denial changed the mapping. Replay from the same RAM
                    # revision without retaining a second index of visible IDs.
                    start = 0
                    break
                batch = checked["items"]
                rows.extend(batch[skip:limit + 1 - len(rows) + skip])
                skip = max(0, skip - len(batch))
                more = len(rows) > limit
                if more or following is None:
                    if more and continuation:
                        with snapshot.publication_lock:
                            if len(snapshot.cursors) >= 32:
                                snapshot.cursors.pop(next(iter(snapshot.cursors)))
                            snapshot.cursors[continuation, revision, offset + limit] = ordinals[rows[limit]["node_id"]]
                    total = raw["total"] if following is None and guard.visibility == "verified" and resume is None else None
                    return dict(items=rows[:limit], total=total, next_offset=offset + limit if more else None,
                                revision=revision, summary=summary)
                if following <= cursor:
                    raise ValueError("invalid_snapshot_page")
                cursor = following

    def _bind_delivery(self, snapshot, identifier, plan, ticket, node, page):
        from marvin.mcp.dependencies import before_publication

        rows = [dict(row) for row in page["items"]]
        revision = page["revision"]

        def verify():
            with self.pin(identifier, plan["selection"]) as (current, _):
                self._external_authority(plan, current)
                if current is not snapshot or not current.guard.end(ticket):
                    raise ValueError("snapshot_visibility_unavailable")
                if getattr(current.native, "historical", False):
                    try:
                        current.native.verify(node)
                        for row in rows:
                            current.native.verify(row["node_id"])
                    except OSError:
                        raise ValueError("snapshot_visibility_unavailable") from None
                else:
                    checked = current.guard.revalidate_rows(dict(items=rows, revision=revision))
                    if len(checked["items"]) != len(rows):
                        raise ValueError("snapshot_visibility_unavailable")
                if (not current.guard.end(ticket) or
                        self.jobs.provider_request(KIND, identifier)["cancel_requested"]):
                    raise ValueError("snapshot_visibility_unavailable")
                self._external_authority(plan, current)

        before_publication(verify)

    def external_report(self, identifier, selection=None, **query):
        """One external path for MCP v3, Dot continuations and compatibility reads."""
        request, plan = self._request(identifier, selection)
        self._external_authority(plan)
        with self.lock:
            snapshot = self._live(identifier)
        if snapshot is None:
            # There is no tree to publish. Do not fall through to a newly
            # attached snapshot or include local diagnostics from report().
            return self._empty_report(identifier, request, plan)
        with self.pin(identifier, selection) as (pinned, plan):
            if snapshot is not pinned:
                raise ValueError("snapshot_expired")
            self._external_authority(plan, snapshot)
            status = self._status(snapshot)

            def cancelled():
                return self.jobs.provider_request(KIND, identifier)["cancel_requested"]

            def authorize():
                self._external_authority(plan, snapshot)
                if cancelled():
                    raise ValueError("cancelled")

            value = self.snapshot_page(snapshot, status, identifier, plan, authorize,
                                       cancelled, external=self._bind_delivery, **query)
            # The opening request is attached first and lives until tree release.
            with self.lock:
                value["snapshot_reused"] = next(iter(snapshot.requests)) != identifier
            if value["state"] == "unverified" or (value["state"] == "completed" and value["visibility"] == "unverified"):
                raise ValueError("snapshot_visibility_unavailable")
            if value["summary"] is None and value["reason"] != "summary_in_progress":
                value["revision"] = 0
            if value["summary"] is None or value["directory"] != snapshot.directory:
                value.update(progress=None, coverage=None, memory=None, timings=None)
            self._external_authority(plan, snapshot)
            return value

    def _empty_report(self, identifier, request, plan):
        pending = request["state"] in {"queued", "running"}
        state = ("deferred" if pending and plan["admission"] == "when_idle"
                 else "expired" if request["state"] == "succeeded" else request["state"])
        if state == "expired" and (request.get("result") or {}).get("state") == "resource_limit":
            state = "resource_limit"
        reason = self.activity.current() if pending else request["error"] or ("snapshot_expired" if state == "expired" else None)
        return dict(schema_version=3, request_id=identifier, snapshot_id=None, state=state,
                    reason=reason, scope_id=plan["selection"], directory=plan["directory"],
                    items=[], summary=None, next_offset=None, revision=0)

    def report(self, identifier, selection=None, *, directory=None, kind="children", revision=0,
               offset=0, limit=50, name_contains="", min_bytes=0, candidates_only=False):
        request, plan = self._request(identifier, selection)
        with self.lock:
            snapshot = self._live(identifier)
            if snapshot is None:
                value = self._empty_report(identifier, request, plan)
                if value["state"] == "failed" and plan["local"] and self.last_failure[0] == identifier:
                    value["diagnostic"] = self.last_failure[1]
                return value
        with self.pin(identifier, selection) as (snapshot, plan):
            def cancelled():
                return request.get("cancel_requested") or self.jobs.provider_request(KIND, identifier).get("cancel_requested")

            return self.snapshot_page(snapshot, self._status(snapshot), identifier, plan,
                                      lambda: self.authorize(plan), cancelled, directory=directory,
                                      kind=kind, revision=revision, offset=offset, limit=limit,
                                      name_contains=name_contains, min_bytes=min_bytes, candidates_only=candidates_only)

    @staticmethod
    def snapshot_page(snapshot, status, identifier, plan, authorize, cancelled, *, directory=None,
                      kind="children", revision=0, offset=0, limit=50, name_contains="", min_bytes=0,
                      candidates_only=False, external=False):
        """One checked page, independent of where the native tree is owned."""
        requested_directory = canonical(directory) if directory is not None else plan["directory"]
        if not inside(requested_directory, plan["directory"]):
            raise ValueError("permission_denied")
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
        result["progress"]["total_entries"] = None
        result["progress"]["mode"] = status["mode"]
        visibility = snapshot.guard.check()
        result.update(fresh=visibility["fresh"], visibility=visibility["visibility"])
        if visibility.get("reason") == "namespace_pending" and status["state"] == "running":
            result.update(reason="namespace_pending", progress=None, coverage=None, revision=0)
            return result
        if visibility["visibility"] not in {"verified", "partial"}:
            result.update(reason=visibility["reason"], state="unverified", progress=None, coverage=None)
            return result
        historical = getattr(snapshot.native, "historical", False)
        if historical and (result["state"] != "completed" or cancelled()):
            if cancelled():
                result["state"] = "cancelled"
            result.update(progress=None, coverage=None, revision=0, visibility="unverified")
            return result
        for attempt in range(2):
            ticket = snapshot.guard.begin()
            if ticket is None:
                continue
            if historical:
                try:
                    snapshot.native.verify(0)
                except OSError:
                    continue
            try:
                node, resolved = snapshot.native.resolve(within(requested_directory, snapshot.directory))
                if kind == "summary":
                    if not external or name_contains or min_bytes or candidates_only:
                        raise ValueError("invalid_argument")
                    if offset and not revision:
                        raise ValueError("snapshot_revision_required")
                    if revision and revision != resolved:
                        raise SnapshotChanged()
                filters = dict(name_contains=name_contains, min_bytes=min_bytes, candidates_only=candidates_only)
                partial_reason = None
                if historical:
                    if node:
                        directory_page = snapshot.native.query("node", node, revision, limit=1)
                        if not snapshot.guard.revalidate_rows(directory_page)["items"]:
                            continue
                    # Volume metadata is already aggregated in the sealed Store.
                    # Only names on this page need live verification. A scoped
                    # folder scan retains its exhaustive publication contract.
                    volume = getattr(snapshot.native, "volume_snapshot", False)
                    if kind == "summary" and volume:
                        if offset:
                            raise ValueError("summary_expired")
                        page = FileAnalytics._visible_page(snapshot, "children", node, resolved, 0, limit,
                                                          dict(folders_only=True), external=True)
                        if page is None:
                            continue
                        page.update(total=None, next_offset=None)
                    elif kind == "summary":
                        page, partial_reason = summary_page(snapshot, identifier, ticket, node,
                                                            resolved, offset, authorize, limit)
                    else:
                        hint = (identifier, ticket, node, kind, name_contains, min_bytes, candidates_only)
                        page = FileAnalytics._visible_page(snapshot, kind, node, revision, offset, limit,
                                                          filters, external=external,
                                                          continuation=hint if external else None)
                        if page is None:
                            continue
                        if external and not volume:
                            partial_reason = page_totals(snapshot, node, page, authorize)
                            if partial_reason and min_bytes and kind != "files":
                                raise ValueError("snapshot_visibility_unavailable")
                    summary = page.pop("summary")
                else:
                    if kind == "summary":
                        if offset:
                            raise ValueError("summary_expired")
                        value = snapshot.native.summary(node, revision)
                        page = dict(items=[], total=None, next_offset=None, revision=value["revision"], summary=value)
                    else:
                        page = snapshot.native.view(kind, node, revision, offset, limit, **filters)
                    if node:
                        directory_page = snapshot.native.query("node", node, page["revision"], limit=1)
                        if not snapshot.guard.revalidate_rows(directory_page)["items"]:
                            continue
                    summary = page.pop("summary")
                    page = snapshot.guard.revalidate_rows(page)
                current = snapshot.native.status()
                if historical and (current["state"] != "completed" or
                                   cancelled()):
                    continue
                publication = snapshot.guard.publication_state(ticket)
                if publication is None:
                    if kind == "summary":
                        raise ValueError("snapshot_visibility_unavailable")
                    continue
                if external:
                    external(snapshot, identifier, plan, ticket, node, page)
                for row in page["items"]:
                    row["path"] = joined(snapshot.directory, row["path"])
                result.update(items=page["items"], revision=page["revision"], next_offset=page["next_offset"],
                              total_matches=page["total"], summary=summary)
                result.update(fresh=publication["fresh"], visibility=publication["visibility"],
                              reason=snapshot.stop_reason or publication["reason"])
                if partial_reason == "summary_in_progress":
                    result.update(reason=partial_reason, visibility="partial", progress=None,
                                  coverage=None, memory=None, timings=None)
                    authorize()
                    return result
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
                if partial_reason:
                    if partial_reason == "row_access_changed":
                        result["fresh"] = False
                    result.update(progress=None, coverage=None, memory=None, timings=None,
                                  visibility="partial", reason=partial_reason, total_matches=None)
                    summary.update(allocated_unique_bytes=None, allocated_unknown_files=None)
                authorize()
                if historical and snapshot.native.status()["state"] != "completed":
                    raise ValueError("snapshot_expired")
                return result
            except SnapshotChanged:
                if revision or attempt:
                    raise
            except OSError as exc:
                if not _file_not_found(exc):
                    raise
                publication = snapshot.guard.publication_state(ticket)
                result.update(reason="directory_not_observed" if publication else "visibility_changed",
                              progress=None, coverage=None,
                              fresh=publication["fresh"] if publication else False,
                              visibility=publication["visibility"] if publication else "unverified")
                return result
        result.update(state="unverified", reason="visibility_changed", progress=None, coverage=None,
                      visibility="unverified", fresh=False)
        return result

    def latest(self, selection, directory="."):
        directory = canonical(directory)
        with self.lock:
            for identifier, request in reversed(tuple(self.pending.items())):
                if request["selection"] == selection and request["directory"] == directory:
                    return identifier
            for identifier in reversed(tuple(self.requests)):
                snapshot = self._live(identifier)
                if snapshot and snapshot.selection == selection and inside(directory, snapshot.directory):
                    # An alias may be narrower than the Store it shares.
                    if inside(directory, snapshot.requests[identifier]):
                        return identifier
        return None

    def candidate(self, identifier, selection, relative, before):
        """Bind a freshly prepared mutation to an observed candidate, not vice versa."""
        with self.pin(identifier, selection, completed=True) as (snapshot, plan):
            path = canonical(relative)
            if not inside(path, plan["directory"]):
                raise ValueError("stale_target")
            ticket = snapshot.guard.begin()
            if ticket is None:
                raise ValueError("stale_target")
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
            if ticket is None:
                raise ValueError("stale_target")
            node, revision = snapshot.native.resolve(within(plan["directory"], snapshot.directory))
            offset = 0
            while True:
                page = snapshot.native.query("files", node, revision, offset, 256, candidates_only=True)
                count = len(page["items"])
                checked = snapshot.guard.revalidate_rows(page)
                if len(checked["items"]) != count or not snapshot.guard.end(ticket):
                    raise ValueError("stale_target")
                for row in checked["items"]:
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
            self._drop(snapshot)

    async def stop(self):
        self.stopping = True
        if self.local_admin:
            await self.local_admin.close()
            self.local_admin = None
        self.changed.set()
        await asyncio.to_thread(self.jobs.cancel_provider, KIND)
        def close():
            with self.lock:
                for snapshot in tuple(self.snapshots.values()):
                    self._drop(snapshot)
                self.pending.clear()
        await asyncio.to_thread(close)
