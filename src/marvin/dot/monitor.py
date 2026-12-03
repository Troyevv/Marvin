"""Sample one existing system counter and consume EDGPT source health only."""

import asyncio
import logging
import time

import psutil
import pysqlite3

from .service import prefs


async def monitor(service, registry):
    def sample():
        service.flush_request_results()
        if not service.store.run(prefs).monitoring:
            return
        percent = None
        if registry.modules["system"].state == "running":
            percent = psutil.virtual_memory().percent
        ed = registry.modules["edgpt"].source_observation()
        service.sample(percent, ed, time.time())

    while True:
        try:
            await asyncio.to_thread(sample)
        except (OSError, ValueError, psutil.Error, pysqlite3.Error) as exc:
            logging.getLogger(__name__).warning(
                "Local monitor unavailable (%s)", type(exc).__name__
            )
        await asyncio.sleep(10)
