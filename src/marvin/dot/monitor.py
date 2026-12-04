"""Runtime-owned local observations. No gateway authority or webhook transport."""
import asyncio
import logging
import time

import psutil
import pysqlite3

from .service import prefs

SAMPLE_INTERVAL = 10


class LocalMonitor:
    def __init__(self, service, registry):
        self.service = service
        self.registry = registry
        self.task = None
        self.wake = asyncio.Event()
        self.stopping = False
        self.state = "stopped"
        self.last_sample_at = None
        self.last_completed = None

    def start(self):
        if self.task is None:
            self.stopping = False
            self.state = "waiting"
            self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task is not None:
            self.stopping = True
            self.wake.set()
            await self.task
            self.task = None
        self.state = "stopped"

    def snapshot(self, enabled):
        state = self.state
        if not enabled:
            state = "paused"
        elif self.task is None or self.task.done():
            state = "stopped"
        elif state == "observing" and time.monotonic() - self.last_completed > 25:
            state = "delayed"
        elif state == "paused":
            state = "waiting"
        return {"state": state, "last_sample_at": self.last_sample_at}

    def sample(self):
        if not self.service.store.run(prefs).monitoring:
            return "paused", None
        percent = None
        if self.registry.modules["system"].state == "running":
            percent = psutil.virtual_memory().percent
        collector = self.registry.modules.get("edgpt")
        observe = getattr(collector, "source_observation", None)
        ed = observe() if observe and collector.state == "running" else None
        observed = time.time()
        self.service.sample(percent, ed, observed)
        if percent is not None:
            return "observing", observed
        if ed:
            # The EDGPT source can return its last known revision. Reading it
            # again proves the worker ran, but does not advance its timestamp.
            return "observing", ed[2]
        return "no_source", None

    async def run(self):
        while not self.stopping:
            self.wake.clear()
            cloud_running = self.registry.modules["dot"].state == "running"
            if cloud_running:
                # Complete only the local history/outbox for previously accepted
                # requests. No remote queries or subscription operations.
                try:
                    await asyncio.to_thread(self.service.flush_request_results)
                except (OSError, ValueError, pysqlite3.Error) as exc:
                    logging.getLogger(__name__).warning("Request history unavailable (%s)", type(exc).__name__)
            try:
                self.state, observed = await asyncio.to_thread(self.sample)
                if self.state == "observing":
                    self.last_sample_at = observed
                    self.last_completed = time.monotonic()
            except (OSError, ValueError, psutil.Error, pysqlite3.Error) as exc:
                self.state = "unavailable"
                logging.getLogger(__name__).warning("Local monitor unavailable (%s)", type(exc).__name__)
            if not self.stopping:
                interval = None if self.state == "paused" and not cloud_running else SAMPLE_INTERVAL
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=interval)
                except TimeoutError:
                    pass
