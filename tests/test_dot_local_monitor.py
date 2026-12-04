"""Boot a disposable runtime and exercise the panel's local monitoring controls."""
import asyncio
import os
from contextlib import closing
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marvin import runtime
from marvin.core import ipc
from marvin.core.storage import Store
from marvin.dot.service import Service


class LocalMonitorLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_local_rule_survives_dot_shutdown_and_cold_start(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with closing(Store(profile, "core")) as core, closing(Store(profile, "dot")) as dot:
            core.run(lambda db: db.executemany("INSERT INTO module_policy VALUES (?,?)",
                                              [("dot", 1), ("edgpt", 0), ("codex", 0)]))
            Service(dot, core).configure({"monitoring": True, "rule": {
                "threshold": 85, "duration": 1, "cooldown": 30, "hysteresis": 5}})
        memory = Mock(return_value=SimpleNamespace(percent=40))
        game = profile / "journal"
        game.mkdir()
        self.enterContext(patch.dict(os.environ, ELITE_JOURNAL_DIR=str(game)))
        ed_observed = time.time() - 45
        ed_source = self.enterContext(patch("marvin.edgpt.module.EDGPT.source_observation",
                                            return_value=(7, True, ed_observed)))
        self.enterContext(patch("marvin.dot.monitor.psutil", virtual_memory=memory, Error=OSError))
        self.enterContext(patch("marvin.dot.monitor.SAMPLE_INTERVAL", .05, create=True))
        self.enterContext(patch.object(runtime.Updates, "start"))
        # Replace only the listener adapters. The real runtime builds and closes
        # the registry, MCP access, stores, subscribers and background workers.
        self.enterContext(patch.object(runtime, "socket", wraps=runtime.socket))
        runtime.socket.socket.return_value = Mock()
        ready = asyncio.Event()
        finished = asyncio.Event()
        bound = []
        loop = asyncio.get_running_loop()

        async def serve(server, **kwargs):
            server.started = True
            await finished.wait()

        def ipc_boot(server):
            bound.append(server.handler.__self__)
            loop.call_soon_threadsafe(ready.set)

        self.enterContext(patch.object(runtime.uvicorn.Server, "serve", serve))
        self.enterContext(patch.object(ipc.Server, "start", ipc_boot))
        self.enterContext(patch.object(ipc.Server, "close"))
        token = "e" * 64
        self.enterContext(patch.object(runtime.PanelHost, "is_alive", return_value=True))
        self.enterContext(patch.object(runtime.PanelHost, "panel_token", token, create=True))

        async def command(op, **fields):
            cmd = ipc.Request.model_validate(dict(
                version=1, proof="0" * 64, nonce="1" * 32, id="2" * 32,
                command=dict(op=op, **fields),
            )).command
            return await bound[-1].handle(cmd)

        async def panel(action="read", **changes):
            return await command("dot_panel", panel_token=token, action=action, changes=changes)

        async def until(check):
            async with asyncio.timeout(5):
                while not check():
                    await asyncio.sleep(.025)

        async def worker_state(expected, failed):
            async with asyncio.timeout(4):
                while True:
                    view = await panel()
                    if (view["local_monitor"]["state"] == expected
                            and view["local_monitor"]["failed_sources"] == failed):
                        return view
                    await asyncio.sleep(.025)

        async def alerts():
            return sum(row["kind"] == "rule" for row in (await panel())["events"])

        for boot in range(2):
            ready.clear()
            finished.clear()
            task = asyncio.create_task(runtime.run(profile, headless=True, port=0))
            try:
                await asyncio.wait_for(ready.wait(), 10)
                if not boot:
                    await until(lambda: memory.called)
                    ed_source.side_effect = OSError("journal unavailable")
                    await command("module", name="edgpt", running=True)
                    await command("module", name="dot", running=False)
                    memory.return_value = SimpleNamespace(percent=98)
                self.assertFalse((await panel())["enabled"])
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    bound[-1].windows.access.require("dot_read")
                with self.assertRaisesRegex(ValueError, "module_disabled|permission_denied"):
                    await panel("refresh_briefing")
                async with asyncio.timeout(4):
                    while not await alerts():
                        await asyncio.sleep(.035)
                before = memory.call_count
                await until(lambda: memory.call_count > before + 1)
                self.assertEqual(await alerts(), 1)
                view = await worker_state("partial", ["edgpt"])
                self.assertEqual(view["sources"]["edgpt"], "degraded")
                self.assertIsNotNone(view["local_monitor"]["last_sample_at"])
                if boot:
                    # A current RAM alert survives a broken journal. Conversely,
                    # an old EDGPT source revision must retain its original time
                    # when the System counter fails.
                    memory.side_effect = OSError("sensor offline")
                    await worker_state("unavailable", ["system", "edgpt"])
                    ed_source.side_effect = None
                    view = await worker_state("partial", ["system"])
                    self.assertEqual(view["sources"]["system"], "degraded")
                    self.assertEqual(view["local_monitor"]["last_sample_at"], ed_observed)
                    self.assertTrue(any(row["kind"] == "source_health" for row in view["events"]))
                    memory.side_effect = None
                    await worker_state("observing", [])
                    view = await panel("settings", monitoring=False)
                    self.assertEqual(view["local_monitor"]["state"], "paused")
                    before = memory.call_count
                    await asyncio.sleep(.18)
                    self.assertEqual(memory.call_count, before)
                with closing(Store(profile, "core")) as core:
                    self.assertEqual(core.run(lambda db: db.execute(
                        "SELECT count(*) FROM messages WHERE id LIKE 'local:alert-%'").fetchone()[0]), 1)
            finally:
                finished.set()
                await task
