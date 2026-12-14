"""System owns provider reads and snapshots. Core owns all task and audit state."""

import asyncio
from contextlib import suppress
from threading import Event
from datetime import UTC, datetime
import json
import logging
import time

from marvin.core.modules import System
from marvin.core.storage import audit
from marvin.core.observations import drain_outbox
from . import history
from .collect import collect
from .contracts import EventFilter
from .sources import SOURCES
from .slow_monitor import INTERVALS, STATIC

KIND = "system_diagnostics"


def grant_for(category):
    if category == "events":
        return "system_event_metadata"
    if category in ("adapters", "connections", "reachability"):
        return "system_network"
    return "system_inventory"


class SystemDiagnostics(System):
    def __init__(self, context):
        super().__init__(context.stores.get("system"))
        self.delivery = None
        self.changed = asyncio.Event()
        self.jobs, self.bus, self.probe = context.jobs, context.bus, context.probe
        if self.jobs and self.probe:
            from .file_service import Files
            from .monitor import Monitor
            from .sensor_package import SensorPackage
            self.monitor = Monitor(self)
            self.sensor_package = SensorPackage(self)
            from .lifecycle import Lifecycle
            self.files = Files(self)
            from .commands import Commands
            self.commands = Commands(self)
            self.lifecycle = Lifecycle(self)
            self.jobs.register_handler(KIND, self.execute)

    def health(self):
        status = super().health()
        if hasattr(self, "files"):
            status["file_folder"] = str(self.files.scope.root or "")
            status["file_scopes"] = self.files.scope.list()
            status["file_scope_error"] = self.files.scope.load_error
        return status

    async def start(self):
        await super().start()
        if hasattr(self, "monitor"):
            self.loop = asyncio.get_running_loop()
            self.files.analysis.start()
            self.monitor.start()
        if self.probe and self.delivery is None and self.publish_observation:
            self.changed.set()
            self.delivery = asyncio.create_task(self.deliver_observations())

    async def stop(self):
        if hasattr(self, "commands"):
            await asyncio.to_thread(self.commands.stop_session)
        if hasattr(self, "monitor"):
            await self.files.analysis.stop()
            await self.monitor.stop()
            if self.sensor_package.task:
                await self.sensor_package.task
        await super().stop()
        self.changed.set()
        if self.delivery:
            await self.delivery
            self.delivery = None
        if self.jobs and self.probe:
            await asyncio.to_thread(self.jobs.cancel_provider, KIND)
            await self.lifecycle.stop()

    async def deliver_observations(self):
        def publish(item):
            if datetime.now(UTC) >= item.expires_at:
                raise ValueError("expired")
            kind = next(k for k in self.manifest.event_kinds if k.name == item.kind)
            if kind.scoped:
                try:
                    self.authorize_observation(kind.name, item.subject_id)
                except (ValueError, OSError):
                    raise ValueError("expired") from None
            self.probe.check(kind.read_permission)
            return self.publish_observation(item)

        while self.state == "running":
            self.changed.clear()
            try:
                count = await asyncio.to_thread(
                    drain_outbox, self.store, publish
                )
                if count == 32:
                    continue
            except Exception as exc:
                # A failed receiver must not fail the diagnostic or lose its pending receipt.
                if not isinstance(exc, ValueError) or str(exc) not in {
                    "unavailable",
                    "queue_full",
                    "permission_denied",
                    "source_unavailable",
                }:
                    logging.getLogger(__name__).warning(
                        "Observation delivery: %s", type(exc).__name__
                    )
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=30)
                except TimeoutError:
                    pass
                continue
            if self.state == "running":
                await self.changed.wait()

    def authorize_observation(self, kind, scope):
        if kind == "system.file_analysis_completed":
            self.files.analysis.completion_receipt(scope)
            return
        if kind == "system.folder_growth" and scope.startswith("snapshot."):
            return self.files.analysis.authorize_growth(scope.removeprefix("snapshot."))
        raise ValueError("permission_denied")

    def register_tools(self, gateway):
        if self.probe and self.jobs:
            from .tools import register

            from .file_tools import register as register_files
            register(gateway, self)
            register_files(gateway, self.files)
            from .lifecycle_tools import register as register_lifecycle
            register_lifecycle(gateway, self.lifecycle)
            from .commands import register as register_commands
            register_commands(gateway, self.commands)
            from .monitor_tools import register as register_monitor
            register_monitor(gateway,self)

    def bind_operations(self, ops):
        ops.register_provider("windows_command", self.commands)
        ops.register_provider("application_lifecycle", self.lifecycle)
        ops.register_provider("file_changes", self.files.operations)

    def generation(self, category):
        self.check(category)
        return self.probe.access.generation("system_inventory", grant_for(category))

    def check(self, category, epoch=None):
        if self.state != "running" or self.store is None:
            raise ValueError("source_unavailable")
        epoch = self.probe.check("system_inventory", epoch)
        self.probe.check(grant_for(category), epoch)
        return epoch

    async def submit(self, category, key, event_filter):
        epoch = self.probe.access.generation("system_inventory", grant_for(category), "jobs")
        self.check(category, epoch)
        self.probe.check("jobs", epoch)
        if event_filter is not None and category != "events":
            raise ValueError("invalid_argument")
        plan = [
            {
                "source": src.key,
                "category": category,
                "epoch": epoch,
                "session": self.probe.access.session_id,
                "filter": event_filter.model_dump(mode="json") if event_filter else {},
            }
            for src in SOURCES[category]
        ]

        def authorize():
            self.check(category, epoch)
            self.probe.check("jobs", epoch)

        identifier = await asyncio.to_thread(
            self.jobs.submit_provider, KIND, "mcp-system-" + key, plan, authorize
        )
        self.jobs.wake.set()
        return identifier

    async def execute(self, identifier, plan, progress):
        category = plan[0]["category"]
        if category not in STATIC:
            return await self._execute(identifier, plan, progress)
        # Jobs owns one provider lane. Explicit refresh always reads native sources.
        # Let any in-flight automatic source finish but discard its superseded batch.
        monitor = self.monitor
        monitor.manual_category = category
        monitor.inventory_deadlines.pop(category, None)
        try:
            return await self._execute(identifier, plan, progress)
        finally:
            monitor.manual_category = None
            monitor.inventory_wake.set()

    async def _execute(self, identifier, plan, progress):
        request = plan[0]
        category, epoch = request["category"], request["epoch"]
        withdrawn = Event()

        def authorize():
            if withdrawn.is_set() or self.probe.access.session_id != request["session"]:
                raise ValueError("permission_denied")
            self.check(category, epoch)
            self.probe.check("jobs", epoch)

        authorize()
        sources = SOURCES[category]
        if [step["source"] for step in plan] != [s.key for s in sources]:
            raise ValueError("unsupported")
        opts = (
            EventFilter.model_validate(request["filter"]).bounds()
            if category == "events"
            else {}
        )
        reports, rows = [], []
        for idx, source in enumerate(sources):
            authorize()
            reading = asyncio.create_task(collect(source, opts))
            try:
                while not reading.done():
                    await asyncio.wait({reading}, timeout=0.25)
                    authorize()
                report, batch = reading.result()
            finally:
                if not reading.done():
                    reading.cancel()
                    with suppress(asyncio.CancelledError):
                        await reading
            reports.append(report)
            rows.extend(batch)
            await progress(idx + 1)
        writing = asyncio.create_task(
            asyncio.to_thread(
                self.store.run,
                history.save,
                identifier,
                category,
                reports,
                rows,
                authorize,
            )
        )
        try:
            seq = await asyncio.shield(writing)
        except asyncio.CancelledError:
            withdrawn.set()
            with suppress(ValueError):
                await writing
            raise
        if category in STATIC and rows and not self.monitor.stopped:
            generation = self.monitor.permission("system_inventory", grant_for(category))
            if generation is not None and generation <= epoch:
                self.monitor.inventory_deadlines[category] = generation, time.monotonic() + INTERVALS[category]
        self.bus.publish("system", seq)
        self.changed.set()
        return {"snapshot_id": identifier}

    def dashboard_snapshot(self):
        """Read the completion time of the last permitted saved diagnostic."""
        try:
            epoch = self.check("hardware")
            allowed = []
            for category in SOURCES:
                try:
                    self.check(category, epoch)
                except ValueError:
                    continue
                allowed.append(category)
            row = self.store.run(lambda db: db.execute(
                """SELECT category, json_extract(info,'$.completed_at') AS completed_at
                   FROM diagnostic_snapshots WHERE category IN (SELECT value FROM json_each(?))
                   ORDER BY seq DESC LIMIT 1""", (json.dumps(allowed),)
            ).fetchone())
            if row:
                self.check(row["category"], epoch)
                return dict(row)
        except ValueError:
            pass
        return None

    async def committed_observations(
        self, revision: int, offset: int = 0, limit: int = 20
    ):
        """Local producer API for an EventBus ('system', revision) receipt."""
        if offset < 0 or not 1 <= limit <= 20 or self.store is None:
            raise ValueError("invalid_argument")
        row = await asyncio.to_thread(
            self.store.run,
            lambda db: db.execute(
                "SELECT id,category FROM diagnostic_snapshots WHERE seq=?", (revision,)
            ).fetchone(),
        )
        if not row:
            raise ValueError("source_unavailable")
        identifier, category = row
        return await self.read(
            category, history.observations, identifier, category, offset, limit
        )

    async def read(self, category, action, *args):
        epoch = self.check(category)
        data = await asyncio.to_thread(self.store.run, action, *args)
        self.check(category, epoch)
        await asyncio.to_thread(
            self.jobs.core.run, audit, "system.read." + action.__name__, category
        )
        self.check(category, epoch)
        return data


def build(context):
    return SystemDiagnostics(context)
