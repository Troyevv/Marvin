"""System owns provider reads and snapshots. Core owns all task and audit state."""
import asyncio
from contextlib import suppress

from marvin.core.modules import Module
from marvin.core.models import now
from marvin.core.storage import audit
from . import history
from .collect import collect
from .contracts import EventFilter
from .descriptor import DESCRIPTOR
from .sources import SOURCES

KIND = "system_diagnostics"

def grant_for(category):
    if category == "events":
        return "system_event_metadata"
    if category in ("adapters", "connections", "reachability"):
        return "system_network"
    return "system_inventory"

class System(Module):
    def __init__(self, context):
        super().__init__(DESCRIPTOR, {})
        self.store = context.stores.get("system")
        self.jobs, self.bus, self.probe = context.jobs, context.bus, context.probe
        if self.jobs and self.probe:
            self.jobs.register_handler(KIND, self.execute)

    async def start(self):
        if self.store is None:
            raise ValueError("source_unavailable")
        await asyncio.to_thread(self.store.run, lambda db: db.execute(
            "INSERT OR REPLACE INTO module_health VALUES ('system',?)", (now(),)))
        await super().start()

    def register_tools(self, gateway):
        if self.probe and self.jobs:
            from .tools import register
            register(gateway, self)

    def check(self, category, epoch=None):
        if self.state != "running" or self.store is None:
            raise ValueError("source_unavailable")
        epoch = self.probe.check("system_inventory", epoch)
        self.probe.check(grant_for(category), epoch)
        return epoch

    async def submit(self, category, key, event_filter):
        epoch = self.check(category)
        self.probe.check("jobs", epoch)
        if event_filter is not None and category != "events":
            raise ValueError("invalid_argument")
        plan = [{"source": src.key, "category": category, "epoch": epoch,
                 "session": self.probe.access.session_id,
                 "filter": event_filter.model_dump(mode="json") if event_filter else {}}
                for src in SOURCES[category]]
        def authorize():
            self.check(category, epoch)
            self.probe.check("jobs", epoch)
        identifier = await asyncio.to_thread(self.jobs.submit_provider, KIND, "mcp-system-"+key,
                                             plan, authorize)
        self.jobs.wake.set()
        return identifier

    async def execute(self, identifier, plan, progress):
        request = plan[0]
        category, epoch = request["category"], request["epoch"]
        def authorize():
            if self.probe.access.session_id != request["session"]:
                raise ValueError("permission_denied")
            self.check(category, epoch)
            self.probe.check("jobs", epoch)
        authorize()
        sources = SOURCES[category]
        if [step["source"] for step in plan] != [s.key for s in sources]:
            raise ValueError("unsupported")
        opts = EventFilter.model_validate(request["filter"]).bounds() if category == "events" else {}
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
        seq = await asyncio.to_thread(self.store.run, history.save, identifier, category,
                                     reports, rows, authorize)
        self.bus.publish("system", seq)
        return {"snapshot_id": identifier}

    async def read(self, category, action, *args):
        epoch = self.check(category)
        data = await asyncio.to_thread(self.store.run, action, *args)
        self.check(category, epoch)
        await asyncio.to_thread(self.jobs.core.run, audit, "system.read."+action.__name__, category)
        self.check(category, epoch)
        return data

def build(context):
    return System(context)
