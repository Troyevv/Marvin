"""Loopback metadata on a disposable installed Server. No host configuration changes."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

import httpx
import test_shell
import test_n8n_mcp
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.metadata import HOST, Request, proof, public_key
from marvin.server.linux import Linux
from marvin.server.metadata import Metadata, listener
from marvin.server.pairing import CLIENTS, KEYS, add, devices, save
from marvin.server.runtime import open_core
from marvin.server.transport import local_server


def signed(http, clients, target="/v1/device", client=0, signer=None, **extra):
    reply, key = clients[client]
    if signer is not None:
        key = clients[signer][1]
    stamp = str(int(time.time()))
    device = reply.client.device_id
    message = proof(reply.device_id, device, reply.token, target, stamp)
    headers = {"Host": HOST, "Authorization": "Bearer " + reply.token, "X-Marvin-Desktop": device,
               "X-Marvin-Proof": key.sign(message).hex(), "X-Marvin-Time": stamp}
    return http.get(target, headers=headers | extra)


class MetadataTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = self.enterContext(open_core(self.base / "state"))
        server, _ = await self.enterAsyncContext(local_server(self.core, 0))
        self.app = server.config.app
        await self.enterAsyncContext(self.core.registry.provider(Linux(self.core)))
        self.host = public_key(Ed25519PrivateKey.generate().public_key())
        self.rows, self.clients = [], []
        for label in ("Ноутбук", "Desktop"):
            key = Ed25519PrivateKey.generate()
            req = Request(device_id=str(uuid4()), label=label, key=public_key(key.public_key()))
            self.rows, reply = add(self.rows, req, self.core.device_id, self.host, 22)
            self.clients.append((reply, key))
        save(self.rows, os.getgid(), self.base)
        port = await self.enterAsyncContext(listener(
            self.app, port=0, clients=lambda: devices(self.base / CLIENTS.name, os.getuid())))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False))

    def get(self, *args, **kwargs):
        return signed(self.http, self.clients, *args, **kwargs)

    async def test_isolation_and_live_revocation(self):
        one, two = self.rows
        for client in (0, 1):
            self.assertEqual((await self.get(client=client)).json()["device_id"], self.core.device_id)
            self.assertEqual((await self.get(client=client, signer=1-client)).status_code, 403)
            self.assertNotIn(self.clients[client][0].token, (self.base / CLIENTS.name).read_text())
        with self.assertRaises(ValueError):
            add(self.rows, self.clients[0][0].client, self.core.device_id, self.host, 22)
        save([two], os.getgid(), self.base)
        self.assertEqual((await self.get()).status_code, 403)
        self.assertEqual((await self.get(client=1)).status_code, 200)
        keys = (self.base / KEYS.name).read_text()
        self.assertNotIn(one.key, keys)
        self.assertIn(f'restrict,port-forwarding,permitopen="{HOST}" {two.key}', keys)
        (self.base / CLIENTS.name).chmod(0o644)
        self.assertEqual((await self.get(client=1)).status_code, 403)

    async def test_closed_surface(self):
        for target in ["/mcp", "/healthz", "/readyz", "/operator", "/v1/tools/", "/v1/admin"]:
            self.assertEqual((await self.get(target)).status_code, 404)
        for headers in [{"Origin": "https://example.org"}, {"X-Forwarded-For": "127.0.0.1"},
                        {"Authorization": "Bearer " + self.app.key.decode()}, {"Host": "localhost"},
                        {"X-Marvin-Origin": self.app.key.decode()}]:
            self.assertEqual((await self.get(**headers)).status_code, 403)
        self.assertEqual((await self.http.post("/v1/tools")).status_code, 404)
        self.assertEqual((await self.http.get("/v1/device", headers={"Host": HOST})).status_code, 403)
        for query in ("limit=21", "limit=0", "limit=1&limit=1", "cursor=x", "grant=server_command"):
            self.assertEqual((await self.get("/v1/tools?" + query)).status_code, 400)

    async def test_gateway_projection_pagination_and_revoked_grants(self):
        self.assertEqual((await self.get("/v1/tools")).json()["items"], [])
        for grant in ["server_read", "server_system_read", "server_logs_read", "server_container_read"]:
            self.core.set_policy(grant, "session")
        result = (await self.get("/v1/tools")).json()
        self.assertEqual(result["catalogue_revision"], self.app.gateway.catalogue_revision())
        tools = await self.app.gateway.list_tools()
        self.assertGreater(len(tools), 1)
        self.assertEqual([row["name"] for row in result["items"]], [tool.name for tool in tools])
        for item, tool in zip(result["items"], tools, strict=True):
            self.assertEqual(item["input_schema"], tool.inputSchema)
            self.assertEqual(item["output_schema"], tool.outputSchema)
            self.assertEqual(item["effect"], "read")
        start = "/v1/tools?limit=1"
        first = await self.get(start)
        cached = {"If-None-Match": first.headers["etag"]}
        self.assertEqual((await self.get(start, **cached)).status_code, 304)
        self.assertEqual((await self.get(start, client=1, **cached)).status_code, 200)
        more = start + "&cursor=" + first.json()["next_cursor"]
        self.assertEqual((await self.get(more, **cached)).json()["items"], result["items"][1:2])
        self.core.revoke_policy("linux")
        self.assertEqual((await self.get(more)).status_code, 409)
        self.assertEqual((await self.get(start, **cached)).status_code, 200)


class MetadataAndShell(test_shell.ShellFixture):
    async def test_admin_tools_never_appear_and_metadata_token_is_not_an_mcp_secret(self):
        self.core.set_policy("server_read", "session")
        async with self.clients():
            await self.form("open")
            self.assertIn(test_shell.RUN, {t.name for t in (await self.admin.list_tools()).tools})
            normal = {t.name for t in (await self.normal.list_tools()).tools}
            key = Ed25519PrivateKey.generate()
            req = Request(device_id=str(uuid4()), label="Desktop", key=public_key(key.public_key()))
            rows, reply = add([], req, self.core.device_id, public_key(Ed25519PrivateKey.generate().public_key()), 22)
            response = await self.http.post("/mcp", headers={"X-Marvin-Origin": reply.token}, json={})
            self.assertEqual(response.status_code, 403)
            async with listener(self.app, port=0, clients=lambda: rows) as port:
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as http:
                    view = await signed(http, [(reply, key)], "/v1/tools")
            self.assertEqual({row["name"] for row in view.json()["items"]}, normal)
            self.assertNotIn(test_shell.RUN, normal)


class MetadataAndWorkflows(test_n8n_mcp.Fixture):
    async def test_named_workflows_without_contacting_n8n(self):
        server, _ = await self.enterAsyncContext(local_server(self.core, 0))
        await self.start()
        self.apply("create", test_n8n_mcp.contract())
        api = Metadata(server.config.app)
        response = await api.read("/v1/tools", "", str(uuid4()), [])
        page = json.loads(response.body)
        self.assertIn(test_n8n_mcp.ECHO, {r["name"] for r in page["items"]})
        self.assertEqual({r["name"] for r in page["items"]}, await self.names())
        self.assertFalse(self.peer.gets or self.peer.posts)
        for value in (test_n8n_mcp.API, test_n8n_mcp.KEY, "header-1", "marvin/echo/"):
            self.assertNotIn(value, response.body.decode())


class OwnerConsole(unittest.TestCase):
    def test_owner_approval_before_account_or_write_and_targeted_revoke(self):
        from unittest.mock import Mock, patch
        from marvin.server import pairing

        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host = public_key(Ed25519PrivateKey.generate().public_key())
        (base / "ssh_host_ed25519_key.pub").write_text(host + " host")
        self.enterContext(patch.object(pairing, "SSH", base))
        self.enterContext(patch("pwd.getpwnam", return_value=Mock(pw_gid=os.getgid())))
        self.enterContext(patch("builtins.print"))
        account = Mock()
        ssh = self.enterContext(patch.object(pairing, "configure_ssh", return_value=2222))
        write = self.enterContext(patch.object(pairing, "save"))
        rows = self.enterContext(patch.object(pairing, "devices", return_value=[]))
        server = str(uuid4())
        request = Request(device_id=str(uuid4()), label="Кабинет",
                          key=public_key(Ed25519PrivateKey.generate().public_key()))
        for decision in ("", "нет", "yes"):
            with patch("builtins.input", side_effect=["+", request.model_dump_json(), decision]):
                pairing.console(account, server)
            if decision != "yes":
                write.assert_not_called()
                ssh.assert_not_called()
                account.assert_not_called()
        ssh.assert_called_once()
        account.assert_called_once()
        current = write.call_args.args[0]
        self.assertEqual(current[0].device_id, request.device_id)
        other = Request(device_id=str(uuid4()), label="Зал",
                        key=public_key(Ed25519PrivateKey.generate().public_key()))
        second, _ = add(current, other, server, host, 2222)
        rows.side_effect = lambda: list(second)
        write.reset_mock()
        with patch("builtins.input", side_effect=["1", "нет"]):
            pairing.console(account, server)
        write.assert_not_called()
        with patch("builtins.input", side_effect=["1", "да"]):
            pairing.console(account, server)
        write.assert_called_once_with([second[1]], os.getgid())
        ssh.assert_called_once()
