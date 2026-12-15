"""Production composition, isolated Core profile and loopback n8n peer."""

import asyncio
import errno
import json
import os
import socket
import ssl
import subprocess
import unittest
from unittest.mock import patch

import httpx

from marvin.server.operator import exchange
from marvin.server.transport import local_server

from marvin.server.n8n.management import readiness
from marvin.server.n8n.provider import FIND, SCHEMA, RUN, NAMED
from marvin.server.n8n.runtime import workflows
from marvin.server.runtime import open_core
from test_n8n_execution import API, CATALOG, READ
from test_n8n_publication import wire
from test_n8n_registration import Fixture, approve, commit, request


class ReadRuntime(Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.directory = self.root / "settings"
        self.directory.mkdir(mode=0o700)
        self.settings = dict(operator_uid=os.geteuid(), n8n_port=self.peer.server_port,
                             allowed_ids=["wf1"], header_ids={"echo": "header-1"},
                             management_host="127.0.0.1", management_peer="127.0.0.1", read_execution=True)
        for name, value in {"workflow-read": API, "workflow-list": "L"*64, "manage-read": "R"*64,
                            "manage-propose": "P"*64, "webhook-echo": "E"*64}.items():
            file = self.directory / name
            file.touch(mode=0o600)
            file.write_text(value)
        (self.directory / "settings.json").touch(mode=0o600)

    def start(self, core, provision=True):
        (self.directory / "settings.json").write_text(json.dumps(self.settings))
        for grant in ("server_operations", CATALOG, READ):
            core.set_policy(grant, "session")
        return workflows(core, self.directory, provision)

    async def test_registered_read_without_refresh(self):
        self.settings.update(home_template=True, allowed_ids=[])
        verify = self.peer.verify
        self.peer.verify = lambda h: (h.answer(200, wire(dict(data=[self.graphs["wf1"]])))
                                      if h.path.startswith("/api/v1/workflows?") else verify(h))
        with open_core(self.profile) as core:
            async with self.start(core) as endpoint:
                self.assertIsNotNone(endpoint)
                reg = core.operations.registration
                gateway = core.registry.gateway
                self.assertIn(RUN, {t.name for t in await gateway.list_tools()})
                self.assertEqual(commit(reg, request()).state, "succeeded")
                page = await gateway.call_tool(FIND, {})
                self.assertEqual(page.structuredContent["data"]["items"][0]["id"], "echo")
                schema = await gateway.call_tool(SCHEMA, {"workflow_id": "echo"})
                self.assertEqual(schema.structuredContent["data"]["state"], "enabled")
                self.assertTrue(readiness(reg, "echo")["execution_available"])
                self.assertFalse(self.peer.posts)
                self.peer.gets.clear()
                args = dict(expected_revision=1, input={"text": "test"})
                for name in (RUN, NAMED + "echo"):
                    params = dict(args, workflow_id="echo") if name == RUN else args
                    result = (await gateway.call_tool(name, params)).structuredContent
                    self.assertEqual(result["data"]["result"], args["input"])
                    self.assertEqual(result["request_id"], self.peer.posts[-1][2]["request_id"])
                self.assertEqual(len(self.peer.gets), 4)
                for path, headers in self.peer.gets:
                    self.assertEqual(path, "/api/v1/workflows/wf1?excludePinnedData=true")
                    self.assertEqual(headers["X-N8N-API-KEY"], API)
                self.assertEqual(len(self.peer.posts), 2)
                for path, headers, _ in self.peer.posts:
                    self.assertEqual(headers["X-Marvin-Workflow-Key"], "E"*64)
                    self.assertIsNone(headers.get("X-N8N-API-KEY"))
                core.set_policy(READ, "denied")
                self.assertFalse(readiness(reg, "echo")["execution_available"])
                self.assertTrue((await gateway.call_tool(NAMED + "echo", args)).isError)
                self.assertEqual(len(self.peer.posts), 2)

    async def test_unknown_survives_restart_and_matching_get(self):
        self.peer.execute = lambda h, body: h.answer(200, wire({"message": "started"}))
        for new in (True, False):
            with open_core(self.profile) as core:
                async with self.start(core, new) as endpoint:
                    self.assertIsNotNone(endpoint)
                    reg = core.operations.registration
                    if new:
                        self.assertEqual(commit(reg, request()).state, "succeeded")
                    result = await core.registry.gateway.call_tool(
                        RUN, dict(workflow_id="echo", expected_revision=1, input={"text": "test"}))
                    self.assertEqual(result.structuredContent["code"],
                                     "workflow_invalid_response" if new else "needs_review")
                    self.assertEqual(result.structuredContent["unknown"], new)
                    self.assertEqual(len(self.peer.posts), 1)
                    status = readiness(reg, "echo")
                    self.assertFalse(status["execution_available"])
                    self.assertEqual(status["last_error_code"], "needs_review")
                    if not new:
                        self.assertEqual(commit(reg, request("disable", 1, 1, "off")).state, "succeeded")
                        drain = reg.book.execution.drain("echo", 1)
                        self.assertEqual(drain.unknown, (self.peer.posts[0][2]["request_id"],))

    async def test_drift_persists_even_when_publication_matches_again(self):
        for new in (True, False):
            with open_core(self.profile) as core:
                async with self.start(core, new):
                    reg = core.operations.registration
                    if new:
                        self.assertEqual(commit(reg, request()).state, "succeeded")
                        self.graphs["wf1"]["settings"]["timezone"] = "Asia/Tokyo"
                    result = await core.registry.gateway.call_tool(
                        NAMED + "echo", dict(expected_revision=1, input={"text": "test"}))
                    self.assertEqual(result.structuredContent["code"], "workflow_publication_changed")
                    self.assertFalse(result.structuredContent["dispatched"])
                    self.graphs["wf1"]["settings"]["timezone"] = "Etc/UTC"
                    self.assertFalse(readiness(reg, "echo")["execution_available"])
                    self.assertFalse(self.peer.posts)

    async def test_registration_does_not_authorize_change(self):
        with open_core(self.profile) as core:
            async with self.start(core):
                reg = core.operations.registration
                self.assertEqual(commit(reg, request(effect="change")).state, "succeeded")
                self.assertFalse(readiness(reg, "echo")["execution_available"])
                gateway = core.registry.gateway
                self.assertNotIn(NAMED + "echo", {t.name for t in await gateway.list_tools()})
                result = await gateway.call_tool(
                    RUN, dict(workflow_id="echo", expected_revision=1, input={"text": "test"}))
                self.assertEqual(result.structuredContent["code"], "permission_denied")
                self.assertFalse(self.peer.posts)

    async def test_unsafe_execution_key_isolated_before_provision(self):
        key = self.directory / "webhook-echo"
        for value in ("R"*64, "P"*64, "L"*64, API, "short", "E"*64+"\n", None):
            if value is not None:
                key.write_text(value)
            else:
                key.chmod(0o644)
            with self.subTest(value=value), open_core(self.profile) as core:
                async with self.start(core) as endpoint:
                    self.assertIsNone(endpoint)
                    self.assertTrue(core.registry.workflow_problem)
                    self.assertFalse((self.profile / "workflows.json").exists())
                    self.assertFalse(self.peer.gets or self.peer.posts)

    async def wait_phase(self, http, expected):
        async with asyncio.timeout(5):
            while True:
                reply = await http.get("/readyz")
                self.assertEqual(reply.status_code, 200)
                if reply.json()["n8n"] == expected:
                    return
                await asyncio.sleep(0.02)

    async def transport(self, core):
        server, _ = await self.enterAsyncContext(local_server(core, 0))
        app = server.config.app
        return await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://" + app.host))

    async def test_late_bind_preserves_policy_socket_and_registration(self):
        core = self.enterContext(open_core(self.profile))
        http = await self.transport(core)
        sock = self.root / "operator.sock"
        busy = self.enterContext(socket.socket())
        busy.bind(("127.0.0.1", 0))
        port = busy.getsockname()[1]
        self.settings.update(management_port=port, operator_socket=str(sock))
        for grant in ("server_operations", CATALOG, READ):
            core.set_policy(grant, "session")
        (self.directory / "settings.json").write_text(json.dumps(self.settings))
        reg = core.operations.registration
        with patch.object(reg, "attach", wraps=reg.attach) as attach:
            async with workflows(core, self.directory, True, policy_socket=sock) as endpoint:
                self.assertIsNone(endpoint)
                await self.wait_phase(http, "degraded")
                self.assertIsNone(core.registry.workflow_provider)
                rights = await asyncio.to_thread(exchange, sock, "policy.list", {})
                self.assertTrue(rights[READ]["active"])
                busy.close()
                await self.wait_phase(http, "running")
                attach.assert_called_once()
                self.assertEqual((await asyncio.to_thread(exchange, sock, "list", {}))["items"], [])
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
            self.assertIsNone(reg.management)
            self.assertIsNone(core.registry.workflow_provider)
            self.assertFalse(sock.exists())

    async def test_n8n_outage_preserves_provider_and_revocations(self):
        core = self.enterContext(open_core(self.profile))
        http = await self.transport(core)
        self.enterContext(patch("marvin.server.n8n.runtime.PROBE_INTERVAL", 0.1))
        self.peer.readiness = 503, b""
        async with self.start(core):
            await self.wait_phase(http, "degraded")
            provider = core.registry.workflow_provider
            self.peer.readiness = 200, wire({"status": "ok"})
            await self.wait_phase(http, "running")
            reg = core.operations.registration
            op = await asyncio.to_thread(reg.prepare, request(), "operator")
            await asyncio.to_thread(approve, reg, op)
            async with asyncio.timeout(5):
                while reg.book.snapshot.revision == 0:
                    await asyncio.sleep(0.02)
            snapshot = reg.book.snapshot
            self.peer.readiness = 200, wire({"status": "error"})
            await self.wait_phase(http, "degraded")
            core.set_policy(READ, "denied")
            self.peer.readiness = 200, wire({"status": "ok"})
            await self.wait_phase(http, "running")
            self.assertIs(core.registry.workflow_provider, provider)
            self.assertIs(reg.book.snapshot, snapshot)
            gateway = core.registry.gateway
            args = dict(expected_revision=1, input={"text": "test"})
            self.assertTrue((await gateway.call_tool(NAMED + "echo", args)).isError)
            self.assertFalse(self.peer.posts)
            core.set_policy(READ, "session")
            self.assertEqual([t.name for t in await gateway.list_tools()].count(NAMED + "echo"), 1)
            self.assertFalse((await gateway.call_tool(NAMED + "echo", args)).isError)
            self.assertEqual(len(self.peer.posts), 1)
            for headers in self.peer.probes:
                self.assertFalse({"x-n8n-api-key", "x-marvin-workflow-key", "authorization"} &
                                 {key.lower() for key in headers})

    async def test_partial_https_bind_is_rolled_back_and_retried_once(self):
        core = self.enterContext(open_core(self.profile))
        http = await self.transport(core)
        with socket.socket() as sock, socket.socket() as https:
            sock.bind(("127.0.0.1", 0))
            https.bind(("127.0.0.1", 0))
            host, port = https.getsockname()
            management = sock.getsockname()
        self.settings.update(management_port=management[1], browser=dict(
            bind=host, origin=f"https://owner.test:{port}", n8n_origin="https://forms.test"))
        verifier = self.directory / "owner-verifier"
        verifier.touch(mode=0o600)
        verifier.write_bytes(b"v" * 48)
        await asyncio.to_thread(subprocess.run, [
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-subj", "/CN=owner.test", "-addext", "subjectAltName=DNS:owner.test",
            "-keyout", "owner.key", "-out", "owner.crt"], cwd=self.directory, capture_output=True, check=True)
        bind = socket.socket.bind
        attempts = []

        def late_address(sock, address):
            if address == (host, port):
                attempts.append(address)
                if len(attempts) == 1:
                    raise OSError(errno.EADDRNOTAVAIL, "sensitive detail")
            return bind(sock, address)

        reg = core.operations.registration
        with (patch.object(socket.socket, "bind", late_address),
              self.assertLogs("marvin.server.n8n.runtime", level="WARNING") as logs):
            async with self.start(core):
                self.assertIsNone(reg.management)
                self.assertIsNone(reg.owner)
                with socket.socket() as free:
                    free.bind(management)
                await self.wait_phase(http, "running")
                self.assertIsNotNone(reg.owner)
                ctx = ssl.create_default_context(cafile=str(self.directory / "owner.crt"))
                _, writer = await asyncio.open_connection(host, port, ssl=ctx, server_hostname="owner.test")
                writer.close()
                await writer.wait_closed()
                self.assertEqual(sum(t.get_name() == "n8n-runtime" for t in asyncio.all_tasks()), 1)
        self.assertIsNone(reg.owner)
        self.assertIsNone(reg.management)
        self.assertEqual(len(attempts), 2)
        self.assertEqual([r.getMessage() for r in logs.records],
                         ["n8n degraded reason=https_EADDRNOTAVAIL", "n8n recovered previous=https_EADDRNOTAVAIL"])

    async def test_stop_during_backoff(self):
        core = self.enterContext(open_core(self.profile))
        with (patch.object(socket.socket, "bind", side_effect=OSError(errno.EADDRNOTAVAIL, "sensitive detail")),
              self.assertLogs("marvin.server.n8n.runtime", level="WARNING") as logs):
            async with asyncio.timeout(1), self.start(core):
                await asyncio.sleep(0)
                self.assertTrue(core.registry.workflow_problem)
                self.assertIsNone(core.registry.workflow_provider)
        self.assertIn("management_EADDRNOTAVAIL", logs.output[0])
        self.assertFalse(any(t.get_name() == "n8n-runtime" for t in asyncio.all_tasks()))
        self.assertFalse(self.peer.probes)
