"""Only the local panel chooses sources and approves saving to Downloads."""
import base64
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from marvin.core.ipc import ServerTransfer
from marvin.desktop.transfers import Transfers


class DesktopFiles(unittest.IsolatedAsyncioTestCase):
    device = "pc"

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = Transfers()
        self.ops = []
        self.digest = hashlib.sha256(b"abc").hexdigest()
        self.offer = dict(id="current", name="Фото.png", size=3, label="Phone")

    def cmd(self, action, target="", path=None):
        return self.files.command(ServerTransfer(op="server_transfer", action=action, panel_token="a"*64,
                                                 path=str(path or self.folder), target=target))["ok"]

    def poll(self, offer=None):
        self.files.poll(self, lambda: True, dict(devices=[
            dict(device_id="pc", online=True, files=True), dict(device_id="old", online=True),
            dict(device_id="offline", online=False, files=True),
            dict(device_id="phone", label="Phone", online=True, files=True)], incoming_file=offer))

    async def exchange(self, action, result):
        self.assertEqual(action, "files")
        op = result["op"]
        self.assertNotIn("path", result)
        self.ops.append(op)
        if op == "wait":
            return {"transfer": {"error": "closed"}}
        if op == "get":
            if result["offset"] == 0:
                return {"transfer": {"data": base64.b64encode(b"abc").decode()}}
            return {"transfer": {"digest": self.digest}}
        return {"transfer": {"id": "current", "state": "saved"}}

    async def test_declined_never_reads_source_or_sends_path(self):
        self.poll()
        self.assertEqual([p["id"] for p in self.files.peers], ["phone"])
        path = self.folder / "secret.txt"
        path.write_bytes(b"abc")
        self.assertFalse(self.cmd("send", "old", path))
        with patch.object(Path, "open", side_effect=AssertionError) as opened:
            self.assertTrue(self.cmd("send", "phone", path))
            await self.files.task
            opened.assert_not_called()
        self.assertEqual(self.ops, ["offer", "wait", "cancel"])

    async def test_stale_consent_bad_digest_and_no_overwrite(self):
        path = self.folder / self.offer["name"]
        path.write_bytes(b"original")
        self.poll(self.offer)
        self.assertFalse(self.cmd("accept", "stale"))
        self.digest = "0"*64
        self.assertTrue(self.cmd("accept", "current"))
        await self.files.task
        self.assertEqual(list(self.folder.iterdir()), [path])
        self.assertEqual(self.ops, ["accept", "get", "get", "cancel"])
        self.poll(self.offer)
        self.assertIsNone(self.files.incoming)
        self.offer["id"] = "next"
        self.digest = hashlib.sha256(b"abc").hexdigest()
        self.poll(self.offer)
        self.assertTrue(self.cmd("accept", "next"))
        await self.files.task
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual((self.folder / "Фото (1).png").read_bytes(), b"abc")
        self.assertEqual(self.ops[-1], "saved")
