"""Exercise both private listeners and the installed CLI against synthetic data."""

import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

import httpx

from marvin.server.n8n.management import PREFIX, LIMIT
from marvin.server.n8n.runtime import workflows, private
from marvin.server.operator import exchange, operator_socket
from marvin.server.runtime import open_core
from marvin.server.transport import local_server
from test_n8n_registration import Fixture, request
from test_n8n_publication import wire

READ = "r" * 64
PROPOSE = "p" * 64


def auth(token):
    return {"Authorization": "Bearer " + token}


def create(**overrides):
    return request(**overrides).model_dump(mode="json", exclude_none=True)


class PrivateTests(Fixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sock = self.root / "operator.sock"
        settings = dict(operator_uid=os.geteuid(), operator_socket=str(self.sock),
                        management_host="127.0.0.1", management_peer="127.0.0.1",
                        n8n_port=self.peer.server_port, allowed_ids=["wf1"], header_ids={"echo": "header-1"})
        directory = self.root / "config"
        directory.mkdir(mode=0o700)
        for filename, data in {"settings.json": json.dumps(settings), "manage-read": READ, "manage-propose": PROPOSE,
                               "workflow-list": "synthetic-list", "workflow-read": "synthetic-api"}.items():
            file = directory / filename
            file.touch(mode=0o600)
            file.write_text(data)
        self.core = self.enterContext(open_core(self.profile))
        for grant in ("server_operations", "server_workflow_catalog", "server_workflow_read"):
            self.core.set_policy(grant, "session")
        original = self.peer.verify

        def serve(h):
            if "?" in h.path and h.path.startswith("/api/v1/workflows?"):
                h.answer(200, wire(dict(data=[self.graphs["wf1"], {"id": "hidden"}])))
            else:
                original(h)

        self.peer.verify = serve
        self.server, _ = await self.enterAsyncContext(local_server(self.core, 0))
        self.api, port = await self.enterAsyncContext(workflows(self.core, directory, True))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}{PREFIX}", headers=auth(READ), trust_env=False))

    async def submit(self, body):
        return await self.http.post("proposals", headers=auth(PROPOSE), json=body)

    async def cli(self, *commands, data=None, success=True):
        proc = await asyncio.create_subprocess_exec(
            str(Path(sys.executable).with_name("marvin-serverctl")), "--socket", str(self.sock), *commands,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(wire(data) if data else b""), 15)
        self.assertEqual(proc.returncode, 0 if success else 1, err[-100:])
        return json.loads(out) if success else err

    async def test_proposal_decision_worker_mcp_and_cli(self):
        candidates = await self.http.get("candidates")
        self.assertEqual(candidates.json()["items"][0]["n8n_workflow_id"], "wf1")
        self.assertNotIn("header-1", candidates.text)
        self.assertEqual(self.peer.gets[0][1]["X-N8N-API-KEY"], "synthetic-list")
        self.assertEqual((await self.http.get("registrations")).json()["items"], [])
        response = await self.submit(create())
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        oid = item["operation_id"]
        self.assertEqual(item["state"], "awaiting_approval")
        self.assertEqual(self.peer.gets[-1][1]["X-N8N-API-KEY"], "synthetic-api")
        self.assertEqual((await self.submit(create())).json(), item)
        self.assertEqual((await self.submit(create(title="different"))).status_code, 409)
        self.assertFalse(self.core.jobs.recent())
        self.assertIn(b"conflict", await self.cli("operations", "approve", oid, "--digest", "0"*64, success=False))
        decision = await self.cli("operations", "approve", oid, "--digest", item["digest"])
        self.assertTrue(decision["task_id"])
        async with asyncio.timeout(6):
            while True:
                status = await self.http.get("proposals/" + oid)
                if status.json()["state"] == "succeeded":
                    break
                await asyncio.sleep(.02)
        self.assertEqual(status.json(), (await self.submit(create())).json())
        self.assertEqual(status.headers["cache-control"], "no-store")
        for hidden in ("webhook_path", "credential", "header-1", "synthetic-api", "wf1", "fingerprint"):
            self.assertNotIn(hidden, status.text)
        self.assertEqual(len(self.core.jobs.recent()), 1)
        self.assertEqual((await self.http.get("registrations/echo/readiness")).json()["publication"], "verified")
        self.assertEqual((await self.cli("workflows", "list"))["items"][0]["id"], "echo")
        gateway = self.core.registry.gateway
        self.assertIn("marvin_server_wf_echo", {t.name for t in await gateway.list_tools()})
        info = await gateway.call_tool("marvin_server_get_workflow_schema", {"workflow_id": "echo"})
        self.assertEqual(info.structuredContent["data"]["state"], "unavailable")
        for name in ("marvin_server_wf_echo", "marvin_server_run_workflow"):
            args = dict(expected_revision=1, input={"text": "test"})
            if name.endswith("run_workflow"):
                args["workflow_id"] = "echo"
            self.assertTrue((await gateway.call_tool(name, args)).isError)
        self.assertFalse(self.peer.posts)

    async def test_separation_validation_and_revocation(self):
        for token in (PROPOSE, "synthetic-api", "synthetic-execution", "wrong"):
            self.assertEqual((await self.http.get("registrations", headers=auth(token))).status_code, 403)
        self.assertEqual((await self.http.post("proposals", json=create())).status_code, 403)
        for headers in ({"Origin": "https://test.invalid"}, {"X-Forwarded-For": "127.0.0.1"},
                        {"Cookie": "fake"}, {"Host": "wrong"}):
            self.assertEqual((await self.http.get("registrations", headers=headers)).status_code, 403)
        for path in ("/mcp", "/v1/owner/registration-approvals/x", "apply", "approve"):
            self.assertGreaterEqual((await self.http.get(path)).status_code, 400)
        for field in ("actor", "verdict", "credential_ref", "url", "webhook_path", "unknown"):
            bad = await self.submit(create() | {field: "private-value"})
            self.assertEqual(bad.status_code, 400)
            self.assertNotIn("private-value", bad.text)
        self.assertEqual((await self.submit(create() | {"title": "x"*LIMIT})).status_code, 413)
        self.assertEqual((await self.http.get("registrations?limit=1&limit=2")).status_code, 400)
        self.assertEqual((await self.http.get("registrations?cursor=bad")).status_code, 400)
        self.assertEqual((await self.http.post("proposals", content=b'{"a":1,"a":2}',
                         headers=auth(PROPOSE) | {"Content-Type": "application/json"})).status_code, 400)
        created = (await self.submit(create())).json()
        self.api.revoke()
        self.assertEqual((await self.http.get("registrations")).status_code, 403)
        await self.cli("operations", "approve", created["operation_id"], "--digest", created["digest"], success=False)
        self.assertFalse(self.core.jobs.recent())
        self.assertFalse(self.peer.posts)

    async def test_pending_cap_and_private_status(self):
        replies = await asyncio.gather(*(self.submit(create(key=str(i))) for i in range(10)))
        self.assertEqual(sorted(r.status_code for r in replies), [200]*8 + [429]*2)
        own = next(r.json() for r in replies if r.status_code == 200)
        self.assertEqual((await self.submit(create(key="new"))).status_code, 429)
        self.assertEqual((await self.cli("operations", "deny", own["operation_id"],
                                         "--digest", own["digest"]))["state"], "cancelled")
        other = await self.cli("workflows", "apply", data=create())
        self.assertEqual((await self.http.get("proposals/" + other["operation_id"])).status_code, 403)
        self.assertFalse(self.core.jobs.recent())

    async def test_typed_fields_and_equivalent_retry(self):
        item = create()
        fields = [dict(name="text", required=True, schema=dict(type="string"))]
        for side in ("input", "output"):
            item.pop(side + "_schema")
            item[side + "_fields"] = fields
        first = await self.submit(item)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), (await self.submit(create())).json())
        for malformed in ({"input_fields": fields * 2}, {"output_fields": [dict(fields[0], required=1)]},
                          {"output_schema": {}}, {"input_fields": [dict(fields[0], schema={"type": "any"})]}):
            self.assertEqual((await self.submit(item | malformed)).status_code, 400)
        self.assertFalse(self.peer.posts)

    async def test_restart_cleans_only_refused_service_socket(self):
        path = self.root / "restart.sock"
        path.write_text("keep")
        with self.assertRaises(OSError):
            async with operator_socket(self.api.reg, path):
                self.fail()
        self.assertEqual(path.read_text(), "keep")
        path.unlink()
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(path))
        async with operator_socket(self.api.reg, path):
            with self.assertRaises(OSError):
                async with operator_socket(self.api.reg, path):
                    self.fail()
            self.assertEqual((await asyncio.to_thread(exchange, path, "list", {}))["items"], [])
        self.assertFalse(path.exists())

    async def test_peer_and_trust_boundary(self):
        with patch("marvin.server.operator.peer_uid", return_value=os.geteuid() + 1):
            with self.assertRaises((OSError, ValueError)):
                await asyncio.to_thread(exchange, self.sock, "list", {})
        for host in ("::", "0.0.0.0", "8.8.8.8", "localhost", "169.254.1.1"):
            with self.assertRaises(ValueError):
                private(host)
        self.api.peer = "127.0.0.2"
        self.assertEqual((await self.http.get("registrations")).status_code, 403)
        self.assertFalse(self.peer.posts or self.peer.gets)
        with open_core(self.root / "other") as core:
            async with workflows(core, self.root / "absent"):
                self.assertIsNone(core.registry.workflow_provider)
                self.assertTrue(core.registry.workflow_problem)
