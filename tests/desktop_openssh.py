"""System OpenSSH against a disposable SSH peer. Run as an ordinary user."""

import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import asyncssh

from marvin.core import tunnel
from marvin.core.link import Frame, STATUS, proof
from marvin.core.metadata import ACCOUNT, HOST, LINK_HOST, Invitation, Request, fingerprint
from marvin.core.storage import Store
from marvin.core.tunnel_client import client_workspace
from marvin.desktop import catalogue
from marvin.runtime import Management
from test_connected import desktop_gateway


class Peer(asyncssh.SSHServer):
    """Accept only the paired key. Answer the two forwards in memory."""

    def __init__(self, invite):
        self.invite = invite
        self.session = str(uuid4())

    def public_key_auth_supported(self):
        return True

    def validate_public_key(self, username, key):
        return username == ACCOUNT and key == asyncssh.import_public_key(self.invite.client.key)

    def connection_requested(self, host, port, orig_host, orig_port):
        if f"{host}:{port}" == HOST:
            return self.metadata
        if self.invite.link_token and f"{host}:{port}" == LINK_HOST:
            return self.link
        return False

    @staticmethod
    def respond(writer, body, headers=""):
        writer.write(f"HTTP/1.1 200 OK\r\nConnection: close\r\n{headers}Content-Length: {len(body)}\r\n\r\n".encode() + body)
        writer.close()

    async def metadata(self, reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        data = dict(version=1, device_id=self.invite.device_id)
        if request.startswith(b"GET /v1/device "):
            data.update(instance_id=self.session, label="Server", observed_at="now", state="connected")
        elif request.startswith(b"GET /v1/tools?limit=20 "):
            tool = dict(name="marvin_server_get_info", title="Server", description="Info", permissions=[],
                        effect="read", input_schema={}, output_schema={})
            data.update(items=[tool], catalogue_revision="a"*64, next_cursor=None)
        else:
            writer.close()
            return
        self.respond(writer, json.dumps(data).encode())

    async def link(self, reader, writer):
        headers = await reader.readuntil(b"\r\n\r\n")
        size = next(int(line.split(b":")[1]) for line in headers.lower().splitlines()
                    if line.startswith(b"content-length:"))
        body = await reader.readexactly(size)
        frame = Frame.model_validate_json(body)
        result = dict(server=self.invite.device_id, device=self.invite.client.device_id, session=self.session,
                      devices=[], addressed=True)
        if frame.action == "check" and any(tool["name"] == STATUS for tool in frame.tools):
            result["call"] = dict(device_id=frame.device, name=STATUS, arguments={}, request_id="read",
                                  revision=frame.revision)
        if frame.action == "reply":
            result["verified"] = frame.result == {"request_id": "read", "ok": True}
        reply = json.dumps(result).encode()
        digest = hashlib.sha256(self.invite.link_token.encode()).hexdigest()
        self.respond(writer, reply, f"X-Marvin-Link: {proof(digest, reply, body)}\r\n")


class OpenSSH(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Тест SSH ")))
        if os.name != "nt":  # Only for local Unix runs. Windows must use DPAPI.
            self.enterContext(patch.object(catalogue, "protect_key", lambda data: data.encode()[::-1]))
            self.enterContext(patch.object(catalogue, "read_key", lambda *args: args[-1][::-1].decode()))
        self.enterContext(patch.object(catalogue, "private_address", lambda addr: addr))
        self.enterContext(patch.dict(os.environ, CONTROL_PLANE_API_KEY="canary", SSH_AUTH_SOCK="canary",
                                     SSH_ASKPASS="canary", HTTPS_PROXY="canary"))
        self.gateway = desktop_gateway()
        self.manager = Management(self.root, None, SimpleNamespace(access=self.gateway.probe.access), Mock(), None, None)
        self.client = self.manager.catalogue
        self.spawn = tunnel.spawn
        self.workspaces = []

    @contextmanager
    def audit_workspace(self, *, dir):
        with client_workspace(dir=dir) as workspace:
            try:
                yield workspace
            finally:
                # Windows OpenSSH holds ssh.log exclusively until termination.
                # Inspect every file after it exits, before TemporaryDirectory cleanup.
                self.check_secrets(Path(workspace))

    def check_secrets(self, workspace):
        invite = self.client.connection.invitation
        markers = [b"PRIVATE KEY", invite.token.encode()]
        if invite.link_token:
            markers.append(invite.link_token.encode())
        for path in self.client.path.rglob("*"):
            # A rejected host never reaches the first snapshot. Its identity
            # is removed by the workspace exit, checked separately below.
            if path == workspace / "identity" and self.client.snapshot is None:
                continue
            if path.is_file():
                contents = path.read_bytes()
                self.assertFalse(any(secret in contents for secret in markers))

    def check_identity(self, path):
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            return
        import ntsecuritycon
        import win32api
        import win32con
        import win32security as sec

        token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            user = sec.GetTokenInformation(token, sec.TokenUser)[0]
        finally:
            token.Close()
        sd = sec.GetNamedSecurityInfo(str(path), sec.SE_FILE_OBJECT,
                                      sec.OWNER_SECURITY_INFORMATION | sec.DACL_SECURITY_INFORMATION)
        self.assertEqual(sd.GetSecurityDescriptorOwner(), user)
        self.assertTrue(sd.GetSecurityDescriptorControl()[0] & sec.SE_DACL_PROTECTED)
        acl = sd.GetSecurityDescriptorDacl()
        self.assertEqual(acl.GetAceCount(), 1)
        self.assertEqual(acl.GetAce(0), ((sec.ACCESS_ALLOWED_ACE_TYPE, 0), ntsecuritycon.FILE_ALL_ACCESS, user))

    def observe(self, args, env, root):
        self.workspaces.append(root)
        self.assertEqual(args[0], str(catalogue.ssh_binary()))
        self.assertFalse("canary" in env.values())
        launch = str((args, env))
        invite = self.client.connection.invitation
        self.assertFalse(any(secret in launch for secret in ("PRIVATE KEY", invite.token, invite.link_token) if secret))
        self.assertEqual({p.name for p in root.iterdir()}, {"identity", "known_hosts"})
        if os.name == "nt" and not invite.link_token:
            version = subprocess.run([args[0], "-V"], env=env, cwd=root, capture_output=True, timeout=5)
            self.assertEqual(version.returncode, 0)
            self.assertIn(b"OpenSSH_for_Windows", version.stderr + version.stdout)
            print((version.stderr + version.stdout).decode().strip())
            self.assertNotIn("PROGRAMDATA", {k.upper() for k in tunnel.client_environment()})
            self.assertEqual(env["ProgramData"], os.environ["ProgramData"])
        self.check_identity(root / "identity")
        return self.spawn(args, env, root)

    async def wait(self, condition):
        async with asyncio.timeout(15):
            while not condition():
                if self.client.task.done():
                    await self.client.task
                    self.fail(self.client.reason)
                self.assertNotEqual(self.client.state, "offline", self.client.reason)
                await asyncio.sleep(.05)

    async def pair(self, version, *, wrong_host=False):
        if version == 2:
            store = Store(self.root, "core")
            self.addCleanup(store.close)
            self.client.bind(store, self.gateway, self.manager.switch_mode)
        request = Request.model_validate_json(self.client.begin("Desktop")["request"])
        self.assertEqual(request.version, version)
        host = asyncssh.generate_private_key("ssh-ed25519")
        server = await asyncssh.listen("127.0.0.1", 0, server_factory=lambda: Peer(invite), server_host_keys=[host])
        await self.enterAsyncContext(server)
        if wrong_host:
            host = asyncssh.generate_private_key("ssh-ed25519")
        invite = Invitation(client=request, device_id=str(uuid4()), host_key=host.export_public_key().decode().strip(),
                            port=server.get_port(), token="md1_" + secrets.token_hex(32),
                            link_token="sc1_" + secrets.token_hex(32) if version == 2 else None)
        self.client.inspect("127.0.0.1", invite.model_dump_json())
        self.enterContext(patch.object(catalogue, "client_workspace", self.audit_workspace))
        self.enterContext(patch.object(tunnel, "spawn", self.observe))
        self.addAsyncCleanup(self.client.stop)
        await self.client.confirm(fingerprint(invite.host_key))
        if wrong_host:
            await asyncio.wait_for(self.client.task, 15)
            self.assertEqual((self.client.state, self.client.reason), ("offline", "host"))
            self.assertFalse(self.workspaces[0].exists())
            self.assertIsNone(self.client.snapshot)
            self.manager.tunnel.stop.assert_not_called()
            return
        await self.wait(lambda: self.client.state == "connected")
        self.assertEqual(self.client.snapshot.items[0]["name"], "marvin_server_get_info")
        self.assertEqual(len(self.workspaces), 1)
        self.assertFalse((self.workspaces[0] / "identity").exists())
        self.assertTrue((self.workspaces[0] / "ssh.log").is_file())
        if version == 1:
            self.manager.tunnel.stop.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows security descriptors")
    def test_acl_failure_prevents_plaintext_write(self):
        import win32file
        import win32security as sec

        path = self.root / "identity"
        insecure = sec.GetNamedSecurityInfo(str(self.root), sec.SE_FILE_OBJECT,
                                            sec.OWNER_SECURITY_INFORMATION | sec.DACL_SECURITY_INFORMATION)
        insecure.SetSecurityDescriptorDacl(True, None, False)
        with patch.object(sec, "GetSecurityInfo", return_value=insecure), patch.object(win32file, "WriteFile") as write:
            with self.assertRaises(PermissionError):
                catalogue.write_identity(path, b"canary")
            write.assert_not_called()
        self.assertEqual(path.stat().st_size, 0)
        with self.assertRaises(tunnel.NativeError):
            catalogue.write_identity(path, b"canary")
        self.assertEqual(path.stat().st_size, 0)

    async def test_host_rejection_cleans_workspace(self):
        await self.pair(2, wrong_host=True)

    async def stop_and_check(self):
        task = self.client.task
        await self.client.stop()
        # stop() gathers cancellation results. Surface any audit or cleanup error.
        self.assertTrue(task.cancelled() or task.result() is None)
        self.assertFalse(self.workspaces[0].exists())

    async def test_p4(self):
        await self.pair(1)
        await self.stop_and_check()

    async def test_p5(self):
        if os.name == "nt":
            # A launcher may have filtered the parent environment as well.
            os.environ.pop("ProgramData", None)
        await self.pair(2)
        self.assertTrue(self.client.connected_mode)
        self.assertFalse(self.client.action)
        self.manager.tunnel.stop.assert_called_once()
        await self.client.command(SimpleNamespace(op="server_mode", mode="standalone"))
        self.assertFalse(self.client.connected_mode)
        await self.stop_and_check()


if __name__ == "__main__":
    unittest.main(verbosity=2)
