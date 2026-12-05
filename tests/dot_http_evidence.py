"""Redacted timings for the first cold loopback MCP call in the native fixture."""
import asyncio
import json
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from marvin.mcp.gateway import Gateway


def frame_name(frame):
    code = frame.f_code
    return f"{Path(code.co_filename).name}:{code.co_name}:{frame.f_lineno}"


class ColdRequest:
    def __init__(self, path):
        self.path = path
        self.started = None
        self.events = []
        self.threads = []
        self.tasks = []

    def mark(self, stage):
        if self.started is not None:
            self.events.append({"ms": round((time.monotonic() - self.started) * 1000), "stage": stage})

    @contextmanager
    def gateway(self):
        # FastMCP binds its handlers during construction. Observe without changing
        # initialization, warming the catalogue, or touching any RPC parameters.
        def observed(method):
            original = getattr(Gateway, method)

            async def invoke(gateway, *args, **kwargs):
                self.mark(method + ".enter")
                try:
                    return await original(gateway, *args, **kwargs)
                finally:
                    self.mark(method + ".exit")
            return invoke

        with ExitStack() as stack:
            for name in ("list_tools", "call_tool"):
                stack.enter_context(patch.object(Gateway, name, observed(name)))
            yield

    async def transport(self, event, info):
        # HTTP Core event names are stable operation markers; info may contain secrets.
        self.mark(event)

    async def acknowledge(self, call, requests, key):
        self.started = time.monotonic()
        self.mark("client.start")
        loop = asyncio.get_running_loop()
        def tasks():
            for task in asyncio.all_tasks(loop):
                if not task.done():
                    chain = task.get_coro()
                    frames = []
                    while chain is not None and len(frames) < 20:
                        frame = getattr(chain, "cr_frame", None) or getattr(chain, "gi_frame", None)
                        if frame:
                            frames.append(frame_name(frame))
                        chain = getattr(chain, "cr_await", None) or getattr(chain, "gi_yieldfrom", None)
                    self.tasks.append(frames)

        def stalled():
            # Capture just before HTTPX's unmodified five-second read deadline,
            # even when the asyncio thread itself cannot make progress.
            self.mark("watchdog")
            for frame in sys._current_frames().values():
                stack = []
                while frame is not None and len(stack) < 18:
                    stack.append(frame_name(frame))
                    frame = frame.f_back
                self.threads.append(stack)
            loop.call_soon_threadsafe(tasks)

        original = requests.started
        def handler(*args, **kwargs):
            self.mark("request_handler.enter")
            try:
                return original(*args, **kwargs)
            finally:
                self.mark("request_handler.exit")

        timer = threading.Timer(4, stalled)
        timer.daemon = True
        timer.start()
        try:
            with patch.object(requests, "started", handler):
                reply = await call("dot_acknowledge_request")
                self.mark("client.response")
                return reply
        except Exception as error:
            self.mark("client." + type(error).__name__)
            raise
        finally:
            timer.cancel()
            # Do not acquire the store lock used by the request: diagnostics must
            # still work if that lock is the point of the stall.
            with requests.service.store.reader() as reader:
                receipt = reader.execute("SELECT state, delivered_at, started_at FROM requests WHERE id=?",
                                         (key,)).fetchone()
            self.path.write_text(json.dumps({"events": self.events, "threads": self.threads,
                                 "tasks": self.tasks, "request_state": list(receipt) if receipt else None},
                                 indent=2), encoding="utf-8")
            self.started = None
