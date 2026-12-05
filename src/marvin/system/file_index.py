"""Incremental, read-only analytics for independently granted directories."""

import asyncio
import errno
import logging
import os
import shutil
import tempfile
import threading
import time
from collections import deque
from contextlib import suppress
from itertools import islice
from pathlib import Path

import pysqlite3 as sql

from . import index_store as store
from . import ntfs_journal as usn
from .directory_metadata import link_sizes, records
from .directory_watch import DirectoryWatch
from .index_listing import apply_listing_hint
from .index_status import snapshot
from .index_visibility import redact_unreadable_paths, volume_reading, volume_still_authorized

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
        from .index_acceleration import IndexAcceleration
        self.module = module
        self.accelerator = IndexAcceleration(self)
        self.scope = module.files.scope
        self.path = module.jobs.profile / "file-index.sqlite"
        self.thread = None
        self.wake = threading.Event()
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
        self.error = None
        self.repaired = False
        self.failures = {}
        self.retry = {}
        self.operations = {}
        self.rate_windows = {}
        self.completed = {}
        self.coverage_retry = {}
        self.lifecycle_lock = threading.Lock()

    def start(self):
        with self.lifecycle_lock:
            if not self.thread or not self.thread.is_alive():
                self.stopping.clear()
                self.thread = threading.Thread(
                    target=self.run, name="system-file-index", daemon=True
                )
                self.thread.start()

    async def stop(self):
        preview = self.accelerator.cancel()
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
        if preview:
            await asyncio.to_thread(preview.join)

    def permit(self, token, epoch=None):
        if self.stopping.is_set() or self.module.state != "running":
            raise ValueError("source_unavailable")
        self.scope.current(token)
        access = self.module.probe.access
        if epoch is None:
            return access.generation("system_file_metadata")
        return access.require("system_file_metadata", epoch)

    def report(self, token, hours):
        epoch = self.permit(token)
        result = {"state": "waiting"}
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
                            if failed and not result.get("paused"):
                                result.update(failed)
                            elif result["state"] in ("ready", "partial"):
                                result.update(state="indexing", stage="attach")
                        else:
                            result = store.report(self.path, token, hours, volume_root=root == root.parent)
                    # While a previous index is still opening, its persisted pause is
                    # unknown. A fresh scope without a DB can already have verified hints.
                    can_sample = ready or not self.path.exists()
                    if not failed and result["state"] in ("waiting", "indexing", "partial", "ready"):
                        result["acceleration"] = self.accelerator.status(token, epoch)
                        if can_sample:
                            hints = self.accelerator.candidates(token, epoch)
                            result = redact_unreadable_paths(
                                self.scope, token, result, hints, verified_hints=verified_hints,
                                folder_hints=self.accelerator.folder_candidates(token, epoch),
                                verified_folder_hints=verified_folder_hints, timing=timing,
                            )
                            if verified_hints or verified_folder_hints:
                                self.permit(token, epoch)
                                self.accelerator.published(token, epoch, verified_hints,
                                                           folder_paths=verified_folder_hints,
                                                           aggregate_seconds=timing["aggregate_seconds"])
                                result["acceleration"] = self.accelerator.status(token, epoch)
        except (ValueError, OSError, sql.DatabaseError) as exc:
            if not isinstance(exc, sql.DatabaseError):
                volume = None
            # A disconnected mount can still have a pause intent and last success.
            # Read only the status row for diagnostics, then suppress size estimates.
            if self.database_ready.is_set() and not isinstance(exc, sql.DatabaseError):
                with suppress(sql.DatabaseError):
                    result = store.status(self.path, token)
            for key in (
                "_candidates",
                "_folder_candidates",
                "verified_folders",
                "acceleration",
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
        self.permit(token, epoch)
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
        if action == "accelerate":
            return self.accelerator.start(token)
        with self.lock:
            if len(self.commands) >= self.commands.maxlen:
                raise ValueError("queue_full")
            if action in ("pause", "cancel", "reconcile"):
                self.accelerator.cancel(token)
            self.commands.append((token, epoch, action))
        self.wake.set()

    def close_reader(self, token):
        task = self.readers.pop(token, None)
        if task:
            with suppress(OSError, ValueError):
                task[-1].close()

    def detach(self, token):
        self.accelerator.invalidate_listings(token)
        self.close_reader(token)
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

    def reconcile(self, db, token, mechanism, cursor=None, reason=None):
        self.accelerator.invalidate_listings(token)
        self.growth_alerts.pop(token, None)
        self.growth_windows.pop(token, None)
        self.close_reader(token)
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
                for path in dirty:
                    store.queue(db, token, path)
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
            return caught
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
            self.growth_alerts[token] = (epoch, delta, max(0.001, now - started))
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

    def advance(self, db, token, root, epoch):
        if token not in self.opened:
            self.operations[token] = "attach"
            self.attach(db, token, root)
        row = db.execute("SELECT * FROM roots WHERE scope=?", (token,)).fetchone()
        if row["paused"]:
            self.detach(token)
            return False
        if token not in self.rate_windows:
            # Anchor at the persisted counter, including for a migrated index.
            # Existing visits must never enter the numerator of the first sample.
            self.record_rate_sample(token, row["processed"])
        self.operations[token] = "prune"
        prune_started = time.perf_counter_ns()
        if store.drain(db, token):
            db.execute(
                """UPDATE roots SET state='indexing',stage='prune',
                   work_prune_ns=work_prune_ns+? WHERE scope=?""",
                (time.perf_counter_ns() - prune_started, token),
            )
            return True
        now = time.monotonic()
        caught = True
        if (
            token not in self.checked
            or not self.checked[token]
            or now - self.checked[token] >= 2
        ):
            self.operations[token] = "journal"
            with self.scope.pinned(".", token, directory=True):
                caught = self.hints(db, token, root, row)
            if caught:
                self.checked[token] = now
            else:
                db.execute(
                    "UPDATE roots SET state='indexing',stage='journal' WHERE scope=?",
                    (token,),
                )
                # Drain a bounded directory batch even when the journal has a backlog.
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
        if token not in self.readers:
            if caught and self.accelerator.apply_empty(db, token, epoch):
                # Replay journal changes that occurred during the proof before
                # allowing the scope to transition to a completed state.
                return True
            work = db.execute(
                "SELECT path,serial,deep FROM pending INDEXED BY pending_fifo WHERE scope=? ORDER BY rowid LIMIT 1",
                (token,),
            ).fetchone()
            if not work:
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
                    self.latest[token] = now
                if first:
                    db.execute(
                        "INSERT OR IGNORE INTO trend VALUES(?,?,?,?)",
                        (token, hour, used, free),
                    )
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
                    self.trended[token] = hour
                if (
                    row["mechanism"] == "reconcile"
                    and now - self.completed.get(token, now) > 300
                ):
                    self.reconcile(db, token, "reconcile")
                return False
            folder, serial, deep = work
            if caught and row["mechanism"] == "usn":
                proof = self.accelerator.take_listing(token, epoch, folder)
                if proof and apply_listing_hint(self, db, token, epoch, folder, proof, historical):
                    # Changes since the pre-listing watermark still belong to the
                    # ordinary journal reader. Poll before another completion check.
                    self.checked[token] = 0
                    return True
            generation = store.next_generation(db, token)
            iterator = records(
                self.scope, token, folder, lambda: self.permit(token, epoch)
            )
            had_children = (
                db.execute(
                    "SELECT 1 FROM nodes INDEXED BY children WHERE scope=? AND parent=? LIMIT 1",
                    (token, folder),
                ).fetchone()
                is not None
            )
            self.readers[token] = (
                folder,
                serial,
                deep,
                generation,
                had_children,
                iterator,
            )
        folder, serial, deep, generation, had_children, iterator = self.readers[token]
        try:
            enumerate_started = time.perf_counter_ns()
            batch = list(islice(iterator, 256))
            enumerate_ns = time.perf_counter_ns() - enumerate_started
        except (OSError, ValueError) as exc:
            self.permit(token, epoch)
            self.close_reader(token)
            if folder == ".":
                raise
            if isinstance(exc, FileNotFoundError):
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
            return True
        self.permit(token, epoch)
        apply_started = time.perf_counter_ns()
        if os.name == "nt" and batch:
            store.refresh_link_sizes(
                db, self.scope, token, folder, batch, historical, link_sizes
            )
        last_batch = len(batch) < 256
        covered = store.update(
            db, token, folder, batch, generation, deep, historical,
            had_children and last_batch, enumerate_ns, apply_started,
        )
        if last_batch:
            self.close_reader(token)
            db.execute(
                "DELETE FROM inaccessible WHERE scope=? AND path=?", (token, folder)
            )
            if had_children and not covered:
                store.sweep(db, token, folder, generation, historical)
            store.finish_directory(db, token, folder, serial)
        if row["state"] != "indexing" or row["stage"] != "enumerate":
            db.execute(
                "UPDATE roots SET state='indexing',stage='enumerate',error=NULL WHERE scope=?",
                (token,),
            )
        self.permit(token, epoch)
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
            epoch = self.permit(token)
            root, _ = self.scope.current(token)
            if token in self.validated and self.validated[token] != epoch:
                self.detach(token)
            with db:
                deadline = time.monotonic() + 0.045
                for _ in range(16):
                    active = self.advance(db, token, root, epoch)
                    if not active or self.wake.is_set() or time.monotonic() >= deadline:
                        break
                if active:
                    processed = db.execute(
                        "SELECT processed FROM roots WHERE scope=?", (token,)
                    ).fetchone()[0]
                self.permit(token, epoch)
            if active:
                self.record_rate_sample(token, processed)
            else:
                self.rate_windows.pop(token, None)
            self.validated[token] = epoch
            self.failures.pop(token, None)
            self.retry.pop(token, None)
            if alert := self.growth_alerts.pop(token, None):
                self.module.record_folder_growth(token, *alert)
            if active:
                return (
                    0.12
                    if (self.module.monitor.hardware.get("cpu") or 0) > 85
                    else 0.008
                )
        except Exception as exc:
            if self.is_corrupt(exc):
                raise
            if self.stopping.is_set():
                return 0
            operation = self.operations.get(token, "attach")
            self.remember_failure(db, token, operation, exc)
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
                        self.retry.pop(token, None)
                        return 0
            return max(0, self.retry[token][1] - time.monotonic())
        return 2.0

    def run(self):
        db = None
        crashes = 0
        next_budget_check = 0.0
        while not self.stopping.is_set():
            self.wake.clear()
            operation = "open_index"
            try:
                grants = self.scope.list()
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
                    if retired:
                        # Historical rows cannot authorize a read. Amortize erasure
                        # across ticks so surviving scopes and pause stay responsive.
                        with db:
                            store.revoke(db, retired[0])
                        delay = 0.008
                    for token in tokens:
                        if self.stopping.is_set():
                            break
                        operation = self.operations.get(token, "attach")
                        delay = min(delay, self.service(db, token))
                        if self.wake.is_set():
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
            self.wake.wait(max(0, delay))
        for token in list(self.opened):
            self.detach(token)
        self.database_ready.clear()
        if db:
            db.close()
