"""One Runtime provider. Jobs serializes heavy work across all save sources."""

import asyncio
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import tempfile
import threading
import time
from uuid import uuid4

import pysqlite3

from marvin.core.models import now
from marvin.core.modules import Module
from marvin.system.directory_watch import DirectoryWatch
from marvin.system.file_scope import FileScope, filesystem_errors, open_file

from . import discovery, profiles
from .descriptor import DESCRIPTOR, JOB, READ
from .imports import copy_input, effective, run_decoder
from .repository import Repository


@contextmanager
def open_journal(store, item):
    path = Path(item.target.location)
    scope = FileScope(store.path.parent)
    scope.entries[item.id] = path.parent, item.target.identity
    with scope.pinned(path.name, item.id) as leaf, open_file(leaf, append_reader=True) as stream:
        yield stream


def build(context):
    return Gaming(context)


class Gaming(Module):
    def __init__(self, context):
        super().__init__(DESCRIPTOR, {})
        self.access = context.registry.access
        self.jobs = context.jobs
        self.store = context.stores.get("gaming")
        self.sources = {}
        self.games = {}
        self.live = set()
        self.cursors = {}
        self.lock = threading.RLock()
        self.observer = None
        self.revision = 0
        if self.jobs:
            self.jobs.register_handler(JOB, self.run, inspect=self.inspect)

    def bind_operations(self, operations):
        from marvin.gaming.protocol.actions import Actions
        self.actions = Actions(self, operations)

    def assistant_context(self, process, pid):
        from .read import assistant_context
        if process.casefold() == "x4.exe" and getattr(self, "x4", None):
            live = self.x4.assistant(pid)
            if live:
                return live
        save = assistant_context(self, process)
        if process.casefold() == "stellaris.exe":
            return self.connections.stellaris.assistant(pid, save) or save
        return save

    def register_tools(self, gateway):
        from .tools import register, register_live

        register(gateway, self)
        register_live(gateway, self)

    def initialize(self):
        self.repo = Repository(self.store)
        root = self.repo.directory
        self.profiles, self.errors = profiles.load(root / "gaming-profiles")
        from marvin.gaming.protocol.connections import Connections
        self.connections = Connections(self.store, self.access, file_scope=FileScope)
        self.connections.open_file = open_journal
        from .x4_live.runtime import Manager
        self.x4 = self.connections.x4 = Manager(self)
        self.connections.x4_points = {}
        from .stellaris_live import Bridge
        from .stellaris_live.install import Deployment
        self.connections.stellaris = Bridge(self.connections)
        self.stellaris = Deployment()
        self.sources = self.repo.restore(self.profiles)
        self.games, self.live = {}, set()
        self.manual = {k: Path(v) for k, v in self.repo.execute("SELECT game,root FROM installations")}
        self.proposals = {}
        self.catalog_revision = uuid4().hex
        self.catalog_cards = None
        self.cursors.clear()
        if self.jobs:
            self.jobs.cancel_provider(JOB)
        # Only private staging folders from a previous interrupted worker.
        for path in root.glob("gaming-stage-*"):
            if not re.fullmatch("gaming-stage-[a-z0-9_]{8}", path.name):
                continue
            if path.is_dir() and not path.is_symlink() and not path.is_junction():
                (path / "input.bin").unlink(missing_ok=True)
                if not any(path.iterdir()):
                    path.rmdir()

    async def start(self):
        if self.state == "running":
            return
        if not self.store or not self.jobs:
            raise ValueError("source_unavailable")
        self.loop = asyncio.get_running_loop()
        await asyncio.to_thread(self.initialize)
        await super().start()
        from marvin.gaming.protocol.collect import Supervisor

        if self.jobs.operations and not hasattr(self, "actions"):
            self.bind_operations(self.jobs.operations)
        self.connections.actions = getattr(self, "actions", None)
        self.connections.publisher = self.publish_observation
        self.supervisor = Supervisor(self.connections)
        self.observer = asyncio.create_task(self.observe())

    def authorize_observation(self, kind, subject):
        self.connections.check_event(kind, subject)

    async def stop(self):
        await super().stop()
        if self.observer:
            await self.supervisor.close()
            self.observer.cancel()
            await asyncio.gather(self.observer, return_exceptions=True)
            self.observer = None

        def close():
            with self.lock:
                self.x4.close()
                for source in self.sources.values():
                    source.close()
                self.sources = {}
                self.cursors.clear()
                if self.jobs:
                    self.jobs.cancel_provider(JOB)

        await asyncio.to_thread(close)

    def authorize(self, source=None, generation=None, remote=False):
        if self.state != "running":
            raise ValueError("source_unavailable")
        current = self.access.generation(READ)
        if generation is not None and current != generation:
            raise ValueError("permission_denied")
        if source and (self.sources.get(source.id) is not source or remote and not source.remote):
            raise ValueError("permission_denied")
        return current

    def get(self, identifier):
        source = self.sources.get(identifier)
        if not source:
            raise ValueError("permission_denied")
        return source

    def inspect(self, plan):
        sid, generation, fingerprint, remote, _, _, remote_epoch = plan
        source = self.get(sid)
        self.authorize(source, generation, remote)
        if source.profile.fingerprint != fingerprint or remote and source.remote_epoch != remote_epoch:
            raise ValueError("permission_denied")
        return source

    def discover(self):
        profiles, manual = self.profiles, self.manual.copy()
        games, live = discovery.discover(profiles, manual)
        from .x4_live.runtime import choices
        self.x4.paths = choices(manual)
        suggestions = {k: discovery.roots(p) for k, p in self.profiles.items()}
        with self.lock:
            if self.state == "running" and self.profiles is profiles and self.manual == manual:
                if games != self.games or suggestions != self.proposals:
                    self.catalog_revision = uuid4().hex
                    self.catalog_cards = None
                self.games, self.live, self.proposals = games, live, suggestions

    async def observe(self):
        previous = scan = 0
        while self.state == "running":
            current = time.monotonic()
            try:
                if current >= scan:
                    await asyncio.to_thread(self.discover)
                    scan = current + 10
                await asyncio.to_thread(self.tick, current - previous > 15)
            except (OSError, ValueError, pysqlite3.Error):
                pass
            previous = current
            await asyncio.sleep(0.4)

    def tick(self, resumed=False):
        with self.lock:
            if self.state != "running":
                return
            self.x4.sync()
            for source in self.sources.values():
                try:
                    generation = self.authorize(source)
                except ValueError:
                    source.close()
                    source.generation = 0
                    continue
                try:
                    if source.retry_at > time.monotonic() and not resumed:
                        continue
                    with filesystem_errors():
                        if source.generation != generation or resumed:
                            source.dirty = True
                            source.generation = generation
                        if os.name == "nt":
                            if source.watch is None:
                                with source.scope.pinned(".", source.token, directory=True) as root:
                                    source.watch = DirectoryWatch(root)
                                source.dirty = True
                            changes = source.watch.changes()
                            if source.changed(changes):
                                source.dirty = True
                        if source.task:
                            row = self.jobs.provider_request(JOB, source.task)
                            if row["state"] in ("queued", "running"):
                                continue
                            source.task = source.active = source.progress = source.stage = None
                            if row["state"] == "cancelled":
                                source.failure = "cancelled"
                                source.rejected = row["plan"][4]
                        if source.dirty and source.budget:
                            source.dirty = False
                            self.refresh(source, automatic=True)
                except (OSError, ValueError, pysqlite3.Error):
                    source.close()
                    source.failure = "source_unavailable"
                    source.retry_at = time.monotonic() + 5

    def refresh(self, source, key=None, *, automatic=False):
        with self.lock:
            remote = key is not None
            generation = self.authorize(source, remote=remote)
            if remote:
                grant = f"{self.access.grant_identity(READ)}:{source.remote_epoch}"
                old = self.repo.execute(
                    "SELECT source,decision FROM decisions WHERE grant_id=? AND key=?", grant, key
                )
                if old:
                    if old[0][0] != source.id:
                        raise ValueError("invalid_argument")
                    return json.loads(old[0][1])
            reason = None
            if source.task:
                disposition = "already_running"
            elif not source.budget:
                disposition, reason = "deferred", "budget_invalid"
            else:
                try:
                    candidate = source.candidate()
                except ValueError as exc:
                    if str(exc) != "resource_limit":
                        raise
                    candidate = None
                    reason = "resource_limit"
                source.observed = now()
                stamp = candidate[1].model_dump_json() if candidate else None
                source.verified = False
                if reason:
                    source.failure, source.detail = reason, "catalog"
                    disposition = "deferred"
                elif not stamp:
                    source.failure = "waiting_for_save"
                    disposition = "waiting_for_save"
                elif source.stamp == stamp:
                    source.pending = False
                    source.failure = None
                    disposition = "unchanged"
                elif source.rejected == stamp and (
                    automatic
                    or remote
                    or source.failure == "resource_limit"
                    and source.limited == effective(source.budget, self.repo.directory)
                ):
                    disposition, reason = (
                        ("waiting_for_save" if source.failure == "incomplete" else "deferred"),
                        source.failure,
                    )
                elif automatic and not source.automatic:
                    source.pending = True
                    disposition, reason = "deferred", "paused"
                else:
                    try:
                        budget = effective(source.budget, self.repo.directory)
                        plan = [
                            source.id,
                            generation,
                            source.profile.fingerprint,
                            remote,
                            stamp,
                            budget.model_dump(),
                            source.remote_epoch,
                        ]
                        source.task = self.jobs.submit_provider(
                            JOB,
                            ("mcp-" if remote else "") + "gaming-" + uuid4().hex,
                            plan,
                            lambda: self.inspect(plan),
                        )
                        source.active = budget
                        source.stage = "queued"
                        source.detail = source.detected = None
                        source.pending = True
                        source.failure = None
                        self.loop.call_soon_threadsafe(self.jobs.wake.set)
                        disposition = "queued"
                    except ValueError as exc:
                        if str(exc) not in ("queue_full", "resource_limit"):
                            raise
                        disposition, reason = "deferred", str(exc)
                        source.failure = reason
                        source.dirty = reason == "queue_full"
            decision = dict(
                source_id=source.id,
                disposition=disposition,
                reason=reason,
                task_id=source.task,
                latest_snapshot_id=(source.latest or {}).get("snapshot_id"),
            )
            if remote:
                self.authorize(source, generation, True)
                self.repo.execute(
                    "INSERT INTO decisions VALUES(?,?,?,?)", grant, key, source.id, json.dumps(decision)
                )
            return decision

    async def run(self, identifier, plan, progress):
        cancelled = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(self.process, identifier, plan, cancelled))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled.set()
            await asyncio.gather(task, return_exceptions=True)
            raise

    def process(self, identifier, plan, cancelled):
        with self.lock:
            source = self.inspect(plan)
            stamp = plan[4]
            source.stage = "stabilizing"

        def check():
            if cancelled.is_set() or source.task != identifier:
                raise ValueError("cancelled")
            self.inspect(plan)

        def final():
            check()
            if self.jobs.provider_request(JOB, identifier)["cancel_requested"]:
                raise ValueError("cancelled")
            if source.candidate() != candidate:
                raise ValueError("waiting_for_save")

        try:
            check()
            if source.active is None or source.active.model_dump() != plan[5]:
                raise ValueError("permission_denied")
            candidate = source.candidate()
            if not candidate or candidate[1].model_dump_json() != stamp or cancelled.wait(0.35):
                raise ValueError("waiting_for_save")
            final()
            with tempfile.TemporaryDirectory(dir=self.repo.directory, prefix="gaming-stage-") as directory:
                source.stage = "copying"
                path, digest = copy_input(source, candidate, directory, check)
                prior = self.repo.execute(
                    "SELECT id FROM snapshots WHERE source=? AND digest=?", source.id, digest
                )
                body = None
                if not prior:
                    source.stage = "decoding"
                    body = run_decoder(source, path, check)
                source.stage = "publishing"
                with self.lock:
                    final()
                    source.verified = True
                    self.repo.publish(source, stamp, digest, body, final)
            return {"published": True}
        except (OSError, ValueError, pysqlite3.Error) as exc:
            code = str(exc)
            if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (32, 33):
                code = "waiting_for_save"
            if code not in {
                "cancelled",
                "permission_denied",
                "resource_limit",
                "incomplete",
                "unsupported_format",
                "unsupported_version",
                "waiting_for_save",
            }:
                code = "source_unavailable"
            with self.lock:
                source.failure = code
                source.verified = False
                if code == "waiting_for_save":
                    source.dirty = True
                    source.retry_at = time.monotonic() + 1
                elif code in ("resource_limit", "unsupported_format", "unsupported_version", "incomplete"):
                    source.rejected = stamp
                    source.limited = source.active
                    self.repo.execute(
                        """UPDATE sources SET rejected=?,failure=?,limited=?,detected=?,detail=?
                           WHERE id=?""",
                        stamp,
                        code,
                        source.active.model_dump_json(),
                        source.detected,
                        source.detail,
                        source.id,
                    )
            raise ValueError(code) from None

    def command(self, cmd):
        from .panel import command

        with self.lock:
            return command(self, cmd)
