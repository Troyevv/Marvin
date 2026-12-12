"""In-process tool contracts against the isolated installed Server wheel."""

import asyncio
import json
import tempfile
import unittest
import warnings
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from pydantic import BaseModel, ConfigDict, Field, model_validator

from marvin.core.modules import Module
from marvin.mcp import gateway
from marvin.mcp.groups import ProviderTool
from marvin.server.runtime import CATALOG, open_core


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: int = Field(ge=1, le=9)


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


async def echo(query: Query) -> Answer:
    return Answer(value=query.number)


async def increment(query: Query) -> Answer:
    return Answer(value=query.number + 1)


async def changed(query: Answer) -> Query:
    return Query(number=query.value)


READ = "server_workflow_read"
CONTROL = "server_workflow_change"
FIRST = ProviderTool("marvin_server_wf_alpha", READ, "Первый тестовый инструмент", echo)
SECOND = replace(FIRST, name="marvin_server_wf_beta")
LINUX = ProviderTool("marvin_server_system_summary", "server_system_read", "Тестовый источник", echo)


class Providers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server"
        self.profile_root = profile.parent
        self.core = self.enterContext(open_core(profile))
        self.registry = self.core.registry
        self.gateway = self.registry.gateway
        self.provider = await self.start("n8n")

    async def start(self, owner, cls=Module):
        return await self.enterAsyncContext(self.registry.provider(cls(CATALOG.modules[owner], {})))

    def publish(self, *specs):
        self.gateway.replace_group(self.provider, specs)

    async def names(self):
        return [tool.name for tool in await self.gateway.list_tools()]

    async def call(self, spec=FIRST, **args):
        return await self.gateway.call_tool(spec.name, args or {"number": 3})

    def error(self, reply, code):
        self.assertTrue(reply.isError)
        self.assertEqual(reply.structuredContent["code"], code)
        self.assertEqual(reply.structuredContent["device_id"], self.core.device_id)
        self.assertEqual(json.loads(reply.content[0].text), reply.structuredContent)

    async def test_closed_registration_owner_namespace_and_required_grants(self):
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.publish(FIRST)
        self.assertEqual(await self.names(), [])
        self.core.set_policy(READ, "session")
        self.core.set_policy(CONTROL, "session")
        self.core.set_policy(LINUX.grant, "session")
        for tool in (LINUX, replace(FIRST, name=LINUX.name), replace(FIRST, name="marvin_get_info"),
                     replace(FIRST, name="marvin_server_wf_../x"), replace(FIRST, grant="unknown"),
                     replace(FIRST, requires=(LINUX.grant,)), replace(FIRST, grant=CONTROL)):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                self.publish(tool)
        control = replace(FIRST, grant=CONTROL, requires=("server_operations",))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.publish(control)
        self.core.set_policy("server_operations", "session")
        self.publish(control)
        self.assertEqual(await self.names(), [FIRST.name])
        self.core.set_policy("server_operations", "denied")
        self.assertEqual(await self.names(), [])
        self.error(await self.call(), "permission_denied")

    async def test_result_failure_and_detached_public_schemas(self):
        self.core.set_policy(READ, "session")
        self.publish(SECOND, FIRST)
        tools = await self.gateway.list_tools()
        self.assertEqual([t.name for t in tools], [FIRST.name, SECOND.name])
        self.assertFalse(tools[0].inputSchema["additionalProperties"])
        self.assertIn("device_id", tools[0].outputSchema["properties"])
        rev = self.gateway.catalogue_revision()
        tools[0].inputSchema.clear()
        tools[0].outputSchema.clear()
        self.assertEqual(rev, self.gateway.catalogue_revision())
        reply = await self.call()
        self.assertFalse(reply.isError)
        body = reply.structuredContent
        self.assertEqual(body["data"], {"value": 3})
        self.assertEqual(body["schema_version"], "1")
        self.assertEqual(body["device_id"], self.core.device_id)
        self.assertEqual(body["meta"]["source"], "n8n")
        self.assertTrue(body["request_id"])
        self.assertEqual(json.loads(reply.content[0].text), body)
        for args in ({"number": True}, {"number": "3"}, {"number": 10}, {"extra": 1, "number": 2}):
            self.error(await self.call(**args), "invalid_argument")
        self.assertEqual(rev, self.gateway.catalogue_revision())

    async def test_rejected_batch_preserves_entire_previous_group(self):
        self.core.set_policy(READ, "session")
        self.publish(FIRST)
        revision = self.gateway.catalogue_revision()

        async def untyped(value):
            return value

        async def open_object(query: Query) -> BaseModel:
            return query

        class Untyped(BaseModel):
            model_config = ConfigDict(extra="forbid")
            payload: dict

        async def open_map(query: Untyped) -> Answer:
            return Answer(value=1)

        for tools in ((SECOND, SECOND), (SECOND, replace(FIRST, handler=open_map)), (SECOND, replace(FIRST, handler=untyped)),
                      (SECOND, replace(FIRST, handler=open_object)), (SECOND, replace(FIRST, revision=0)),
                      (SECOND, replace(FIRST, handler=changed)), (SECOND, replace(FIRST, handler=print))):
            with self.subTest(tools=tools), self.assertRaises(ValueError):
                self.publish(*tools)
            self.assertEqual(revision, self.gateway.catalogue_revision())
            self.assertEqual(await self.names(), [FIRST.name])
            self.assertEqual((await self.call()).structuredContent["data"], {"value": 3})
        self.publish(replace(FIRST, revision=2, handler=changed))
        self.assertNotEqual(revision, self.gateway.catalogue_revision())
        self.error(await self.call(), "invalid_argument")
        self.assertEqual((await self.call(value=5)).structuredContent["data"], {"number": 5})
        with self.assertRaises(ValueError):
            self.publish(FIRST)

    async def test_atomic_replacement_under_concurrent_listing_and_permission_changes(self):
        self.core.set_policy(READ, "session")
        self.publish(FIRST, SECOND)
        compiled, release = Event(), Event()
        compile_tool = gateway.compile_tool

        def pause(owner, epoch, spec):
            item = compile_tool(owner, epoch, spec)
            if spec.name == FIRST.name:
                compiled.set()
                self.assertTrue(release.wait(5))
            return item

        with patch.object(gateway, "compile_tool", pause):
            for revoke in (True, False):
                compiled.clear()
                release.clear()
                new = replace(FIRST, revision=2, handler=changed)
                writer = asyncio.create_task(asyncio.to_thread(self.publish, new))
                try:
                    self.assertTrue(await asyncio.to_thread(compiled.wait, 5))
                    self.assertEqual(await self.names(), [FIRST.name, SECOND.name])
                    self.assertEqual((await self.call()).structuredContent["data"], {"value": 3})
                    if revoke:
                        self.core.set_policy(READ, "denied")
                        self.assertEqual(await self.names(), [])
                        self.core.set_policy(READ, "session")
                finally:
                    release.set()
                if revoke:
                    with self.assertRaisesRegex(ValueError, "permission_denied"):
                        await writer
                    self.assertEqual(await self.names(), [FIRST.name, SECOND.name])
                else:
                    await writer
        self.assertEqual(await self.names(), [FIRST.name])
        self.error(await self.call(SECOND), "unsupported")
        self.assertEqual((await self.call(value=4)).structuredContent["data"], {"number": 4})

    async def test_swap_or_revoke_after_validation_prevents_execution(self):
        self.core.set_policy(READ, "session")
        calls = []
        validated, resume = Event(), Event()

        class SlowQuery(Query):
            @model_validator(mode="after")
            def pause(self):
                validated.set()
                if not resume.wait(5):
                    raise TimeoutError()
                return self

        async def old(query: SlowQuery) -> Answer:
            calls.append(query.number)
            return Answer(value=query.number)

        for revision, swap in enumerate((False, True), start=1):
            validated.clear()
            resume.clear()
            self.publish(replace(FIRST, handler=old, revision=revision))
            worker = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(self.call())))
            try:
                self.assertTrue(await asyncio.to_thread(validated.wait, 5))
                if swap:
                    self.publish(replace(FIRST, revision=3))
                else:
                    self.core.set_policy(READ, "denied")
                    self.core.set_policy(READ, "session")
            finally:
                resume.set()
            self.error(await worker, "stale_target" if swap else "permission_denied")
            self.assertEqual(calls, [])

    async def test_old_result_discarded_after_replace_disable_or_revoke(self):
        self.core.set_policy(READ, "always")
        started, resume = asyncio.Event(), asyncio.Event()

        async def delayed(query: Query) -> Answer:
            started.set()
            await resume.wait()
            return Answer(value=12345)

        for action in ("swap", "revoke", "restart"):
            started.clear()
            resume.clear()
            self.publish(replace(FIRST, handler=delayed))
            old = asyncio.create_task(self.call())
            await asyncio.wait_for(started.wait(), 5)
            if action == "swap":
                self.publish(replace(FIRST, handler=increment))
                self.assertEqual((await self.call()).structuredContent["data"], {"value": 4})
            elif action == "revoke":
                self.core.set_policy(READ, "denied")
                self.core.set_policy(READ, "always")
            else:
                await self.registry.change("n8n", False)
                self.assertEqual(await self.names(), [])
                await self.registry.change("n8n", True)
                self.assertEqual(await self.names(), [])
                self.assertTrue((await self.call()).isError)
            resume.set()
            reply = await old
            self.assertTrue(reply.isError)
            self.assertNotIn("12345", reply.content[0].text)
        self.publish(FIRST)
        self.assertFalse((await self.call()).isError)

    async def test_provider_failure_is_local_and_recoverable(self):
        class Flaky(Module):
            async def start(self):
                if not self.settings.get("ready"):
                    raise RuntimeError("private-value")
                await super().start()

        self.core.set_policy(READ, "session")
        self.publish(FIRST)
        linux = await self.start("linux", Flaky)
        self.assertEqual(linux.state, "degraded")
        self.assertEqual(await self.names(), [FIRST.name])
        self.assertFalse((await self.call()).isError)
        with self.assertRaises(ValueError):
            self.gateway.replace_group(linux, (LINUX,))
        linux.settings["ready"] = True
        await self.registry.change("linux", True)
        self.core.set_policy(LINUX.grant, "session")
        self.gateway.replace_group(linux, (LINUX,))

        async def broken(query: Query) -> Answer:
            raise RuntimeError("private-value")

        async def invalid(query: Query) -> Answer:
            return Answer.model_construct(value="private-value")

        for handler in (broken, invalid):
            self.publish(replace(FIRST, handler=handler))
            with warnings.catch_warnings(record=True) as recorded:
                result = await self.call()
            self.assertEqual(recorded, [])
            self.error(result, "source_unavailable")
            self.assertNotIn("private-value", result.content[0].text)
            self.assertFalse((await self.call(LINUX)).isError)
        self.publish()
        self.assertEqual(await self.names(), [LINUX.name])

    async def test_descriptor_must_match_trusted_catalog(self):
        for manifest in (replace(CATALOG.modules["linux"], api_version=2),
                         replace(CATALOG.modules["linux"], permissions=()),
                         replace(CATALOG.modules["linux"], name="external")):
            with self.assertRaisesRegex(ValueError, "invalid_provider"):
                async with self.registry.provider(Module(manifest, {})):
                    self.fail("incompatible descriptor")
        self.assertNotIn("linux", self.registry.modules)

    async def test_slow_writer_cannot_overwrite_concurrent_publication(self):
        linux = await self.start("linux")
        self.core.set_policy(LINUX.grant, "session")
        self.core.set_policy(READ, "session")
        self.publish(FIRST)
        waiting, resume = Event(), Event()
        original = gateway.compile_tool

        def pause(owner, epoch, spec):
            item = original(owner, epoch, spec)
            if spec is SECOND:
                waiting.set()
                self.assertTrue(resume.wait(5))
            return item

        with patch.object(gateway, "compile_tool", pause):
            worker = asyncio.create_task(asyncio.to_thread(self.publish, SECOND))
            try:
                self.assertTrue(await asyncio.to_thread(waiting.wait, 5))
                self.gateway.replace_group(linux, (LINUX,))
                self.publish(replace(FIRST, handler=increment))
            finally:
                resume.set()
            with self.assertRaisesRegex(ValueError, "conflict"):
                await worker
        self.assertEqual(await self.names(), [LINUX.name, FIRST.name])
        self.assertEqual((await self.call()).structuredContent["data"], {"value": 4})

    async def test_n8n_start_and_stop_failure_cannot_stop_core(self):
        class Offline(Module):
            async def start(self):
                raise ConnectionError("private-value")

            async def stop(self):
                raise RuntimeError("private-value")

        with open_core(self.profile_root / "offline") as core:
            registry = core.registry
            core.set_policy("server_read", "session")
            info = ProviderTool("marvin_server_get_info", "server_read", "Тестовый Core", echo)
            async with registry.provider(Module(CATALOG.modules["core"], {})) as base:
                registry.gateway.replace_group(base, (info,))
                async with registry.provider(Offline(CATALOG.modules["n8n"], {})) as offline:
                    self.assertEqual(offline.state, "degraded")
                    self.assertFalse(registry.access.enabled("n8n"))
                    self.assertEqual([t.name for t in await registry.gateway.list_tools()], [info.name])
                self.assertNotIn("n8n", registry.modules)
                reply = await registry.gateway.call_tool(info.name, {"number": 1})
                self.assertEqual(reply.structuredContent["data"], {"value": 1})
