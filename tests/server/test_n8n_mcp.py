"""One real loopback MCP transport and a synthetic HTTP recipient. No product credentials."""

import asyncio
from contextlib import asynccontextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx
from jsonschema import Draft202012Validator, validate
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from marvin.core.config import Model
from marvin.mcp import gateway
from marvin.mcp.groups import ProviderTool, compile_tool
from marvin.server.n8n.catalogue import WorkflowCatalogue
from marvin.server.n8n.execution import WorkflowError
from marvin.server.n8n.manifest import Manifest
from marvin.server.n8n.provider import WorkflowProvider, Run
from marvin.server.runtime import open_core
from marvin.server.transport import local_server
from test_n8n_catalogue import change, target
from test_n8n_execution import API, CATALOG, CHANGE, KEY, READ, Peer, config, contract, success
from test_n8n_publication import HEADERS, check_publication, publication, wire

FIND = "marvin_server_find_workflows"
SCHEMA = "marvin_server_get_workflow_schema"
RUN = "marvin_server_run_workflow"
ECHO = "marvin_server_wf_echo"
STABLE = {FIND, SCHEMA, RUN}
OPERATIONS = "server_operations"
ALLOWED = frozenset({"wf1", "wf2"})


def args(name, value, revision=1):
    data = dict(expected_revision=revision, input=value)
    if name == RUN:
        data["workflow_id"] = "echo"
    return data


def version_two():
    graph = publication()
    graph["id"] = graph["activeVersion"]["workflowId"] = "wf2"
    graph["activeVersionId"] = graph["activeVersion"]["versionId"] = "v2"
    graph["activeVersion"]["nodes"][0]["parameters"]["path"] = "marvin/echo/v2"
    manifest = contract().normalized()
    del manifest["publication_fingerprint"]
    schema = dict(type="object", additionalProperties=False, required=["flags"], properties={
        "flags": dict(type="array", maxItems=2, items=dict(type="integer", enum=[1, 2]))})
    manifest.update(revision=2, n8n_workflow_id="wf2", n8n_published_version_id="v2",
                    webhook_path="marvin/echo/v2", input_schema=schema, output_schema=schema)
    return graph, check_publication(Manifest(**manifest), wire(graph), allowed_ids=ALLOWED, header_ids=HEADERS)


class Fixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server"
        self.core = self.enterContext(open_core(self.profile))
        self.registry = self.core.registry
        self.gateway = self.registry.gateway
        self.peer = peer = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Peer))
        peer.posts, peer.gets = [], []
        self.graph = publication()
        peer.verify = lambda h: h.answer(200, wire(self.graph))
        peer.execute = lambda h, body: h.answer(200, wire(success(body)))
        thread = threading.Thread(target=peer.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(peer.shutdown)
        self.book = WorkflowCatalogue(self.core, credential_refs=frozenset({"echo", "alias"}),
                                      webhook=config(peer.server_port, allowed_ids=ALLOWED))
        self.book.initialize()
        self.provider = WorkflowProvider(self.book)
        for grant in (CATALOG, READ):
            self.core.set_policy(grant, "session")

    async def start(self):
        await self.enterAsyncContext(self.registry.provider(self.provider))
        self.assertEqual(self.provider.state, "running")

    def apply(self, action, manifest=None, slug="echo"):
        self.book.apply(change(self.book.snapshot, action, slug, manifest))

    async def names(self):
        return {item.name for item in await self.gateway.list_tools()}

    def error(self, reply, code):
        self.assertTrue(reply.isError)
        body = reply.structuredContent
        self.assertEqual(body["code"], code)
        self.assertEqual(body["device_id"], self.core.device_id)
        self.assertEqual(body, json.loads(reply.content[0].text))
        self.assertTrue(body["request_id"])
        for forbidden in (API, KEY, "private-value", "wf1", "wf2", "header-1", "marvin/echo/"):
            self.assertNotIn(forbidden, reply.content[0].text)
        return body


class Transport(Fixture):
    @asynccontextmanager
    async def session(self):
        async with local_server(self.core, 0) as (server, listener):
            self.assertIs(server.config.app.gateway, self.gateway)
            host, port = listener.getsockname()
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        await asyncio.sleep(0.01)
                headers = {"X-Marvin-Origin": (self.profile / "mcp-route.key").read_text()}
                async with (
                    httpx.AsyncClient(headers=headers, trust_env=False) as http,
                    streamable_http_client(f"http://{host}:{port}/mcp", http_client=http) as (rx, tx, _),
                    ClientSession(rx, tx) as client,
                ):
                    hello = await client.initialize()
                    self.assertFalse(hello.capabilities.tools.listChanged)
                    yield client
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 5)

    async def test_one_session_discovers_and_runs_without_relisting(self):
        await self.start()
        self.core.set_policy("server_read", "session")
        async with self.session() as client:
            info = "marvin_server_get_info"
            before = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual(set(before), STABLE | {info})
            revision = (await client.call_tool(info, {})).structuredContent["data"]["catalogue_revision"]
            self.apply("create", contract())
            with patch.object(client, "list_tools", wraps=client.list_tools) as relist:
                page = await client.call_tool(FIND, {"query": "Ech", "limit": 1})
                self.assertEqual([row["id"] for row in page.structuredContent["data"]["items"]], ["echo"])
                description = await client.call_tool(SCHEMA, {"workflow_id": "echo"})
                schema = description.structuredContent["data"]
                self.assertEqual(schema["tool_name"], ECHO)
                self.assertEqual(schema["input_schema"], contract().normalized()["input_schema"])
                self.assertFalse(self.peer.gets or self.peer.posts)
                payload = {"text": "проба"}
                stable = await client.call_tool(RUN, args(RUN, payload))
                relist.assert_not_called()
            current = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual(set(current), set(before) | {ECHO})
            for name in STABLE:
                self.assertEqual(current[name], before[name])
            for tool in current.values():
                Draft202012Validator.check_schema(tool.inputSchema)
                Draft202012Validator.check_schema(tool.outputSchema)
            for forbidden in (KEY, API, "wf1", "header-1", "credential_ref", "marvin/echo/", "fingerprint"):
                for item in (page, description, current[ECHO]):
                    self.assertNotIn(forbidden, item.model_dump_json())
            named = await client.call_tool(ECHO, args(ECHO, payload))
            self.assertEqual(len(self.peer.posts), 2)
            for response, (_, _, request) in zip((stable, named), self.peer.posts, strict=True):
                self.assertFalse(response.isError)
                body = response.structuredContent
                self.assertEqual(body["data"], dict(workflow_id="echo", revision=1, result=payload))
                self.assertEqual(body["request_id"], request["request_id"])
                self.assertEqual(body["device_id"], self.core.device_id)
            self.assertNotEqual(revision, self.gateway.catalogue_revision())
            self.assertEqual((await client.call_tool(info, {})).structuredContent["data"]["catalogue_revision"],
                             self.gateway.catalogue_revision())

    async def test_new_revision_rejects_cached_name_and_parameters(self):
        await self.start()
        self.apply("create", contract())
        async with self.session() as client:
            old = {t.name: t for t in (await client.list_tools()).tools}
            previous = self.gateway.catalogue_revision()
            self.apply("disable")
            self.assertNotIn(ECHO, await self.names())
            self.error(await client.call_tool(ECHO, args(ECHO, {"text": "x"})), "workflow_not_found")
            self.error(await client.call_tool(RUN, args(RUN, {"text": "x"})), "workflow_disabled")
            self.graph, target2 = version_two()
            self.apply("update", target2)
            self.assertNotIn(ECHO, await self.names())
            self.apply("enable", target2)
            for name in (RUN, ECHO):
                self.error(await client.call_tool(name, args(name, {"text": "x"})), "stale_revision")
                for value in ({"text": "x"}, {"flags": [True]}, {"flags": [1.0]}, {"flags": [3]},
                              {"flags": [1, 1, 1]}, {"flags": [1], "extra": 0}):
                    self.error(await client.call_tool(name, args(name, value, 2)), "invalid_argument")
            self.assertFalse(self.peer.gets or self.peer.posts)
            new = {t.name: t for t in (await client.list_tools()).tools}
            self.assertNotEqual(self.gateway.catalogue_revision(), previous)
            self.assertEqual(old[RUN], new[RUN])
            self.assertNotEqual(old[ECHO], new[ECHO])
            schema = new[ECHO].inputSchema
            self.assertEqual(schema["properties"]["expected_revision"]["const"], 2)
            self.assertEqual(schema["properties"]["input"]["properties"]["flags"]["items"]["enum"], [1, 2])
            validate(args(ECHO, {"flags": [1]}, 2), schema)
            for name in (RUN, ECHO):
                result = await client.call_tool(name, args(name, {"flags": [1]}, 2))
                self.assertEqual(result.structuredContent["data"]["result"], {"flags": [1]})
            self.assertEqual([post[0] for post in self.peer.posts], ["/webhook/marvin/echo/v2"] * 2)
            self.apply("disable")
            self.apply("remove")
            self.assertNotIn(ECHO, {t.name for t in (await client.list_tools()).tools})
            self.error(await client.call_tool(RUN, args(RUN, {}, 2)), "workflow_not_found")
            self.error(await client.call_tool(ECHO, args(ECHO, {}, 2)), "workflow_not_found")
            self.assertEqual(len(self.peer.posts), 2)

    async def test_list_and_disable_during_a_wire_call(self):
        entered, release = threading.Event(), threading.Event()

        def execute(h, body):
            entered.set()
            if release.wait(5):
                h.answer(200, wire(success(body)))

        self.peer.execute = execute
        await self.start()
        self.apply("create", contract())
        async with self.session() as client:
            await client.list_tools()
            call = asyncio.create_task(client.call_tool(ECHO, args(ECHO, {"text": "private-value"})))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.apply("disable")
                tools, denied = await asyncio.gather(
                    client.list_tools(), client.call_tool(RUN, args(RUN, {"text": "x"})))
                self.assertEqual({tool.name for tool in tools.tools}, STABLE)
                self.error(denied, "workflow_disabled")
                self.assertEqual(self.book.execution.drain("echo", 1).state, "draining")
                with self.assertRaisesRegex(ValueError, "busy"):
                    self.apply("remove")
            finally:
                release.set()
            failure = self.error(await call, "workflow_disabled")
            self.assertTrue(failure["dispatched"])
            self.assertFalse(failure["unknown"])
            self.assertEqual(self.book.execution.drain("echo", 1).state, "drained")
            self.apply("remove")
            self.error(await client.call_tool(ECHO, args(ECHO, {})), "workflow_not_found")
            self.assertEqual(len(self.peer.posts), 1)

    async def test_auth_unknown_and_invalid_inputs_on_wire(self):
        await self.start()
        self.apply("create", contract())
        self.peer.execute = lambda h, _: h.answer(403, b"private-value")
        async with self.session() as client:
            await client.list_tools()
            for name, invalid in ((FIND, {"query": API * 10}), (FIND, {"limit": True}),
                                  (FIND, {"cursor": "a" * 64}), (SCHEMA, {"workflow_id": "bad/url"}),
                                  (SCHEMA, {"workflow_id": "echo", "credential_ref": API})):
                self.error(await client.call_tool(name, invalid), "invalid_argument")
            for name in (RUN, ECHO):
                valid = args(name, {"text": "private-value"})
                for key in ("expected_revision", "input"):
                    self.error(await client.call_tool(name, {k: v for k, v in valid.items() if k != key}),
                               "invalid_argument")
                for patch_args in ({"input": None}, {"input": {"text": 3}}, {"extra": KEY},
                                   {"expected_revision": True}, {"expected_revision": "1"}):
                    self.error(await client.call_tool(name, valid | patch_args), "invalid_argument")
                oversized = args(name, {"text": "x" * 16384})
                self.error(await client.call_tool(name, oversized), "size_limit")
            self.assertEqual(len(self.peer.gets), 0)
            body = self.error(await client.call_tool(ECHO, args(ECHO, {"text": "private-value"})),
                              "workflow_auth_failed")
            self.assertTrue(body["dispatched"] and body["unknown"])
            self.assertEqual(body["request_id"], self.peer.posts[0][2]["request_id"])
            self.error(await client.call_tool(RUN, args(RUN, {"text": "x"})), "needs_review")
            self.assertEqual(len(self.peer.posts), 1)


class Contracts(Fixture):
    async def test_no_provider_wrong_profile_stop_and_closed_admission(self):
        self.apply("create", contract())
        self.assertEqual(await self.names(), set())
        self.error(await self.gateway.call_tool(RUN, args(RUN, {})), "unsupported")
        with open_core(self.profile.parent / "other") as other:
            with self.assertRaisesRegex(ValueError, "invalid_provider"):
                async with other.registry.provider(self.provider):
                    self.fail("catalogue crossed profiles")
        async with self.registry.provider(self.provider):
            self.assertIn(ECHO, await self.names())
            self.book.load(expected_digest=self.book.snapshot.digest)
            for name in (RUN, ECHO):
                result = self.error(await self.gateway.call_tool(name, args(name, {"text": "x"})), "needs_review")
                self.assertFalse(result["dispatched"] or result["unknown"])
        self.assertEqual(await self.names(), set())
        self.error(await self.gateway.call_tool(ECHO, args(ECHO, {})), "unsupported")
        self.assertFalse(self.peer.posts or self.peer.gets)

    async def test_permissions_and_unavailable_change(self):
        await self.start()
        self.apply("create", contract())
        self.apply("create", target("modify", effect="change"), "modify")
        baseline = self.gateway.catalogue_revision()
        self.assertEqual(await self.names(), STABLE | {ECHO})
        for grant in (CHANGE, OPERATIONS):
            self.error(await self.gateway.call_tool(SCHEMA, {"workflow_id": "modify"}), "workflow_not_found")
            self.core.set_policy(grant, "session")
        info = await self.gateway.call_tool(SCHEMA, {"workflow_id": "modify"})
        self.assertEqual(info.structuredContent["data"]["state"], "unavailable")
        self.assertEqual(await self.names(), STABLE | {ECHO})
        self.error(await self.gateway.call_tool(RUN, args(RUN, {}) | {"workflow_id": "modify"}),
                   "permission_denied")
        self.core.set_policy(OPERATIONS, "denied")
        self.error(await self.gateway.call_tool(SCHEMA, {"workflow_id": "modify"}), "workflow_not_found")
        self.core.set_policy(READ, "denied")
        self.assertNotEqual(self.gateway.catalogue_revision(), baseline)
        self.assertEqual(await self.names(), {FIND, SCHEMA})
        self.assertEqual((await self.gateway.call_tool(FIND, {})).structuredContent["data"]["items"], [])
        self.core.set_policy(CATALOG, "denied")
        self.assertEqual(await self.names(), set())
        self.core.set_policy(READ, "session")
        self.assertEqual(await self.names(), {RUN})
        self.error(await self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"})), "permission_denied")
        self.assertFalse(self.peer.posts or self.peer.gets)
        self.core.set_policy(CATALOG, "session")
        self.assertEqual(self.gateway.catalogue_revision(), baseline)
        self.assertFalse((await self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"}))).isError)
        self.assertEqual(self.gateway.catalogue_revision(), baseline)

    async def test_no_schema_escape_for_other_tools_or_arbitrary_dicts(self):
        class Unsafe(Model):
            input: dict

        class Empty(Model):
            pass

        async def unbounded(q: Unsafe) -> Empty:
            return Empty()

        async def bounded(q: Run) -> Empty:
            return Empty()

        for owner, name, fn in (("linux", RUN, bounded), ("n8n", ECHO, bounded),
                                ("n8n", RUN, unbounded), ("n8n", SCHEMA, unbounded)):
            with self.assertRaisesRegex(ValueError, "invalid_tool_schema"):
                compile_tool(owner, 1, ProviderTool(name, READ, "test", fn))
        await self.start()
        unusual = dict(type="object", properties={"discriminator": dict(type="boolean")},
                       additionalProperties=False)
        self.apply("create", contract(input_schema=unusual, output_schema=unusual))
        named = next(t for t in await self.gateway.list_tools() if t.name == ECHO)
        self.assertIn("discriminator", named.inputSchema["properties"]["input"]["properties"])
        self.assertFalse((await self.gateway.call_tool(ECHO, args(ECHO, {"discriminator": True}))).isError)

    async def test_only_safe_failure_details_and_no_invalid_results(self):
        await self.start()
        self.apply("create", contract())
        self.peer.execute = lambda h, body: h.answer(200, wire(dict(
            schema_version=1, request_id=body["request_id"], status="error",
            error={"code": "invalid_domain_input"})))
        for name in (RUN, ECHO):
            failure = self.error(await self.gateway.call_tool(name, args(name, {"text": "private-value"})),
                                 "workflow_failed")
            self.assertTrue(failure["dispatched"])
            self.assertFalse(failure["unknown"])
            self.assertEqual(failure["domain_code"], "invalid_domain_input")
        for exc in [WorkflowError("workflow_private-value", "wf1", domain_code=KEY, fields=(API,)),
                    RuntimeError("private-value"), ValueError(KEY)]:
            with patch.object(self.book.execution, "run", side_effect=exc):
                failure = self.error(await self.gateway.call_tool(RUN, args(RUN, {"text": "x"})),
                                     "source_unavailable")
                self.assertNotIn("domain_code", failure)
        with patch.object(self.book.execution, "run",
                          side_effect=WorkflowError("workflow_failed", KEY, dispatched=True, domain_code=API)):
            failure = self.error(await self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"})),
                                 "workflow_failed")
            self.assertNotIn("domain_code", failure)
        self.peer.execute = lambda h, body: h.answer(200, wire(success(body, data={"text": 1, "extra": KEY})))
        failure = self.error(await self.gateway.call_tool(RUN, args(RUN, {"text": "x"})),
                             "workflow_invalid_response")
        self.assertTrue(failure["unknown"] and failure["dispatched"])
        self.error(await self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"})), "needs_review")

    async def test_named_bad_output_and_drift_remain_closed(self):
        await self.start()
        self.apply("create", contract())
        self.graph["settings"]["timezone"] = "Asia/Tokyo"
        for name in (ECHO, RUN):
            failure = self.error(await self.gateway.call_tool(name, args(name, {"text": "x"})),
                                 "workflow_publication_changed")
            self.assertFalse(failure["dispatched"])
            self.graph = publication()
        self.assertFalse(self.peer.posts)
        self.apply("disable")
        self.graph, second = version_two()
        self.apply("update", second)
        self.apply("enable", second)
        self.peer.execute = lambda h, body: h.answer(200, wire(success(body, data={"flags": [True]})))
        failure = self.error(await self.gateway.call_tool(ECHO, args(ECHO, {"flags": [1]}, 2)),
                             "workflow_invalid_response")
        self.assertTrue(failure["unknown"] and failure["dispatched"])
        self.error(await self.gateway.call_tool(RUN, args(RUN, {"flags": [1]}, 2)), "needs_review")
        self.assertEqual(len(self.peer.posts), 1)

    async def test_compilation_failure_closes_previous_group(self):
        await self.start()
        self.apply("create", contract())
        self.assertIn(ECHO, await self.names())
        old = self.gateway._groups["n8n"][ECHO]
        self.apply("create", target("second"), "second")
        with patch.object(gateway, "compile_tool", side_effect=ValueError("private-value")):
            self.assertEqual(await self.names(), set())
            self.error(await self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"})), "needs_review")
            self.error(await self.gateway.call_tool(RUN, args(RUN, {"text": "x"})), "needs_review")
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.gateway._dispatch(old, args(ECHO, {"text": "x"}), self.registry.check(READ))
        self.assertFalse(self.peer.posts or self.peer.gets)
        self.assertEqual(await self.names(), STABLE | {ECHO, "marvin_server_wf_second"})


class Races(Fixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.start()
        self.apply("create", contract())
        self.assertIn(ECHO, await self.names())
        self.entered, self.resume = threading.Event(), threading.Event()
        self.addCleanup(self.resume.set)

    def pause(self):
        self.entered.set()
        if not self.resume.wait(5):
            raise TimeoutError()

    async def test_change_while_building_never_publishes_stale_snapshot(self):
        compile_original = gateway.compile_tool

        def blocked(owner, epoch, spec):
            if spec.name == ECHO:
                self.pause()
            return compile_original(owner, epoch, spec)

        self.apply("create", target("second"), "second")
        with patch.object(gateway, "compile_tool", blocked):
            listing = asyncio.create_task(self.names())
            try:
                self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
                invocation = asyncio.create_task(self.gateway.call_tool(ECHO, args(ECHO, {"text": "x"})))
                self.apply("disable")
                self.graph, replacement = version_two()
                self.apply("update", replacement)
                self.apply("enable", replacement)
            finally:
                self.resume.set()
            self.assertTrue((await invocation).isError)
            self.assertIn(await listing, (set(), STABLE | {ECHO, "marvin_server_wf_second"}))
        self.assertFalse(self.peer.posts or self.peer.gets)
        item = next(t for t in await self.gateway.list_tools() if t.name == ECHO)
        self.assertEqual(item.inputSchema["properties"]["expected_revision"]["const"], 2)

    async def test_disable_or_revoke_during_get_prevents_post(self):
        def verify(h):
            self.pause()
            h.answer(200, wire(publication()))

        self.peer.verify = verify
        for action, name in ((READ, RUN), (CATALOG, ECHO), ("disable", ECHO)):
            self.entered.clear()
            self.resume.clear()
            call = asyncio.create_task(self.gateway.call_tool(name, args(name, {"text": "x"})))
            try:
                self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
                if action == "disable":
                    self.apply("disable")
                    self.assertNotIn(ECHO, await self.names())
                    with self.assertRaisesRegex(ValueError, "busy"):
                        self.apply("remove")
                else:
                    self.core.set_policy(action, "denied")
                    self.assertNotIn(name, await self.names())
                    self.core.set_policy(action, "session")
                    self.assertIn(name, await self.names())
            finally:
                self.resume.set()
            failure = self.error(await call, "workflow_disabled" if action == "disable" else "permission_denied")
            self.assertFalse(failure["dispatched"] or failure["unknown"])
        self.apply("remove")
        self.assertNotIn(ECHO, await self.names())
        self.assertEqual(self.peer.posts, [])

    async def test_revoked_result_is_never_published(self):
        def execute(h, body):
            self.pause()
            h.answer(200, wire(success(body)))

        self.peer.execute = execute
        call = asyncio.create_task(self.gateway.call_tool(ECHO, args(ECHO, {"text": "private-value"})))
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
            self.core.set_policy(CATALOG, "denied")
            self.assertNotIn(ECHO, await self.names())
            self.core.set_policy(CATALOG, "session")
        finally:
            self.resume.set()
        failure = self.error(await call, "permission_denied")
        self.assertTrue(failure["dispatched"])
        self.assertFalse(failure["unknown"])
        self.assertEqual(len(self.peer.posts), 1)

    async def test_revocation_at_handoff_preserves_dispatch_without_returning_data(self):
        dispatch = self.gateway._dispatch

        async def revoke(*args):
            reply = await dispatch(*args)
            self.core.set_policy(READ, "denied")
            return reply

        with patch.object(self.gateway, "_dispatch", revoke):
            failure = self.error(await self.gateway.call_tool(RUN, args(RUN, {"text": "private-value"})),
                                 "permission_denied")
        self.assertEqual(len(self.peer.posts), 1)
        self.assertTrue(failure["dispatched"])
        self.assertFalse(failure["unknown"])
