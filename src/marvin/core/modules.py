"""Built-in modules own their stores; notifications can be reconciled from SQLite."""

import asyncio
import os
import time
import psutil
import stat as statmod
from .catalog import CATALOG, Manifest
from pathlib import Path

from .models import now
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
    def __init__(self, store, bus, source, interval=5):
        super().__init__(
            CATALOG.modules["edgpt"], {"interval": interval}
        )
        self.store, self.bus, self.source = store, bus, Path(source) / "Status.json"
        self.task = None
        self.available = None
        self.last_observation = None
        self.revision = None
        self.game_running = None
        self.game_checked = 0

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
        try:
            stat = self.source.stat()
            if not statmod.S_ISREG(stat.st_mode):
                raise OSError("Status.json is not a regular file")
            values = (1, stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            values = (0, None, None)

        def commit(db):
            old = db.execute(
                "SELECT available,modified_ns,size,revision FROM source_health WHERE source='Status.json'"
            ).fetchone()
            if old is not None and tuple(old)[:3] == values:
                return old[3]
            revision = old[3] + 1 if old else 1
            db.execute(
                "INSERT OR REPLACE INTO source_health VALUES ('Status.json',?,?,?,?,?)",
                (*values, now(), revision),
            )
            return revision

        return bool(values[0]), self.store.run(commit)

    async def collect(self):
        while not self.stopping.is_set():
            try:
                self.available, revision = await asyncio.to_thread(self.observe)
                self.state, self.error = "running", None
                self.last_observation = now()
                if revision != self.revision:
                    self.revision = revision
                    self.bus.publish("edgpt", revision)
            except Exception as exc:  # noqa: BLE001 - isolate built-in module failures
                self.available = None
                self.state, self.error = "degraded", type(exc).__name__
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
        await super().stop()

    def health(self):
        return {
            **super().health(),
            "source_available": self.available,
            "source_path": str(self.source),
            "source_directory": str(self.source.parent),
            "source_time": self.last_observation,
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


class Registry:
    def __init__(self, stores, bus, access=None):
        self.core = stores.get("core")
        self.access = access
        self.lifecycle = asyncio.Lock()
        source = os.environ.get(
            "ELITE_JOURNAL_DIR",
            Path.home() / "Saved Games" / "Frontier Developments" / "Elite Dangerous",
        )
        modules = [
            EDGPT(stores.get("edgpt"), bus, source),
            System(stores.get("system")),
            Module(CATALOG.modules["desktop"], {}),
        ]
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
        if row:
            self.modules["edgpt"].source = Path(row[0]) / "Status.json"

    async def set_journal_folder(self, folder):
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
        module.available = module.revision = None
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

        def save(db):
            db.execute(
                "INSERT OR REPLACE INTO module_policy VALUES (?,?)",
                (name, int(running)),
            )
            audit(db, "module.enabled" if running else "module.disabled", name)

        if not running:
            result = await self.change(name, False)
            try:
                if self.access:
                    await asyncio.to_thread(self.access.revoke_policy, name)
            finally:
                await asyncio.to_thread(self.core.run, save)
            return result
        if self.access and (await asyncio.to_thread(self.settings)).get(name) == 0:
            # A previous stop may have persisted the disabled state while the
            # separate grant file was read-only. Clear it before reactivation.
            await asyncio.to_thread(self.access.revoke_policy, name)
        await asyncio.to_thread(self.core.run, save)
        return await self.change(name, True)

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
