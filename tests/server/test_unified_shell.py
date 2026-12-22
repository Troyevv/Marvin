import asyncio
import time

from marvin.server.link import Devices
from marvin.server.n8n.owner import ADMIN
from test_shell import ShellFixture, RUN, GET
from test_root import RootFixture, PREPARE


class UnifiedTests(ShellFixture):
    unified = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.core.set_policy("server_read", "always")
        self.app.gateway.devices = Devices(self.app, lambda: [])

    async def catalogue(self):
        reply = await self.admin.call_tool("marvin_list_device_tools", {"device_id": self.core.device_id})
        self.assertFalse(reply.isError, reply.structuredContent)
        return reply.structuredContent

    async def test_permanent_private_gateway_and_revocation(self):
        async with self.peer() as self.admin:
            before = await self.catalogue()
            self.assertNotIn(RUN, before["tools"])
            await self.form("always")
            await self.form("logout")
            current = await self.catalogue()
            self.assertNotEqual(before["catalogue_revision"], current["catalogue_revision"])
            self.assertIn(RUN, current["tools"])
            self.assertNotIn(GET, current["tools"])
            self.assertIn("marvin_server_get_shell_operation", current["tools"])
            self.assertFalse(self.core.registry.access.live["server_operations"].value)
            self.assertTrue(self.core.registry.access.permanent["server_command"].value)
            target = dict(device_id=self.core.device_id, tool_name=RUN, expected_revision=current["catalogue_revision"],
                          arguments=self.command("printf unified"))
            async with self.peer() as second:
                reply = await second.call_tool("marvin_call_device_tool", target)
                self.assertFalse(reply.isError, reply.structuredContent)
                receipt = reply.structuredContent["data"]
                self.assertEqual((await self.wait(receipt))["stdout"], "unified")
            self.core.set_policy("server_command", "denied")
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertTrue((await self.admin.call_tool(RUN, self.command("true"))).isError)
            self.core.set_policy("server_command", "always")
            self.assertNotEqual(current["catalogue_revision"], (await self.catalogue())["catalogue_revision"])
            old = await self.admin.call_tool("marvin_call_device_tool", target)
            self.assertEqual(old.structuredContent["code"], "stale_revision")

    async def test_once_atomic_and_replay(self):
        async with self.peer() as self.admin:
            await self.form("once", 15)
            replies = await asyncio.gather(*(self.admin.call_tool(RUN, self.command("printf single", key))
                                             for key in ("first", "second")))
            self.assertEqual(sum(not reply.isError for reply in replies), 1)
            winner = next(i for i, reply in enumerate(replies) if not reply.isError)
            receipt = replies[winner].structuredContent["data"]
            result = await self.wait(receipt)
            self.assertEqual(result["stdout"], "single")
            again = await self.call(RUN, **self.command("printf single", ("first", "second")[winner]))
            self.assertEqual(receipt["operation_id"], again["operation_id"])
            self.assertFalse(self.core.registry.access.permanent["server_command"].value)
            self.assertTrue((await self.admin.call_tool(RUN, self.command("true", "third"))).isError)
            await self.form("close")
            self.assertNotIn(RUN, (await self.catalogue())["tools"])

    async def test_temporary_no_extra_policy_and_expiry(self):
        async with self.peer() as self.admin:
            await self.form("open", 15)
            self.assertFalse(self.core.registry.access.live["server_operations"].value)
            self.assertEqual((await self.wait(await self.call(RUN, **self.command("true"))))["exit_code"], 0)
            self.shell.deadline = time.monotonic() - 1
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertFalse(self.core.registry.access.live["server_command"].value)
            self.assertIn("marvin_server_get_info", (await self.catalogue())["tools"])

    async def test_permanent_revoke_stops_running(self):
        async with self.peer() as self.admin:
            await self.form("always")
            receipt = await self.call(RUN, **self.command("sleep 25", timeout=30))
            await self.wait(receipt, running=True)
            self.core.set_policy("server_command", "denied")
            async with asyncio.timeout(5):
                while self.core.jobs.get(receipt["job_id"])["state"] == "running":
                    await asyncio.sleep(.05)
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertEqual((await self.browser.get(ADMIN)).status_code, 200)


class UnifiedRoot(RootFixture):
    unified = True

    async def test_permanent_never_signs_for_owner(self):
        async with self.peer() as self.admin:
            await self.form("close")
            await self.form("always")
            op = await self.call(PREPARE, **self.script())
            self.assertEqual(op["state"], "awaiting_approval")
            self.assertFalse((self.folder / "count").exists())
            proof = await self.review(op)
            await self.post(proof)
            self.assertEqual((await self.wait(op))["exit_code"], 0)
            await self.post(proof, 403)
            self.assertEqual((self.folder / "count").read_text(), "once\n")
