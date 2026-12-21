"""Local user paths for a pending consent and a temporary provider suspension."""
import asyncio
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marvin.core import ipc
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.runtime import Management


class ModuleLifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.game = self.profile / "sample-journal"
        self.game.mkdir()
        self.stores = {}
        for key in ("core", "edgpt"):
            store = self.stores[key] = Store(self.profile, key)
            self.addCleanup(store.close)
        self.open_runtime()

    def open_runtime(self):
        self.access = LocalAccess(self.profile)
        with patch.dict(os.environ, ELITE_JOURNAL_DIR=str(self.game)):
            self.registry = Registry(self.stores, EventBus(), self.access)
        host = SimpleNamespace(access=self.access, panel_token="d" * 64, is_alive=lambda: True)
        self.runtime = Management(self.profile, None, host, None, self.registry, None)

    async def command(self, op, **fields):
        command = ipc.Request.model_validate(dict(
            version=1, proof="0" * 64, nonce="a" * 32, id="b" * 32,
            command=dict(op=op, **fields),
        )).command
        return await self.runtime.handle(command)

    async def pause(self, name, paused):
        return await self.command("module_pause", name=name, running=not paused,
                                  panel_token=self.runtime.windows.panel_token)

    async def test_neighbor_and_restart_preserve_edgpt_cursor_and_grant(self):
        journal = self.game / "Journal.01.log"
        def append(event, **fields):
            with journal.open("ab") as stream:
                stream.write((json.dumps(dict(timestamp="2026-01-01T00:00:00Z", event=event, **fields)) + "\n").encode())
            return journal.stat().st_size

        async def committed(end):
            async with asyncio.timeout(8):
                while True:
                    rows = self.stores["edgpt"].run(lambda db: [tuple(row) for row in db.execute(
                        "SELECT generation,end_offset,seq,raw,commander,epoch FROM raw_events ORDER BY seq")])
                    if rows and rows[-1][1] == end:
                        return rows
                    await asyncio.sleep(0.02)

        append("Fileheader", part=1, gameversion="4.2")
        first = append("NewCommander", FID="F-test-96")
        self.registry.modules["edgpt"].settings["interval"] = 0.02
        await self.command("module", name="edgpt", running=True)
        edgpt = self.registry.modules["edgpt"]
        self.addAsyncCleanup(edgpt.stop)
        initial = await committed(first)
        self.access.set_policy("edgpt_game", "always")
        permit = self.access.require("edgpt_game")
        identity = self.access.grant_identity("edgpt_game")
        await self.command("module", name="desktop", running=False)
        self.access.require("edgpt_game", permit)
        next_offset = append("Location", StarSystem="Synthetic")
        await self.command("module", name="desktop", running=True)
        self.access.require("edgpt_game", permit)
        records = await committed(next_offset)
        self.assertEqual(records[:-1], initial)
        self.assertEqual(len(records), 3)
        commander, save_epoch = records[-1][-2:]
        self.assertEqual(commander, "F-test-96")
        self.assertTrue(save_epoch)
        await edgpt.stop()
        self.open_runtime()
        self.registry.modules["edgpt"].settings["interval"] = 0.02
        await self.command("module", name="edgpt", running=True)
        self.addAsyncCleanup(self.registry.modules["edgpt"].stop)
        self.access.restore_policy()
        self.assertEqual(identity, self.access.grant_identity("edgpt_game"))
        self.assertEqual(records, await committed(next_offset))
        last = append("Location", StarSystem="Another")
        after_restart = await committed(last)
        self.assertEqual(after_restart[:-1], records)
        self.assertEqual(after_restart[-1][0], initial[0][0])
        self.assertEqual(after_restart[-1][-2:], (commander, save_epoch))

    async def test_temporary_pause_is_local_drops_session_and_preserves_only_live_durable_rights(self):
        await self.command("module", name="desktop", running=True)
        self.access.set_policy("desktop_metadata", "always")
        self.access.set_policy("image", "session")
        identity = self.access.grant_identity("desktop_metadata")
        ticket = self.access.require("desktop_metadata")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.command("module_pause", name="desktop", running=False, panel_token="c" * 64)
        await self.pause("desktop", True)
        self.assertEqual(self.registry.settings()["desktop"], 1)
        for name in ("image", "desktop_metadata"):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.access.require(name)
        await self.pause("desktop", False)
        self.assertEqual(identity, self.access.grant_identity("desktop_metadata"))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_metadata", ticket)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("image")
        await self.pause("desktop", True)
        self.access.revoke_policy()
        await self.pause("desktop", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_metadata")

    async def test_restart_after_temporary_pause_uses_saved_catalog_preference(self):
        await self.command("module", name="desktop", running=True)
        self.access.set_policy("desktop_metadata", "always")
        self.access.set_policy("image", "session")
        identity = self.access.grant_identity("desktop_metadata")
        await self.pause("desktop", True)
        self.open_runtime()
        # The ordinary cold-start path in run() reads this profile's module settings.
        await self.registry.change("desktop", self.registry.settings()["desktop"])
        self.access.restore_policy()
        self.assertEqual(self.access.grant_identity("desktop_metadata"), identity)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("image")
        with self.assertRaisesRegex(ValueError, "module_not_paused"):
            await self.pause("desktop", False)

    async def test_destructive_stop_is_not_coalesced_with_pending_session_pause(self):
        await self.command("module", name="desktop", running=True)
        self.access.set_policy("desktop_metadata", "always")
        module = self.registry.modules["desktop"]
        original_stop = module.stop
        stopping, release = asyncio.Event(), asyncio.Event()

        async def slow_stop():
            stopping.set()
            await release.wait()
            await original_stop()

        with patch.object(module, "stop", slow_stop):
            result = await self.command("module_pause", name="desktop", running=False, wait=False,
                                        panel_token=self.runtime.windows.panel_token)
            self.assertEqual(result["state"], "stopping")
            await asyncio.wait_for(stopping.wait(), 2)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.access.require("desktop_metadata")
            explicit = asyncio.create_task(self.command("module", name="desktop", running=False, wait=False))
            await asyncio.sleep(0)
            release.set()
            await explicit
            await self.command("module", name="desktop", running=True)
        self.access.restore_policy()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_metadata")

    async def test_catalog_disable_wins_even_from_temporary_pause(self):
        await self.command("module", name="desktop", running=True)
        self.access.set_policy("desktop_metadata", "always")
        await self.pause("desktop", True)
        await self.command("module", name="desktop", running=False)
        self.assertEqual(self.registry.settings()["desktop"], 0)
        with self.assertRaises(ValueError):
            await self.pause("desktop", False)
        self.open_runtime()
        await self.command("module", name="desktop", running=True)
        self.access.restore_policy()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_metadata")


class PanelConsent(unittest.TestCase):
    def test_other_grant_does_not_cancel_visible_consent(self):
        child = subprocess.run([sys.executable, __file__], env=os.environ | {
            "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            capture_output=True, text=True, errors="replace", timeout=20)
        self.assertEqual(child.returncode, 0, child.stderr)


def check_panel():
    from PySide6.QtWidgets import QApplication
    from marvin.mcp.window import PanelRequest, PanelReply
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        access = LocalAccess(Path(tmp))
        runtime, channel = multiprocessing.Pipe()
        panel = RuntimePanel(channel, access, Path(tmp), Mock(), Mock(), "")
        try:
            def edit(name, scope):
                panel.grantPolicy(name, scope)
                until = time.monotonic() + 3
                while panel.access_pending and time.monotonic() < until:
                    app.processEvents()
                assert not panel.access_pending and not panel.problem
            edit("desktop_capture", "session")
            request = PanelRequest(version=1, id="f" * 32, deadline=time.monotonic() + 30,
                grant="desktop_capture", epoch=access.require("desktop_capture"),
                payload={"source_id": "a" * 32, "session_approved": True})
            with patch("marvin.desktop.windows.protect_consent", return_value=True):
                for source in ("b" * 32, "a" * 32):
                    panel.desktop_filter = source
                    runtime.send_bytes(request.model_dump_json().encode())
                    panel.dispatch_capture()
                    assert not panel.capture_request and runtime.poll()
                    error = PanelReply.model_validate_json(runtime.recv_bytes()).error
                    assert error == (None if source == "a" * 32 else "permission_denied")
            panel.desktop_filter = ""
            edit("system_file_read", "always")
            request = PanelRequest(version=1,id="a" * 32, deadline=time.monotonic() + 30,
                grant="system_file_read", epoch=access.require("system_file_read"),
                payload={"file": "synthetic.txt", "byte_range": "0 + 16"})
            runtime.send_bytes(request.model_dump_json().encode())
            panel.dispatch_capture()
            assert panel.capture_request and panel.capture_request.id == request.id
            edit("read", "session")
            assert not runtime.poll() and panel.capture_request, "unrelated read revoked a pending file consent"
            edit("system_file_read", "denied")
            assert not panel.capture_request and runtime.poll(), "own revoke did not terminate file consent"
            assert PanelReply.model_validate_json(runtime.recv_bytes()).error == "permission_denied"

            # The Dot synthetic source depends on a running Desktop provider, even though
            # the user explicitly approved dot_image. Keep the dialog pending across both
            # Desktop transitions, as could happen if the Qt event loop was busy painting.
            async def toggle_provider():
                store = Store(Path(tmp), "core")
                try:
                    registry = Registry({"core": store}, EventBus(), access)
                    await registry.configure("desktop", False)
                    await registry.configure("desktop", True)
                finally:
                    store.close()

            access.module("dot", True)
            edit("dot_image", "always")
            request = PanelRequest(version=1, id="c" * 32, deadline=time.monotonic() + 30,
                                   grant="dot_image", epoch=access.require("dot_image"), payload=None)
            runtime.send_bytes(request.model_dump_json().encode())
            panel.dispatch_capture()
            assert panel.capture_request and panel.capture_request.id == request.id
            asyncio.run(toggle_provider())
            # A normal panel grant edit refreshes its open consent and visible controls.
            edit("read", "always")
            assert not panel.capture_request and runtime.poll(), "previous Desktop instance authorized Dot pixels"
            assert PanelReply.model_validate_json(runtime.recv_bytes()).error == "permission_denied"
        finally:
            panel.close()
            runtime.close()
            channel.close()
    app.processEvents()


if __name__ == "__main__":
    check_panel()
