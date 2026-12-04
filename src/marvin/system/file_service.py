import asyncio
import base64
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

    async def submit(self, directory, key, scope_id=None):
        root, token = self.scope.current(scope_id)
        epoch = self.check("system_file_metadata")

        def authorize():
            self.scope.current(token)
            self.check("system_file_metadata", epoch)
            self.check("jobs", epoch)

        def verify():
            with self.scope.pinned(directory, token, directory=True):
                authorize()

        await asyncio.to_thread(verify)
        plan = [
            dict(
                directory=directory,
                selection=token,
                epoch=epoch,
                session=self.module.probe.access.session_id,
            )
        ]
        identifier = await asyncio.to_thread(
            self.jobs.submit_provider, SCAN, "mcp-disk-" + key, plan, authorize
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
            last = 0

            def report(count):
                nonlocal last
                if time.monotonic() - last > 0.25:
                    self.store.run(
                        lambda db: db.execute(
                            "INSERT OR REPLACE INTO file_scan_progress VALUES(?,?,?)",
                            (identifier, req["selection"], count),
                        )
                    )
                    last = time.monotonic()

            published = False

            def flush(rows):
                authorize()
                self.store.run(
                    lambda db: db.executemany(
                        "INSERT INTO file_entries VALUES(?,?,?,?,?)",
                        ((identifier, *row) for row in rows),
                    )
                )

            try:
                summary, rows = disk_scan.scan(
                    self.scope,
                    req["selection"],
                    req["directory"],
                    authorize,
                    report,
                    flush=flush,
                )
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
