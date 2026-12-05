"""An event receiver that waits to return HTTP 202 until its correlated MCP call finishes."""
import asyncio
import json
import threading


class DelayedReceiver:
    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.event = self.loop.create_future()
        self.release = threading.Event()

    def __call__(self, sub, event, key, check):
        check()
        if "challenge" in event:
            return 200, json.dumps({"challenge": event["challenge"]}).encode()
        self.loop.call_soon_threadsafe(self.event.set_result, event["data"])
        if not self.release.wait(5):
            raise TimeoutError("test receiver timed out waiting for its MCP result")
        return 202, b""
