"""Incremental, read-only analytics for independently granted directories."""

import asyncio
import errno
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections import deque
from contextlib import closing, suppress
from itertools import count
from pathlib import Path

import pysqlite3 as sql

from . import index_store as store
from . import ntfs_journal as usn
from .directory_metadata import link_sizes, records
from .directory_watch import DirectoryWatch
from .directory_pipeline import DirectoryLeases, DirectoryPipeline, Ticket, set_writer_background
from .directory_analytics import DirectoryAnalytics
from .index_activity import IndexActivity
from .native_directory_scan import require_ordinary_token
from .index_status import OrdinaryScan, snapshot
from .index_visibility import growth_witnesses_visible, redact_unreadable_paths, volume_reading, volume_still_authorized

COVERAGE_RETRY_SECONDS = 30
GROWTH_WINDOW = 300
GROWTH_THRESHOLD = 512 * 1024**2
RATE_WINDOW_SECONDS = 5


def failure(exc):
    """Only stable operation categories and numeric codes may leave the worker."""
    if isinstance(exc, sql.DatabaseError):
        code = getattr(exc, "sqlite_errorcode", None)
        primary = (code or 0) & 255
        return (
            "error",
            {5: "sqlite_busy", 6: "sqlite_busy", 13: "sqlite_full"}.get(
                primary, "sqlite_error"
            ),
            code,
        )
    code = getattr(exc, "winerror", None)
    if code is None:
        code = getattr(exc, "errno", None)
    if str(exc) == "ordinary_token_required":
        return "unavailable", "ordinary_token_required", code
    if isinstance(exc, PermissionError) or str(exc) == "permission_denied":
        return "unavailable", "access_denied", code
    if str(exc) == "stale_target":
        return "unavailable", "stale_volume", code
    if isinstance(exc, FileNotFoundError) or (
        getattr(exc, "winerror", None) in (3, 15, 21, 55, 1167)
        or getattr(exc, "errno", None) in (errno.ENODEV, errno.ENXIO)
    ):
        return "unavailable", "volume_offline", code
    if str(exc) in ("source_unavailable", "incompatible_file_index"):
        return "error", str(exc), code
    return (
        "error",
        "filesystem_error" if isinstance(exc, OSError) else "index_worker_error",
        code,
    )


class FileIndex:
    def __init__(self, module):
        self.module = module
        self.activity = IndexActivity(module)
        self.analytics = DirectoryAnalytics()
        self.ticket_ids = count(1)
        self.leases = DirectoryLeases()
        self.pipeline_db = None
        self.native_unsupported = set()
        self.waiting_pages = set()
        self.next_slice = {}
        self.final_poll = set()
        self.requested_check = {}
        self.checking_cache = set()
        self.verification_requests = set()
        self.scope = module.files.scope
        self.path = module.jobs.profile / "file-index.sqlite"
        self.thread = None
        self.wake = threading.Event()
        self.sleeping = threading.Event()
        self.stopping = threading.Event()
        self.database_ready = threading.Event()
        self.commands = deque(maxlen=256)
        self.lock = threading.Lock()
        self.opened = {}
        self.readers = {}
        self.validated = {}
        self.checked = {}
        self.latest = {}
        self.trended = {}
        self.growth_windows = {}
        self.growth_alerts = {}
        self.growth_publications = {}
        self.error = None
        self.repaired = False
        self.failures = {}
        self.retry = {}
        self.operations = {}
        self.rate_windows = {}
        self.completed = {}
        self.coverage_retry = {}
        self.lifecycle_lock = threading.Lock()
        self.publication_lock = threading.Lock()
        self.admission = {}
        self.authority_watches = {}
        self.certifications = {}
        self.coverage_attempted = {}
        self.coverage_changed = set()
        self.coverage_staged = {}
        self.notice_backlog = set()
        self.proof_recovery = {}

    def start(self):
        with self.lifecycle_lock:
            if not self.thread or not self.thread.is_alive():
                self.stopping.clear()
                self.thread = threading.Thread(
                    target=self.run, name="system-file-index", daemon=True
                )
                self.thread.start()

    async def stop(self):
        with self.lifecycle_lock:
            thread = self.thread
            if thread:
                self.stopping.set()
                self.wake.set()
        if thread:
            await asyncio.to_thread(thread.join)
            with self.lifecycle_lock:
                if self.thread is thread:
                    self.thread = None

    def permit(self, token, epoch=None):
        if self.stopping.is_set() or self.module.state != "running":
            raise ValueError("source_unavailable")
        try:
            require_ordinary_token()
        except PermissionError as exc:
            raise ValueError("ordinary_token_required") from exc
        self.scope.current(token)
        access = self.module.probe.access
        if epoch is None:
            return access.generation("system_file_metadata")
        return access.require("system_file_metadata", epoch)

    def writer_permit(self, token, epoch=None):
        with self.activity.measure(token, "grant"):
            return self.permit(token, epoch)

    def report(self, token, hours):
        report_started = self.activity.clock()
        epoch = self.permit(token)
        result = {"state": "waiting"}
        deadline = time.monotonic() + 0.2
        verified_hints = set()
        verified_folder_hints = set()
        timing = {}
        volume = None
        try:
            with self.scope.pinned_listing(".", token) as (root, handle):
                if handle is None:
                    # Probe POSIX list access without fetching any entries.
                    with os.scandir(root):
                        pass
                volume = volume_reading(self.scope, token, root, self.module.probe.access)
                if problem := self.error:
                    result.update(problem)
                else:
                    ready = self.database_ready.is_set()
                    failed = self.failures.get(token)
                    if ready:
                        if failed or self.validated.get(token) != epoch:
                            result = store.status(self.path, token)
                            # Stored counters alone cannot establish that every
                            # constituent is still visible after an ACL change.
                            for key in ("file_count", "directory_count", "logical_bytes"):
                                result.pop(key, None)
                            if failed and not result.get("paused"):
                                result.update(failed)
                            elif result["state"] in ("ready", "partial"):
                                result.update(state="indexing", stage="attach")
                        else:
                            result = store.report(self.path, token, hours, volume_root=root == root.parent)
                    if (ready and not failed and not result.get("paused")
                            and result["state"] in ("waiting", "indexing", "partial", "ready")):
                        result = redact_unreadable_paths(
                            self.scope, token, result, self.analytics.candidates(token, epoch),
                            verified_hints=verified_hints, folder_hints=self.analytics.folder_candidates(token, epoch),
                            verified_folder_hints=verified_folder_hints, timing=timing, deadline=deadline,
                            live_evidence=self.analytics.evidence(token, epoch), epoch=epoch,
                            certification=self.certifications.get(token),
                        )
        except (ValueError, OSError, sql.DatabaseError) as exc:
            if not isinstance(exc, sql.DatabaseError):
                volume = None
            # A disconnected mount can still have a pause intent and last success.
            # Read only the status row for diagnostics, then suppress size estimates.
            if self.database_ready.is_set() and not isinstance(exc, sql.DatabaseError):
                with suppress(sql.DatabaseError):
                    result = store.status(self.path, token)
            for key in (
                "_aggregate_manifest",
                "_aggregate_fence",
                "_history_proofs",
                "_candidates",
                "_folder_candidates",
                "verified_folders",
                "live_folders",
                "preliminary",
                "files",
                "temporary_files",
                "folders",
                "growth",
                "categories",
                "physical",
                "history",
                "latest",
                "file_count",
                "directory_count",
                "logical_bytes",
                "work",
            ):
                result.pop(key, None)
            if not result.get("paused"):
                state, reason, code = failure(exc)
                result.update(
                    state=state,
                    error=reason,
                    reason=reason,
                    system_code=code,
                    stage="open_index"
                    if isinstance(exc, sql.DatabaseError)
                    else "attach",
                )
        if result.get("paused") or result.get("state") in ("paused", "error", "unavailable"):
            for key in ("file_count", "directory_count", "logical_bytes", "physical", "categories", "folders",
                        "growth", "history", "latest"):
                result.pop(key, None)
        for key in ("_aggregate_fence", "_aggregate_manifest", "_history_proofs", "_candidates", "_folder_candidates"):
            result.pop(key, None)
        if volume is not None:
            ticket, guid, usage = volume
            result["volume_space"] = usage
        retry = self.retry.get(token)
        if retry and not result.get("paused"):
            result["retry_at"] = time.time() + max(0, retry[1] - time.monotonic())
        result["entries_per_second"] = (
            self.current_rate(token, result.get("processed"))
            if result["state"] == "indexing" and self.validated.get(token) == epoch else None
        )
        data = snapshot(dict(result, rebuilt_after_damage=self.repaired))
        if volume is not None and not volume_still_authorized(
            self.scope, token, ticket, guid, self.module.probe.access
        ):
            data["volume_space"] = None
        with self.publication_lock:
            self.permit(token, epoch)
            self.activity.report_cost(token, self.activity.clock() - report_started)
            self.activity.observe_report(token, data)
            data["ordinary"] = OrdinaryScan.model_validate(self.activity.snapshot(token)).model_dump()
        return data

    def current_rate(self, token, processed):
        # Readers use an immutable set of samples from committed transactions.
        # Elapsed wall time includes waiting for Windows, SQLite and other scopes.
        samples = self.rate_windows.get(token, ())
        if processed is None or not samples or samples[0][1] > processed:
            return None
        now = time.monotonic()
        start, initial = samples[0]
        for stamp, count in samples[1:]:
            if stamp > now - RATE_WINDOW_SECONDS or count > processed:
                break
            start, initial = stamp, count
        elapsed = now - start
        return (processed - initial) / elapsed if elapsed >= 0.5 else None

    def record_rate_sample(self, token, processed):
        samples = self.rate_windows.get(token, ())
        # Keep about one point per second plus the latest commit, even during
        # long stretches with no new entries (e.g. reconciling removed nodes).
        if len(samples) >= 2 and samples[-1][0] - samples[-2][0] < 1:
            samples = samples[:-1]
        self.rate_windows[token] = (
            *samples[-(RATE_WINDOW_SECONDS + 1):], (time.monotonic(), processed)
        )

    def command(self, token, action):
        epoch = self.permit(token)
        if action == "analyze":
            with self.lock:
                will_pause = any(item[0] == token and item[2] in ("pause", "cancel") for item in self.commands)
                saved = None
                if self.path.exists() and not will_pause:
                    # A request may arrive while the writer is still migrating V1.
                    # Only these two original columns influence admission.
                    with closing(sql.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
                        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='roots' AND type='table'").fetchone():
                            saved = db.execute("SELECT paused,state FROM roots WHERE scope=?", (token,)).fetchone()
                if will_pause or (saved and saved[0]):
                    raise ValueError("index_paused")
                if not self.activity.requested(token):
                    # SQLite's last state is only a candidate. Sample the live
                    # notification source before calling this a cache hit.
                    self.requested_check[token] = (epoch, bool(saved and saved[1] in ("ready", "partial")))
                self.activity.start(token)
                self.next_slice.pop(token, None)
            self.wake.set()
            return
        with self.lock:
            if len(self.commands) >= self.commands.maxlen:
                raise ValueError("queue_full")
            self.commands.append((token, epoch, action))
        self.wake.set()

    def close_reader(self, token):
        pipeline = self.readers.pop(token, None)
        if pipeline is not None:
            pipeline.close()
        self.leases.release(token)

    def invalidate_coverage(self, token, reason):
        self.certifications.pop(token, None)
        watch = self.authority_watches.pop(token, None)
        if watch is not None:
            from .index_snapshot_visibility import evidence_event
            evidence_event("drop_" + reason)
            watch.close()

    def begin_coverage(self, token, epoch):
        from .index_snapshot_visibility import start_aggregate_watch
        self.invalidate_coverage(token, "new_root")
        if len(self.authority_watches) >= 4:
            self.invalidate_coverage(next(iter(self.authority_watches)), "capacity")
        watch = start_aggregate_watch(self.scope, token, epoch, self.path)
        if watch is not None:
            self.authority_watches[token] = watch
            self.proof_recovery.setdefault(token, True)

    def queue_changes(self, db, token, dirty):
        """A change needs a future listing. A not-yet-started covering ticket is sufficient."""
        if not dirty:
            return
        pipeline = self.readers.get(token)
        active = {task.folder: task.serial for task in pipeline.jobs.values()} if pipeline else {}
        # Query direct requests and their nearest parents by primary key; avoid
        # walking a volume's entire queue or materializing every possible prefix.
        # Keep SQLite's exact spellings even in case-sensitive NTFS directories.
        keys = set(dirty) | {str(Path(folder).parent) for folder in dirty}
        pending = {}
        for name, deep, serial, deep_serial in db.execute(
            """SELECT path,deep,serial,deep_serial FROM pending
               WHERE scope=? AND path IN (SELECT value FROM json_each(?))""", (token, json.dumps(list(keys)))
        ):
            issued = active.get(name)
            # An issued deep ticket whose own page predates this notification
            # only covers the change if another deep pass is already scheduled.
            pending[name] = (issued is None or serial > issued, deep if issued is None else deep_serial > issued)
        deep_roots = {path for path, deep in dirty.items() if deep}
        deep_roots.update(path for path, (_, deep) in pending.items() if deep)
        for path, deep in dirty.items():
            if any(str(parent) in deep_roots for parent in Path(path).parents):
                continue
            future, future_deep = pending.get(path, (False, False))
            if not future or (deep and not future_deep):
                store.queue(db, token, path, deep)

    def coverage_changes(self, db, token):
        from .index_snapshot_visibility import NOTICE_PAGE, evidence_event
        self.notice_backlog.discard(token)
        watch = self.authority_watches.get(token)
        if watch is None:
            return
        try:
            names = watch.changes()
        except (ValueError, OSError) as exc:
            evidence_event("notice_read_error", exc)
            names = None
        if names is None:
            self.invalidate_coverage(token, "notice_source_lost")
            # A true overflow during an initial/explicit full pass invalidates
            # coverage before the loss. Allow one fresh verification anchored
            # to a new watcher, without resetting rows or the USN checkpoint.
            if self.proof_recovery.get(token):
                self.proof_recovery[token] = False
                store.queue(db, token, ".", True)
                evidence_event("retry_full_after_gap")
            elif token not in self.proof_recovery and db.execute(
                "SELECT 1 FROM nodes WHERE scope=? LIMIT 1", (token,)
            ).fetchone() is None:
                # A previously empty scope has no retained subtree to re-read.
                # Anchor its next ordinary root listing before accepting the new
                # names. The same ticket consumes the root's concurrent USN hints.
                self.proof_recovery[token] = False
                self.queue_changes(db, token, {".": True})
                evidence_event("rearm_empty_frontier")
            return
        if len(names) == NOTICE_PAGE:
            # The guard retains any further evidence until another turn. Yield
            # after this bounded transaction and leave the writer frontier open.
            self.notice_backlog.add(token)
        if not names:
            return
        if any(len(Path(name).parts) > 128 for name in names):
            self.invalidate_coverage(token, "notice_depth")
            return
        self.certifications.pop(token, None)
        dirty = {}
        for name in names:
            path = Path(name)
            critical = not isinstance(names, dict) or names[name] is not False
            if path.is_absolute() or path.drive or ".." in path.parts:
                self.invalidate_coverage(token, "notice_path")
                return
            # The original-user notification is only a routing hint. Resolve
            # existing rows inside this scope; new names need their nearest
            # already known parent, never an arbitrary watchdog-supplied path.
            node = db.execute("SELECT directory,fid FROM nodes WHERE scope=? AND path=?",
                              (token, str(path))).fetchone()
            if node is None:
                # A notification may use an alternative spelling. Match the
                # live identity before interpreting it as a new ordinary name.
                try:
                    with self.scope.pinned(str(path), token) as target:
                        identity = str(target.stat(follow_symlinks=False).st_ino)
                    matches = list(store.changed_nodes(db, token, {identity}))
                    for parent, known, directory in matches:
                        dirty.setdefault(parent, False)
                        if directory and critical:
                            dirty[known] = True
                except (OSError, ValueError):
                    # Deleted or unresolvable names cannot establish ACL
                    # continuity. The normal scoped journal still reconciles the
                    # parent; a temporary file must not cause a full-volume crawl.
                    self.invalidate_coverage(token, "unresolved_notice")
            elif node[0]:
                if critical:
                    dirty[str(path)] = True  # ACL inheritance may affect this subtree.
                # Metadata changes are reflected in the parent's listing below.
            else:
                for parent, _, _ in store.changed_nodes(db, token, {node[1]}):
                    dirty.setdefault(parent, False)
            parent = path.parent
            deep = path.name.casefold() in {
                "core.sqlite", "system.sqlite", "settings.json", "instance.json"
            }
            original_parent = parent
            while parent != Path(".") and not db.execute(
                "SELECT 1 FROM nodes WHERE scope=? AND path=? AND directory=1", (token, str(parent))
            ).fetchone():
                parent = parent.parent
            if deep and parent != original_parent:
                self.invalidate_coverage(token, "unknown_parent")
                deep = False
            dirty[str(parent)] = dirty.get(str(parent), False) or deep
        if dirty and (token in self.coverage_attempted or token in self.authority_watches):
            self.coverage_changed.add(token)
        self.queue_changes(db, token, dirty)

    def certify(self, token, row):
        self.proof_recovery.pop(token, None)
        watch = self.authority_watches.get(token)
        if watch is not None:
            if row["state"] != "ready" or row["skipped"] or row["mechanism"] != "usn":
                self.invalidate_coverage(token, "partial")
                return
            fence = dict(journal=row["journal"], position=row["position"], root_generation=row["generation"],
                         processed=row["processed"], updated=row["updated"])
            try:
                proof = watch.certify(fence)
            except (ValueError, OSError):
                proof = None
            if proof is not None:
                self.certifications[token] = proof
            else:
                self.certifications.pop(token, None)

    def detach(self, token):
        self.close_reader(token)
        self.invalidate_coverage(token, "detach")
        self.notice_backlog.discard(token)
        self.proof_recovery.pop(token, None)
        self.analytics.discard(token)
        self.activity.discard(token)
        self.native_unsupported.discard(token)
        self.next_slice.pop(token, None)
        self.final_poll.discard(token)
        self.checking_cache.discard(token)
        self.verification_requests.discard(token)
        with self.lock:
            self.requested_check.pop(token, None)
            self.growth_publications = {key: proof for key, proof in self.growth_publications.items()
                                        if not key.startswith(token + ".")}
        self.waiting_pages.discard(token)
        watch = self.opened.pop(token, None)
        if watch:
            with suppress(OSError, ValueError):
                watch.close()
        self.growth_alerts.pop(token, None)
        self.growth_windows.pop(token, None)
        self.latest.pop(token, None)
        self.trended.pop(token, None)
        self.checked.pop(token, None)
        self.validated.pop(token, None)
        self.rate_windows.pop(token, None)
        self.completed.pop(token, None)
        self.coverage_retry.pop(token, None)

    @staticmethod
    def change_source(root):
        if os.name == "nt":
            from .file_scope import filesystem_errors

            try:
                with filesystem_errors():
                    return usn.tail(root), None
            except (OSError, ValueError):
                pass
            try:
                with filesystem_errors():
                    return None, DirectoryWatch(root)
            except (OSError, ValueError):
                pass
        return None, None

    def attach(self, db, token, root):
        row = db.execute("SELECT * FROM roots WHERE scope=?", (token,)).fetchone()
        if row and row["paused"]:
            return
        with self.scope.pinned(".", token, directory=True):
            cursor, watch = self.change_source(root)
        mechanism = "usn" if cursor else "directory_changes" if watch else "reconcile"
        self.opened[token] = watch
        # The first pass has a cut before enumeration. Subsequent startups resume
        # that cut only when the journal identity and retained range still agree.
        if not row or row["mechanism"] == "pending":
            db.execute(
                """INSERT INTO roots(scope,mechanism,state,journal,position,stage)
                   VALUES(?,?,'indexing',?,?,'enumerate') ON CONFLICT(scope) DO UPDATE SET
                   mechanism=excluded.mechanism,state=excluded.state,journal=excluded.journal,
                   position=excluded.position,stage=excluded.stage,error=NULL""",
                (
                    token,
                    mechanism,
                    str(cursor.journal) if cursor else None,
                    cursor.position if cursor else None,
                ),
            )
            store.queue(db, token, ".", True)
        elif (
            not cursor
            or row["mechanism"] != mechanism
            or str(cursor.journal) != row["journal"]
            or row["position"] is None
        ):
            reason = (
                "journal_changed" if cursor and row["journal"] is not None else None
            )
            self.reconcile(db, token, mechanism, cursor, reason)
        else:
            db.execute(
                "UPDATE roots SET state='indexing',stage='journal',error=NULL,system_code=NULL WHERE scope=?",
                (token,),
            )
        self.checked[token] = 0

    def requested_verification(self, db, token, epoch, row):
        # An unchanged durable USN index resumes without a directory replay.
        # Only explicit analysis may request large-scope visibility verification.
        if os.name != "nt" or row["mechanism"] != "usn":
            return
        if token in self.authority_watches and (
            token in self.certifications or row["state"] != "ready" or token not in self.coverage_changed
        ):
            return
        previous = self.coverage_attempted.get(token)
        if previous and previous[0] == epoch:
            if token not in self.coverage_changed:
                return
            if time.monotonic() < previous[1] + COVERAGE_RETRY_SECONDS:
                # Keep this explicit request pending through the cooldown. An
                # edit alone may schedule its usual shallow work but cannot ask
                # for a volume-wide pass.
                self.verification_requests.add(token)
                return
        if not db.execute("SELECT 1 FROM nodes WHERE scope=? LIMIT 1 OFFSET 128", (token,)).fetchone():
            return
        from .native_directory_scan import native_available
        if not native_available():
            return
        self.coverage_staged[token] = epoch
        prior = db.execute("SELECT deep FROM pending WHERE scope=? AND path='.'", (token,)).fetchone()
        if not (prior and prior[0]):
            store.queue(db, token, ".", True)  # preserves all other retained FIFO tickets

    def reconcile(self, db, token, mechanism, cursor=None, reason=None):
        self.close_reader(token)
        self.invalidate_coverage(token, "reconcile")
        self.notice_backlog.discard(token)
        self.analytics.discard(token)
        self.growth_alerts.pop(token, None)
        self.growth_windows.pop(token, None)
        db.execute(
            """UPDATE roots SET mechanism=?,state='indexing',stage='reconcile',reason=?,system_code=NULL,
                      error=NULL,
                      journal=?,position=?,work_journal_at_tail=NULL,work_journal_sample_at=NULL WHERE scope=?""",
            (
                mechanism,
                reason,
                str(cursor.journal) if cursor else None,
                cursor.position if cursor else None,
                token,
            ),
        )
        # Previously accumulated counters remain visible while the deep walk
        # checks in-place writes, which need not change the parent directory mtime.
        store.queue(db, token, ".", True)

    def hints(self, db, token, root, row):
        if row["mechanism"] == "usn":
            self.coverage_changes(db, token)
            from .file_scope import filesystem_errors

            try:
                with filesystem_errors():
                    cursor, ids, caught = usn.read(
                        root, usn.Cursor(int(row["journal"]), row["position"])
                    )
            except usn.Discontinuity:
                with filesystem_errors():
                    self.reconcile(db, token, "usn", usn.tail(root), "journal_gap")
                return False
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (1, 5, 50, 87, 1178, 1179):
                    raise
                try:
                    with filesystem_errors():
                        watcher = DirectoryWatch(root)
                except (OSError, ValueError):
                    watcher = None
                self.opened[token] = watcher
                self.reconcile(
                    db, token, "directory_changes" if watcher else "reconcile"
                )
                return False
            if ids:
                self.certifications.pop(token, None)
                # The parent ID locates the listing containing a changed name. It
                # does not say that this directory's own parent changed. Look up
                # each role separately, including all indexed names of a hard link.
                changed = {file_id for file_id, _ in ids}
                parents = {parent_id for _, parent_id in ids}
                dirty = {
                    path for _, path, directory in store.changed_nodes(db, token, parents)
                    if directory
                }
                for parent, path, directory in store.changed_nodes(db, token, changed):
                    dirty.add(parent)
                    if directory:
                        dirty.add(path)
                root_id = str(self.scope.identity_for(token)[1])
                if root_id in parents or root_id in changed:
                    dirty.add(".")
                if dirty and (token in self.coverage_attempted or token in self.authority_watches):
                    self.coverage_changed.add(token)
                self.queue_changes(db, token, dict.fromkeys(dirty, False))
            if cursor.position != row["position"]:
                db.execute(
                    """UPDATE roots SET position=?,work_journal_advances=work_journal_advances+1,
                       work_journal_at_tail=?,work_journal_sample_at=? WHERE scope=?""",
                    (cursor.position, caught, time.time(), token),
                )
            elif row["work_journal_at_tail"] != int(caught):
                # A poll which sees no change must not continuously dirty our own WAL.
                db.execute("UPDATE roots SET work_journal_at_tail=?,work_journal_sample_at=? WHERE scope=?",
                           (caught, time.time(), token))
            return caught and token not in self.notice_backlog
        watch = self.opened[token]
        if watch:
            from .file_scope import filesystem_errors

            with filesystem_errors():
                dirs = watch.changes()
            if dirs is None:
                self.reconcile(db, token, "directory_changes", reason="watch_gap")
            else:
                for directory in dirs:
                    # Only enumerate a known, permitted parent. A newly moved-in
                    # tree is discovered on enumerating its previously known parent.
                    if (
                        directory == "."
                        or db.execute(
                            "SELECT 1 FROM nodes WHERE scope=? AND path=? AND directory=1",
                            (token, directory),
                        ).fetchone()
                    ):
                        store.queue(db, token, directory)
        return True

    def growth_sample(self, db, token, epoch, now, changed):
        # Only compare observations from one uninterrupted live watch and grant.
        window = self.growth_windows.get(token)
        if not window or window[1] != epoch or now - window[0] > GROWTH_WINDOW:
            db.execute("DELETE FROM live_growth WHERE scope=?", (token,))
            db.execute("DELETE FROM live_witnesses WHERE scope=?", (token,))
            self.growth_windows[token] = (now, epoch, False)
            return
        started, _, sent = window
        if not changed or sent:
            return
        net = db.execute(
            "SELECT bytes FROM live_growth WHERE scope=? AND path='.'", (token,)
        ).fetchone()
        if not net or net[0] < GROWTH_THRESHOLD:
            return
        # The root aggregates its children. Prefer a specific directory, and
        # report the root only when files directly under it grew sufficiently.
        row = db.execute(
            "SELECT max(bytes) FROM live_growth WHERE scope=? AND path!='.'", (token,)
        ).fetchone()
        direct = db.execute(
            "SELECT coalesce(sum(bytes),0) FROM live_growth WHERE scope=? AND path!='.' AND instr(path,?)=0",
            (token, os.sep),
        ).fetchone()[0]
        delta = max(row[0] or 0, net[0] - direct)
        if delta >= GROWTH_THRESHOLD:
            proof = db.execute("SELECT items FROM live_witnesses WHERE scope=?", (token,)).fetchone()
            if proof and proof[0]:
                self.growth_alerts[token] = (epoch, delta, max(0.001, now - started), json.loads(proof[0]))
            self.growth_windows[token] = (started, epoch, True)

    def retry_inaccessible(self, db, token, now):
        # An I/O error may clear without a journal record. Page over only the
        # missing directories and back off after each complete unsuccessful round.
        deadline, attempts, cursor = self.coverage_retry.setdefault(
            token, (now + COVERAGE_RETRY_SECONDS, 0, "")
        )
        if now < deadline:
            return False
        page = db.execute(
            "SELECT path FROM inaccessible WHERE scope=? AND path>? ORDER BY path LIMIT 8",
            (token, cursor),
        ).fetchall()
        for (folder,) in page:
            store.queue(db, token, folder, True)
        if len(page) == 8:
            self.coverage_retry[token] = (now + 2, attempts, page[-1][0])
        else:
            attempts = min(5, attempts + 1)
            self.coverage_retry[token] = (
                now + min(900, COVERAGE_RETRY_SECONDS * 2**attempts),
                attempts,
                "",
            )
        return bool(page)

    def page_available(self):
        if self.sleeping.is_set():
            self.wake.set()

    def schedule(self, db, token, epoch):
        pipeline = self.readers.get(token)
        budget = self.activity.budget(token)
        if pipeline and (self.leases.must_yield(token) or pipeline.requested_workers != budget.workers):
            # Preserve already issued tickets on a policy change. Recreate only an
            # empty pool; no directory is replayed solely to change its priority.
            if pipeline.jobs:
                return True
            self.close_reader(token)
            pipeline = None
        occupied = {t.folder for t in pipeline.jobs.values()} if pipeline else set()
        slots = (pipeline.capacity if pipeline else 2 * budget.workers) - len(occupied)
        if slots <= 0:
            return bool(occupied)
        work = store.pending_batch(db, token, len(occupied) + slots)
        if not work:
            if pipeline is None:
                self.leases.release(token)
            return False
        if pipeline is None:
            granted = self.leases.claim(token, budget.workers)
            if not granted:
                self.waiting_pages.add(token)
                return True
        if self.pipeline_db is not db:
            # Pending's ROWID may be reused after pruning a directory. Keep the
            # exact lifetime of every issued ticket without changing the index schema.
            db.execute("""CREATE TEMP TABLE IF NOT EXISTS index_directory_tickets(
                       scope TEXT,path TEXT,job INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID""")
            db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS index_directory_retired AFTER DELETE ON main.pending
                       BEGIN DELETE FROM index_directory_tickets WHERE scope=old.scope AND path=old.path; END""")
            self.pipeline_db = db
        if pipeline is None:
            def observe(task, page, sequence):
                self.analytics.observe(token, epoch, task.job, task.folder, page.rows, page.done and not page.skipped,
                                       sequence=sequence, folder_fid=task.fid)
                self.activity.step(token, enumerated=len(page.rows), worker_ns=page.enumerate_ns,
                                   worker_timing_ns=getattr(page, "worker_timing_ns", None),
                                   cache_hits=getattr(page, "cache_hits", 0),
                                   cache_misses=getattr(page, "cache_misses", 0),
                                   page_facts=getattr(page, "page_facts", 0),
                                   live_size_reads=getattr(page, "live_size_reads", 0))
            pipeline = DirectoryPipeline(
                self.scope, token, lambda: self.permit(token, epoch), records, observe, self.page_available,
                workers=granted, use_native=token not in self.native_unsupported, clock=self.activity.clock,
            )
            if pipeline.native is None:
                self.leases.synchronous(token)
            pipeline.requested_workers = budget.workers
            self.readers[token] = pipeline
            slots = min(slots, pipeline.capacity)
        self.final_poll.add(token)
        self.checking_cache.discard(token)
        db.execute("""UPDATE roots SET state='indexing',stage='enumerate',error=NULL WHERE scope=?
                   AND (state!='indexing' OR stage!='enumerate')""", (token,))
        self.activity.step(token, backend=pipeline.backend, active=True)
        for rowid, folder, serial, deep, fid in work:
            if folder in occupied:
                continue
            if folder == ".":
                fid = self.scope.identity_for(token)[1]
            if not fid:
                store.finish_directory(db, token, folder, serial)
                store.queue(db, token, str(Path(folder).parent))
                continue
            # Assign independent seen markers so simultaneous wide directories
            # may span many committed writer slices in any arrival order.
            has_children = db.execute(
                "SELECT 1 FROM nodes INDEXED BY children WHERE scope=? AND parent=? LIMIT 1",
                (token, folder),
            ).fetchone() is not None
            task = Ticket(next(self.ticket_ids), folder, serial, deep, str(fid),
                          store.next_generation(db, token), has_children)
            db.execute("INSERT OR REPLACE INTO temp.index_directory_tickets VALUES(?,?,?)",
                       (token, folder, task.job))
            if folder == "." and deep and pipeline.native is not None and os.name == "nt":
                source = db.execute("SELECT mechanism FROM roots WHERE scope=?", (token,)).fetchone()
                if source[0] == "usn":
                    self.begin_coverage(token, epoch)
            if not pipeline.submit(task):
                if folder == "." and deep:
                    self.invalidate_coverage(token, "admission")
                break
            self.leases.issued(token)
            slots -= 1
            if not slots:
                break
        return True

    def advance(self, db, token, root, epoch):
        if token not in self.opened:
            # Bind persisted pause before creating a read pool or starting an analysis clock.
            saved = db.execute("SELECT paused FROM roots WHERE scope=?", (token,)).fetchone()
            admitted = self.admission.pop(token, None)
            if not saved or not saved[0]:
                self.activity.step(token, active=True, started_at_ns=admitted)
            self.operations[token] = "attach"
            self.attach(db, token, root)
        with self.activity.measure(token, "sql_state"):
            row = db.execute("SELECT * FROM roots WHERE scope=?", (token,)).fetchone()
        if row["paused"]:
            self.detach(token)
            return False
        if token not in self.rate_windows:
            # Anchor at the persisted counter, including for a migrated index.
            # Existing visits must never enter the numerator of the first sample.
            self.record_rate_sample(token, row["processed"])
        self.operations[token] = "prune"
        prune_started = self.activity.clock()
        if store.drain(db, token):
            self.activity.owner_span(token, "prune", prune_started)
            db.execute(
                """UPDATE roots SET state='indexing',stage='prune',
                   work_prune_ns=work_prune_ns+? WHERE scope=?""",
                (self.activity.clock() - prune_started, token),
            )
            return True
        self.activity.owner_span(token, "prune_check", prune_started)
        now = time.monotonic()
        caught = True
        if (
            token not in self.checked
            or not self.checked[token]
            or now - self.checked[token] >= 2
        ):
            self.operations[token] = "journal"
            pin_started = time.perf_counter_ns()
            with self.scope.pinned(".", token, directory=True):
                journal_started = time.perf_counter_ns()
                self.activity.step(token, stage="pin", elapsed_ns=journal_started - pin_started)
                caught = self.hints(db, token, root, row)
            self.activity.step(token, stage="journal", elapsed_ns=time.perf_counter_ns()-journal_started)
            if caught:
                self.checked[token] = now
            else:
                self.checked[token] = 0
                db.execute(
                    "UPDATE roots SET state='indexing',stage='journal' WHERE scope=?",
                    (token,),
                )
                # Drain a bounded directory batch even when the journal has a backlog.
        if token in self.verification_requests:
            self.verification_requests.discard(token)
            self.requested_verification(db, token, epoch, row)
        window = self.growth_windows.get(token)
        historical = (
            "live"
            if window
            and window[1] == epoch
            and not window[2]
            and now - window[0] <= GROWTH_WINDOW
            else row["updated"] is not None
        )
        self.operations[token] = "enumerate"
        pipeline = self.readers.get(token)
        if pipeline is None or len(pipeline.jobs) < pipeline.capacity:
            scheduling = time.perf_counter_ns()
            available = self.schedule(db, token, epoch)
            self.activity.step(token, stage="schedule", elapsed_ns=time.perf_counter_ns() - scheduling)
            pipeline = self.readers.get(token)
            if not available and (pipeline is None or not pipeline.jobs):
                self.close_reader(token)
                if token in self.final_poll:
                    self.final_poll.discard(token)
                    if row["mechanism"] != "reconcile":
                        self.checked[token] = 0
                        return True
                if not caught:
                    return True
                if row["state"] == "partial" and self.retry_inaccessible(
                    db, token, now
                ):
                    db.execute(
                        "UPDATE roots SET state='indexing',stage='reconcile' WHERE scope=?",
                        (token,),
                    )
                    return True
                finished = row["state"] not in ("ready", "partial")
                if finished:
                    skipped = db.execute(
                        "SELECT count(*) FROM inaccessible WHERE scope=?", (token,)
                    ).fetchone()[0]
                    db.execute(
                        """UPDATE roots SET state=?,skipped=?,updated=CASE WHEN ?=0 THEN ?
                           ELSE updated END,stage='idle',reason=?,error=NULL,system_code=NULL WHERE scope=?""",
                        (
                            "partial" if skipped else "ready",
                            skipped,
                            skipped,
                            time.time(),
                            "inaccessible_directories" if skipped else None,
                            token,
                        ),
                    )
                    if not skipped:
                        self.coverage_retry.pop(token, None)
                    self.completed[token] = now
                if row["mechanism"] != "reconcile":
                    self.growth_sample(db, token, epoch, now, finished)
                hour = int(time.time() // 3600)
                first = self.trended.get(token) != hour
                if first or finished or now - self.latest.get(token, 0) >= 60:
                    used = db.execute(
                        "SELECT coalesce(sum(bytes),0) FROM totals WHERE scope=?",
                        (token,),
                    ).fetchone()[0]
                    free = shutil.disk_usage(root).free
                    db.execute(
                        "INSERT OR REPLACE INTO latest VALUES(?,?,?,?)",
                        (token, time.time(), used, free),
                    )
                    store.record_sample(db, token, "latest", 0)
                    self.latest[token] = now
                if first:
                    queued_refresh = False
                    if db.execute(
                        "INSERT OR IGNORE INTO trend VALUES(?,?,?,?)", (token, hour, used, free)
                    ).rowcount:
                        store.record_sample(db, token, "trend", hour)
                    store.expire_sample_proofs(db, token, hour - 24 * 30)
                    db.execute(
                        "DELETE FROM trend WHERE scope=? AND hour<?",
                        (token, hour - 24 * 30),
                    )
                    db.execute(
                        "DELETE FROM growth WHERE scope=? AND hour<?",
                        (token, hour - 24 * 30),
                    )
                    # A file can reach the retention age without an OS change.
                    # Refresh only the two supported provider directories.
                    if token in self.trended:
                        candidates = [Path(tempfile.gettempdir())]
                        if local := os.environ.get("LOCALAPPDATA"):
                            candidates.append(Path(local) / "CrashDumps")
                        for path in candidates:
                            if path.is_relative_to(root):
                                rel = str(path.relative_to(root))
                                if (
                                    rel == "."
                                    or db.execute(
                                        "SELECT 1 FROM nodes WHERE scope=? AND path=? AND directory=1",
                                        (token, rel),
                                    ).fetchone()
                                ):
                                    store.queue(db, token, rel)
                                    queued_refresh = True
                    self.trended[token] = hour
                    if queued_refresh:
                        # The maintenance pass just reopened the frontier. Its terminal
                        # page also needs to precede the final change fence and commit.
                        self.checking_cache.discard(token)
                        db.execute("UPDATE roots SET state='indexing',stage='enumerate' WHERE scope=?", (token,))
                        return True
                if (
                    row["mechanism"] == "reconcile"
                    and now - self.completed.get(token, now) > 300
                ):
                    self.reconcile(db, token, "reconcile")
                    return True
                return False
        if pipeline is None:
            return True
        started = time.perf_counter_ns()
        page = pipeline.poll()
        self.activity.step(token, stage="wait" if pipeline.native is not None else "enumerate",
                           elapsed_ns=time.perf_counter_ns()-started)
        if page is None:
            self.waiting_pages.add(token)
            return True
        self.waiting_pages.discard(token)
        task = pipeline.jobs.get(page.job)
        if task is None:
            return True
        folder, serial = task.folder, task.serial
        with self.activity.measure(token, "ticket_check"):
            current = db.execute("SELECT job FROM temp.index_directory_tickets WHERE scope=? AND path=?",
                                 (token, folder)).fetchone()
        if current is None or current[0] != task.job:
            # Removed/recreated pending rows, including ROWID reuse, cannot
            # authorize an old in-flight directory page.
            pipeline.finish(task.job)
            self.invalidate_coverage(token, "stale_ticket")
            self.analytics.discard_folder(token, epoch, folder, task.job)
            return True
        if page.error or (page.skipped and not page.done):
            if pipeline.native is not None and page.error in (1, 50, 87):
                # Restart all outstanding original tickets from their beginning.
                # Every page uses a new seen generation, including partial replays.
                self.native_unsupported.add(token)
                self.invalidate_coverage(token, "fallback")
                self.close_reader(token)
                self.analytics.discard(token)
                return True
            exc = page.error
            if not isinstance(exc, Exception):
                import ctypes
                exc = ctypes.WinError(exc or 5)
            self.writer_permit(token, epoch)
            pipeline.finish(task.job)
            self.analytics.discard_folder(token, epoch, folder, task.job)
            self.invalidate_coverage(token, "read_error")
            if folder == ".":
                raise exc
            relative = Path(folder)
            if relative.anchor or ".." in relative.parts or self.scope.blocked(root / relative):
                # A migrated ticket for an intentionally excluded subtree is
                # retired permanently, rather than retried as an inaccessible
                # directory every time coverage is checked.
                store.discard(db, token, folder, False)
            elif isinstance(exc, FileNotFoundError):
                store.queue(db, token, str(Path(folder).parent))
            else:
                db.execute(
                    "INSERT OR IGNORE INTO inaccessible(scope,path) VALUES(?,?)",
                    (token, folder),
                )
            db.execute(
                """UPDATE roots SET state='indexing',stage='prune',
                          skipped=(SELECT count(*) FROM inaccessible WHERE scope=?) WHERE scope=?""",
                (token, token),
            )
            store.sweep(db, token, folder, None, False)
            store.finish_directory(db, token, folder, serial)
            self.activity.accept_terminal(token, task.terminal_ns)
            return True
        self.writer_permit(token, epoch)
        batch, last_batch = page.rows, page.done
        apply_started = time.perf_counter_ns()
        if os.name == "nt" and batch:
            store.refresh_link_sizes(
                db, self.scope, token, folder, batch, historical, link_sizes
            )
        if task.had_children and not last_batch and task.comparison is None:
            task.comparison = store.DirectoryComparison()
        covered = store.update(
            db, token, folder, batch, task.generation, task.deep, historical,
            task.had_children and last_batch, page.enumerate_ns, apply_started, task.comparison,
        )
        if last_batch:
            pipeline.finish(task.job)
            if page.skipped:
                self.invalidate_coverage(token, "skipped")
                # EOF is proven but some individual leaves were inaccessible. Keep
                # the authorized siblings and retry this directory's missing coverage.
                db.execute("INSERT OR IGNORE INTO inaccessible(scope,path) VALUES(?,?)", (token, folder))
            else:
                db.execute("DELETE FROM inaccessible WHERE scope=? AND path=?", (token, folder))
            if task.had_children and not covered:
                store.sweep(db, token, folder, task.generation, historical)
            store.finish_directory(db, token, folder, serial)
            self.activity.accept_terminal(token, task.terminal_ns)
        self.activity.step(token, stage="sql_apply", elapsed_ns=time.perf_counter_ns()-apply_started)
        if row["state"] != "indexing" or row["stage"] != "enumerate":
            db.execute(
                "UPDATE roots SET state='indexing',stage='enumerate',error=NULL WHERE scope=?",
                (token,),
            )
        self.writer_permit(token, epoch)
        return True

    def apply_commands(self, db):
        with self.lock:
            commands = list(self.commands)
        # Keep a command in the bounded FIFO until it commits. A busy writer
        # must not lose an accepted pause; later commands for that scope wait.
        deferred = set()
        for command in commands:
            token, epoch, action = command
            retry = self.retry.get(token)
            if token in deferred or (
                retry
                and self.failures.get(token, {}).get("stage") == "command"
                and time.monotonic() < retry[1]
            ):
                deferred.add(token)
                continue
            try:
                self.permit(token, epoch)
            except ValueError:
                with self.lock:
                    self.commands.remove(command)
                continue
            try:
                self.detach(token)
                with db:
                    # Persist intent even if the disk was unplugged before first use.
                    db.execute(
                        """INSERT OR IGNORE INTO roots(scope,mechanism,state)
                                  VALUES(?,'pending','waiting')""",
                        (token,),
                    )
                    if action in ("pause", "cancel"):
                        db.execute(
                            """UPDATE roots SET paused=1,state='paused',stage='idle',reason=?,
                               error=NULL,system_code=NULL WHERE scope=?""",
                            ("manual_" + action, token),
                        )
                        if action == "cancel":
                            db.execute("DELETE FROM pending WHERE scope=?", (token,))
                            db.execute(
                                "UPDATE roots SET journal=NULL WHERE scope=?", (token,)
                            )
                    else:
                        db.execute(
                            """UPDATE roots SET paused=0,state='indexing',stage='attach',
                               error=NULL,reason=NULL,system_code=NULL WHERE scope=?""",
                            (token,),
                        )
                        if action == "reconcile":
                            store.queue(db, token, ".", True)
                    self.permit(token, epoch)
                # A successful manual transition ends the old coverage watch.
                # The next explicit analysis may verify this epoch's retained
                # index again, without replaying anything just to resume.
                self.coverage_attempted.pop(token, None)
                self.coverage_changed.discard(token)
                self.failures.pop(token, None)
                self.retry.pop(token, None)
                with self.lock:
                    self.commands.remove(command)
            except Exception as exc:
                if self.is_corrupt(exc):
                    raise
                self.remember_failure(db, token, "command", exc)
                deferred.add(token)

    @staticmethod
    def is_corrupt(exc):
        return isinstance(exc, sql.DatabaseError) and (
            (getattr(exc, "sqlite_errorcode", 0) & 255) in (11, 26)
            or str(exc)
            in {"file is not a database", "database disk image is malformed"}
        )

    def quarantine(self):
        for token in list(self.opened):
            self.detach(token)
        backup = self.path.with_name("damaged-file-index-" + str(time.time_ns()))
        backup.mkdir()
        for suffix in ("", "-wal", "-shm"):
            file = Path(str(self.path) + suffix)
            if file.exists():
                file.replace(backup / (file.name + ".damaged"))
        self.database_ready.clear()
        self.repaired = True

    def remember_failure(self, db, token, operation, exc):
        self.pipeline_db = None
        self.detach(token)
        state, reason, code = failure(exc)
        # SQLite can itself be locked/full. Keep a diagnostic available to readers
        # even when its transaction cannot commit; retry from the last commit.
        details = {
            "state": state,
            "stage": operation,
            "reason": reason,
            "error": reason,
            "system_code": code,
        }
        self.failures[token] = details
        attempts = min(self.retry.get(token, (0, 0))[0] + 1, 7)
        self.retry[token] = (
            attempts,
            time.monotonic() + min(60, 0.5 * 2 ** (attempts - 1)),
        )
        try:
            with db:
                db.execute(
                    """INSERT INTO roots(scope,mechanism,state,stage,error,reason,system_code)
                              VALUES(?,'pending',?,?,?,?,?) ON CONFLICT(scope) DO UPDATE SET
                              state=excluded.state,stage=excluded.stage,error=excluded.error,
                              reason=excluded.reason,system_code=excluded.system_code WHERE paused=0""",
                    (token, state, operation, reason, reason, code),
                )
        except sql.DatabaseError as write_error:
            if self.is_corrupt(write_error):
                raise

    def service(self, db, token):
        retry = self.retry.get(token)
        if retry and retry[1] > time.monotonic():
            return retry[1] - time.monotonic()
        try:
            epoch = self.writer_permit(token)
            root, _ = self.scope.current(token)
            with self.lock:
                request = self.requested_check.pop(token, None)
            if token in self.validated and self.validated[token] != epoch:
                self.detach(token)
            if request and request[0] == epoch:
                self.activity.start(token)
                self.checked[token] = 0
                self.verification_requests.add(token)
                if request[1]:
                    self.checking_cache.add(token)
            budget = self.activity.budget(token)
            delay = self.next_slice.get(token, 0) - time.monotonic()
            if delay > 0 and not self.activity.requested(token):
                return delay
            self.waiting_pages.discard(token)
            self.activity.service_enter(token)
            with db:
                deadline = time.monotonic() + budget.batch_seconds
                with self.activity.measure(token, "sql_state"):
                    before = db.execute("SELECT processed FROM roots WHERE scope=?", (token,)).fetchone()
                for _ in range(budget.pages):
                    active = self.advance(db, token, root, epoch)
                    if (not active or self.wake.is_set() or token in self.waiting_pages
                            or token in self.notice_backlog or time.monotonic() >= deadline):
                        break
                with self.activity.measure(token, "sql_state"):
                    row = db.execute("""SELECT processed,state,skipped,mechanism,journal,position,generation,updated
                                        FROM roots WHERE scope=?""", (token,)).fetchone()
                self.writer_permit(token, epoch)
                # Reader reports may already have opened a fresh WAL snapshot.
                # Publish the durable milestone and rate sample on this same commit edge.
                lock_started = self.activity.clock()
                with self.publication_lock:
                    self.activity.owner_span(token, "publication_lock", lock_started)
                    commit_started = time.perf_counter_ns()
                    db.commit()
                    if token in self.coverage_staged:
                        self.coverage_attempted[token] = (self.coverage_staged.pop(token), time.monotonic())
                        self.coverage_changed.discard(token)
                    self.activity.step(token, stage="sql_commit", elapsed_ns=time.perf_counter_ns() - commit_started,
                                       committed=max(0, row[0] - (before[0] if before else 0)))
                    if active:
                        self.record_rate_sample(token, row[0])
                    else:
                        self.rate_windows.pop(token, None)
                        if row[1] in ("ready", "partial") and token not in self.verification_requests:
                            if token in self.checking_cache:
                                self.checking_cache.discard(token)
                                self.activity.cached(token)
                            else:
                                self.activity.milestone(token, "traversal")
                                self.activity.milestone(token, "durable")
                    self.validated[token] = epoch
            if not active and row[1] in ("ready", "partial"):
                self.certify(token, row)
            self.failures.pop(token, None)
            self.retry.pop(token, None)
            if alert := self.growth_alerts.pop(token, None):
                if growth_witnesses_visible(self.scope, token, alert[-1]):
                    self.module.record_folder_growth(token, *alert)
            if active:
                # New reader pages wake the shared loop. Preserve the quiet-mode
                # slice spacing even while a producer is filling its mailbox.
                self.next_slice[token] = time.monotonic() + budget.delay
                if token in self.waiting_pages:
                    self.activity.park(token, "wait")
                    return max(0.02, budget.delay)
                self.activity.park(token, "idle")
                return budget.delay
        except Exception as exc:
            if self.is_corrupt(exc):
                raise
            if self.stopping.is_set():
                return 0
            operation = self.operations.get(token, "attach")
            verification = self.coverage_staged.pop(token, None)
            self.remember_failure(db, token, operation, exc)
            if verification is not None:
                # The queue insert and its first SQL changes rolled back. Retry
                # the original user intent after backoff, in its original epoch.
                with self.lock:
                    self.requested_check.setdefault(token, (verification, False))
            # A removed drive letter can be rejected by the fixed-drive policy
            # before Win32 returns a missing-path error. The reconnect adapter
            # still requires the saved volume GUID and directory identity.
            if self.failures[token]["reason"] in (
                "stale_volume",
                "volume_offline",
                "access_denied",
            ):
                with suppress(ValueError, OSError):
                    self.permit(token)
                    if self.scope.reconnect(token):
                        self.coverage_attempted.pop(token, None)
                        self.coverage_changed.discard(token)
                        self.retry.pop(token, None)
                        return 0
            return max(0, self.retry[token][1] - time.monotonic())
        finally:
            self.activity.service_exit(token)
        return 2.0

    def run(self):
        db = None
        crashes = 0
        writer_background = False
        self.coverage_attempted.clear()
        self.coverage_changed.clear()
        self.coverage_staged.clear()
        next_budget_check = 0.0
        while not self.stopping.is_set():
            self.wake.clear()
            operation = "open_index"
            try:
                admission = self.activity.clock()
                grants = self.scope.list()
                for grant in grants:
                    if grant["id"] not in self.opened:
                        self.admission.setdefault(grant["id"], admission)
                if not db and (grants or self.path.exists()):
                    db = store.open_index(self.path)
                    next_budget_check = time.monotonic() + 60
                    self.database_ready.set()
                    self.error = None
                elif db and time.monotonic() >= next_budget_check:
                    # The file index lives on the profile disk, irrespective of
                    # which source volumes are being processed on this connection.
                    store.refresh_budget(db, self.path)
                    next_budget_check = time.monotonic() + 60
                delay = 2.0
                if db:
                    operation = "command"
                    tokens = {r["id"] for r in grants}
                    self.apply_commands(db)
                    retired = [
                        r[0]
                        for r in db.execute("SELECT scope FROM roots")
                        # An unreadable grant file closes all live access. It does
                        # not establish that the user has revoked every old scope.
                        if not self.scope.load_error and r[0] not in tokens
                    ]
                    for token in retired:
                        self.detach(token)
                        self.failures.pop(token, None)
                        self.retry.pop(token, None)
                        self.operations.pop(token, None)
                        self.admission.pop(token, None)
                        self.coverage_attempted.pop(token, None)
                        self.coverage_changed.discard(token)
                    if retired:
                        # Historical rows cannot authorize a read. Amortize erasure
                        # across ticks so surviving scopes and pause stay responsive.
                        with db:
                            store.revoke(db, retired[0])
                        delay = 0.008
                    for token in sorted(tokens, key=self.activity.requested, reverse=True):
                        if self.stopping.is_set():
                            break
                        operation = self.operations.get(token, "attach")
                        background = not self.activity.requested(token)
                        if background != writer_background:
                            set_writer_background(background)
                            writer_background = background
                        delay = min(delay, self.service(db, token))
                        if self.commands:
                            break
                crashes = 0
            except Exception as exc:  # noqa: BLE001 - restart the worker after internal failures.
                for token in list(self.opened):
                    self.detach(token)
                self.database_ready.clear()
                if db:
                    db.close()
                    db = None
                state, reason, code = failure(exc)
                self.error = {
                    "state": state,
                    "stage": operation,
                    "error": reason,
                    "reason": reason,
                    "system_code": code,
                }
                if self.is_corrupt(exc):
                    try:
                        self.quarantine()
                    except OSError as backup_error:
                        logging.getLogger(__name__).warning(
                            "Cannot quarantine index: %s", type(backup_error).__name__
                        )
                logging.getLogger(__name__).warning(
                    "Index worker retry after %s", type(exc).__name__
                )
                crashes = min(crashes + 1, 7)
                delay = min(60, 0.5 * 2 ** (crashes - 1))
            self.sleeping.set()
            self.wake.wait(max(0, delay))
            self.sleeping.clear()
        if writer_background:
            set_writer_background(False)
        for token in list(self.opened):
            self.detach(token)
        self.database_ready.clear()
        if db:
            db.close()
