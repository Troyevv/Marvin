"""Opt-in end-to-end test with a new, disposable local n8n and the installed Server."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from marvin.server.operator import exchange
from marvin.server.runtime import open_core

ROOT = Path(__file__).resolve().parents[2] / "packaging/server/n8n"
TOOL = "marvin_server_wf_echo_report"


def docker(*args):
    return subprocess.check_output(
        ["docker", "--host=unix:///var/run/docker.sock", *args], text=True, timeout=150).strip()


def publish(client, key):
    def post(path, **body):
        return client.post("/rest/" + path, json=body).raise_for_status().json()["data"]

    post("owner/setup", email="probe@example.invalid", firstName="Test", lastName="Probe",
         password="Aa2!" + secrets.token_hex(12))
    keys = {scope: post("api-keys", label=scope, expiresAt=None, scopes=["workflow:" + scope])["rawApiKey"]
            for scope in ("read", "list")}
    credential = post("credentials", name="Echo", type="httpHeaderAuth",
                      data=dict(name="X-Marvin-Workflow-Key", value=key))
    flow = json.loads((ROOT / "workflows/echo_report.json").read_bytes())
    flow["nodes"][0]["credentials"] = {"httpHeaderAuth": dict(id=credential["id"], name=credential["name"])}
    saved = post("workflows", **flow)
    post("workflows/" + saved["id"] + "/activate", versionId=saved["versionId"])
    return saved["id"], credential["id"], keys


@unittest.skipUnless(os.getenv("MARVIN_TEST_N8N_DOCKER") == "1", "requires isolated local Docker and pinned n8n image")
class DockerRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "profile"
        self.sock = self.root / "operator.sock"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        image = next(line.split()[1] for line in (ROOT / "compose.yaml").read_text().splitlines()
                     if line.strip().startswith("image:"))
        self.container = docker(
            "run", "--pull=never", "--detach", "--publish", f"127.0.0.1:{port}:5678",
            "--cap-drop=ALL", "--security-opt=no-new-privileges:true",
            "-e", "N8N_USE_WORKFLOW_PUBLICATION_SERVICE=false", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
            "-e", "N8N_VERSION_NOTIFICATIONS_ENABLED=false", "-e", "N8N_COMMUNITY_PACKAGES_ENABLED=false",
            "-e", "N8N_TEMPLATES_ENABLED=false", "-e", "N8N_DISABLED_MODULES=mcp-registry",
            "-e", "N8N_SECURE_COOKIE=false", "-e", "GENERIC_TIMEZONE=Etc/UTC", image)
        self.addCleanup(docker, "rm", "-fv", self.container)
        key = secrets.token_hex(32)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as n8n:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                try:
                    if n8n.get("/healthz/readiness").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(1)
            else:
                self.fail("n8n startup timeout")
            self.workflow, credential, keys = publish(n8n, key)
        settings = dict(operator_uid=os.geteuid(), operator_socket=str(self.sock), n8n_port=port,
                        allowed_ids=[self.workflow], header_ids={"echo_report": credential}, read_execution=True,
                        management_host="127.0.0.1", management_peer="127.0.0.1")
        for name, value in {"settings.json": json.dumps(settings), "webhook-echo_report": key,
                            "workflow-read": keys["read"], "workflow-list": keys["list"],
                            "manage-read": secrets.token_hex(32), "manage-propose": secrets.token_hex(32)}.items():
            path = self.root / name
            path.touch(mode=0o600)
            path.write_text(value)
        with open_core(self.profile) as core:
            for grant in ("server_operations", "server_workflow_catalog", "server_workflow_read", "server_read"):
                core.set_policy(grant, "always")

    @asynccontextmanager
    async def server(self, *options):
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-m", "marvin.server", "--profile", str(self.profile),
            "--workflows", str(self.root), *options, stdout=asyncio.subprocess.PIPE)
        try:
            info = json.loads(await asyncio.wait_for(process.stdout.readline(), 30))
            self.base = f"http://127.0.0.1:{info['port']}"
            self.instance = info["instance_id"]
            yield
        finally:
            if process.returncode is None:
                process.terminate()
            self.assertEqual(await asyncio.wait_for(process.wait(), 30), 0)
            self.assertFalse(self.sock.exists())

    async def phase(self, expected):
        async with httpx.AsyncClient(base_url=self.base, trust_env=False) as http, asyncio.timeout(100):
            while True:
                response = await http.get("/readyz")
                self.assertEqual(response.status_code, 200)
                if response.json()["n8n"] == expected:
                    return
                await asyncio.sleep(0.5)

    async def test_cold_start_and_restart(self):
        async with self.server("--provision-workflows"):
            await self.phase("running")
            example = json.loads((ROOT / "manifests/echo_report.json").read_bytes())
            proposal = {k: example[k] for k in ("title", "description", "effect", "input_schema", "output_schema")}
            op = await asyncio.to_thread(exchange, self.sock, "apply", dict(
                proposal, action="create", expected_catalogue_revision=0, idempotency_key="one",
                n8n_workflow_id=self.workflow))
            oid = op["operation_id"]
            await asyncio.to_thread(exchange, self.sock, "approve", dict(id=oid, digest=op["digest"]))
            async with asyncio.timeout(15):
                while True:
                    status = await asyncio.to_thread(exchange, self.sock, "status", dict(id=oid))
                    if status["state"] == "succeeded":
                        break
                    self.assertIn(status["state"], ("approved", "running"))
                    await asyncio.sleep(0.1)
        catalogue = (self.profile / "workflows.json").read_bytes()
        await asyncio.to_thread(docker, "stop", "-t", "50", self.container)
        async with self.server():
            headers = {"X-Marvin-Origin": (self.profile / "mcp-route.key").read_text()}
            async with (
                httpx.AsyncClient(headers=headers, trust_env=False) as http,
                streamable_http_client(self.base + "/mcp", http_client=http) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                for label in ("cold", "restart"):
                    if label == "restart":
                        await asyncio.to_thread(docker, "stop", "-t", "50", self.container)
                    await self.phase("degraded")
                    await asyncio.to_thread(docker, "start", self.container)
                    await self.phase("running")
                    info = await session.call_tool("marvin_server_get_info", {})
                    self.assertEqual(info.structuredContent["data"]["instance_id"], self.instance)
                    self.assertEqual([t.name for t in (await session.list_tools()).tools].count(TOOL), 1)
                    result = await session.call_tool(TOOL, dict(expected_revision=1, input=dict(label=label)))
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent["data"]["result"], dict(label=label, count=1))
                    self.assertEqual((self.profile / "workflows.json").read_bytes(), catalogue)
