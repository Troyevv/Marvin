import asyncio
import base64
import json
from contextlib import suppress
from threading import Event
import time
from uuid import uuid4

from marvin.core.storage import audit
from . import disk_scan
from .file_operations import FileOperations
from .file_scope import FileScope, file_info, stream_identity, open_file

SCAN = "system_disk_scan"


class Files:
    def __init__(self, module):
        self.module = module
        self.store, self.jobs = module.store, module.jobs
        self.scope = FileScope(module.jobs.profile, persist=True)
        self.operations = FileOperations(
            self.scope, self.store, self.check, self.jobs.core
        )
        # Module composition runs once before the Task Manager starts its workers.
        if self.store is not None:
            self.store.run(self._discard_interrupted_scans)
        self.jobs.register_handler(SCAN, self.execute_scan, inspect=self.inspect_scan)

    def inspect_scan(self, plan):
        self.check("system_file_metadata")
        self.scope.current(plan[0]["selection"])

    @staticmethod
    def _discard_interrupted_scans(db):
        db.execute(
            "DELETE FROM file_entries WHERE scan NOT IN (SELECT id FROM file_scans)"
        )
        db.execute("DELETE FROM file_scan_progress")

    def check(self, grant, epoch=None):
        if self.module.state != "running":
            raise ValueError("source_unavailable")
        return self.module.probe.check(grant, epoch)

    def scan_plan(self, directory, token):
        epoch = self.module.probe.access.generation("system_file_metadata", "jobs")
        return [dict(directory=directory, selection=token, epoch=epoch,
                     session=self.module.probe.access.session_id)]

    async def submit(self, directory, key, scope_id=None, *, reuse_active=False):
        _, token = self.scope.current(scope_id)
        plan = self.scan_plan(directory, token)
        epoch = plan[0]["epoch"]
        self.check("system_file_metadata", epoch)

        def authorize():
            self.scope.current(token)
            self.check("system_file_metadata", epoch)
            self.check("jobs", epoch)

        def verify():
            with self.scope.pinned(directory, token, directory=True):
                authorize()

        await asyncio.to_thread(verify)
        identifier = await asyncio.to_thread(
            self.jobs.submit_provider, SCAN, "mcp-disk-" + key, plan, authorize,
            reuse_active=reuse_active,
        )
        self.jobs.wake.set()
        return identifier

    async def execute_scan(self, identifier, plan, progress):
        req = plan[0]
        stop = Event()

        def authorize():
            self.scope.current(req["selection"])
            if stop.is_set() or self.module.probe.access.session_id != req["session"]:
                raise ValueError("permission_denied")
            self.check("system_file_metadata", req["epoch"])
            self.check("jobs", req["epoch"])

        def run():
            timings = dict(
                directories=0,
                pin_seconds=0.0,
                metadata_samples=0,
                sampled_metadata_seconds=0.0,
                batches=0,
                rows=0,
                store_wait_seconds=0.0,
                store_write_seconds=0.0,
            )
            started = time.monotonic()
            last = started
            previous = 0

            def report(count, *, final=False):
                nonlocal last, previous
                stamp = time.monotonic()
                if stamp <= last or (not final and stamp - last < 0.5):
                    return

                def save(db):
                    authorize()
                    db.execute(
                        "INSERT OR REPLACE INTO file_scan_progress VALUES(?,?,?)",
                        (identifier, req["selection"], count),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO scan_measurements VALUES(?,?,?,?,?,?,?)",
                        (
                            identifier,
                            req["selection"],
                            count,
                            stamp - started,
                            (count - previous) / (stamp - last),
                            time.time(),
                            json.dumps(timings),
                        ),
                    )
                    authorize()

                self.store.run(save)
                last, previous = stamp, count

            self.store.run(
                lambda db: db.execute(
                    "DELETE FROM scan_measurements WHERE job IN (SELECT job FROM scan_measurements ORDER BY observed DESC LIMIT -1 OFFSET 31)"
                )
            )
            published = False

            def flush(rows):
                authorize()
                waiting = time.perf_counter()

                def write(db):
                    timings["store_wait_seconds"] += time.perf_counter() - waiting
                    db.executemany(
                        "INSERT INTO file_entries VALUES(?,?,?,?,?)",
                        ((identifier, *row) for row in rows),
                    )

                before = timings["store_wait_seconds"]
                self.store.run(write)
                timings["batches"] += 1
                timings["rows"] += len(rows)
                timings["store_write_seconds"] += (
                    time.perf_counter()
                    - waiting
                    - (timings["store_wait_seconds"] - before)
                )

            try:
                summary, rows = disk_scan.scan(
                    self.scope,
                    req["selection"],
                    req["directory"],
                    authorize,
                    report,
                    flush=flush,
                    timings=timings,
                )
                report(summary["observed_entries"], final=True)
                self.store.run(
                    disk_scan.save_scan,
                    identifier,
                    req["selection"],
                    summary,
                    rows,
                    authorize,
                )
                published = True
            finally:
                if not published:
                    self.store.run(
                        lambda db: db.execute(
                            "DELETE FROM file_entries WHERE scan=?", (identifier,)
                        )
                    )
                self.store.run(
                    lambda db: db.execute(
                        "DELETE FROM file_scan_progress WHERE id=?", (identifier,)
                    )
                )

        worker = asyncio.create_task(asyncio.to_thread(run))
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            stop.set()
            with suppress(ValueError):
                await worker
            raise
        await progress(1)
        return {"scan_id": identifier}

    def measurements(self, identifier):
        epoch = self.check("system_file_metadata")
        row = self.store.run(
            lambda db: db.execute(
                "SELECT scope,entries,elapsed,rate,observed,phases FROM scan_measurements WHERE job=?",
                (identifier,),
            ).fetchone()
        )
        if row:
            with self.scope.pinned(".", row["scope"], directory=True):
                self.check("system_file_metadata", epoch)
                return {
                    k: row[k] for k in ("entries", "elapsed", "rate", "observed")
                } | {"phases": json.loads(row["phases"])}

    def find(self, identifier, *filters, scope_id=None):
        epoch = self.check("system_file_metadata")
        _, token = self.scope.current(scope_id)

        def read(db):
            row = db.execute(
                "SELECT entries FROM file_scan_progress WHERE id=? AND selection=?",
                (identifier, token),
            ).fetchone()
            if row:
                return dict(
                    progress_entries=row[0], items=[], summary=None, next_offset=None
                )
            return disk_scan.page(db, identifier, token, *filters)

        value = self.store.run(read)
        self.check("system_file_metadata", epoch)
        with self.scope.pinned(".", token, directory=True):
            pass
        return value

    async def read(
        self,
        relative,
        offset,
        length,
        *,
        recipient="Ответ на текущий запрос MCP",
        scope_id=None,
    ):
        epoch = self.check("system_file_read")
        _, token = self.scope.current(scope_id)

        def inspect():
            with self.scope.pinned(relative, token) as path:
                return str(path), file_info(path)

        path, before = await asyncio.to_thread(inspect)
        if offset > before.size:
            raise ValueError("invalid_argument")
        request = uuid4().hex
        deadline = time.monotonic() + 30

        def log(event):
            self.jobs.core.run(audit, "file_read." + event, request)

        try:
            await asyncio.to_thread(log, "requested")
            accepted = await asyncio.to_thread(
                self.module.probe.window.call,
                "system_file_read",
                epoch,
                dict(
                    file=path,
                    byte_range=f"{offset} + {length}",
                    recipient=recipient,
                ),
            )
            if accepted is not True:
                raise ValueError("permission_denied")

            def authorize():
                self.check("system_file_read", epoch)
                self.scope.current(token)
                if time.monotonic() >= deadline:
                    raise ValueError("permission_denied")

            def fetch():
                authorize()
                with self.scope.pinned(relative, token) as p, open_file(p) as stream:
                    if stream_identity(stream) != before:
                        raise ValueError("stale_target")
                    authorize()
                    stream.seek(offset)
                    data = stream.read(length)
                    if stream_identity(stream) != before:
                        raise ValueError("stale_target")
                return dict(
                    path=relative,
                    offset=offset,
                    length=len(data),
                    size=before.size,
                    encoding="base64",
                    data=base64.b64encode(data).decode("ascii"),
                )

            value = await asyncio.to_thread(fetch)
            await asyncio.to_thread(log, "authorized_transfer")
            authorize()
            return value
        except (ValueError, OSError, asyncio.CancelledError):
            await asyncio.to_thread(log, "denied")
            raise
