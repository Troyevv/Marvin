"""Desktop contract and mode checks, including Windows DPAPI on a disposable profile."""

import asyncio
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
from marvin.desktop import enroll
from marvin.desktop.catalogue import Catalogue, Connection
from marvin.desktop.link import Link, Mismatch
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.mcp.operation_tools import register
from marvin.mcp.probe import Probe, create_server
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

    async def test_portal_opens_only_the_issued_ticket_on_the_enrolled_route(self):
        host, nonce = "home-42.example.ts.net", str(uuid4())
        ticket = {"request": nonce, "ticket": "1" * 64}
        self.assertEqual(enroll.portal_url(host, nonce, ticket), f"https://{host}:8443/start#" + "1" * 64)
        for bad in ("example.org", "localhost", host + "/extra", host + "@example.org", host + ".example.org"):
            with self.assertRaises(ValueError):
                enroll.portal_url(bad, nonce, ticket)
        for bad in (None, {}, dict(ticket, request=str(uuid4())), dict(ticket, ticket="https://elsewhere/")):
            with self.assertRaises(ValueError):
                enroll.portal_url(host, nonce, bad)
        client = self.manager.catalogue
        with self.assertRaises(ValueError):
            await client.command(SimpleNamespace(op="server_portal"))

    async def test_private_invitation_rejects_external_hosts_and_unverified_discovery(self):
        client = self.manager.catalogue
        client.bind(self.store, self.gateway, self.manager.switch_mode)
        url = f"marvin://pair/192.168.1.3:8769#{'a'*64}/{uuid4()}/{'b'*64}/012345"
        offer, code = enroll.parse_link(url)
        self.assertEqual(code, "012345")
        for host in ("127.0.0.1", "8.8.8.8", "192.168.1.3:443", "169.254.169.254", "example.org"):
            with self.assertRaises(ValueError):
                enroll.parse_link(url.replace("192.168.1.3", host))

        async def submit(value, pin=""):
            cmd = SimpleNamespace(op="server_pair_quick", invite=value, pin=pin, label="Office")
            self.assertTrue((await client.command(cmd))["joining"])
            await client.joining
            self.assertNotIn(code, str(client.view()))

        with (patch.object(enroll, "certificate", return_value="cert") as lookup,
              patch.object(enroll, "discover", return_value=offer),
              patch.object(enroll, "register", side_effect=ValueError("invalid_code")) as send):
            await submit("")
            self.assertEqual(client.view()["offer_pin"], offer.pin)
            await submit(code, "e"*64)
            lookup.assert_not_awaited()
            send.assert_not_awaited()
            await submit(code, offer.pin)
            send.assert_awaited_once()
            self.assertIn("Код не принят", client.join_error)
            self.assertFalse((client.path / "connection").exists())

    async def test_private_pair_survives_lost_ack_without_resending_code(self):
        client = self.manager.catalogue
        client.bind(self.store, self.gateway, self.manager.switch_mode)
        url = f"marvin://pair/192.168.1.3:8769#{'a'*64}/{uuid4()}/{'b'*64}/013845"
        cmd = SimpleNamespace(op="server_pair_quick", invite=url, pin="", label="Office")
        with (patch.object(enroll, "certificate", return_value="cert"),
              patch.object(enroll, "register", side_effect=httpx.ReadTimeout("ack")) as send,
              patch.object(client, "run")):
            await client.command(cmd)
            await client.joining
            await client.task
            send.assert_awaited_once()
            self.assertFalse(client.join_error)
            self.assertEqual(client.action, "check")
            self.assertFalse(client.connected_mode)
            self.manager.tunnel.stop.assert_not_called()
            stored = client.load("connection", Connection)
            self.assertIsInstance(stored.invitation, enroll.PrivateInvitation)
            self.assertEqual(stored.invitation, send.await_args.args[1])
            self.assertNotIn("code", stored.model_dump())
            self.assertNotIn(stored.invitation.link_token, str(client.view()))
            self.assertEqual(stored.invitation.client.device_id, client.device_id)
            with self.assertRaises(ValueError):
                await client.command(cmd)
            await client.stop()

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
                    await asyncio.sleep(0)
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

    async def test_verified_primary_and_offline_backup_survive_restart(self):
        client = self.manager.catalogue
        self.pair(client)
        self.manager.settings = self.manager.settings.model_copy(
            update={"tunnel_id": "tunnel_" + "1"*32, "connect_at_start": True})
        with patch.object(client, "run"):
            await client.confirm(fingerprint(self.host))
            self.assertEqual(client.action, "check")
            self.assertFalse(client.connected_mode)
            await client.stop()
        await self.manager.switch_mode(True)

        def restart():
            instance = self.manager.catalogue = Catalogue(self.path)
            instance.bind(self.store, self.gateway, self.manager.switch_mode)
            return instance

        client = restart()
        self.assertTrue(client.connected_mode)
        self.manager.connect()
        self.assertIsNone(self.manager.connecting)
        self.manager.requests = Mock()
        with patch.object(self.manager, "connect") as start:
            client.update("offline", "network")
            await client.command(SimpleNamespace(op="server_mode", mode="standalone"))
            start.assert_called_once()
            self.manager.requests.server_mode.assert_called_once_with(False)

        client = restart()
        with patch.object(client, "run"):
            client.start()
            self.assertTrue(client.view()["link"])
            self.assertFalse(client.connected_mode)
            self.assertFalse(client.action)
            await client.stop()
        client.update("connected")
        await client.command(SimpleNamespace(op="server_mode", mode="server"))
        self.assertEqual(client.action, "check")
        self.assertFalse(client.connected_mode)
        self.assertFalse((client.path / "connected").exists())

    async def test_dot_only_after_negotiation_and_current_profile(self):
        from marvin.core.link import Edition, ReaderCard
        from unittest.mock import AsyncMock

        client = self.manager.catalogue
        link = Link(None, self.pair(client), client.key, client.instance, self.gateway)
        link.session = str(uuid4())
        owner = str(uuid4())
        tools = [dict(name=name) for name in ("dot_get_latest_briefing", "dot_get_context")]
        card = ReaderCard(category="system", title="Title", text="Body", severity="info",
                          provenance="Test", availability="available")
        self.gateway.share_edition = AsyncMock(return_value=Edition(briefing_id="read", generated=1,
                                                                  valid_until=300, cards=[card]))
        seen = []
        async def exchange(action, **fields):
            seen.append(fields.get("publication"))
            return dict(devices=[dict(device_id=link.device, online=False, profile_id=owner)],
                        measurement_generation=4, measurement_minute=30)
        link.exchange = exchange
        link.catalogue = AsyncMock(return_value=tools)
        await link.announce("poll")
        link.supports_briefings = link.measurements = True
        await link.announce("poll")
        self.gateway.share_edition.assert_not_called()
        await link.announce("poll")
        self.assertEqual(seen[-1].edition.briefing_id, "read")
        self.assertEqual(seen[-1].profile_id, owner)
        await link.announce("poll")
        self.assertIsNone(seen[-1])
        tools.pop()
        await link.announce("poll")
        self.assertIsNone(seen[-1].edition)

    async def test_profile_tasks_only_on_demand_with_live_grant(self):
        from marvin.core.jobs import Jobs
        from marvin.core.link import TaskLine

        jobs = Jobs({"core": self.store}, self.path)
        jobs.import_progress("hidden-id", "secret", 5, 10, "running")
        jobs.import_progress("finished", "secret", 9, 9, "succeeded")
        Jobs({"core": self.store}, self.path / "other").submit("backup", "hidden")
        gateway = Gateway("Desktop", probe=self.gateway.probe)
        register(gateway, None, SimpleNamespace(modules={}), self.gateway.probe, jobs)
        client = self.manager.catalogue
        link = Link(None, self.pair(client), client.key, client.instance, gateway)
        link.session = str(uuid4())
        owner, sent = str(uuid4()), []

        async def exchange(action, **fields):
            sent.append(fields)
            return dict(devices=[dict(device_id=link.device, online=False, profile_id=owner)],
                        measurement_generation=4, measurement_minute=30, tasks_requested=True)

        link.exchange = exchange
        self.access.set_grant("jobs", True)
        await link.announce("poll")
        self.assertNotIn("task_source", sent[-1])
        link.measurements = link.supports_tasks = True
        await link.announce("poll")
        self.assertNotIn("task_lines", sent[-1])
        await link.announce("poll")
        lines = sent[-1]["task_lines"]
        self.assertEqual([x.state for x in lines], ["running", "succeeded"])
        self.assertEqual((lines[0].done, lines[0].total), (5, 10))
        self.assertEqual(set(lines[0].model_dump()), {"kind", "state", "updated", "done", "total"})
        with self.assertRaises(ValueError):
            TaskLine(**lines[0].model_dump(), result="private")
        link.tasks_requested = False
        await link.announce("poll")
        self.assertNotIn("task_lines", sent[-1])
        self.access.set_grant("jobs", False)
        await link.announce("poll")
        self.assertNotIn("task_lines", sent[-1])
        with self.assertRaises(ValueError):
            await gateway.share_tasks()

    async def test_device_measurements_opt_in_and_permission_loss(self):
        from marvin.system.monitor_tools import device_measurement

        client = self.manager.catalogue
        link = Link(None, self.pair(client), client.key, client.instance, self.gateway)
        link.session = str(uuid4())
        monitor = SimpleNamespace(settings={}, permission=lambda name: 7, network_epoch=6,
                                  reading=lambda: dict(measuredAt=55, ram=20, cpu=0, netRx=9, interfaces={"secret": 1}))
        module = SimpleNamespace(check=Mock(return_value=4), monitor=monitor)
        self.gateway.device_measurement = lambda due: device_measurement(module, due)
        sent = []
        async def catalogue():
            return [dict(name="system_get_current_load")]
        async def exchange(action, **fields):
            sent.append(fields)
            return dict(devices=[], measurement_generation=2, measurement_minute=12)
        link.catalogue, link.exchange = catalogue, exchange
        await link.announce("poll")
        self.assertNotIn("measurement_generation", sent[-1])
        link.measurements = True
        await link.announce("poll")
        await link.announce("poll")
        self.assertEqual(sent[-1]["measurement"].model_dump(exclude_none=True),
                         dict(observed=55, ram=20, cpu=0))
        await link.announce("poll")
        self.assertNotIn("measurement", sent[-1])
        module.check.side_effect = ValueError("permission_denied")
        await link.announce("poll")
        self.assertTrue(sent[-1]["withdraw_measurements"])

    async def test_catalogue_reuse_is_per_device_and_session(self):
        client = self.manager.catalogue
        invite = self.pair(client)
        link = Link(None, invite, client.key, client.instance, self.gateway)
        link.session = str(uuid4())
        peer = str(uuid4())
        entry = dict(device_id=peer, online=True, catalogue_revision="a"*64)
        catalogue = [dict(name="read")]
        expected = None

        async def exchange(action, **fields):
            self.assertEqual(fields["known_catalogues"], expected)
            return dict(devices=[dict(response)])

        link.exchange = exchange
        response = dict(device_id=peer, online=True, catalogue=catalogue)
        await link.announce("poll")  # old server
        response = dict(entry, catalogue=catalogue)
        await link.announce("poll")
        expected = {peer: "a"*64}
        response = entry
        self.assertEqual((await link.announce("poll"))["devices"][0]["catalogue"], catalogue)
        for response in [dict(entry, device_id=link.device), dict(entry, catalogue_revision="b"*64)]:
            with self.assertRaisesRegex(ValueError, "missing_catalogue"):
                await link.announce("poll")
        response = dict(device_id=peer, online=False)
        await link.announce("poll")
        expected = None
        response = entry
        with self.assertRaisesRegex(ValueError, "missing_catalogue"):
            await link.announce("poll")

    async def test_fake_server_cannot_assert_success(self):
        client = self.manager.catalogue
        invite = self.pair(client)
        async with httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(
                lambda _: httpx.Response(200, stream=httpx.ByteStream(b"{}")))) as http:
            with self.assertRaises(Mismatch):
                await Link(http, invite, client.key, client.instance, self.gateway).exchange("open")

    async def test_direct_handshake_explains_server_route_on_429(self):
        gateway = create_server(self.gateway.probe, jobs=Mock())
        app = gateway.streamable_http_app()
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client:
            response = await client.post("/mcp", json=dict(jsonrpc="2.0", id=1, method="initialize",
                params=dict(protocolVersion="2025-11-25", capabilities={}, clientInfo=dict(name="lab", version="1"))))
        instructions = response.json()["result"]["instructions"]
        for phrase in ("HTTP 429", "Marvin Server", "marvin_list_devices", "marvin_call_device_tool",
                       "Never replay a change"):
            self.assertIn(phrase, instructions)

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

    async def test_refresh_and_search_keep_two_live_sessions_including_in_flight_call(self):
        from marvin.desktop.catalogue import Snapshot
        from marvin.core.metadata import Device

        reading, finish, called, answered = (asyncio.Event() for _ in range(4))
        sessions = []
        server = str(uuid4())
        for i in range(2):
            path = self.path / str(i)
            path.mkdir()
            store = Store(path, "core")
            self.addCleanup(store.close)
            client = Catalogue(path)
            gateway = desktop_gateway()
            client.bind(store, gateway, self.manager.switch_mode)
            client.begin("Office")
            invite = Invitation(client=client.pending, device_id=server, host_key=self.host,
                                port=22, token="md1_"+"2"*64, link_token="sc1_"+str(i)*64)
            client.inspect("192.168.1.1", invite.model_dump_json())
            client.connection, client.connected_mode = client.candidate, True
            client.snapshot = Snapshot(device=Device(version=1, device_id=invite.device_id, instance_id=str(uuid4()),
                                                     state="connected", label="Server", observed_at="now"), items=[], etag="")
            link = Link(None, invite, client.key, client.instance, gateway)
            sessions.append((client, link))
        a, b = sessions
        self.assertNotEqual(a[1].device, b[1].device)

        async def fetch(http, invitation, key, previous):
            self.assertIs(invitation, a[0].connection.invitation)
            reading.set()
            await finish.wait()
            raise httpx.ReadTimeout("metadata")

        async def serve(client, link):
            session = str(uuid4())
            child = SimpleNamespace(poll=Mock(return_value=None))
            trace, revisions = [], []

            async def exchange(action, **fields):
                trace.append(action)
                if action == "open":
                    link.session = session
                else:
                    self.assertEqual(link.session, session)
                if action == "check":
                    return dict(call=dict(name=STATUS, arguments={}, request_id="probe",
                                          revision=fields["revision"], device_id=link.device))
                if action == "reply":
                    if fields["result"]["request_id"] == "live":
                        self.assertFalse(fields["result"]["reply"]["isError"])
                        answered.set()
                    return dict(verified=True)
                if action == "poll":
                    revisions.append(fields["revision"])
                    if client is a[0] and len(revisions) == 1:
                        for op in ("server_refresh", "server_catalogue"):
                            await client.command(SimpleNamespace(op=op, query="status", page=0, device=""))
                    elif len(revisions) == 2:
                        await reading.wait()
                        if client is a[0]:
                            self.assertFalse(finish.is_set())
                            called.set()
                            return dict(call=dict(name=STATUS, arguments={}, revision=link.revision,
                                                  device_id=link.device, request_id="live"))
                        await called.wait()
                        await answered.wait()
                        finish.set()
                    elif len(revisions) >= 3:
                        await finish.wait()
                        await asyncio.sleep(0)
                        child.poll.return_value = 1
                return dict(addressed=True, devices=[])

            link.exchange = exchange
            client.task = asyncio.current_task()
            await client.link_session(link, child, None)
            self.assertEqual(trace.count("open"), 1)
            self.assertNotIn("close", trace)
            self.assertEqual(len(revisions), 3)
            self.assertEqual(set(revisions), {link.revision})
            self.assertEqual(client.problem, "catalogue" if client is a[0] else "")
            self.assertTrue(client.connected_mode)

        with patch("marvin.desktop.catalogue.fetch", side_effect=fetch) as read:
            async with asyncio.timeout(4):
                await asyncio.gather(*(serve(*pair) for pair in sessions))
            read.assert_awaited_once()
        self.assertNotEqual(a[1].session, b[1].session)
        self.assertNotEqual(a[1].revision, b[1].revision)

    async def test_refresh_propagates_authentication_failure(self):
        client = self.manager.catalogue
        self.pair(client)
        client.connection = client.candidate
        for reason in ("device", "access"):
            with patch("marvin.desktop.catalogue.fetch", side_effect=Mismatch(reason)):
                with self.assertRaisesRegex(Mismatch, reason):
                    await client.refresh_snapshot(None)
