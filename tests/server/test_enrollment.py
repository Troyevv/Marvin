"""Private TLS onboarding and reconnect using fresh signed P5 frames."""

from base64 import b64encode
from hashlib import sha256
from ipaddress import IPv4Interface
from pathlib import Path
import json
import ssl
import re
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
import httpx

from marvin.core.link import PATH, STATUS, Frame, proof, encode, revision
from marvin.core.metadata import public_key
from marvin.server import enrollment, household, private_link
import test_link


class Enrollment(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route

    def test_portal_projects_only_home_functions(self):
        from marvin.server.portal import command, render
        html = render('<a href="https://private.example/login">Owner</a><a href="#wow">WoW</a>'
                      '<a href="http://marvin.local:8080/resources">Monitor</a>'
                      'fetch("http://10.2.3.4:8001/control")', "10.2.3.4")
        self.assertNotIn("private.example", html)
        self.assertIn('href="/resources"', html)
        self.assertIn('href="#wow"', html)
        self.assertIn('fetch("/control/rpg")', html)
        self.assertTrue(command("/api/director", dict(action="pause", revision=3)))
        self.assertFalse(command("/api/director", dict(action="delete", revision=3)))
        self.assertTrue(command("/api/models", dict(action="load", name="example", source="wow")))
        self.assertFalse(command("/api/models", dict(action="load", name="example", source="other")))
        self.assertFalse(command("/control/rpg", dict(enabled=True, port=8000)))

    async def test_game_control_preserves_accepted_without_retry(self):
        from marvin.server.portal import Portal
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        link = SimpleNamespace(address=IPv4Interface("127.0.0.1/8"))
        portal = Portal(link, "home.example.ts.net", root / "portal.token")
        requests = []

        def accept(request):
            requests.append((str(request.url), request.method, request.headers["origin"], request.content))
            self.assertNotIn("x-marvin-portal", request.headers)
            return httpx.Response(202, stream=httpx.ByteStream(b'{"enabled":true}'))

        client = httpx.AsyncClient
        with patch("marvin.server.portal.httpx.AsyncClient",
                   side_effect=lambda **kw: client(**kw, transport=httpx.MockTransport(accept))):
            for path in ("/control/rpg", "/control/wow", "/control/spt"):
                result = await portal.forward(path, {"enabled": True})
                self.assertEqual(result.status_code, 202)
                self.assertEqual(result.body, b'{"enabled":true}')
        self.assertEqual(requests, [(f"http://127.0.0.1:{port}/control", "POST", "http://marvin.local",
                                     b'{"enabled":true}') for port in (8001, 8002, 8003)])

    def test_home_service_does_not_read_game_data_for_overview(self):
        import runpy
        from unittest.mock import Mock

        adapter = Path(__file__).resolve().parents[2] / "packaging/server/deploy/kit/adapt_portal.py"
        overview = runpy.run_path(str(adapter))["overview"]
        source = '''def collect():
    if True:
        data = CACHE
        try:
            data["wow"]=json.loads(Path("/app/wow-stats.json").read_text())
        except (OSError,ValueError):
            data["wow"]=None
        return data

class Handler:
    def get(self):
        if self.path == "/":
            body = b"home"; content = "text/html"
        elif self.path=="/api/status":
            try: body=json.dumps(collect(),ensure_ascii=False).encode(); content="application/json"
            except Exception:
                self.send_error(503); return
        self.send_header("Content-Type",content)
        return body
'''
        file = Mock()
        namespace = dict(CACHE={"cpu": 7}, Path=file, json=json, HOST="127.0.0.1")
        changed = overview(source)
        with self.assertRaises(ValueError):
            overview(changed)
        exec(compile(changed, "test_home_service", "exec"), namespace)
        handler = namespace["Handler"]()
        handler.send_header, handler.send_error = Mock(), Mock()
        handler.path, handler.client_address = "/", ("127.0.0.1", 8080)
        handler.get()
        handler.send_header.assert_any_call("X-Marvin-Overview", "1")
        handler.path = "/api/overview"
        file.return_value.read_text.side_effect = OSError("no game")
        self.assertEqual(json.loads(handler.get()), {"cpu": 7})
        file.assert_not_called()
        handler.path = "/api/status"
        self.assertIsNone(json.loads(handler.get())["wow"])
        file.return_value.read_text.side_effect = None
        file.return_value.read_text.return_value = '{"detail":"' + "w" * (9 * 1024 * 1024) + '"}'
        self.assertGreater(len(handler.get()), 8 * 1024 * 1024)
        handler.path = "/api/overview"
        file.reset_mock()
        self.assertEqual(json.loads(handler.get()), {"cpu": 7})
        file.assert_not_called()
        handler.client_address = ("192.0.2.1", 9000)
        handler.get()
        handler.send_error.assert_called_once_with(403)

    async def test_portal_overview_and_compression(self):
        from marvin.server.portal import Portal, render, COOKIE

        fetch = 'fetch("/api/status",{cache:"no-store"})'
        marker = '<div id="wow-view" hidden></div>'
        home = fetch + ';window.dispatchEvent(new CustomEvent("telemetry",{detail:d}));'
        page = home + marker + fetch + ';s.wow?.detail;' + " " * 2048
        self.assertEqual(render(fetch, "127.0.0.1"), fetch)
        for unknown in (fetch + page, page.replace("s.wow?.detail", "other"), page.replace(marker, "")):
            self.assertEqual(render(unknown, "127.0.0.1", overview=True), unknown)
        self.assertEqual(render(page, "127.0.0.1"), page)
        self.assertEqual(render(page, "127.0.0.1", overview=True),
                         page.replace("/api/status", "/api/overview", 1))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        link = SimpleNamespace(address=IPv4Interface("127.0.0.1/8"))
        portal = Portal(link, "home.example.ts.net", root / "portal.token")
        device = SimpleNamespace(device_id="test")
        link.portal = portal
        link.devices = SimpleNamespace(private_link=link)
        portal.put(portal.sessions, device, "test", 60)
        status = {"cpu": 7, "services": {"wow": True}, "wow": {"detail": "data" * 10000}}

        def upstream(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["accept-encoding"], "identity")
            if request.url.path == "/":
                return httpx.Response(200, headers={"X-Marvin-Overview": "1"}, stream=httpx.ByteStream(page.encode()))
            if request.url.path == "/api/overview":
                return httpx.Response(200, stream=httpx.ByteStream(summary))
            self.assertTrue(full_allowed, "home must not read the full upstream status")
            self.assertEqual(str(request.url), "http://127.0.0.1:8080/api/status")
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps(status).encode()))

        client = httpx.AsyncClient
        origin = "https://" + portal.host
        browser = await self.enterAsyncContext(client(
            base_url=origin, transport=httpx.ASGITransport(app=portal)))
        with patch.object(portal, "live", return_value=True), patch("marvin.server.portal.httpx.AsyncClient",
                side_effect=lambda **kw: client(**kw, transport=httpx.MockTransport(upstream))):
            self.assertEqual((await browser.get("/api/overview")).status_code, 403)
            browser.cookies.set(COOKIE, "test")
            self.assertEqual((await browser.post("/api/overview", headers={"Origin": origin}, json={})).status_code, 403)
            full_allowed = False
            summary = b'{"cpu":7,"services":{"wow":true}}'
            overview = await browser.get("/api/overview")
            self.assertEqual(overview.json(), {"cpu": 7, "services": {"wow": True}})
            self.assertNotIn("content-encoding", overview.headers)
            for summary in (b'{"wow":null}', b'{"cpu":7}' + b' ' * 65536):
                self.assertEqual((await browser.get("/api/overview")).status_code, 403)
            full_allowed = True
            full = await browser.get("/api/status", headers={"Accept-Encoding": "br, gzip"})
            self.assertEqual(full.json(), status)
            self.assertEqual(full.headers["content-encoding"], "gzip")
            self.assertLess(int(full.headers["content-length"]), len(full.content) // 5)
            self.assertIn("Accept-Encoding", full.headers["vary"])
            self.assertIn("no-store", full.headers["cache-control"])
            html = await browser.get("/", headers={"Accept-Encoding": "GZIP"})
            self.assertEqual(html.headers["content-encoding"], "gzip")
            self.assertEqual(html.text, render(page, "127.0.0.1", overview=True))
            for enc in ("identity", "gzip;q=0, br", "x-gzip-test"):
                raw = await browser.get("/api/status", headers={"Accept-Encoding": enc})
                self.assertNotIn("content-encoding", raw.headers)
                self.assertEqual(raw.json(), status)

    async def test_network_opt_in(self):
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        address = "192.168.9.9/24"
        net = private_link.Network(devices, address, root)
        self.assertFalse(net.enabled)
        net.set_enabled(True)
        self.assertTrue(private_link.Network(devices, address, root).enabled)
        self.assertFalse(private_link.Network(devices, "192.168.9.10/24", root).enabled)
        net.set_enabled(False)
        self.assertFalse(private_link.Network(devices, address, root).enabled)

    async def test_offer(self):
        for cidr in ("127.0.0.1/8", "192.168.9.9/0", "8.8.8.8/24", "192.168.9.255/24"):
            with self.assertRaises(ValueError):
                private_link.network(cidr)
        self.assertEqual(private_link.network("192.168.9.9/24").network.prefixlen, 24)
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host = "home-42.example.ts.net"
        link = await self.enterAsyncContext(private_link.listener(
            devices, IPv4Interface("127.0.0.1/8"), root, port=0, funnel=host, ports=(0, 0)))
        cert = (root / "device.pem").read_text().split("-----BEGIN PRIVATE KEY-----")[0]
        self.assertEqual(sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest(), link.pin)
        tls = ssl.create_default_context(cadata=cert)
        http = await self.enterAsyncContext(httpx.AsyncClient(base_url="https://" + link.host, trust_env=False, verify=tls))
        self.assertEqual((await http.get("/mcp")).status_code, 403)
        remote = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"https://127.0.0.1:{link.remote_port}", headers={"Host": host}, verify=tls, trust_env=False))
        for path in ("/", "/mcp", "/v1/enroll", "/v1/tools", "/v1/device", "/v1/owner/shell", PATH):
            self.assertEqual((await remote.post(path, json={})).status_code, 403)
        origin = "https://" + host + ":8443"
        browser = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=origin, transport=httpx.ASGITransport(app=link.portal)))
        self.assertEqual((await browser.get("/")).status_code, 403)
        self.assertEqual((await browser.get("/start")).status_code, 200)
        devices.store.run(household.change, 0, {}, "create", "", "Первый")
        group, = devices.store.run(household.read).profiles
        from marvin.server.household_owner import panel
        from marvin.server.n8n.owner import FAMILY

        challenges = {}
        owner = SimpleNamespace(session=lambda token: challenges, shell=SimpleNamespace(core=self.core), origin="https://test")

        def submit(action, target="", value=""):
            html = panel(owner, "owner", None, FAMILY).body.decode()
            nonce = re.search('name="challenge" value="([^"]+)"', html)[1]
            response = panel(owner, "owner", dict(action=action, target=target, value=value,
                                                 challenge=nonce), FAMILY)
            self.assertEqual(response.status_code, 303)
            return panel(owner, "owner", None, FAMILY).body.decode()

        for kind in ("phone", "windows"):
            if kind == "phone":
                key = ec.generate_private_key(ec.SECP256R1())
                public = b64encode(key.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

                def sign(message):
                    return key.sign(message, ec.ECDSA(hashes.SHA256())).hex()
            else:
                key = ed25519.Ed25519PrivateKey.generate()
                public = public_key(key.public_key())

                def sign(message):
                    return key.sign(message).hex()

            device = str(uuid4())
            token = "md1_" + sha256(uuid4().bytes).hexdigest()
            digest = sha256(token.encode()).hexdigest()
            secret = sha256(uuid4().bytes).hexdigest()

            def body(ticket, code=None):
                data = dict(server=devices.server, device_id=device, key=public, kind=kind, label="Дом",
                            digest=digest, link_digest=secret, code=code or ticket.code, invitation=ticket.invitation)
                return dict(data, signature=sign(b"marvin-join-v1\0" + encode(data)))

            old = link.offer(group)
            old.deadline = 0
            self.assertEqual((await http.post(private_link.JOIN, json=body(old))).status_code, 403)
            old = link.offer(group)
            wrong = "123456" if old.code != "123456" else "234567"
            for _ in range(5):
                self.assertEqual((await http.post(private_link.JOIN, json=body(old, wrong))).status_code, 403)
            self.assertEqual((await http.post(private_link.JOIN, json=body(old))).status_code, 403)
            submit("offer", value=group)
            cancelled = body(link.ticket)
            submit("cancel")
            self.assertEqual((await http.post(private_link.JOIN, json=cancelled)).status_code, 403)
            view = submit("offer", value=group)
            grant = link.ticket
            # Navigation icons are also SVG. Only the invitation contains a pairing QR.
            qr = re.search(r'<div class="qr">(<svg\b.*?</svg>)</div>', view, re.S)
            self.assertIsNotNone(qr)
            self.assertIn(grant.invitation, view)
            self.assertIn(grant.code, view)
            self.assertIn(link.pin, view)
            import json
            self.assertEqual(set(json.loads(link.announcement(grant))),
                             {"marvin", "host", "pin", "server", "invitation"})
            data = body(grant)
            self.assertEqual((await http.post(private_link.JOIN, json=data, headers={"Origin": "https://foreign.test"})).status_code, 403)
            wrong_key = dict(data, signature="00"*64)
            self.assertEqual((await http.post(private_link.JOIN, json=wrong_key)).status_code, 403)
            self.assertEqual((await http.post(private_link.JOIN, json=data)).status_code, 200)
            self.assertEqual((await http.post(private_link.JOIN, json=data)).status_code, 403)
            self.assertEqual(next(d for d in devices.roster() if d["device_id"] == device)["profile_id"], group)

            async def post(action, instance, session=None):
                frame = Frame(server=devices.server, device=device, action=action, sequence=int(bool(session)),
                              instance=instance, session=session)
                raw = frame.model_dump_json(exclude_none=True).encode()
                headers = {"X-Marvin-Proof": sign(raw), "X-Marvin-Link": proof(secret, raw)}
                return await http.post(PATH, content=raw, headers=headers)

            import time
            from marvin.core.metadata import proof as metadata_proof

            stamp = str(int(time.time()))
            headers = {"Authorization": "Bearer " + token, "X-Marvin-Desktop": device, "X-Marvin-Time": stamp,
                       "X-Marvin-Proof": sign(metadata_proof(devices.server, device, token, "/v1/device", stamp))}
            self.assertEqual((await http.get("/v1/device", headers=headers)).json()["device_id"], devices.server)
            first = str(uuid4())
            hello = (await post("open", first)).json()
            session = hello["session"]
            self.assertEqual(hello["device_funnel"], host)
            self.assertEqual(hello["portal"], 1)
            self.assertEqual(hello.get("agent_chat"), 1 if kind == "phone" else None)
            self.assertEqual((await post("close", first, session)).status_code, 200)
            metadata_headers = headers
            frame = Frame(server=devices.server, device=device, action="open", sequence=0, instance=str(uuid4()))
            raw = frame.model_dump_json(exclude_none=True).encode()
            headers = {"X-Marvin-Proof": sign(raw), "X-Marvin-Link": proof(secret, raw),
                       "X-Marvin-Device": device, "Content-Type": "application/json"}
            for invalid in ({"Host": "localhost"}, {"Origin": origin}, {"X-Forwarded-For": "127.0.0.1"},
                            {"X-Marvin-Device": str(uuid4())}, {"X-Marvin-Link": "0"*64},
                            {"X-Marvin-Proof": "00"*64}, {"Cookie": "bad"}):
                self.assertEqual((await remote.post(PATH, content=raw, headers=headers | invalid)).status_code, 403)
            opened = await remote.post(PATH, content=raw, headers=headers)
            self.assertEqual(opened.status_code, 200)
            self.assertNotIn("device_funnel", opened.json())
            self.assertNotEqual(opened.json()["session"], session)
            self.assertEqual(opened.headers["X-Marvin-Link"], proof(secret, opened.content, raw))
            self.assertEqual((await remote.post(PATH, content=raw, headers=headers)).status_code, 409)
            remote_session = opened.json()["session"]

            async def exchange(action, sequence, **fields):
                packet = Frame(server=devices.server, device=device, action=action, sequence=sequence,
                               instance=frame.instance, session=remote_session, **fields)
                body = packet.model_dump_json(exclude_none=True).encode()
                reply = await remote.post(PATH, content=body, headers=headers | {
                    "X-Marvin-Proof": sign(body), "X-Marvin-Link": proof(secret, body)})
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(reply.headers["X-Marvin-Link"], proof(secret, reply.content, body))
                return reply.json()

            tools = [dict(name=STATUS, read=True, grant="read", description="Status", schema={})]
            rev = revision(tools, remote_session)
            probe = await exchange("check", 1, tools=tools, revision=rev)
            await exchange("reply", 2, result={"request_id": probe["call"]["request_id"], "ok": True})
            request = str(uuid4())
            with patch("marvin.server.agent_chat.exchange", return_value=dict(
                    version=1, owner=False, notices=[])) as bridge:
                packet = await exchange("poll", 3, revision=rev, portal_request=request, agent={"action": "sync"})
                login = packet["portal_ticket"]
                if kind == "phone":
                    bridge.assert_awaited_once()
                    self.assertEqual(bridge.await_args.args[0]["device"], device)
                    self.assertEqual(bridge.await_args.args[0]["profile"], group)
                    self.assertEqual(packet["agent_chat"]["scope"], bridge.await_args.args[0]["assignment"])
                else:
                    bridge.assert_not_awaited()
                    self.assertIsNone(packet.get("agent_chat"))
            self.assertEqual(login["request"], request)
            token = {"ticket": login["ticket"]}
            self.assertEqual((await browser.post("/enter", json=token)).status_code, 403)
            same = {"Origin": origin}
            reply = await browser.post("/enter", json=token, headers=same)
            self.assertEqual(reply.status_code, 204)
            self.assertIn("HttpOnly", reply.headers["set-cookie"])
            self.assertEqual((await browser.post("/enter", json=token, headers=same)).status_code, 403)
            with patch.object(link.portal, "forward", return_value=private_link.Response(status_code=200)) as send:
                for path in ("/v1/device", "/v1/owner/shell", "/v1/enroll", "/mcp", "/api/status?url=other",
                             "/control/other", "/api/%73tatus"):
                    self.assertEqual((await browser.get(path)).status_code, 403)
                for obj, meta in (({}, same), ({"enabled": 1}, same), ({"enabled": True}, {"Origin": "https://bad"})):
                    self.assertEqual((await browser.post("/control/wow", json=obj, headers=meta)).status_code, 403)
                send.assert_not_awaited()
                self.assertEqual((await browser.get("/")).status_code, 200)
                self.assertEqual((await browser.post("/control/wow", json={"enabled": True}, headers=same)).status_code, 200)
                send.assert_awaited_with("/control/wow", {"enabled": True})
            forgotten = submit("forget", target=device)
            self.assertEqual((await browser.get("/")).status_code, 403)
            self.assertEqual((await remote.post(PATH, content=raw, headers=headers)).status_code, 403)
            self.assertNotIn(qr[1], forgotten)
            self.assertNotIn('class="qr"', forgotten)
            self.assertNotIn("marvin://pair/", forgotten)
            self.assertNotIn(grant.invitation, forgotten)
            self.assertEqual((await http.get("/v1/device", headers=metadata_headers)).status_code, 403)
            self.assertEqual((await post("open", str(uuid4()))).status_code, 403)
