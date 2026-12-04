"""Incremental, read-only analytics for independently granted directories."""

import asyncio
from collections import deque
from contextlib import closing, suppress
from itertools import islice
import json
import logging
import os
from pathlib import Path
import shutil
import threading
import tempfile
import time

import pysqlite3 as sql
from . import index_store as store, ntfs_journal as usn
from .directory_metadata import link_sizes, records
from .directory_watch import DirectoryWatch


GROWTH_WINDOW = 300
GROWTH_THRESHOLD = 512 * 1024**2


class FileIndex:
    def __init__(self, module):
        self.module = module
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
        self.error = ""
        self.repaired = False

    def start(self):
        if self.thread is None:
            self.stopping.clear()
            self.thread = threading.Thread(
                target=self.run, name="system-file-index", daemon=True
            )
            self.thread.start()

    async def stop(self):
        if self.thread:
            self.stopping.set()
            self.wake.set()
            await asyncio.to_thread(self.thread.join)
            self.thread = None

    def permit(self, token, epoch=None):
        if self.stopping.is_set() or self.module.state != "running":
            raise ValueError("source_unavailable")
        self.scope.current(token)
        return self.module.probe.access.require("system_file_metadata", epoch)

    def report(self, token, hours):
        epoch = self.permit(token)
        # Reconnects or a different directory at the old mount point must not expose the cache.
        if not self.database_ready.is_set() and not self.error:
            return {"state": "waiting"}
        with self.scope.pinned(".", token, directory=True):
            result = (
                store.report(self.path, token, hours)
                if not self.error
                else {"state": "unavailable", "error": self.error}
            )
        self.permit(token, epoch)
        if result.get("state") == "ready" and self.validated.get(token) != epoch:
            result["state"] = "checking"
        return dict(result, rebuilt_after_damage=self.repaired)

    def command(self, token, action):
        epoch = self.permit(token)
        with self.lock:
            if len(self.commands) >= self.commands.maxlen:
                raise ValueError("queue_full")
            self.commands.append((token, epoch, action))
        self.wake.set()

    def close_reader(self, token):
        task = self.readers.pop(token, None)
        if task:
            task[-1].close()

    def detach(self, token):
        self.close_reader(token)
        watch = self.opened.pop(token, None)
        if watch:
            watch.close()
        self.growth_alerts.pop(token, None)
        self.growth_windows.pop(token, None)
        self.latest.pop(token, None)
        self.trended.pop(token, None)
        self.checked.pop(token, None)
        self.validated.pop(token, None)

    def attach(self, db, token, root):
        row = db.execute("SELECT * FROM roots WHERE scope=?", (token,)).fetchone()
        if row and row["paused"]:
            return
        with self.scope.pinned(".", token, directory=True):
            cursor = None
            if os.name == "nt":
                from .file_scope import filesystem_errors

                try:
                    with filesystem_errors():
                        cursor = usn.tail(root)
                except (OSError, ValueError):
                    pass
            watch = None
            if cursor is None and os.name == "nt":
                try:
                    with filesystem_errors():
                        watch = DirectoryWatch(root)
                except (OSError, ValueError):
                    pass
        mechanism = "usn" if cursor else "directory_changes" if watch else "reconcile"
        self.opened[token] = watch
        # The first pass has a cut before enumeration. Subsequent startups resume
        # that cut only when the journal identity and retained range still agree.
        if not row:
            db.execute(
                "INSERT INTO roots(scope,mechanism,state,journal,position) VALUES(?,?,?,?,?)",
                (
                    token,
                    mechanism,
                    "building",
                    str(cursor.journal) if cursor else None,
                    cursor.position if cursor else None,
                ),
            )
            store.queue(db, token, ".", True)
        elif (
            not cursor
            or row["mechanism"] != mechanism
            or str(cursor.journal) != row["journal"]
        ):
            self.reconcile(db, token, mechanism, cursor)
        else:
            db.execute(
                "UPDATE roots SET state='checking',error=NULL WHERE scope=?", (token,)
            )
        self.checked[token] = 0

    def reconcile(self, db, token, mechanism, cursor=None):
        self.growth_alerts.pop(token, None)
        self.growth_windows.pop(token, None)
        self.close_reader(token)
        db.execute(
            """UPDATE roots SET mechanism=?,state='reconciling',error=NULL,processed=0,skipped=0,
                      journal=?,position=? WHERE scope=?""",
            (
                mechanism,
                str(cursor.journal) if cursor else None,
                cursor.position if cursor else None,
                token,
            ),
        )
        # Immediately keep previous results available as incomplete. Bounded work
        # checks unchanged directories too, since an in-place write need not touch the parent mtime.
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
                    self.reconcile(db, token, "usn", usn.tail(root))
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
                joined = db.execute(
                    """SELECT DISTINCT parent,path,directory FROM nodes
                    WHERE scope=? AND fid IN (SELECT value FROM json_each(?))""",
                    (token, json.dumps(list(ids))),
                )
                dirty = {
                    p
                    for parent, path, directory in joined
                    for p in ([path, parent] if directory else [parent])
                }
                if str(self.scope.identity_for(token)[1]) in ids:
                    dirty.add(".")
                for path in dirty:
                    store.queue(db, token, path)
            if cursor.position != row["position"]:
                db.execute(
                    "UPDATE roots SET position=? WHERE scope=?",
                    (cursor.position, token),
                )
            return caught
        watch = self.opened[token]
        if watch:
            from .file_scope import filesystem_errors

            with filesystem_errors():
                dirs = watch.changes()
            if dirs is None:
                self.reconcile(db, token, "directory_changes")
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

    def advance(self, db, token, root, epoch):
        if token not in self.opened:
            self.attach(db, token, root)
        row = db.execute("SELECT * FROM roots WHERE scope=?", (token,)).fetchone()
        if row["paused"]:
            self.detach(token)
            return False
        now = time.monotonic()
        caught = True
        if now - self.checked.get(token, 0) >= 2:
            with self.scope.pinned(".", token, directory=True):
                caught = self.hints(db, token, root, row)
            if caught:
                self.checked[token] = now
            else:
                db.execute("UPDATE roots SET state='checking' WHERE scope=?", (token,))
                # Drain a bounded directory batch even when the journal has a backlog.
        if token not in self.readers:
            work = db.execute(
                "SELECT path,serial,deep FROM pending WHERE scope=? ORDER BY path LIMIT 1",
                (token,),
            ).fetchone()
            if not work:
                if not caught:
                    return True
                if row["state"] != "ready":
                    db.execute(
                        "UPDATE roots SET state='ready',updated=?,error=NULL WHERE scope=?",
                        (time.time(), token),
                    )
                if row["mechanism"] != "reconcile":
                    self.growth_sample(db, token, epoch, now, row["state"] != "ready")
                hour = int(time.time() // 3600)
                first = self.trended.get(token) != hour
                if (
                    first
                    or row["state"] != "ready"
                    or now - self.latest.get(token, 0) >= 60
                ):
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
                    and row["state"] == "ready"
                    and time.time() - (row["updated"] or 0) > 300
                ):
                    self.reconcile(db, token, "reconcile")
                return False
            folder, serial, deep = work
            generation = time.time_ns()
            iterator = records(
                self.scope, token, folder, lambda: self.permit(token, epoch)
            )
            self.readers[token] = folder, serial, deep, generation, iterator
        folder, serial, deep, generation, iterator = self.readers[token]
        try:
            batch = list(islice(iterator, 256))
        except (OSError, ValueError):
            self.permit(token, epoch)
            self.close_reader(token)
            db.execute("UPDATE roots SET skipped=skipped+1 WHERE scope=?", (token,))
            if folder == ".":
                raise
            # A formerly visible directory may now forbid listing. Withdraw its rows.
            for (child,) in db.execute(
                "SELECT path FROM nodes INDEXED BY children WHERE scope=? AND parent=?",
                (token, folder),
            ).fetchall():
                store.discard(db, token, child, False)
            db.execute(
                "DELETE FROM pending WHERE scope=? AND path=? AND serial=?",
                (token, folder, serial),
            )
            return True
        self.permit(token, epoch)
        window = self.growth_windows.get(token)
        historical = (
            "live"
            if window
            and window[1] == epoch
            and not window[2]
            and now - window[0] <= GROWTH_WINDOW
            else row["updated"] is not None
        )
        if os.name == "nt" and batch:
            store.refresh_link_sizes(
                db, self.scope, token, folder, batch, historical, link_sizes
            )
        store.update(db, token, folder, batch, generation, deep, historical)
        if len(batch) < 256:
            self.close_reader(token)
            for (child,) in db.execute(
                "SELECT path FROM nodes INDEXED BY children WHERE scope=? AND parent=? AND seen!=?",
                (token, folder, generation),
            ).fetchall():
                store.discard(db, token, child, historical)
            db.execute(
                "DELETE FROM pending WHERE scope=? AND path=? AND serial=?",
                (token, folder, serial),
            )
        if row["state"] == "ready":
            db.execute("UPDATE roots SET state='checking' WHERE scope=?", (token,))
        self.permit(token, epoch)
        return True

    def apply_commands(self, db):
        with self.lock:
            commands = list(self.commands)
            self.commands.clear()
        for token, epoch, action in commands:
            try:
                self.permit(token, epoch)
            except ValueError:
                continue
            root, _ = self.scope.current(token)
            if not db.execute("SELECT 1 FROM roots WHERE scope=?", (token,)).fetchone():
                self.attach(db, token, root)
            self.detach(token)
            if action in ("pause", "cancel"):
                db.execute(
                    "UPDATE roots SET paused=1,state=? WHERE scope=?", (action, token)
                )
                if action == "cancel":
                    db.execute("DELETE FROM pending WHERE scope=?", (token,))
            else:
                db.execute(
                    "UPDATE roots SET paused=0,state='checking' WHERE scope=?", (token,)
                )
                if (
                    action == "reconcile"
                    or not db.execute(
                        "SELECT 1 FROM pending WHERE scope=?", (token,)
                    ).fetchone()
                ):
                    store.queue(db, token, ".", True)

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
                file.replace(backup / file.name)
        self.database_ready.clear()
        self.repaired = True

    def run(self):
        db = None
        try:
            while not self.stopping.is_set():
                self.wake.clear()
                grants = self.scope.list()
                if not db and (grants or self.path.exists()):
                    try:
                        db = store.open_index(self.path)
                        self.database_ready.set()
                        self.error = ""
                    except (sql.DatabaseError, ValueError) as exc:
                        self.error = "file_index_unreadable"
                        if self.is_corrupt(exc):
                            self.quarantine()
                            continue
                delay = 2.0
                if db:
                    tokens = {r["id"] for r in grants}
                    with db:
                        for (token,) in db.execute(
                            "SELECT scope FROM roots"
                        ).fetchall():
                            if token not in tokens:
                                self.detach(token)
                                store.revoke(db, token)
                        self.apply_commands(db)
                    for token in tokens:
                        try:
                            epoch = self.permit(token)
                            root, _ = self.scope.current(token)
                            with db:
                                deadline = time.monotonic() + 0.045
                                for _ in range(16):
                                    active = self.advance(db, token, root, epoch)
                                    if (
                                        not active
                                        or self.wake.is_set()
                                        or time.monotonic() >= deadline
                                    ):
                                        break
                                self.permit(token, epoch)
                            if alert := self.growth_alerts.pop(token, None):
                                self.module.record_folder_growth(token, *alert)
                            self.validated[token] = epoch
                            if active:
                                delay = (
                                    0.12
                                    if (self.module.monitor.hardware.get("cpu") or 0)
                                    > 85
                                    else 0.008
                                )
                        except (OSError, ValueError, sql.DatabaseError) as exc:
                            self.detach(token)
                            if isinstance(exc, (ValueError, OSError)):
                                with suppress(ValueError, OSError):
                                    self.permit(token)
                                    if self.scope.reconnect(token):
                                        continue
                            if self.is_corrupt(exc):
                                db.close()
                                db = None
                                self.quarantine()
                                break
                            if not self.stopping.is_set():
                                with db:
                                    db.execute(
                                        "UPDATE roots SET state='unavailable',error=? WHERE scope=? AND state!='unavailable'",
                                        (
                                            "storage_limit"
                                            if isinstance(exc, sql.DatabaseError)
                                            else "access_or_volume_unavailable",
                                            token,
                                        ),
                                    )
                self.wake.wait(delay)
        except Exception as exc:
            self.error = "file_index_unavailable"
            logging.getLogger(__name__).warning(
                "File index stopped: %s", type(exc).__name__
            )
        finally:
            for token in list(self.opened):
                self.detach(token)
            self.database_ready.clear()
            if db:
                db.close()
