"""Desktop contract and mode checks, including Windows DPAPI on a disposable profile."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.link import STATUS, Frame, profile_device, proof
from marvin.core.metadata import Invitation, fingerprint, public_key
from marvin.core.storage import Store
from marvin.desktop.catalogue import Catalogue
from marvin.desktop.link import Link, Mismatch
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.mcp.operation_tools import register
from marvin.mcp.probe import Probe
from marvin.runtime import Management


def desktop_gateway():
    access = LocalAccess()
    access.set_grant("read", True)
    window = SimpleNamespace(process=SimpleNamespace(is_alive=lambda: True))
    probe = Probe(None, window, access)
    gateway = Gateway("Desktop", probe=probe)
    register(gateway, None, SimpleNamespace(modules={}), probe, None)
    return gateway


class Connected(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.path, "core")
        self.addCleanup(self.store.close)
        self.gateway = desktop_gateway()
        self.access = self.gateway.probe.access
        self.manager = Management(self.path, None, SimpleNamespace(access=self.access), Mock(), None, None)
        if os.name != "nt":
            self.enterContext(patch("marvin.desktop.catalogue.protect_key", lambda x: x.encode()))
            self.enterContext(patch("marvin.desktop.catalogue.read_key", lambda *args: args[-1].decode()))
        self.host = public_key(Ed25519PrivateKey.generate().public_key())

    def pair(self, client):
        client.bind(self.store, self.gateway, self.manager.switch_mode)
        draft = client.begin("Office")
        self.assertEqual(json.loads(draft["request"])["version"], 2)
        invitation = Invitation(client=client.pending, device_id=str(uuid4()), host_key=self.host,
                                port=22, token="md1_"+"2"*64, link_token="sc1_"+"3"*64)
        client.inspect("192.168.1.1", invitation.model_dump_json())
        return invitation

    async def test_old_profile_import_preserves_key_and_id_without_enabling_live_cutover(self):
        client = self.manager.catalogue
        old_key = client.begin("Old")["fingerprint"]
        legacy = uuid4()
        self.assertEqual(profile_device(self.store, legacy.hex), str(legacy))
        invitation = self.pair(client)
        self.assertEqual(fingerprint(invitation.client.key), old_key)
        self.assertEqual(invitation.client.device_id, str(legacy))
        self.assertEqual(profile_device(self.store), str(legacy))
        self.assertNotIn(invitation.link_token, str(client.view()))
        with patch.object(client, "start"):
            await client.confirm(fingerprint(self.host))
        second = Catalogue(self.path)
        second.bind(self.store, self.gateway, self.manager.switch_mode)
        self.assertEqual(second.begin("Other")["id"], str(legacy))
        self.assertFalse(second.connected_mode)
        self.manager.tunnel.stop.assert_not_called()

    async def test_disposable_switch_requires_real_read_and_retains_rights(self):
        (self.path / ".pr-testing").touch()
        client = self.manager.catalogue = Catalogue(self.path)
        with patch("marvin.desktop.catalogue.protect_key", side_effect=AssertionError):
            client.bind(self.store, self.gateway, self.manager.switch_mode)
        self.assertNotEqual(client.device_id, profile_device(self.store))
        invite = self.pair(client)
        self.manager.settings = self.manager.settings.model_copy(update={"connect_at_start": True})
        ticket = self.access.require("read")
        child = SimpleNamespace(poll=Mock(return_value=None))
        client.connection = client.candidate
        from marvin.desktop.catalogue import Snapshot
        from marvin.core.metadata import Device
        client.snapshot = Snapshot(device=Device(version=1, device_id=invite.device_id, instance_id=str(uuid4()),
                                                state="connected", label="Server", observed_at="now"), items=[], etag="")
        session = str(uuid4())
        seen = []
        async def respond(request):
            frame = Frame.model_validate_json(request.content)
            seen.append(frame.action)
            response = dict(addressed=True, session=session, server=invite.device_id, device=invite.client.device_id, devices=[])
            if frame.action == "check":
                if any(t["name"] == STATUS for t in frame.tools):
                    response["call"] = dict(device_id=frame.device, name=STATUS, arguments={},
                                            request_id="read", revision=frame.revision)
            if frame.action == "reply":
                self.assertEqual(frame.result, {"request_id": "read", "ok": True})
                self.manager.tunnel.stop.assert_not_called()
                response["verified"] = True
            if frame.action == "poll":
                self.manager.tunnel.stop.assert_called_once()
                self.assertTrue(client.connected_mode)
                self.assertTrue(Catalogue(self.path).path.joinpath("connected").exists())
                if seen.count("poll") == 1:
                    client.refresh.set()
                else:
                    child.poll.return_value = 1
            body = json.dumps(response).encode()
            return httpx.Response(200, stream=httpx.ByteStream(body), headers={"X-Marvin-Link": proof(link.digest, body, request.content)})
        async with httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(respond)) as http:
            for granted in (False, True):
                self.access.set_grant("read", granted)
                if granted:
                    ticket = self.access.require("read")
                link = Link(http, invite, client.key, client.instance, self.gateway)
                client.update("connected")
                await client.command(SimpleNamespace(op="server_mode", mode="server"))
                with patch("marvin.desktop.catalogue.fetch", return_value=client.snapshot) as fetch_catalogue:
                    await client.link_session(link, child, http)
                if granted:
                    self.assertEqual(seen.count("poll"), 2)
                    fetch_catalogue.assert_awaited_once()
                    self.assertEqual(seen.count("open"), 2)  # denied attempt and successful session
                self.assertEqual(client.connected_mode, granted)
            self.assertIn("reply", seen)
            with self.assertRaises(ValueError):
                self.access.require("read", ticket)
            self.access.require("read")
            with patch.object(self.manager, "connect") as start:
                await client.command(SimpleNamespace(op="server_mode", mode="standalone"))
                start.assert_called_once()
                self.assertTrue(self.manager.settings.connect_at_start)
            self.assertFalse(client.connected_mode)
            self.assertFalse((client.path / "connected").exists())

    async def test_fake_server_cannot_assert_success(self):
        client = self.manager.catalogue
        invite = self.pair(client)
        async with httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(
                lambda _: httpx.Response(200, stream=httpx.ByteStream(b"{}")))) as http:
            with self.assertRaises(Mismatch):
                await Link(http, invite, client.key, client.instance, self.gateway).exchange("open")

    async def test_dispatch_checks_schema_device_revision_and_permission_on_target(self):
        from marvin.core.link import revision

        invite = self.pair(self.manager.catalogue)
        link = Link(None, invite, self.manager.catalogue.key, str(uuid4()), self.gateway)
        link.session = str(uuid4())
        call = dict(name=STATUS, arguments={}, device_id=link.device, request_id=uuid4().hex,
                    revision=revision(await link.catalogue(), link.session))
        async def run(**changes):
            return await link.execute(call | changes, lambda: True)
        reply = await run()
        self.assertEqual(reply["reply"]["structuredContent"]["request_id"], call["request_id"])
        self.assertEqual((await run(device_id=str(uuid4())))["error"], "permission_denied")
        self.assertEqual((await run(arguments={"unknown": True}))["error"], "invalid_argument")
        self.assertEqual((await run(revision="1"*64))["error"], "stale_revision")
        self.access.set_grant("read", False)
        self.assertEqual((await run())["error"], "stale_revision")
        self.access.set_grant("read", True)
        link.session = str(uuid4())
        self.assertEqual((await run())["error"], "stale_revision")
