"""Production composition, isolated Core profile and loopback n8n peer."""

import json
import os
import unittest

from marvin.server.n8n.management import readiness
from marvin.server.n8n.provider import FIND, SCHEMA, RUN, NAMED
from marvin.server.n8n.runtime import workflows
from marvin.server.runtime import open_core
from test_n8n_execution import API, CATALOG, READ
from test_n8n_publication import wire
from test_n8n_registration import Fixture, commit, request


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
