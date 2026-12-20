"""Incremental directory reconciliation with bounded pages of persisted source names."""

import hashlib
import os
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from marvin.core.models import now

from .journal import (
    BATCH_ROWS,
    MAX_RECORD,
    InputError,
    field,
    ingest_file,
    parse,
    signature,
)

SIDECARS = (
    "Status.json",
    "Cargo.json",
    "NavRoute.json",
    "Market.json",
    "Outfitting.json",
    "Shipyard.json",
    "ModulesInfo.json",
    "ShipLocker.json",
    "Backpack.json",
    "FCMaterials.json",
)


def diagnostic(db, source, name, message):
    row = db.execute(
        "SELECT id,message FROM source_diagnostics WHERE source=? AND name=? AND resolved_at IS NULL",
        (source, name),
    ).fetchone()
    if row and row["message"] == message:
        return
    if row:
        db.execute(
            "UPDATE source_diagnostics SET resolved_at=? WHERE id=?", (now(), row["id"])
        )
    if message:
        db.execute(
            "INSERT INTO source_diagnostics(source,name,message,opened_at) VALUES(?,?,?,?)",
            (source, name, message, now()),
        )


def open_snapshot(path):
    if os.name != "nt" or path.name != "Status.json":
        return path.open("rb")
    # The default Windows CRT reader denies deletion. Even a short read at
    # a notification boundary must not prevent the game's next replacement.
    import ctypes
    import msvcrt
    import pywintypes
    import win32con
    import win32file

    share = win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE
    try:
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, share, None,
                                      win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
    except pywintypes.error as exc:
        raise ctypes.WinError(exc.winerror) from exc
    raw = handle.Detach()
    try:
        fd = msvcrt.open_osfhandle(raw, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        import win32api
        win32api.CloseHandle(raw)
        raise
    return os.fdopen(fd, "rb")


def sidecar(db, source, path, collector=None, retry_partial=False):
    old = db.execute(
        "SELECT * FROM sidecars WHERE source=? AND name=?", (source, path.name)
    ).fetchone()
    digest = old["digest"] if old else None
    latest = old["latest"] if old else None
    stamp = info = None
    status = "ok"
    try:
        info = path.stat()
        stamp = signature(info)
        # Equal size and timestamps do not imply equal bytes on Windows.
        if info.st_size > MAX_RECORD:
            raise InputError("Превышен предел размера снимка")
        with open_snapshot(path) as stream:
            raw = stream.read(info.st_size + 1)
            if (
                len(raw) != info.st_size
                or signature(os.fstat(stream.fileno())) != stamp
                or signature(path.stat()) != stamp
            ):
                raise InputError("Идёт перезапись")
        current = hashlib.sha256(raw).digest()
        if current != digest:
            data = parse(raw)
            if not data:
                raise InputError("Пустой снимок")
            if collector is not None and path.name == "Status.json":
                collector.received_ns = time.monotonic_ns()
            latest = db.execute(
                """INSERT INTO observations(kind,source,filename,event,source_time,observed_at,raw)
                   VALUES('snapshot',?,?,?,?,?,?)""",
                (
                    source,
                    path.name,
                    field(data, "event"),
                    field(data, "timestamp"),
                    now(),
                    raw,
                ),
            ).lastrowid
            digest = current
    except FileNotFoundError:
        status = "missing"
    except (ValueError, OSError, RecursionError) as exc:
        # A truncate notification can precede the writer's first bytes.
        # Leave both the stored reading and the live feed alone until rechecked.
        if retry_partial and (info is None or info.st_size <= MAX_RECORD):
            return None
        status = str(exc)[:180]
    if not old or (old["signature"], old["status"], old["latest"]) != (
        stamp,
        status,
        latest,
    ):
        diagnostic(
            db, source, path.name, status if status not in {"ok", "missing"} else None
        )
        db.execute(
            """INSERT OR REPLACE INTO sidecars(source,name,signature,digest,latest,observed_at,status)
               VALUES(?,?,?,?,?,?,?)""",
            (source, path.name, stamp, digest, latest, now(), status),
        )
    elif status == "ok" and datetime.now(UTC) - datetime.fromisoformat(
        old["observed_at"]
    ) >= timedelta(minutes=5):
        observed = now()
        db.execute(
            "INSERT INTO snapshot_heartbeats VALUES(?,?,?,?)",
            (source, path.name, latest, observed),
        )
        db.execute(
            "UPDATE sidecars SET observed_at=? WHERE source=? AND name=?",
            (observed, source, path.name),
        )
    if path.name == "Status.json":
        if collector is not None:
            checked = time.monotonic_ns()
            # A slow check expires the HUD watchdog until the next successful
            # read. It does not change the identity of an intact source.
            if status != "ok" or collector.status_stamp != stamp:
                collector.continuous_seq = None
            if status == "ok" and latest is not None and (not old or old["latest"] != latest):
                collector.continuous_seq = latest
                point = (data.get("BodyName"), data.get("Latitude"), data.get("Longitude"))
                if point != collector.point:
                    collector.point = point
                    collector.moved_at = field(data, "timestamp")
            collector.status_stamp = stamp
            collector.checked_ns = checked if status == "ok" else 0
        # Only the ephemeral reading may precede the durable write barrier.
        # Journal, session and sample transitions still require a commit.
        if (collector is not None and collector.on_status and status == "ok"
                and latest is not None and (not old or old["latest"] != latest)):
            collector.on_status(db, latest)
        available = info is not None and stamp is not None
        values = (
            int(available),
            info.st_mtime_ns if available else None,
            info.st_size if available else None,
        )
        old_health = db.execute(
            "SELECT available,modified_ns,size,revision,observed FROM source_health WHERE source='Status.json'"
        ).fetchone()
        if old_health and tuple(old_health)[:3] == values and old and old["latest"] == latest:
            return available, old_health[3], now()
        revision = old_health[3] + 1 if old_health else 1
        observed = now()
        db.execute(
            "INSERT OR REPLACE INTO source_health VALUES ('Status.json',?,?,?,?,?)",
            (*values, observed, revision),
        )
        return available, revision, observed


def file_error(db, source, name, error):
    diagnostic(db, source, name, error)
    db.execute(
        """INSERT INTO journal_files(source,name,error) VALUES(?,?,?)
           ON CONFLICT(source,name) DO UPDATE SET signature=NULL,error=excluded.error""",
        (source, name, error),
    )


class Collector:
    def __init__(self, store, directory):
        self.store, self.directory = store, directory
        # No persisted snapshot can establish continuity on a new process.
        self.received_ns = self.checked_ns = 0
        self.continuous_seq = self.status_stamp = None
        self.point = self.moved_at = None
        self.on_status = None
        self.source, self.import_id = store.run(self.register)
        self.done = self.total = 0
        self.complete = False
        self.scan_error = None
        self.directory_error = None
        self.iteration = None
        self.last_sidecars = self.last_heartbeat = float("-inf")
        self.status_health = (None, None, None)
        self.last_scan = None
        self.watch_since = None
        self.verify_inputs = True
        self.inventory_ready = False
        self.activity = deque(maxlen=64)
        self.sample_time = time.monotonic()
        self.sample_records = store.run(
            lambda db: db.execute(
                "SELECT coalesce(sum(events),0) FROM generations"
            ).fetchone()[0]
        )

    def register(self, db):
        directory = os.path.normcase(str(self.directory.resolve()))
        db.execute(
            "INSERT OR IGNORE INTO journal_sources(directory,import_id) VALUES(?,?)",
            (directory, uuid4().hex),
        )
        source, job, last = db.execute(
            "SELECT id,import_id,last_poll FROM journal_sources WHERE directory=?",
            (directory,),
        ).fetchone()
        if last:
            db.execute(
                "INSERT INTO observation_gaps VALUES(?,?,?)", (source, last, now())
            )
        return source, job

    def discover(self, db, entries, scan_id):
        for name, stamp, error in entries:
            self.total += 1
            if error:
                file_error(db, self.source, name, error)
                self.scan_error = f"{name} · {error}"
                continue
            old = db.execute(
                "SELECT signature FROM journal_files WHERE source=? AND name=?",
                (self.source, name),
            ).fetchone()
            if not self.verify_inputs and old and old[0] == stamp:
                self.done += 1
            else:
                db.execute(
                    """INSERT INTO journal_files(source,name,scan_id) VALUES(?,?,?)
                       ON CONFLICT(source,name) DO UPDATE SET scan_id=excluded.scan_id""",
                    (self.source, name, scan_id),
                )

    @staticmethod
    def journal_name(item):
        name = item.name.casefold()
        if not name.endswith(".log"):
            return False
        if name.startswith(("journal.", "journalbeta.")):
            return True
        # An arbitrarily renamed Elite archive still has its Fileheader. Do not
        # import unrelated application logs from a manually selected directory.
        try:
            if not item.is_file():
                return False
            with open(item.path, "rb") as stream:
                head = stream.readline(8192)
            return head.endswith(b"\n") and field(parse(head), "event") == "Fileheader"
        except (OSError, ValueError, RecursionError):
            return False

    def live_changes(self, after_ns, active_name, active_header):
        """During backfill, service files written since discovery (including rotation)."""
        with os.scandir(self.directory) as items:
            for index, item in enumerate(items):
                if index and index % BATCH_ROWS == 0:
                    yield
                if item.name == active_name or not item.name.casefold().endswith(
                    ".log"
                ):
                    continue
                try:
                    info = os.stat(item.path)
                    if info.st_mtime_ns < after_ns or not self.journal_name(item):
                        continue
                    old = self.store.run(
                        lambda db, name=item.name: db.execute(
                            "SELECT signature FROM journal_files WHERE source=? AND name=?",
                            (self.source, name),
                        ).fetchone()
                    )
                    if not old or old[0] != signature(info):
                        yield from ingest_file(
                            self.store,
                            self.source,
                            self.directory / item.name,
                            except_header=active_header,
                            watch_since=self.watch_since,
                        )
                except (OSError, InputError) as exc:
                    self.store.run(file_error, self.source, item.name, str(exc)[:180])

    def scan(self):
        self.done = self.total = 0
        self.scan_error = None
        self.inventory_ready = False
        scan_id = uuid4().hex
        started_ns = time.time_ns()
        last_live = time.monotonic()
        entries = []
        with os.scandir(self.directory) as items:
            for index, item in enumerate(items):
                if index and index % BATCH_ROWS == 0:
                    yield
                if not self.journal_name(item):
                    continue
                try:
                    entries.append((item.name, signature(os.stat(item.path)), None))
                except (InputError, OSError) as exc:
                    entries.append((item.name, None, str(exc)[:180]))
                if len(entries) == BATCH_ROWS:
                    self.store.run(self.discover, entries, scan_id)
                    entries.clear()
        self.store.run(self.discover, entries, scan_id)
        self.inventory_ready = True
        self.store.run(diagnostic, self.source, "", None)
        self.directory_error = None
        after = ""
        while True:
            rows = self.store.run(
                lambda db, after=after: db.execute(
                    "SELECT name FROM journal_files WHERE scan_id=? AND name>? ORDER BY name LIMIT ?",
                    (scan_id, after, BATCH_ROWS),
                ).fetchall()
            )
            if not rows:
                break
            for (after,) in rows:
                try:
                    for header in ingest_file(
                        self.store, self.source, self.directory / after, watch_since=self.watch_since
                    ):
                        yield
                        if time.monotonic() - last_live >= 1:
                            yield from self.live_changes(started_ns, after, header)
                            last_live = time.monotonic()
                    self.store.run(diagnostic, self.source, after, None)
                    self.done += 1
                except (OSError, InputError) as exc:
                    self.store.run(file_error, self.source, after, str(exc)[:180])
                    self.scan_error = f"{after} · {str(exc)[:180]}"
                yield
        self.verify_inputs = False
        self.complete = self.scan_error is None
        if self.complete and self.watch_since is None:
            self.watch_since = time.time()
        self.last_scan = now()

    def read_status(self, project=None):
        path = self.directory / "Status.json"

        def ingest(db, retry):
            health = sidecar(db, self.source, path, self, retry)
            # Publish the durable observation and its index in one FULL
            # commit. There is no second disk flush before the next change.
            more = project(db) if project and health and db.in_transaction else False
            return health, more

        health, more = self.store.run(ingest, self.on_status is not None)
        if health is None:
            # One retry outside the store lock, only for an unreadable write.
            # Deletion and complete snapshots (including invalid flags) never wait.
            time.sleep(.008)
            health, more = self.store.run(ingest, False)
        self.status_health = health
        return more

    def tick(self, interval):
        clock = time.monotonic()
        if clock - self.last_sidecars >= interval:
            for name in SIDECARS:
                if name == "Status.json":
                    self.read_status()
                else:
                    self.store.run(sidecar, self.source, self.directory / name, self)
            self.last_sidecars = time.monotonic()
            if clock - self.last_heartbeat >= 30:
                self.heartbeat()
                self.last_heartbeat = clock
        if self.iteration is None:
            self.iteration = self.scan()
        deadline = time.monotonic() + 0.1
        try:
            while time.monotonic() < deadline:
                if next(self.iteration, False) is False:
                    self.iteration = None
                    return False
        except OSError as exc:
            self.directory_error = str(exc)[:200]
            self.store.run(diagnostic, self.source, "", self.directory_error)
            self.complete = False
            self.iteration = None
            return False
        except BaseException:
            self.iteration.close()
            self.iteration = None
            raise
        return True

    def heartbeat(self):
        self.store.run(
            lambda db: db.execute(
                "UPDATE journal_sources SET last_poll=? WHERE id=?",
                (now(), self.source),
            )
        )

    def close(self):
        if self.iteration:
            self.iteration.close()
        self.heartbeat()

    def activity_samples(self, records):
        """Relative monotonic seconds and mean committed events/s for measured intervals."""
        end = time.monotonic()
        elapsed = end - self.sample_time
        if elapsed >= 1:
            if elapsed <= 10 and records >= self.sample_records:
                self.activity.append(
                    (self.sample_time, end, (records - self.sample_records) / elapsed)
                )
            self.sample_time, self.sample_records = end, records
        return [
            [round(start - end, 3), round(stop - end, 3), round(rate, 2)]
            for start, stop, rate in self.activity
            if stop > end - 60
        ]

    def metrics(self, db):
        records, damaged, generations = db.execute(
            "SELECT coalesce(sum(events),0),coalesce(sum(damaged),0),count(*) FROM generations"
        ).fetchone()
        recent = [
            dict(row)
            for row in db.execute(
                """SELECT seq,substr(event,1,160) AS event,substr(source_time,1,64) AS source_time,
                      observed_at,filename FROM observations
               WHERE kind='event' ORDER BY seq DESC LIMIT 5"""
            )
        ]
        sources = [
            dict(row)
            for row in db.execute(
                """SELECT s.name,s.observed_at,s.status,o.source_time,o.observed_at AS processed_at,s.latest
               FROM sidecars s LEFT JOIN observations o ON o.seq=s.latest WHERE s.source=? ORDER BY s.name""",
                (self.source,),
            )
        ]
        last_gap = db.execute(
            "SELECT last_poll,resumed FROM observation_gaps WHERE source=? ORDER BY rowid DESC LIMIT 1",
            (self.source,),
        ).fetchone()
        damage = db.execute(
            "SELECT filename,position,error FROM read_errors ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        size = 0
        for path in (self.store.path, self.store.path.with_suffix(".sqlite-wal")):
            try:
                size += path.stat().st_size
            except FileNotFoundError:
                pass
        return {
            "records": records,
            "damaged": damaged,
            "generations": generations,
            "revision": db.execute(
                "SELECT coalesce(max(seq),0) FROM observations"
            ).fetchone()[0],
            "last_event": recent[0] if recent else None,
            "recent_events": recent,
            "activity": self.activity_samples(records),
            "inventory_ready": self.inventory_ready,
            "directory_error": self.directory_error,
            "sidecars": sources,
            "storage_bytes": size,
            "done": self.done,
            "total": self.total,
            "complete": self.complete,
            "scan_time": self.last_scan,
            "pending": db.execute(
                "SELECT count(*) FROM journal_files WHERE source=? AND pending>0",
                (self.source,),
            ).fetchone()[0],
            "error": self.directory_error or self.scan_error,
            "last_damage": dict(damage) if damage else None,
            "last_gap": dict(last_gap) if last_gap else None,
            "import_id": self.import_id,
        }
