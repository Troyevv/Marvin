"""Sample one existing system counter and consume EDGPT source health only."""

import asyncio
import logging
import time

import psutil
import pysqlite3

from .service import prefs


async def monitor(service, registry, stopping):
    def sample():
        service.flush_request_results()
        if not service.store.run(prefs).monitoring:
            return
        percent = None
        if registry.modules["system"].state == "running":
            percent = psutil.virtual_memory().percent
        collector = registry.modules.get("edgpt")
        ed = collector.source_observation() if hasattr(collector, "source_observation") else None
        service.sample(percent, ed, time.time())

    while not stopping.is_set():
        try:
            await asyncio.to_thread(sample)
        except (OSError, ValueError, psutil.Error, pysqlite3.Error) as exc:
            logging.getLogger(__name__).warning(
                "Local monitor unavailable (%s)", type(exc).__name__
            )
        try:
            await asyncio.wait_for(stopping.wait(), timeout=10)
        except TimeoutError:
            pass
