"""Dot lifecycle, local monitoring and delivery on the shared MCP endpoint."""
import asyncio

from marvin.core.modules import Module
from .descriptor import DESCRIPTOR
from .events import Requests
from .monitor import LocalMonitor
from .service import Service

class DotModule(Module):
    def register_tools(self, gateway):
        if self.requests:
            from marvin.mcp.dot_tools import register
            register(gateway, self.requests.service, self.requests, gateway.probe)

    def __init__(self, store):
        super().__init__(DESCRIPTOR, {})
        self.store = store
        self.drain = None
        self.registry = None
        self.local_monitor = self.requests = self.event_worker = self.generation = None

    async def start(self):
        if self.store is None:
            raise ValueError("storage_unavailable")
        if self.requests and self.event_worker is None:
            self.stopping = asyncio.Event()
            engine = self.requests.proactive
            if self.registry is not None:
                self.registry.observation_receiver = engine.receive
                self.registry.discovery_view = engine.discoveries
            engine.delegation.recover()
            self.event_worker = asyncio.create_task(engine.run(self.stopping, self.drain))
            self.generation = asyncio.create_task(self.requests.briefings.run(
                lambda: self.state == "running", self.stopping))
        await super().start()
        if self.local_monitor:
            self.local_monitor.wake.set()

    async def stop(self):
        if self.registry is not None:
            self.registry.observation_receiver = None
            self.registry.discovery_view = None
        if self.event_worker is not None:
            self.stopping.set()
            self.requests.briefings.wake.set()
            self.requests.proactive.wake.set()
            await asyncio.gather(self.generation, self.event_worker)
            self.event_worker = self.generation = None
        if self.requests:
            await self.requests.close()
        await super().stop()
        if self.local_monitor:
            self.local_monitor.wake.set()

    async def suspend(self):
        try:
            if self.requests:
                self.requests.suspend()
        finally:
            await self.stop()

    def wrap_mcp(self, app, gateway):
        if not self.requests:
            return app
        from marvin.mcp.dot_events import install_events
        return install_events(app, gateway, self.requests)


def build(context):
    def source_state(category):
        module = context.registry.modules.get(category)
        if module is None or module.state != "running":
            return "unavailable"
        if category == "edgpt":
            return (
                "unknown"
                if module.available is None
                else "available"
                if module.available
                else "unavailable"
            )
        return "available"


    module = DotModule(context.stores.get("dot"))
    module.registry = context.registry
    module.service = None
    if module.store and context.probe:
        module.service = Service(module.store, context.stores["core"], source_state,
                                 steam_source=lambda: context.registry.modules.get("steam"))
        from marvin.core.link import profile_device
        from marvin.pr_testing.isolation import is_test_profile
        from .service import get, put

        if not is_test_profile(module.store.path.parent):
            legacy = module.store.run(get, "device")
            device = profile_device(context.stores["core"], legacy).replace("-", "")
            if legacy != device:
                # A new Dot DB must not revive another DB's leases by inheriting
                # the stable profile UUID. Existing installations retain their IDs.
                from uuid import uuid4

                def initialize(db):
                    put(db, "receiver_generation", uuid4().hex)
                    put(db, "device", device)
                module.store.run(initialize)
        module.requests = Requests(
            module.service, context.probe.check,
            authority=context.probe.access.grant_identity, generation=context.probe.access.generation,
        )
        access = context.probe.access

        def permanent(grant):
            with access.lock:
                return bool(access.policy_file and access.permanent[grant].value)

        for channel in (module.requests, module.requests.briefings, module.requests.proactive):
            channel.permanent = permanent
        catalog = access.catalog
        engine = module.requests.proactive
        engine.registry = catalog.events
        def flight_scope(subject):
            game = context.registry.modules.get("edgpt")
            if not game or game.state != "running":
                raise ValueError("source_unavailable")
            return game.flight_scope(subject)
        engine.flight_scope = flight_scope
        engine.source_access = context.registry.authorize_observation
        engine.operations = context.jobs.operations if context.jobs else None
        if context.jobs:
            # File request completions and Codex outboxes share the existing
            # event wake. Core calls it after a durable terminal commit.
            context.jobs.observation_committed = engine.signal
            system = context.registry.modules.get("system")
            if getattr(getattr(system, "files", None), "analysis", None) is not None:
                from marvin.system.analysis_events import FileAnalysisEvents

                def analysis():
                    if system.state != "running":
                        raise ValueError("source_unavailable")
                    return system.files.analysis

                engine.file_analysis = FileAnalysisEvents(engine, analysis)
                system.files.analysis.completed_callback = engine.file_analysis.completed
        if context.jobs:
            from marvin.core.observations import drain_outbox

            def publish(item):
                if item.kind.startswith("core."):
                    return catalog.events.bind("core", context.registry.receive_observation)(item)
                producer = context.registry.modules.get("codex")
                if not producer or not producer.publish_observation:
                    raise ValueError("expired")
                return producer.publish_observation(item)

            def drain():
                while drain_outbox(context.stores["core"], publish) == 32:
                    pass
            module.drain = drain
        module.local_monitor = LocalMonitor(module.service, context.registry)
    return module
