"""Real server wheel, isolated profiles, synthetic n8n API and a loopback MCP client."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import sys
import threading
import unittest
from unittest.mock import patch

from jsonschema import validate

from marvin.server.linux import Linux, sources, system
from marvin.server.runtime import open_core
import test_n8n_registration as registration
import test_shell
import test_transport

PREFIX = "marvin_server_"
SYSTEM = "server_system_read"
SUMMARY = PREFIX + "system_summary"
GRANTS = {
    SYSTEM: ("system_summary", "list_processes", "list_services", "run_diagnostic"),
    "server_network_read": ("network_summary", "list_ports"),
    "server_container_read": ("list_containers", "n8n_status"),
    "server_config_read": ("read_config",),
    "server_logs_read": ("read_logs",),
}


class Wire(unittest.IsolatedAsyncioTestCase):
    peer = test_transport.TransportTests.peer

    async def asyncSetUp(self):
        await test_transport.TransportTests.asyncSetUp(self)
        self.linux = await self.enterAsyncContext(self.core.registry.provider(Linux(self.core)))

    async def test_closed_and_scoped_contracts(self):
        async with self.peer() as client:
            self.assertFalse((await client.list_tools()).tools)
            for grant, suffixes in GRANTS.items():
                self.core.set_policy(grant, "session")
                tools = (await client.list_tools()).tools
                self.assertEqual({t.name for t in tools}, {PREFIX + name for name in suffixes})
                for tool in tools:
                    self.assertTrue(tool.annotations.readOnlyHint)
                    self.assertIn(grant, tool.description)
                    self.assertFalse(tool.inputSchema["additionalProperties"])
                    self.assertNotIn("$ref", json.dumps(tool.inputSchema))
                self.core.set_policy(grant, "denied")
                self.assertTrue((await client.call_tool(tools[0].name, {})).isError)
                self.assertFalse((await client.list_tools()).tools)
            for grant in GRANTS:
                self.core.set_policy(grant, "session")
            tools = {t.name: t for t in (await client.list_tools()).tools}
            for suffix, args in (
                ("list_processes", {"limit": 101}), ("list_ports", {"limit": 0}),
                ("list_services", {"unit": "sshd"}), ("read_logs", {"source": "../secrets"}),
                ("run_diagnostic", {"command_id": "id"}), ("run_diagnostic", {"command_id": "uptime_summary",
                                                                            "argv": ["--help"]}),
                ("n8n_status", {"url": "http://example.invalid"}), ("read_config", {"resource_id": "/etc/shadow"}),
            ):
                error = await client.call_tool(PREFIX + suffix, args)
                self.assertEqual(error.structuredContent["code"], "invalid_argument", suffix)
            for suffix, args in (("list_containers", {}), ("read_logs", {"source": "n8n"})):
                error = await client.call_tool(PREFIX + suffix, args)
                self.assertEqual(error.structuredContent["code"], "source_unavailable")
            for suffix, args in (("system_summary", {}), ("list_processes", {"limit": 10, "sort": "ram"}),
                                 ("list_ports", {}), ("network_summary", {}),
                                 ("run_diagnostic", {"command_id": "uptime_summary"})):
                tool = tools[PREFIX + suffix]
                validate(args, tool.inputSchema)
                reply = await client.call_tool(tool.name, args)
                body = reply.structuredContent
                self.assertFalse(reply.isError, body)
                validate(body, tool.outputSchema)
                self.assertEqual(json.loads(reply.content[0].text), body)
                self.assertLessEqual(len(reply.content[0].text.encode()), 32768)
                self.assertEqual(body["data"]["observed_at"], body["meta"]["observed_at"])
                self.assertEqual(body["meta"]["source"], body["data"]["source"])
                self.assertLessEqual(body["meta"]["observed_at"], body["meta"]["generated_at"])

    async def test_examples_and_redaction_on_wire(self):
        for grant in GRANTS:
            self.core.set_policy(grant, "session")
        with patch.object(sources, "SSH_CONFIG", self.profile.parent / "ssh_config"):
            sources.SSH_CONFIG.write_text("ForwardAgent no # private-value")
            async with self.peer() as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                event = dict(__CURSOR="private-value", __REALTIME_TIMESTAMP=int(sources.time.time() * 1e6),
                             PRIORITY="3", MESSAGE="password=private-value")
                with patch.object(sources, "run", side_effect=[
                    "usage", json.dumps(event), "LoadState=loaded\nActiveState=failed\nSubState=failed",
                    PermissionError(),
                ]):
                    for suffix, args in (("read_logs", {"source": "marvin_server", "limit": 5}),
                                         ("list_services", {}), ("read_config", {"resource_id": "ssh_client"})):
                        tool = tools[PREFIX + suffix]
                        validate(args, tool.inputSchema)
                        reply = await client.call_tool(tool.name, args)
                        self.assertFalse(reply.isError, reply.structuredContent)
                        validate(reply.structuredContent, tool.outputSchema)
                        self.assertNotIn("private-value", reply.content[0].text)

    async def test_partial_and_revoke_regrant_while_collecting(self):
        self.core.set_policy(SYSTEM, "session")
        entered, resume = threading.Event(), threading.Event()

        def sensor():
            entered.set()
            resume.wait(5)
            return 25.0

        async with self.peer() as client:
            with patch.object(system, "temperature", return_value=None):
                result = (await client.call_tool(SUMMARY, {})).structuredContent
                self.assertEqual(result["meta"]["completeness"], "partial")
                self.assertIn("cpu_temperature_unavailable", result["meta"]["limitations"])
            with patch.object(system, "temperature", sensor):
                task = asyncio.create_task(client.call_tool(SUMMARY, {}))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                    self.core.set_policy(SYSTEM, "denied")
                    self.core.set_policy(SYSTEM, "session")
                finally:
                    resume.set()
                self.assertEqual((await task).structuredContent["code"], "permission_denied")
            self.assertFalse((await client.call_tool(SUMMARY, {})).isError)


class SharedLinux(test_shell.ShellFixture):
    async def test_shell_route_does_not_replace_scoped_reads(self):
        self.core.set_policy(SYSTEM, "session")
        async with self.clients():
            for action in ("open", "close"):
                await self.form(action)
                admin = {t.name for t in (await self.admin.list_tools()).tools}
                self.assertEqual(test_shell.RUN in admin, action == "open")
                self.assertIn(SUMMARY, admin)
                normal = {t.name for t in (await self.normal.list_tools()).tools}
                self.assertEqual(normal, {PREFIX + suffix for suffix in GRANTS[SYSTEM]})
                self.assertFalse((await self.normal.call_tool(SUMMARY, {})).isError)
                self.assertTrue((await self.normal.call_tool(test_shell.RUN, {})).isError)


class EntryPoint(registration.Fixture, unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def server(self, directory):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-m", "marvin.server", "--profile", str(self.profile),
            "--workflows", str(directory), stdout=asyncio.subprocess.PIPE)
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), 15)
            self.base = f"http://127.0.0.1:{json.loads(line)['port']}"
            self.auth = {test_transport.ORIGIN: (self.profile / "mcp-route.key").read_text()}
            async with test_transport.TransportTests.peer(self) as client:
                yield client
        finally:
            if proc.returncode is None:
                proc.terminate()
            self.assertIn(await asyncio.wait_for(proc.wait(), 10), (0, -15))

    async def test_installed_server_both_providers_and_degraded_neighbor(self):
        directory = self.root / "settings"
        directory.mkdir(mode=0o700)
        settings = dict(operator_uid=os.geteuid(), n8n_port=self.peer.server_port,
                        allowed_ids=["wf1", "wf2"], header_ids={"echo": "header-1"})
        for name, value in {"settings.json": json.dumps(settings), "workflow-read": "synthetic-api",
                            "workflow-list": "synthetic-list"}.items():
            (directory / name).touch(mode=0o600)
            (directory / name).write_text(value)
        with self.opened(True) as reg:
            self.assertEqual(registration.commit(reg, registration.request()).state, "succeeded")
            for grant in (SYSTEM, "server_read", "server_workflow_read", "server_workflow_catalog",
                          "server_container_read"):
                self.core.set_policy(grant, "always")

        self.peer.readiness = 503, b"{}"
        async with self.server(directory) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertIn(PREFIX + "wf_echo", names)
            self.assertIn(SUMMARY, names)
            self.assertNotIn(PREFIX + "read_logs", names)
            probes = len(self.peer.probes)
            status = (await client.call_tool(PREFIX + "n8n_status", {})).structuredContent["data"]
            self.assertGreater(len(self.peer.probes), probes)  # GET /healthz/readiness
            self.assertEqual(status["http_status"], 503)
            info = (await client.call_tool(PREFIX + "get_info", {})).structuredContent["data"]
            self.assertEqual(info["sources"]["n8n"], "degraded")
            self.assertTrue(status["reachable"])
            self.assertFalse(status["ready"])
            self.assertTrue((await client.call_tool(PREFIX + "list_containers", {})).isError)
            page = await client.call_tool(PREFIX + "find_workflows", {})
            self.assertEqual(page.structuredContent["data"]["items"][0]["id"], "echo")
            self.assertFalse((await client.call_tool(SUMMARY, {})).isError)
        async with self.server(self.root / "absent") as client:
            info = (await client.call_tool(PREFIX + "get_info", {})).structuredContent["data"]
            self.assertEqual(info["sources"]["n8n"], "degraded")
            self.assertFalse((await client.call_tool(SUMMARY, {})).isError)
            self.assertTrue((await client.call_tool(PREFIX + "wf_echo", {})).isError)
        with open_core(self.profile) as core:
            core.set_policy(SYSTEM, "denied")
        async with self.server(directory) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertIn(PREFIX + "wf_echo", names)
            self.assertNotIn(SUMMARY, names)
