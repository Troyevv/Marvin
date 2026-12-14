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
        self.failed_sources = []
        self.lifecycle = None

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
        elif state in {"observing", "partial"} and time.monotonic() - self.last_completed > 25:
            state = "delayed"
        elif state == "paused":
            state = "waiting"
        return {"state": state, "last_sample_at": self.last_sample_at, "failed_sources": list(self.failed_sources)}

    def sample(self):
        if not self.service.store.run(prefs).monitoring:
            return "paused", None, []
        failed = []
        percent = None
        if self.registry.modules["system"].state == "running":
            try:
                percent = psutil.virtual_memory().percent
            except (OSError, ValueError, psutil.Error):
                failed.append("system")
        collector = self.registry.modules.get("edgpt")
        observe = getattr(collector, "source_observation", None)
        ed = None
        if observe and collector.state == "running":
            try:
                ed = observe()
            except Exception:  # Isolate the optional provider from the independent RAM rule.
                failed.append("edgpt")
        observed = time.time()
        self.service.sample(percent, ed, observed)
        if percent is None and not ed:
            return ("unavailable" if failed else "no_source"), None, failed
        # Reading the same EDGPT revision proves that the collector ran, but
        # does not advance its source timestamp.
        return ("partial" if failed else "observing"), (observed if percent is not None else ed[2]), failed

    async def run(self):
        while not self.stopping:
            self.wake.clear()
            cloud_running = self.registry.modules["dot"].state == "running"
            if cloud_running:
                # Complete only the local history/outbox for previously accepted
                # requests. No remote queries or subscription operations.
                try:
                    await asyncio.to_thread(self.service.flush_request_results)
                    if self.lifecycle:
                        await asyncio.to_thread(self.lifecycle.sample)
                        # Also drain operation receipts committed since the last tick.
                        self.signal()
                except (OSError, ValueError, pysqlite3.Error) as exc:
                    logging.getLogger(__name__).warning("Request history unavailable (%s)", type(exc).__name__)
            try:
                self.state, observed, failed = await asyncio.to_thread(self.sample)
                if failed and failed != self.failed_sources:
                    logging.getLogger(__name__).warning("Local observation unavailable: %s", ", ".join(failed))
                self.failed_sources = failed
                if self.state in {"observing", "partial"}:
                    self.last_sample_at = observed
                    self.last_completed = time.monotonic()
            except (OSError, ValueError, psutil.Error, pysqlite3.Error) as exc:
                self.state = "unavailable"
                self.failed_sources = []
                logging.getLogger(__name__).warning("Local monitor unavailable (%s)", type(exc).__name__)
            if not self.stopping:
                interval = None if self.state == "paused" and not cloud_running else SAMPLE_INTERVAL
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=interval)
                except TimeoutError:
                    pass
