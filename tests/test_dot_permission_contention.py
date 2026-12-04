"""An active control-center frame must not stall an already delivered Dot request."""
import asyncio
import json
import multiprocessing as mp
import os
import unittest
from unittest.mock import Mock, patch

import httpx
import test_dot

from marvin.mcp.dot_events import install_events


def panel_refresh(access, profile, ready, refresh, rendering, acknowledged, stalled):
    # Real cross-process authority and Qt signal dispatch. Only the IPC listener
    # is unnecessary: the receiver in the parent exercises the HTTP gateway.
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_QUICK_BACKEND"] = "software"
    from PySide6.QtWidgets import QApplication
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    ctx = mp.get_context("spawn")
    with patch.object(RuntimePanel, "request"):
        panel = RuntimePanel(Mock(), access, profile, ctx.Event(), ctx.Event(), "")
        try:
            def render_policy_change():
                rendering.set()
                if not acknowledged.wait(5):
                    stalled.set()

            panel.accessChanged.connect(render_policy_change)
            ready.set()
            if not refresh.wait(20):
                raise AssertionError("Parent did not change the profile permission")
            panel.tick()
        finally:
            panel.close()
            app.quit()


class ControlCenterAndGateway(unittest.IsolatedAsyncioTestCase):
    setUp = test_dot.DotTests.setUp
    open_dot = test_dot.DotTests.open_dot

    async def test_first_http_ack_completes_while_panel_renders_unrelated_grant(self):
        self.access.set_policy("dot_events", "always")
        channel = self.requests
        correlation = {}

        def receiver(sub, body, event_id, check):
            check()
            if "challenge" in body:
                return 200, json.dumps({"challenge": body["challenge"]}).encode()
            correlation.update({k: v for k, v in body["data"].items() if k != "text"})
            return 202, b""

        channel.sender = receiver
        await test_dot.DotTests.subscribe_after_approval(self, channel, channel, "https://example.org/receiver")
        await channel.submit("request before independent permission change")
        await asyncio.gather(*channel.jobs)
        self.assertEqual(self.dot.request_history()["items"][0]["state"], "sent")

        ctx = mp.get_context("spawn")
        ready, refresh, rendering, acknowledged, stalled = [ctx.Event() for _ in range(5)]
        panel = ctx.Process(target=panel_refresh, args=(
            self.access, self.profile, ready, refresh, rendering, acknowledged, stalled))
        panel.start()
        worker = None
        stop = asyncio.Event()
        try:
            self.assertTrue(await asyncio.to_thread(ready.wait, 30), "Control center did not initialize")
            self.access.set_policy("read", "session")
            refresh.set()
            self.assertTrue(await asyncio.to_thread(rendering.wait, 10), "Qt did not receive the grant change")
            generation = channel.briefings
            worker = asyncio.create_task(generation.run(lambda: True, stop))
            app = self.mcp.streamable_http_app()
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=install_events(app, self.mcp, channel)),
                base_url="http://127.0.0.1:8765", headers={"accept": "application/json, text/event-stream"},
            ) as client:
                response = await client.post("/mcp", json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "dot_acknowledge_request", "arguments": correlation},
                })
                response.raise_for_status()
                result = response.json()["result"]["structuredContent"]
                if result.get("state") == "running":
                    acknowledged.set()
            self.assertFalse(stalled.is_set(), "The control center blocked the gateway during Qt signal dispatch")
            self.assertEqual(result.get("state"), "running", result.get("code"))
        finally:
            refresh.set()
            acknowledged.set()
            if worker:
                stop.set()
                channel.briefings.wake.set()
                await worker
            await asyncio.to_thread(panel.join, 10)
            if panel.is_alive():
                panel.kill()
                panel.join()
            self.assertEqual(panel.exitcode, 0, "Control-center process did not exit normally")
            panel.close()
