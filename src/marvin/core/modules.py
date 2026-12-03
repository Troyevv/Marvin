"""Built-in modules own their stores; notifications can be reconciled from SQLite."""

import asyncio
import os
import time
from pathlib import Path
from datetime import datetime
import psutil
import pysqlite3
from .catalog import CATALOG, Manifest
from .models import now
from .vision import VisionProviders
from .storage import audit


class EventBus:
    def __init__(self):
        self.subscribers = set()

    def subscribe(self):
        queue = asyncio.Queue(maxsize=64)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue):
        self.subscribers.discard(queue)

    def publish(self, module, revision):
        for queue in self.subscribers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait((module, revision))


class Module:
    def __init__(self, manifest, settings):
        self.manifest = manifest
        self.settings = settings
        self.state = "stopped"
        self.error = None

    def register_tools(self, gateway):
        """Install this instance's trusted handlers at composition time."""

    async def start(self):
        self.state = "running"
        self.error = None

    async def stop(self):
        self.state = "stopped"

    def health(self):
        return {
            "name": self.manifest.name,
            "version": self.manifest.version,
            "api_version": self.manifest.api_version,
            "dependencies": self.manifest.dependencies,
            "tools": self.manifest.tools,
            "builtin": self.manifest.builtin,
            "ui": self.manifest.ui,
            "capabilities": self.manifest.capabilities,
            "settings": self.settings,
            "state": self.state,
            "error": self.error,
        }


class EDGPT(Module):
    def register_tools(self, gateway):
        from marvin.mcp.operation_tools import register_edgpt
        register_edgpt(gateway, self)

    def __init__(self, store, bus, source, interval=1, jobs=None):
        super().__init__(
            CATALOG.modules["edgpt"], {"interval": interval}
        )
        self.store, self.bus, self.source = store, bus, Path(source) / "Status.json"
        self.jobs = jobs
        self.task = self.collector = None
        self.available = self.last_observation = self.revision = None
        self.game_running = None
        self.game_checked = 0
        self.metrics = {}
        self.reported = False
        self.last_report = 0

    def observe(self):
        if os.name == "nt" and time.monotonic() - self.game_checked > 30:
            self.game_checked = time.monotonic()
            try:
                self.game_running = any(
                    (p.info["name"] or "").casefold()
                    in {"elitedangerous64.exe", "elitedangerous.exe"}
                    for p in psutil.process_iter(["name"])
                )
            except psutil.Error:
                self.game_running = None
        if self.collector is None:
            from marvin.edgpt.collector import Collector
            self.collector = Collector(self.store, self.source.parent)
        c = self.collector
        more = c.tick(self.settings["interval"])
        if not more or time.monotonic() - self.last_report >= 0.5:
            metrics = self.store.run(c.metrics)
            if self.jobs and not self.reported:
                state = (
                    "failed"
                    if metrics["error"]
                    else "succeeded"
                    if c.complete
                    else "running"
                )
                state = self.jobs.import_progress(
                    c.import_id, c.source, c.done, c.total, state, metrics["error"]
                )
                self.reported = state == "succeeded"
            self.metrics = metrics
            self.last_report = time.monotonic()
        return more

    async def collect(self):
        while not self.stopping.is_set():
            old_revision = self.metrics.get("revision")
            try:
                more = await asyncio.to_thread(self.observe)
                self.available, self.revision, self.last_observation = (
                    self.collector.status_health
                )
                self.state, self.error = "running", None
                revision = self.metrics.get("revision")
                if revision is not None and revision != old_revision:
                    self.bus.publish("edgpt", revision)
                if more:
                    continue
            except Exception as exc:  # noqa: BLE001 - retry from committed offsets
                self.state = "degraded"
                self.error = (
                    getattr(exc, "sqlite_errorname", None)
                    or str(exc)[:180]
                    or type(exc).__name__
                )
                if self.jobs and self.collector and not self.reported:
                    c = self.collector
                    try:
                        await asyncio.to_thread(
                            self.jobs.import_progress,
                            c.import_id,
                            c.source,
                            c.done,
                            c.total,
                            "failed",
                            self.error,
                        )
                    except (OSError, pysqlite3.Error):
                        pass  # core.sqlite can be on the same full disk
            try:
                await asyncio.wait_for(self.stopping.wait(), self.settings["interval"])
            except TimeoutError:
                pass

    async def start(self):
        if self.store is None:
            raise RuntimeError("storage_unavailable")
        if self.task is None:
            await super().start()
            self.stopping = asyncio.Event()
            self.task = asyncio.create_task(self.collect())

    async def stop(self):
        if self.task:
            self.stopping.set()
            await self.task
            self.task = None
            c, self.collector = self.collector, None
            if c:
                try:
                    await asyncio.to_thread(c.close)
                except (OSError, pysqlite3.Error) as exc:
                    self.error = str(exc)[:180]
                if self.jobs and not self.reported:
                    try:
                        await asyncio.to_thread(
                            self.jobs.import_progress,
                            c.import_id,
                            c.source,
                            c.done,
                            c.total,
                            "interrupted",
                        )
                    except (OSError, pysqlite3.Error) as exc:
                        self.error = str(exc)[:180]
            self.reported = False
        await super().stop()

    def source_observation(self):
        """Last observed availability change, without path or game payload."""
        if self.state != "running" or not self.store:
            return None
        row = self.store.run(
            lambda db: db.execute(
                "SELECT revision,available,observed FROM source_health WHERE source='Status.json'"
            ).fetchone()
        )
        if row:
            return row[0], bool(row[1]), datetime.fromisoformat(row[2]).timestamp()
        return None

    def health(self):
        return {
            **super().health(),
            "collector": self.metrics,
            "collecting": self.task is not None,
            "source_available": self.available,
            "source_path": str(self.source),
            "source_directory": str(self.source.parent),
            "source_time": next(
                (
                    s["source_time"]
                    for s in self.metrics.get("sidecars", ())
                    if s["name"] == "Status.json"
                ),
                None,
            ),
            "observed_at": self.last_observation,
            "game_running": self.game_running if self.state == "running" else None,
            "revision": self.revision,
        }


class System(Module):
    def __init__(self, store):
        super().__init__(CATALOG.modules["system"], {})
        self.store = store

    async def start(self):
        if self.store is None:
            raise RuntimeError("storage_unavailable")
        if self.state != "running":
            await asyncio.to_thread(
                self.store.run,
                lambda db: db.execute(
                    "INSERT OR REPLACE INTO module_health VALUES ('system',?)", (now(),)
                ),
            )
            await super().start()


class DesktopModule(Module):
    def register_tools(self, gateway):
        desktop = getattr(gateway.probe, "desktop", None)
        if desktop is not None:
            from marvin.mcp.desktop_tools import register
            register(gateway, desktop)


class DotModule(Module):
    def register_tools(self, gateway):
        if self.requests:
            from marvin.mcp.dot_tools import register
            register(gateway, self.requests.service, self.requests, gateway.probe)

    def __init__(self, store):
        super().__init__(CATALOG.modules["dot"], {})
        self.store = store
        self.monitor = self.requests = self.worker = None

    async def start(self):
        if self.store is None:
            raise ValueError("storage_unavailable")
        if self.monitor and self.worker is None:
            self.stopping = asyncio.Event()
            self.worker = asyncio.create_task(self.monitor(self.stopping))
        await super().start()

    async def stop(self):
        if self.worker is not None:
            self.stopping.set()
            await self.worker
            self.worker = None
        if self.requests:
            await self.requests.close()
        await super().stop()


class UnavailableModule(Module):
    async def start(self):
        raise ValueError("source_unavailable")


class Registry:
    def __init__(self, stores, bus, access=None, jobs=None):
        self.vision_providers = VisionProviders()
        self.core = stores.get("core")
        self.access = access
        self.lifecycle = asyncio.Lock()
        modules = [
            System(stores.get("system")),
            DesktopModule(CATALOG.modules["desktop"], {}),
        ]
        if "edgpt" in CATALOG.modules:
            try:
                from marvin.edgpt.source import journal_directory
                modules.append(EDGPT(stores.get("edgpt"), bus, journal_directory(), jobs=jobs))
            except Exception as error:
                module = UnavailableModule(CATALOG.modules["edgpt"], {})
                module.state, module.error = "degraded", type(error).__name__
                modules.append(module)
        if "dot" in CATALOG.modules:
            modules.append(DotModule(stores.get("dot")))
        self.modules = {}
        for module in modules:
            self.register(module)

    def register(self, module):
        name = module.manifest.name
        catalog = self.access.catalog if self.access else CATALOG
        if name in self.modules or catalog.modules.get(name) != module.manifest:
            raise ValueError(f"invalid_provider: {name}")
        self.modules[name] = module

    def load_source(self):
        row = self.core.run(
            lambda db: db.execute(
                "SELECT value FROM local_preferences WHERE name='journal_folder'"
            ).fetchone()
        )
        if row and isinstance(self.modules.get("edgpt"), EDGPT):
            self.modules["edgpt"].source = Path(row[0]) / "Status.json"

    async def set_journal_folder(self, folder):
        async with self.lifecycle:
            await self._set_journal_folder(folder)

    async def _set_journal_folder(self, folder):
        if not folder.is_absolute() or not await asyncio.to_thread(folder.is_dir):
            raise ValueError("Папка журналов недоступна")
        module = self.modules["edgpt"]
        await asyncio.to_thread(
            self.core.run,
            lambda db: db.execute(
                "INSERT OR REPLACE INTO local_preferences VALUES ('journal_folder',?)",
                (str(folder),),
            ),
        )
        running = module.task is not None
        if running:
            await module.stop()
        module.source = folder / "Status.json"
        module.metrics = {}
        module.available = module.revision = module.last_observation = None
        if running:
            await module.start()

    def register_tools(self, gateway):
        for module in self.modules.values():
            try:
                with gateway.provider(module.manifest.name):
                    module.register_tools(gateway)
            except Exception as exc:
                module.registration_error = type(exc).__name__
                module.state, module.error = "degraded", module.registration_error
                if self.access:
                    self.access.module(module.manifest.name, False)
        self.bind_tools(gateway.grants, gateway.probe.access.catalog.owners)

    def health(self, module):
        try:
            return module.health()
        except Exception as exc:
            if self.access:
                self.access.module(module.manifest.name, False)
            module.state, module.error = "degraded", type(exc).__name__
            return Module.health(module)

    def bind_tools(self, grants, owners):
        from dataclasses import replace

        for name, module in self.modules.items():
            module.manifest = replace(
                module.manifest,
                tools=tuple(
                    tool for tool, grant in grants.items() if owners[grant] == name
                ),
            )

    def settings(self):
        return self.core.run(
            lambda db: dict(db.execute("SELECT name,enabled FROM module_policy"))
        )

    async def configure(self, name, running):
        async with self.lifecycle:
            return await self._configure(name, running)

    async def _configure(self, name, running):
        if name not in self.modules:
            raise ValueError("unsupported")
        if self.access and name in self.access.modules and not running:
            await asyncio.to_thread(self.access.revoke_policy, name)
            self.access.module(name, False)

        def save(db):
            db.execute(
                "INSERT OR REPLACE INTO module_policy VALUES (?,?)",
                (name, int(running)),
            )
            audit(db, "module.enabled" if running else "module.disabled", name)

        await asyncio.to_thread(self.core.run, save)
        return await self.change(name, running)

    async def change(self, name, running):
        module = self.modules[name]
        if self.access and name in self.access.modules and not running:
            self.access.module(name, False)
        try:
            if running and getattr(module, "registration_error", None):
                raise ValueError("tool_registration_failed")
            if running and any(dep != "core" and (dep not in self.modules or self.modules[dep].state != "running")
                               for dep in module.manifest.dependencies):
                raise ValueError("dependency_unavailable")
            await (module.start() if running else module.stop())
        except Exception as exc:  # noqa: BLE001 - isolate built-in module failures
            if running:
                try:
                    await module.stop()
                except Exception:
                    pass  # Keep the original failure and deny access.
            module.state, module.error = "degraded", type(exc).__name__
        if self.access and name in self.access.modules and running:
            self.access.module(name, module.state == "running")
        return self.health(module)
