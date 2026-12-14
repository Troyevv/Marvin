"""Loopback peer, without a tunnel, external services or agent credentials."""

import asyncio
import json
import secrets
import tempfile
import unittest
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import httpx
from jsonschema import validate
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from marvin.core.modules import Module
from marvin.mcp.results import call_id
from marvin.server.runtime import CATALOG, open_core
from marvin.server.transport import local_server


INFO = "marvin_server_get_info"
ORIGIN = "X-Marvin-Origin"
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "profile"
        self.core = self.enterContext(open_core(self.profile))
        server, listener = await self.enterAsyncContext(local_server(self.core, 0))
        host, port = listener.getsockname()
        self.assertEqual(host, "127.0.0.1")
        self.base = f"http://{host}:{port}"
        self.app = server.config.app
        self.assertIs(self.app.gateway, self.core.registry.gateway)
        self.key = (self.profile / "mcp-route.key").read_text()
        self.auth = {ORIGIN: self.key}
        task = asyncio.create_task(server.serve(sockets=[listener]))

        async def shutdown():
            server.should_exit = True
            await asyncio.wait_for(task, 5)
            self.assertEqual(listener.fileno(), -1)

        self.addAsyncCleanup(shutdown)
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(0.01)
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=self.base, trust_env=False, headers=ACCEPT))

    @asynccontextmanager
    async def peer(self):
        async with (
            httpx.AsyncClient(headers=self.auth, trust_env=False) as http,
            streamable_http_client(self.base + "/mcp", http_client=http) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            handshake = await session.initialize()
            self.assertEqual(handshake.protocolVersion, "2025-11-25")
            self.assertFalse(handshake.capabilities.tools.listChanged)
            self.assertEqual(handshake.serverInfo.name, "Marvin Server")
            yield session

    async def test_tunnel_client_cert_is_discarded_and_cannot_authorize(self):
        cert = {"X-Forwarded-Client-Cert": "untrusted"}
        for headers in (cert, {**cert, ORIGIN: secrets.token_hex(32)},
                        {**cert, **self.auth, "X-Forwarded-For": "127.0.0.1"},
                        {**cert, **self.auth, "X-Forwarded-Client-Cert-Other": "unknown"}):
            self.assertEqual((await self.http.post("/mcp", headers=headers, json=LIST)).status_code, 403)

        original = self.app.app
        seen = []

        async def record(scope, receive, send):
            seen.append(dict(scope["headers"]))
            await original(scope, receive, send)

        with patch.object(self.app, "app", record):
            result = await self.http.post("/mcp", headers={**cert, **self.auth}, json=LIST)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(seen), 1)
        self.assertNotIn(b"x-forwarded-client-cert", seen[0])
        self.assertNotIn(b"x-marvin-origin", seen[0])

    async def test_only_exact_origin_header_admits_route(self):
        denied = [
            {}, {ORIGIN: secrets.token_hex(32)}, {"Authorization": "Bearer " + self.key},
            {"X-Marvin-Transport": self.key}, {"X-Forwarded-For": "127.0.0.1"},
            {**self.auth, "X-Marvin-Transport": "tunnel"},
            {**self.auth, "Forwarded": "for=127.0.0.1"}, {**self.auth, "X-Forwarded-Host": "localhost"},
            {**self.auth, "Origin": "https://example.invalid"}, {**self.auth, "Host": "example.invalid"},
            [(ORIGIN, self.key), (ORIGIN.lower(), "second")],
        ]
        for headers in denied:
            response = await self.http.post("/mcp", headers=headers, json=LIST)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.content, b"")
        for method in ("GET", "DELETE"):
            self.assertEqual((await self.http.request(method, "/mcp")).status_code, 403)
        self.assertEqual((await self.http.post("/mcp", params={"token": self.key}, json=LIST)).status_code, 403)
        for path in ("/mcp/", "/v1/device", "/operations/approve", "/"):
            self.assertEqual((await self.http.post(path, headers=self.auth, json=LIST)).status_code, 404)
        oversized = await self.http.post("/mcp", headers=self.auth, json=LIST | {"pad": "a" * 65536})
        self.assertEqual(oversized.status_code, 413)

    async def test_negotiation_schema_permissions_and_revoke(self):
        async with self.peer() as client:
            self.assertEqual((await client.list_tools()).tools, [])
            self.assertTrue((await client.call_tool(INFO, {})).isError)
            empty = self.app.gateway.catalogue_revision()
            for grant in ("server_operations", "server_service_change", "server_read"):
                self.core.set_policy(grant, "session")
            tools = (await client.list_tools()).tools
            self.assertEqual([tool.name for tool in tools], [INFO])
            tool = tools[0]
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertEqual(tool.inputSchema["properties"], {})
            self.assertFalse(tool.inputSchema["additionalProperties"])
            validate({}, tool.inputSchema)
            reply = await client.call_tool(INFO, {})
            self.assertFalse(reply.isError)
            data = reply.structuredContent
            validate(data, tool.outputSchema)
            self.assertEqual(json.loads(reply.content[0].text), data)
            self.assertEqual(data["meta"]["source"], "core")
            self.assertEqual(data["device_id"], self.core.device_id)
            info = data["data"]
            self.assertEqual(info["device_id"], self.core.device_id)
            self.assertEqual(info["instance_id"], self.core.instance_id)
            self.assertEqual(info["version"], version("marvin-server"))
            self.assertEqual(info["catalogue_revision"], self.app.gateway.catalogue_revision())
            self.assertNotEqual(info["catalogue_revision"], empty)
            self.assertNotIn(self.key, str(reply))
            self.assertNotIn(str(self.profile), str(reply))
            for name, args, code in ((INFO, {"unexpected": True}, "invalid_argument"),
                                     ("marvin_server_approve_operation", {}, "unsupported"),
                                     ("marvin_server_decide", {}, "unsupported")):
                error = await client.call_tool(name, args)
                self.assertTrue(error.isError)
                self.assertEqual(error.structuredContent["code"], code)
            self.core.set_policy("server_read", "denied")
            self.assertEqual((await client.list_tools()).tools, [])
            self.assertEqual(self.app.gateway.catalogue_revision(), empty)
            denied = await client.call_tool(INFO, {})
            self.assertTrue(denied.isError)
            self.assertEqual(denied.structuredContent["code"], "permission_denied")

    async def test_revoke_and_regrant_during_call_discards_response(self):
        self.core.set_policy("server_read", "session")
        async with self.peer() as client:
            entered, resume = asyncio.Event(), asyncio.Event()
            status = self.app.status

            async def pause():
                if call_id.get():  # Inside Gateway._dispatch, after admission.
                    entered.set()
                    await resume.wait()
                return await status()

            with patch.object(self.app, "status", pause):
                call = asyncio.create_task(client.call_tool(INFO, {}))
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    self.core.set_policy("server_read", "denied")
                    self.core.set_policy("server_read", "session")
                finally:
                    resume.set()
                reply = await call
                self.assertTrue(reply.isError)
                self.assertEqual(reply.structuredContent["code"], "permission_denied")
            self.assertFalse((await client.call_tool(INFO, {})).isError)

    async def test_optional_failure_does_not_close_core(self):
        class Broken(Module):
            async def start(self):
                raise RuntimeError("private details")

        self.core.set_policy("server_read", "session")
        registry = self.core.registry
        for provider, expected in ((Broken, "degraded"), (Module, "running")):
            async with registry.provider(provider(CATALOG.modules["n8n"], {})):
                ready = await self.http.get("/readyz")
                self.assertEqual(ready.status_code, 200)
                self.assertEqual(ready.json()["n8n"], expected)
                self.assertEqual(ready.json()["tunnel"], "not_configured")
                self.assertEqual(ready.json()["transport"], "loopback")
                self.assertNotIn("private details", ready.text)
                self.assertNotIn(self.core.device_id, ready.text)
                async with self.peer() as client:
                    reply = await client.call_tool(INFO, {})
                    self.assertFalse(reply.isError)
                    self.assertEqual(reply.structuredContent["data"]["sources"], ready.json())
        self.assertEqual((await self.http.get("/readyz")).json()["n8n"], "not_configured")

    async def test_route_file_must_remain_private_and_unchanged(self):
        path = self.profile / "mcp-route.key"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.chmod(0o644)
        self.assertEqual((await self.http.get("/readyz")).status_code, 503)
        self.assertEqual((await self.http.post("/mcp", headers=self.auth, json=LIST)).status_code, 503)
        path.chmod(0o600)
        path.write_text(secrets.token_hex(32))
        self.assertEqual((await self.http.get("/readyz")).status_code, 503)
        path.unlink()
        self.assertEqual((await self.http.get("/readyz")).status_code, 503)
        self.assertFalse(path.exists())

    async def test_disabled_gateway_cannot_claim_readiness_without_republishing(self):
        self.core.set_policy("server_read", "always")
        async with self.peer() as client:
            self.assertEqual([t.name for t in (await client.list_tools()).tools], [INFO])
            await self.core.registry.change("core", False)
            self.assertEqual((await self.http.get("/readyz")).status_code, 503)
            await self.core.registry.change("core", True)
            self.assertEqual((await self.http.get("/readyz")).status_code, 200)
            self.assertEqual([t.name for t in (await client.list_tools()).tools], [INFO])

    async def test_stopped_queue_is_not_ready(self):
        await self.core.jobs.stop()
        ready = await self.http.get("/readyz")
        self.assertEqual(ready.status_code, 503)
        self.assertFalse(ready.json()["core"])
        self.assertTrue(ready.json()["policy"])
        self.assertEqual((await self.http.get("/healthz")).status_code, 200)

    async def test_missing_job_table_closes_route(self):
        self.core.registry.core.run(lambda db: db.execute("ALTER TABLE jobs RENAME TO missing"))
        self.assertEqual((await self.http.get("/readyz")).status_code, 503)
        self.assertEqual((await self.http.post("/mcp", headers=self.auth, json=LIST)).status_code, 503)

    async def test_liveness_survives_failure_but_mcp_is_closed(self):
        async def closed(component):
            self.assertEqual((await self.http.get("/healthz")).json(), {"alive": True})
            ready = await self.http.get("/readyz")
            self.assertEqual(ready.status_code, 503)
            self.assertFalse(ready.json()[component])
            response = await self.http.post("/mcp", headers=self.auth, json=LIST)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.content, b"")
            self.assertEqual((await self.http.post("/mcp", json=LIST)).status_code, 403)

        self.core.set_policy("server_read", "always")
        registry = self.core.registry
        self.assertEqual((await self.http.get("/readyz")).status_code, 200)
        with patch.object(registry.access, "policy_problem", "private failure"):
            await closed("policy")
        policy = self.profile / "access-policy.modules.json"
        saved = policy.read_bytes()
        policy.write_bytes(b"broken")
        await closed("policy")
        policy.write_bytes(saved)
        registry.core.run(lambda db: db.execute("ALTER TABLE local_preferences RENAME TO missing"))
        await closed("core")
        registry.core.run(lambda db: db.execute("ALTER TABLE missing RENAME TO local_preferences"))
        self.assertEqual((await self.http.get("/readyz")).status_code, 200)
        await registry.change("core", False)
        await closed("gateway")
