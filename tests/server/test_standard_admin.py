import unittest
from unittest.mock import patch

from marvin.server.maintenance import AdminRequest, Deploy
from marvin.server.managed import compose
from marvin.server.n8n.owner import ADMIN
from marvin.server.shell_worker import Output
from test_root import RootFixture, PREPARE
from test_shell import RUN

TOOL = "marvin_server_administer"


class Boundaries(unittest.TestCase):
    def test_isolation(self):
        image = "docker.io/library/example@sha256:" + "a"*64
        app = dict(action="deploy", name="demo", image=image, local_port=21010, port=8080)
        config = compose(Deploy(**app))
        self.assertTrue(config["networks"]["default"]["internal"])
        service = config["services"]["app"]
        self.assertEqual(service["user"], "65534:65534")
        self.assertNotIn("volumes", service)
        self.assertTrue(service["read_only"])
        for bad in (dict(image="latest"), dict(name="../ssh"), dict(name="n8n"), dict(local_port=22),
                    dict(settings=[dict(name="TOKEN", value="never")]), dict(settings=[dict(name="ENV", value="${HOME}")]),
                    dict(privileged=True), dict(volumes=["/:/"]), dict(command="sh"), dict(network_mode="host")):
            with self.assertRaises(ValueError):
                Deploy(**(app | bad))
        for step in (dict(action="ensure", component="sudo"), dict(action="restart", name="marvin-tunnel"),
                     dict(action="format"), dict(action="directory", name="../", mode="0777"),
                     dict(action="start", name="ssh.service"), dict(action="ensure", component="n8n", script="true")):
            with self.assertRaises(ValueError):
                AdminRequest(steps=[step], idempotency_key="test")


class StandardTests(RootFixture):
    unified = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.form("close")
        await self.form("always")

    async def test_admin_requires_independent_grant_and_is_revocable(self):
        args = dict(steps=[dict(action="ensure", component="n8n")], idempotency_key="a")
        async with self.peer() as self.admin:
            self.assertTrue((await self.admin.call_tool(TOOL, args)).isError)
            await self.form("admin")
            self.assertIn(TOOL, [x.name for x in (await self.admin.list_tools()).tools])
            with patch("marvin.server.root_worker.standard", return_value=Output(status="exited", exit_code=0,
                                                                                 stdout="ready")) as execute:
                receipt = await self.call(TOOL, **args)
                self.assertEqual((await self.wait(receipt))["stdout"], "ready")
                self.assertEqual((await self.call(TOOL, **args))["operation_id"], receipt["operation_id"])
                self.assertEqual(execute.call_count, 1)
            await self.form("revoke_admin")
            self.assertTrue((await self.admin.call_tool(TOOL, args)).isError)
            self.assertIn(RUN, [x.name for x in (await self.admin.list_tools()).tools])

    async def test_approval_is_bound_to_exact_link(self):
        self.shell.mobile_origin = "https://192.168.1.5:18446"
        async with self.peer() as self.admin:
            op = await self.call(PREPARE, **self.script())
            self.assertEqual(op["approval_url"], self.shell.mobile_origin + ADMIN + "/" + op["operation_id"])
            self.assertEqual((await self.browser.get(ADMIN + "/" + "f"*32)).status_code, 403)
            packet = await self.browser.get(ADMIN + "/" + op["operation_id"])
            self.assertEqual(packet.json()["plan"]["operation_id"], op["operation_id"])
            await self.post(await self.review(op))
            await self.wait(op)
            self.assertEqual((await self.browser.get(ADMIN + "/" + op["operation_id"])).status_code, 403)
