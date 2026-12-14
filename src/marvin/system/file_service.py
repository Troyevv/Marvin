"""System file capabilities; metadata snapshots are process-local and native."""

from marvin.core.language import tr

import asyncio
import base64
import time
from uuid import uuid4

from marvin.core.ordinary import ordinary_access
from marvin.core.storage import audit
from .file_analytics import FileAnalytics, KIND as SCAN
from .file_operations import FileOperations
from .file_scope import FileScope, file_info, stream_identity, open_file
from .volume_history import _volume as volume_identity


class Files:
    def __init__(self, module):
        self.module = module
        self.store, self.jobs = module.store, module.jobs
        self.scope = FileScope(module.jobs.profile, persist=True)
        self.volume_cache = {}
        self.analysis = FileAnalytics(self)
        self.operations = FileOperations(self.scope, self.store, self.check, self.jobs.core,
                                         analysis=self.analysis)

    def check(self, grant, epoch=None):
        if self.module.state != "running":
            raise ValueError("source_unavailable")
        return self.module.probe.check(grant, epoch)

    async def submit(self, directory, key, scope_id=None, *, reuse_active=True,
                     admission="immediate", local=False, force=False):
        return await self.analysis.submit(directory, key, scope_id, admission=admission,
                                          local=local, force=force)

    def measurements(self, identifier):
        value = self.analysis.report(identifier, limit=1)
        return dict(entries=(value.get("progress") or {}).get("entries"),
                    elapsed=value.get("timings", {}).get("elapsed_seconds"),
                    rate=None, observed=value.get("created_at"), phases=value.get("timings", {}))

    def find(self, identifier, name_contains="", min_bytes=0, candidates_only=False,
             offset=0, limit=20, *, scope_id=None, revision=0):
        return self.analysis.report(identifier, scope_id, kind="files", name_contains=name_contains,
                                    min_bytes=min_bytes, candidates_only=candidates_only,
                                    offset=offset, limit=limit, revision=revision)

    def volume_space(self, scope_id):
        """Independent OS capacity reading, with no traversal or analytics DB."""
        import shutil
        try:
            epoch = self.check("system_inventory")
            root, token = self.scope.current(scope_id)
            key = volume_identity(self.scope.volumes.get(token, str(self.scope.identity_for(token)[0])).lower())
            cached = self.volume_cache.get(key)
            if cached and time.time() - cached["observed_at"] < 60:
                self.check("system_inventory", epoch)
                return dict(cached)
            with self.scope.metadata_pinned(".", token, directory=True):
                usage = shutil.disk_usage(root)
            value = dict(volume_id=key, capacity=usage.total, used=usage.used, free=usage.free,
                         observed_at=time.time(), quality="os")
            self.check("system_inventory", epoch)
            self.volume_cache[key] = value
            return dict(value)
        except (ValueError, OSError):
            return None

    def volume_history(self, scope_id, hours=24):
        from . import volume_history
        epoch = self.check("system_inventory")
        self.check("system_file_metadata", epoch)
        _, token = self.scope.current(scope_id)
        key = volume_identity(self.scope.volumes.get(token, str(self.scope.identity_for(token)[0])).lower())
        end = time.time()
        value = self.store.run(lambda db: dict(
            items=volume_history.samples(db, key, since=end-hours*3600, until=end),
            change24h=volume_history.change24h(db, key, now=end)))
        self.check("system_inventory", epoch)
        self.check("system_file_metadata", epoch)
        return value

    async def read(
        self,
        relative,
        offset,
        length,
        *,
        recipient=None,
        scope_id=None,
    ):
        epoch = self.check("system_file_read")
        _, token = self.scope.current(scope_id)

        @ordinary_access()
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
                    recipient=recipient if recipient is not None else tr("system.file_service", "Response to the current MCP request"),
                ),
            )
            if accepted is not True:
                raise ValueError("permission_denied")

            def authorize():
                self.check("system_file_read", epoch)
                self.scope.current(token)
                if time.monotonic() >= deadline:
                    raise ValueError("permission_denied")

            @ordinary_access()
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
