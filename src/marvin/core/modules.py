"""Built-in modules own their stores; notifications can be reconciled from SQLite."""

import asyncio
from dataclasses import dataclass
from importlib import import_module
import logging
from .contract import Manifest as Manifest
from .discoveries import DiscoveryView, ProjectCatalog
from .models import now
from .observations import Observation, Publisher, Receipt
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
    project_catalog: ProjectCatalog | None = None

    def __init__(self, manifest, settings):
        self.manifest = manifest
        self.settings = settings
        self.state = "stopped"
        self.error = None
        self.publish_observation: Publisher | None = None

    def register_tools(self, gateway):
        """Install this instance's trusted handlers at composition time."""

    def wrap_mcp(self, app, gateway):
        return app

    async def start(self):
        self.state = "running"
        self.error = None

    async def stop(self):
        self.state = "stopped"

    async def suspend(self):
        """Local operator stopped execution. Process shutdown uses stop() directly."""
        await self.stop()

    def health(self):
        return {
            "name": self.manifest.name,
            "version": self.manifest.version,
            "api_version": self.manifest.api_version,
            "dependencies": self.manifest.dependencies,
            "tools": self.manifest.tools,
            "builtin": self.manifest.builtin,
            "preserve_grants_on_disable": self.manifest.preserve_grants_on_disable,
            "ui": self.manifest.ui,
            "capabilities": self.manifest.capabilities,
            "settings": self.settings,
            "state": self.state,
            "error": self.error,
        }


class System(Module):
    def __init__(self, store):
        from .catalog import CATALOG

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


class UnavailableModule(Module):
    async def start(self):
        raise ValueError("source_unavailable")


@dataclass
class ModuleContext:
    stores: dict
    bus: EventBus
    jobs: object
    probe: object
    route: object
    registry: "Registry"


class Registry:
    def __init__(self, stores, bus, access=None, jobs=None, probe=None, route=None):
        self.vision_providers = VisionProviders()
        self.observation_receiver = None
        self.discovery_view: DiscoveryView | None = None
        self.core = stores.get("core")
        self.access = access
        self.lifecycle = asyncio.Lock()
        self.modules = {}
        self.paused = set()
        context = ModuleContext(stores, bus, jobs, probe, route, self)
        if access is None:
            from .catalog import CATALOG

            self.catalog = CATALOG
        else:
            self.catalog = access.catalog
        for descriptor in self.catalog.modules.values():
            if descriptor.name == "desktop":
                self.register(DesktopModule(descriptor, {}))
                continue
            if not descriptor.provider:
                continue
            try:
                module = import_module(descriptor.provider).build(context)
                if module is not None:
                    self.register(module)
            except Exception as exc:
                logging.getLogger(__name__).warning("Module %s unavailable (%s)", descriptor.name, type(exc).__name__)
                module = UnavailableModule(descriptor, {})
                module.state, module.error = "degraded", type(exc).__name__
                self.register(module)
                if access:
                    access.module(descriptor.name, False)

    def authorize_observation(self, owner, kind, subject):
        if kind.scoped:
            provider = self.modules.get(owner)
            check = getattr(provider, "authorize_observation", None)
            if not check or provider.state != "running":
                raise ValueError("permission_denied")
            check(kind.name, subject)

    def receive_observation(self, owner, kind, observation: Observation) -> Receipt:
        self.authorize_observation(owner, kind, observation.subject_id)
        receiver = self.observation_receiver
        if receiver is None:
            raise ValueError("unavailable")
        return receiver(owner, kind, observation)

    def register(self, module):
        name = module.manifest.name
        catalog = self.catalog
        if name in self.modules or catalog.modules.get(name) != module.manifest:
            raise ValueError(f"invalid_provider: {name}")
        module.publish_observation = catalog.events.bind(name, self.receive_observation)
        self.modules[name] = module

    async def set_journal_folder(self, folder):
        module = self.modules.get("edgpt")
        if not hasattr(module, "set_journal_folder"):
            raise ValueError("source_unavailable")
        async with self.lifecycle:
            await module.set_journal_folder(self.core, folder)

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

    def check_transition(self, name, running, *, temporary):
        if name not in self.modules:
            raise ValueError("unsupported")
        paused = name in self.paused
        if temporary and running and not paused:
            raise ValueError("module_not_paused")
        if temporary and not running and not paused and self.modules[name].state != "running":
            raise ValueError("module_not_running")
        if not temporary and running and paused:
            raise ValueError("module_paused")

    async def temporary(self, name, running):
        """Suspend this runtime only. Cold start still uses the saved catalog decision."""
        async with self.lifecycle:
            self.check_transition(name, running, temporary=True)
            module = self.modules[name]
            if not running:
                self.paused.add(name)
            result = await self.change(name, running, suspend=not running)
            if running and module.state == "running":
                self.paused.discard(name)
            return result

    async def _configure(self, name, running):
        self.check_transition(name, running, temporary=False)
        self.paused.discard(name)

        def save(db):
            db.execute(
                "INSERT OR REPLACE INTO module_policy VALUES (?,?)",
                (name, int(running)),
            )
            audit(db, "module.enabled" if running else "module.disabled", name)

        revoke_on_disable = not self.modules[name].manifest.preserve_grants_on_disable
        if not running:
            result = await self.change(name, False, suspend=True)
            try:
                if self.access and revoke_on_disable:
                    await asyncio.to_thread(self.access.revoke_policy, name)
            finally:
                await asyncio.to_thread(self.core.run, save)
            return result
        if self.access and revoke_on_disable and (await asyncio.to_thread(self.settings)).get(name) == 0:
            # A previous stop may have persisted the disabled state while the
            # separate grant file was read-only. Clear it before reactivation.
            await asyncio.to_thread(self.access.revoke_policy, name)
        await asyncio.to_thread(self.core.run, save)
        return await self.change(name, True)

    async def change(self, name, running, *, suspend=False):
        module = self.modules[name]
        if self.access and name in self.access.modules and not running:
            self.access.module(name, False)
        try:
            if running and getattr(module, "registration_error", None):
                raise ValueError("tool_registration_failed")
            if running and any(dep != "core" and (dep not in self.modules or self.modules[dep].state != "running")
                               for dep in module.manifest.dependencies):
                raise ValueError("dependency_unavailable")
            if running:
                await module.start()
            elif suspend:
                await module.suspend()
            else:
                await module.stop()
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
