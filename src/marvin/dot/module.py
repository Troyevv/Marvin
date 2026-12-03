"""Dot lifecycle, local monitoring and delivery on the shared MCP endpoint."""
import asyncio

from marvin.core.modules import Module
from .descriptor import DESCRIPTOR
from .events import Requests
from .monitor import monitor
from .service import Service

class DotModule(Module):
    def register_tools(self, gateway):
        if self.requests:
            from marvin.mcp.dot_tools import register
            register(gateway, self.requests.service, self.requests, gateway.probe)

    def __init__(self, store):
        super().__init__(DESCRIPTOR, {})
        self.store = store
        self.monitor = self.requests = self.worker = self.generation = None

    async def start(self):
        if self.store is None:
            raise ValueError("storage_unavailable")
        if self.monitor and self.worker is None:
            self.stopping = asyncio.Event()
            self.worker = asyncio.create_task(self.monitor(self.stopping))
            self.generation = asyncio.create_task(self.requests.briefings.run(
                lambda: self.state == "running", self.stopping))
        await super().start()

    async def stop(self):
        if self.worker is not None:
            self.stopping.set()
            self.requests.briefings.wake.set()
            await asyncio.gather(self.worker, self.generation)
            self.worker = self.generation = None
        if self.requests:
            await self.requests.close()
        await super().stop()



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
    module.service = None
    if module.store and context.probe:
        module.service = Service(module.store, context.stores["core"], source_state)
        module.requests = Requests(module.service, context.probe.check, authority=context.probe.access.grant_identity)
        module.monitor = lambda stopping: monitor(module.service, context.registry, stopping)
    return module
