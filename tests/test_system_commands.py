"""Exercise the public HTTP client, local decision and real operation worker."""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import httpx
import uvicorn

from marvin.core.command_plan import CommandOutput, CommandStep
from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import create_server
from marvin.system import command_uac, command_windows
from marvin.core.tunnel import Tunnel

GRANTS = {"system_command", "operations", "jobs"}


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = root / "Команды Windows"
        self.folder.mkdir()
        self.args = dict(shell="cmd", command="echo hello", cwd=str(self.folder) if os.name == "nt" else "C:\\Test",
                         timeout=10, idempotency_key="confirmed-command")
        stores = {name: Store(root, name) for name in ("core", "system")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.access.configure(GRANTS)
        probe = SimpleNamespace(access=self.access, check=self.access.require, window=SimpleNamespace())
        self.jobs = Jobs(stores, root)
        self.ops = self.jobs.operations = Operations(stores["core"], stores["system"],
                                                    lambda epoch: probe.check("operations", epoch))
        registry = Registry(stores, EventBus(), self.access, self.jobs, probe)
        self.registry = registry
        self.system = registry.modules["system"]
        await registry.change("system", True)
        self.addAsyncCleanup(self.system.stop)
        self.system.bind_operations(self.ops)
        self.listener = self.enterContext(socket.socket())
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.tunnel = probe.window.tunnel = Tunnel(root, self.port, None)
        self.tunnel.child = SimpleNamespace(poll=lambda: None)
        self.tag = "a"*64
        self.generation = "b"*32
        self.tunnel.transport_tag = self.tag
        self.tunnel._command_generation = self.generation
        self.gateway = create_server(probe, self.port, self.jobs, self.ops, registry)
        self.enterContext(patch("marvin.system.commands.WINDOWS", True))

    @asynccontextmanager
    async def connection(self, headers):
        async with httpx.AsyncClient(headers=headers, timeout=30) as http, streamable_http_client(
            f"http://127.0.0.1:{self.port}/mcp", http_client=http
        ) as (read, write, _), ClientSession(read, write) as session:
            await session.initialize()
            yield session

    @asynccontextmanager
    async def client(self):
        server = uvicorn.Server(uvicorn.Config(self.gateway.streamable_http_app(), log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[self.listener]))
        await self.jobs.start()
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            async with self.connection({"X-Marvin-Transport": self.tag}) as session:
                yield session
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 5)
            await self.jobs.stop()

    async def prepare(self, **overrides):
        reply = await self.gateway.call_tool("system_prepare_command", self.args | overrides)
        return self.ops.get(reply[1]["data"]["operation_id"])

    async def test_command_approval_over_http(self):
        with patch.object(command_windows, "run", return_value=CommandOutput(
            status="exited", exit_code=7, stdout="out", stderr="err",
        )) as run:
            async with self.client() as client:
                names = {t.name for t in (await client.list_tools()).tools}
                self.assertIn("system_prepare_command", names)
                self.assertNotIn("operations_approve", names)
                for allowed in (False, True):
                    args = self.args | {"idempotency_key": f"approval-{allowed}"}
                    reply = await client.call_tool("system_prepare_command", args)
                    self.assertFalse(reply.isError, reply)
                    data = reply.structuredContent["data"]
                    self.assertEqual(data["state"], "awaiting_approval")
                    self.assertIsNone(data["task_id"])
                    op = self.ops.pending(local_details=True)
                    self.assertEqual(op["plan"]["steps"][0]["command"], args["command"])
                    run.assert_not_called()
                    oid = data["operation_id"]
                    with self.assertRaisesRegex(ValueError, "conflict"):
                        self.ops.decide(oid, "0"*64, True)
                    self.ops.decide(oid, op["digest"], allowed)
                    self.jobs.wake.set()
                    async with asyncio.timeout(10):
                        while True:
                            reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
                            self.assertFalse(reply.isError, reply)
                            result = reply.structuredContent["data"]
                            if result["state"] not in ("approved", "running"):
                                break
                            await asyncio.sleep(.02)
                    if not allowed:
                        self.assertEqual(result["state"], "cancelled")
                        run.assert_not_called()
                        continue
                    self.assertEqual(result["state"], "failed")
                    output = result["output"]
                    self.assertEqual((output["stdout"], output["stderr"], output["exit_code"]), ("out","err",7))
                    job = await client.call_tool("marvin_get_task", {"task_id": result["task_id"]})
                    self.assertEqual(job.structuredContent["data"]["result"]["exit_code"], 7)
                    self.assertNotIn("stdout", job.structuredContent["data"]["result"])
                    repeat = await client.call_tool("system_prepare_command", args)
                    self.assertEqual(repeat.structuredContent["data"]["operation_id"], oid)
                    run.assert_called_once()
                    self.assertEqual(self.ops.local_details(oid)["command_result"]["exit_code"], 7)
                    self.assertEqual(self.ops.page(0, 10, True)["items"], [])
                    self.assertEqual(self.jobs.remote_page(0, 10, True)["items"], [])
                    self.access.set_grant("system_command", False)
                    denied = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    self.assertTrue(denied.isError)

    async def test_administrative_plan_over_http(self):
        admin = "system_command_admin"
        self.access.set_grant(admin, True)
        async with self.client() as client:
            for status, state in (("denied", "cancelled"), ("uac_cancelled", "cancelled"),
                                  ("exited", "succeeded"), ("needs_review", "needs_review")):
                args = dict(self.args, elevated=True, idempotency_key="admin-" + status)
                with patch.object(command_uac, "_admin", return_value=False), patch.object(
                    command_uac, "_exchange",
                    return_value=CommandOutput(status=status if status != "denied" else "exited",
                                               exit_code=0 if status == "exited" else None,
                                               stdout="Пример", stderr="err"),
                ) as launch:
                    reply = await client.call_tool("system_prepare_command", args)
                    self.assertFalse(reply.isError, reply)
                    oid = reply.structuredContent["data"]["operation_id"]
                    op = self.ops.get(oid)
                    self.assertNotIn("marvin.dev/command-session", reply.meta or {})
                    self.assertIsNone(op.plan.verification_code)
                    self.assertTrue(op.plan.elevation)
                    self.assertEqual(op.plan.risk, "admin_command")
                    self.assertEqual(op.plan.steps[0].command, args["command"])
                    conflict = await client.call_tool("system_prepare_command", dict(args, elevated=False))
                    self.assertTrue(conflict.isError)
                    launch.assert_not_called()
                    self.ops.decide(oid, op.digest, status != "denied")
                    self.jobs.wake.set()
                    async with asyncio.timeout(5):
                        while self.ops.get(oid).state in ("approved", "running"):
                            await asyncio.sleep(.02)
                    result = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    data = result.structuredContent["data"]
                    self.assertEqual(data["state"], state)
                    if status == "denied":
                        launch.assert_not_called()
                        continue
                    self.assertEqual(data["summary"]["status"], status)
                    if status == "exited":
                        self.assertEqual(data["output"]["stdout"], "Пример")
                        self.assertEqual(data["output"]["stderr"], "err")
                        self.assertEqual(data["output"]["exit_code"], 0)
                    repeated = await client.call_tool("system_prepare_command", args)
                    self.assertEqual(repeated.structuredContent["data"]["operation_id"], oid)
                    launch.assert_called_once()
                    self.assertEqual(launch.call_args.args[2], "admin")
                    self.access.set_grant(admin, False)
                    hidden = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    self.assertTrue(hidden.isError)
                    self.access.set_grant(admin, True)

    async def test_server_commands_require_one_local_decision_per_live_link(self):
        from uuid import uuid4
        from marvin.core.link import revision
        from marvin.desktop.catalogue import Catalogue
        from marvin.desktop.link import Link

        self.access.set_grant("system_command_admin", True)
        module = self.system.commands
        client = Catalogue(self.folder)
        client.gateway = self.gateway
        client.connected_mode = True
        invite = SimpleNamespace(device_id=str(uuid4()), client=SimpleNamespace(device_id=str(uuid4())),
                                 link_token="test")
        link = Link(None, invite, None, client.instance, self.gateway)
        link.session = str(uuid4())
        child = SimpleNamespace(poll=lambda: None)

        async def call(args, name="system_prepare_command"):
            request = dict(name=name, request_id=uuid4().hex, device_id=link.device, arguments=args,
                           revision=revision(await link.catalogue(), link.session))
            reply = await link.execute(request, lambda: True)
            self.assertFalse(reply["reply"]["isError"], reply)
            return reply["reply"]["structuredContent"]["data"]

        async def exchange(action, **kw):
            if action == "poll":
                first = await call(self.args)
                self.assertEqual(first["state"], "awaiting_approval")
                self.assertRegex(first["verification_code"], r"^[0-9]{6}$")
                oid = first["operation_id"]
                self.ops.decide(oid, self.ops.get(oid).digest, True, start_session=True, minutes=120)
                self.jobs.wake.set()
                active = module.session_state()
                self.assertTrue(active["via_server"])
                self.assertTrue(7195 <= active["seconds"] <= 7200)
                self.assertIsNone(module.screenshot_check(link.command_generation))
                follow = self.args | dict(idempotency_key="next", command="echo next")
                next_op = await call(follow)
                self.assertTrue(next_op["task_id"])
                self.assertEqual(self.ops.get(next_op["operation_id"]).plan.session_id, oid)
                async with asyncio.timeout(5):
                    while self.ops.get(next_op["operation_id"]).state in ("approved", "running"):
                        await asyncio.sleep(.02)
                result = await call(dict(operation_id=next_op["operation_id"]), "system_get_command_result")
                self.assertEqual(result["output"]["stdout"].strip(), "next")
                self.assertIsNone(self.gateway.command_generation())
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    module.read(oid, self.generation)
                admin = await call(self.args | dict(idempotency_key="admin", elevated=True))
                self.assertIsNone(admin.get("verification_code"))
                self.assertEqual(admin["state"], "awaiting_approval")
                client.connected_mode = False
                self.assertFalse(module._current(link.command_generation))
            return dict(devices=[], addressed=True)

        link.exchange = exchange
        await self.jobs.start()
        self.addAsyncCleanup(self.jobs.stop)
        with patch.object(client, "roster"), patch.object(link, "check", return_value=True):
            if os.name != "nt":
                self.enterContext(patch.object(command_windows, "run", return_value=CommandOutput(
                    status="exited", exit_code=0, stdout="next")))
            await client.link_session(link, child, None)
        self.assertIsNone(module.session)
        self.assertIsNone(module.server_link)
        self.assertNotEqual(link.command_generation, Link(None, invite, None, client.instance, self.gateway).command_generation)

    async def test_trusted_phone_same_link_only(self):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from marvin.core import phone_access
        from marvin.desktop.phone_review import Phone
        from uuid import uuid4

        commands = self.ops.providers["windows_command"]
        link = SimpleNamespace(share_profile=str(uuid4()),binding="x",command_generation="server:"+"9"*32,
                               measurement_generation=1,device=str(uuid4()),gateway=SimpleNamespace(commands=commands))
        commands.server_link = (link.command_generation,lambda:True)
        phone = Phone(self.ops.core)
        private = ec.generate_private_key(ec.SECP256R1())
        point = private.public_key().public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint).hex()
        key = phone_access.fingerprint(point)
        peer = dict(profile=link.share_profile,device=str(uuid4()),binding="y",point=point,pin=key,label="Phone")
        self.assertFalse(phone.exchange(link,dict(phones=[peer])))
        phone.trust(key,True)

        def reply(card,choice):
            signature = private.sign(card["choices"][choice].encode(),ec.ECDSA(hashes.SHA256()))
            decision = dict(choice=choice,signature=signature.hex(),target=link.device,ticket=card["ticket"])
            return phone.exchange(link,dict(phones=[peer], decision=decision))

        card = phone.exchange(link)["view"]
        self.assertTrue(reply(card,"open")["accepted"])
        self.assertGreater(commands.session.remaining(),7190)
        commands.stop_session()
        self.assertFalse(phone.exchange(link,dict(phones=[dict(peer,profile=str(uuid4()))])))
        self.assertFalse(phone.exchange(link,dict(phones=[dict(peer,binding="new")])))
        phone.exchange(link,dict(phones=[peer]))
        step = CommandStep.model_validate({k:v for k,v in self.args.items() if k != "idempotency_key"})
        op = commands.prepare(step,"phone-test",generation=link.command_generation)
        card = phone.exchange(link)["view"]
        self.assertEqual(card["operation"],op.operation_id)
        self.assertTrue(reply(card,"deny")["accepted"])
        self.assertEqual(self.ops.get(op.operation_id).state,"cancelled")
        self.access.set_grant("system_command_admin", True)
        admin = commands.prepare(step,"phone-admin",elevated=True,generation=link.command_generation)
        card = phone.exchange(link)["view"]
        self.assertEqual(set(card["choices"]),{"deny","once"})
        self.assertIn('"elevated":true',card["command"])
        self.assertTrue(reply(card,"once")["accepted"])
        self.assertEqual(self.ops.get(admin.operation_id).state,"approved")
        local = commands.prepare(step,"local-admin",elevated=True)
        self.assertNotIn("operation",phone.exchange(link)["view"])
        self.assertEqual(self.ops.get(local.operation_id).state,"awaiting_approval")
        phone.trust(key,False)
        self.assertFalse(phone.exchange(link))

    async def test_tunnel_session_over_http(self):
        module = self.system.commands
        self.access.set_grant("system_command_admin", True)
        with patch.object(command_windows, "run", return_value=CommandOutput(
                status="exited", exit_code=0, stdout="first", stderr="err")) as shell:
            async with self.client() as client, streamable_http_client(
                f"http://127.0.0.1:{self.port}/mcp"
            ) as (read, write, _), ClientSession(read, write) as other:
                await other.initialize()
                first = await client.call_tool("system_prepare_command", self.args)
                self.assertFalse(first.isError)
                self.assertNotIn("marvin.dev/command-session", first.meta or {})
                self.assertNotIn(self.tag, str(first))
                data = first.structuredContent["data"]
                oid = data["operation_id"]
                op = self.ops.get(oid)
                self.assertRegex(data["verification_code"], r"^[0-9]{6}$")
                self.assertEqual(data["verification_code"], op.plan.verification_code)
                self.assertIsNone(data["session_expires"])
                follow = dict(self.args, command="echo next", idempotency_key="next", use_session=True)
                before = await client.call_tool("system_prepare_command", follow)
                self.assertTrue(before.isError)
                self.ops.decide(oid, op.digest, True, start_session=True)
                self.jobs.wake.set()
                async with asyncio.timeout(5):
                    while self.ops.get(oid).state in ("approved", "running"):
                        await asyncio.sleep(.02)
                active = module.session_state()
                self.assertEqual(active["id"], oid)
                self.assertTrue(0 < active["seconds"] <= 600)
                replay = await client.call_tool("system_prepare_command", self.args)
                self.assertEqual(replay.structuredContent["data"]["operation_id"], oid)
                for meta in (None, {"openai/session": "same", "openai/subject": "same"},
                             {"marvin.dev/command-session": oid}, {"marvin.dev/command-session": self.generation}):
                    for request in (follow, self.args, dict(self.args, idempotency_key="foreign")):
                        rejected = await other.call_tool("system_prepare_command", request, meta=meta)
                        self.assertEqual(rejected.structuredContent["code"], "permission_denied")
                self.assertTrue((await other.call_tool("system_get_command_result", {"operation_id": oid})).isError)
                self.assertTrue((await client.call_tool("system_prepare_command",
                                                        dict(follow, elevated=True))).isError)
                shell.assert_called_once()
                second, repeat = await asyncio.gather(*(
                    client.call_tool("system_prepare_command", follow) for _ in range(2)))
                self.assertFalse(second.isError, second.content)
                result = second.structuredContent["data"]
                self.assertTrue(result["task_id"])
                self.assertEqual(result["task_id"], repeat.structuredContent["data"]["task_id"])
                self.assertIsNotNone(result["session_expires"])
                sid = result["operation_id"]
                self.assertEqual(self.ops.get(sid).plan.session_id, oid)
                async with asyncio.timeout(5):
                    while self.ops.get(sid).state in ("approved", "running"):
                        await asyncio.sleep(.02)
                reply = await client.call_tool("system_get_command_result", {"operation_id": sid})
                self.assertEqual(reply.structuredContent["data"]["output"]["stdout"], "first")
                self.assertEqual(shell.call_count, 2)
                self.assertFalse(self.tag in str(reply))
                self.assertFalse(self.tag in str(module.session_state()))
                for table in ("operations", "jobs", "operation_steps", "audit"):
                    rows = self.ops.core.run(lambda db: [tuple(r) for r in db.execute(f"SELECT * FROM {table}")])
                    self.assertFalse(self.tag in str(rows), table)
                events = self.ops.history(0, 100)["items"]
                self.assertIn("operation.session_started", {e["event"] for e in events})
                self.assertIn("operation.session_authorized", {e["event"] for e in events})
                from marvin.core.history import History
                page = History(self.ops.core).page(kind="command", query="NEXT")
                self.assertEqual([r["object_id"] for r in page["items"]], [sid])
                module.session_state(stop=oid)
                self.assertFalse(module.session_state())
                stale = await client.call_tool("system_prepare_command", dict(follow, idempotency_key="last"))
                self.assertTrue(stale.isError)
                self.assertEqual(shell.call_count, 2)

    async def test_automatic_followups_over_http(self):
        self.access.set_grant("system_command_admin", True)
        module = self.system.commands
        with patch.object(command_windows, "run", return_value=CommandOutput(
                status="exited", exit_code=0, stdout="ok")) as shell, patch.object(
                command_uac, "_exchange") as admin:
            async with self.client() as client:
                async def completed(oid):
                    async with asyncio.timeout(5):
                        while self.ops.get(oid).state in ("approved", "running"):
                            await asyncio.sleep(.02)
                    reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    result = reply.structuredContent["data"]
                    self.assertEqual(result["state"], "succeeded")
                    self.assertEqual(result["output"]["exit_code"], 0)
                    return result["session_expires"]

                prepare = "system_prepare_command"
                first = await client.call_tool(prepare, self.args)
                root = first.structuredContent["data"]["operation_id"]
                self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
                self.jobs.wake.set()
                deadline = await completed(root)
                self.assertIsNotNone(deadline)
                for key, kind, command, flags in (
                    ("ps", "powershell", "Get-Date", {}),
                    ("cmd", "cmd", "echo follow", {"use_session": True}),
                    ("ps2", "powershell", "Get-Location", {"use_session": False}),
                ):
                    args = dict(self.args, shell=kind, command=command, idempotency_key=key, **flags)
                    reply = await client.call_tool(prepare, args)
                    data = reply.structuredContent["data"]
                    self.assertTrue(data["task_id"], data["state"])
                    self.assertIsNone(data["verification_code"])
                    self.assertNotIn("marvin.dev/command-session", reply.meta or {})
                    oid = data["operation_id"]
                    self.assertEqual(self.ops.get(oid).plan.session_id, root)
                    self.assertEqual(await completed(oid), deadline)
                    retry = await client.call_tool(prepare, dict(args, use_session=True))
                    self.assertEqual(retry.structuredContent["data"]["task_id"], data["task_id"])
                self.assertEqual(shell.call_count, 4)

                async def requires_decision(key, **flags):
                    args = dict(self.args, idempotency_key=key, **flags)
                    reply = await client.call_tool(prepare, args)
                    data = reply.structuredContent["data"]
                    self.assertEqual(data["state"], "awaiting_approval")
                    self.assertIsNone(data["task_id"])
                    op = self.ops.get(data["operation_id"])
                    self.assertIsNone(op.plan.session_id)
                    self.ops.decide(op.plan.operation_id, op.digest, False)

                self.assertTrue((await client.call_tool(prepare, dict(self.args, use_session=None))).isError)
                await requires_decision("admin", elevated=True)
                with patch.object(type(module.session), "remaining", return_value=0):
                    await requires_decision("elapsed")
                module.stop_session()
                await requires_decision("stopped")
                admin.assert_not_called()
                self.assertEqual(shell.call_count, 4)

    async def test_session_only_through_current_managed_tunnel(self):
        prepare = "system_prepare_command"
        header = "X-Marvin-Transport"
        module = self.system.commands
        with patch.object(command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)) as shell:
            async with self.client() as first:
                async with self.connection({}) as direct:
                    op = await direct.call_tool(prepare, dict(self.args, idempotency_key="direct"))
                    data = op.structuredContent["data"]
                    self.assertIsNone(data["verification_code"])
                    self.assertIsNone(data["task_id"])
                    oid = data["operation_id"]
                    with self.assertRaises(ValueError):
                        self.ops.decide(oid, self.ops.get(oid).digest, True, start_session=True)
                    self.ops.decide(oid, self.ops.get(oid).digest, False)
                plan = await first.call_tool(prepare, self.args)
                root = plan.structuredContent["data"]["operation_id"]
                self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
                self.jobs.wake.set()
                for headers in ({header: "c"*64}, {header: self.generation},
                                [(header, self.tag), (header, self.tag)]):
                    async with self.connection(headers) as foreign:
                        denied = await foreign.call_tool(prepare, dict(self.args, idempotency_key="rejected"))
                        self.assertEqual(denied.structuredContent["code"], "permission_denied")
                async with self.connection({header: self.tag}) as same:
                    reply = await same.call_tool(prepare, dict(self.args, idempotency_key="shared"),
                                                 meta={"openai/session": "another-chat"})
                    oid = reply.structuredContent["data"]["operation_id"]
                    self.assertEqual(self.ops.get(oid).plan.session_id, root)
                    async with asyncio.timeout(5):
                        while self.ops.get(oid).state in ("approved", "running"):
                            await asyncio.sleep(.02)
                self.assertEqual(shell.call_count, 2)
                self.tunnel.transport_tag = "d"*64
                self.tunnel._command_generation = "e"*32
                async with self.connection({header: self.tunnel.transport_tag}) as replacement:
                    reply = await replacement.call_tool(prepare, dict(self.args, idempotency_key="fresh"))
                    self.assertEqual(reply.structuredContent["data"]["state"], "awaiting_approval")
                    self.assertIsNone(reply.structuredContent["data"]["task_id"])
                self.assertFalse(module.session_state())
                self.assertEqual(shell.call_count, 2)

    async def test_command_session_follows_verified_child_across_settings_saves(self):
        import base64
        from unittest.mock import AsyncMock, Mock
        from starlette.datastructures import Headers
        from marvin.core.config import Route, Settings, key_path, save
        from marvin.core.tunnel_client import Client, digest
        from marvin.runtime import Management

        # Exercise the real trial, reuse check, Tunnel.start/stop and Core decisions.
        # Replace only the executable, health endpoint and platform key store.
        tunnel = self.tunnel
        tunnel.child = None
        binary = self.folder / "client"
        binary.write_bytes(b"first")
        settings = Settings(tunnel_id="tunnel_first", client_path=str(binary), connect_at_start=True)
        save(tunnel.profile, settings)
        host = Management(tunnel.profile, Mock(started=True, accepting=True, should_exit=False), Mock(), tunnel, SimpleNamespace(modules={}), self.jobs)
        host.requests = Mock()
        host.setup = SimpleNamespace(probe=AsyncMock(return_value=True))
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        headers = []

        def spawn(args, env, profile):
            self.assertEqual(args[-2:], ["--control-plane.initial-poll-timeout", "1s"])
            name, value = env["MCP_EXTRA_HEADERS"].split(": ", 1)
            headers.append(Headers({name: value}))
            return SimpleNamespace(poll=lambda: None)

        def read_key(profile, tunnel_id, fallback, sealed=None):
            path = key_path(profile, tunnel_id)
            blob = sealed or (path.read_bytes() if path.exists() else b"")
            return "changed" if blob == b"new" else "saved"

        def resolve(*args):
            return Client(binary, "test", "test", digest(binary), initial_poll=True), []

        async def submit(settings, key=b""):
            cmd = SimpleNamespace(settings=settings, sealed_key=base64.b64encode(key).decode())
            await host.check_connection(cmd)
            self.assertEqual(host.trial_status, {"state": "succeeded"})
            self.assertFalse(tunnel.testing)
            self.assertTrue(tunnel.command_generation(headers[-1]))

        self.enterContext(patch("marvin.core.tunnel.resolve", resolve))
        self.enterContext(patch("marvin.core.tunnel.spawn", spawn))
        self.enterContext(patch("marvin.core.tunnel.terminate"))
        self.enterContext(patch("marvin.core.tunnel.read_key", read_key))
        self.enterContext(patch.object(tunnel, "prepare_profile", return_value=self.folder))
        self.enterContext(patch.object(tunnel, "status", return_value=dict(
            error=None, channel="connected", process="running", client_readiness="ready")))
        self.addAsyncCleanup(host.disconnect)
        await submit(settings)
        for case in ("key", "route", "recipient", "binary", "disconnect"):
            with self.subTest(change=case):
                previous = headers[-1]
                generation = tunnel.command_generation(previous)
                first = module.prepare(step, case, generation=generation)
                self.ops.decide(first.operation_id, self.ops.get(first.operation_id).digest, True, start_session=True)
                active = module.session
                count = len(headers)
                for same in ((b"", b"same") if case == "key" else (b"",)):
                    await submit(settings, same)
                    self.assertIn("reused", host.connection_timing)
                    self.assertEqual(len(headers), count)
                    self.assertIs(module.session, active)
                    self.assertEqual(tunnel.command_generation(previous), generation)
                follow = module.prepare(step, case + "-next", generation=tunnel.command_generation(previous))
                self.assertEqual(follow.session_expires, int(active.expires))
                self.assertTrue(follow.task_id)
                if case == "disconnect":
                    await host.disconnect()
                    self.assertIsNone(tunnel.command_generation(previous))
                    self.assertIsNone(tunnel.key_tag)
                else:
                    if case == "route":
                        settings = settings.model_copy(update={"route": Route(mode="http")})
                    elif case == "recipient":
                        settings = settings.model_copy(update={"tunnel_id": "tunnel_second"})
                    elif case == "binary":
                        binary.write_bytes(b"second")
                    await submit(settings, b"new" if case == "key" else b"")
                    self.assertEqual(len(headers), count + 1)
                    self.assertIsNone(tunnel.command_generation(previous))
                    self.assertNotEqual(tunnel.command_generation(headers[-1]), generation)
                self.assertFalse(tunnel.command_current(generation))
                self.assertIsNone(module.session)
                for oid in (first.operation_id, follow.operation_id):
                    self.assertEqual(self.ops.get(oid).state, "cancelled")
        host.windows.access.revoke_policy.assert_called_once()

    async def test_dead_tunnel_cannot_approve_or_run_queued_work(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        first = module.prepare(step, "start", generation=self.generation)
        root = first.operation_id
        plan = self.ops.get(root)
        with patch.object(self.tunnel, "testing", True), self.assertRaises(ValueError):
            self.ops.decide(root, plan.digest, True, start_session=True)
        self.ops.decide(root, plan.digest, True, start_session=True)
        follow = module.prepare(step, "next", generation=self.generation)
        self.tunnel.child.poll = lambda: 1
        with patch.object(command_windows, "run") as run:
            self.ops.execute(follow.task_id)
            run.assert_not_called()
        self.assertFalse(module.session_state())
        self.assertEqual(self.ops.get(root).state, "cancelled")
        self.assertEqual(self.ops.get(follow.operation_id).state, "cancelled")

    @unittest.skipUnless(os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client")
    async def test_session_through_managed_tunnel(self):
        from contextlib import ExitStack
        from tunnel_loopback import forward, command_for

        def command(key):
            return {"name": "system_prepare_command", "arguments": dict(self.args, idempotency_key=key)}

        # Only the hosted queue and shell are simulated. Each launch injects its own local header.
        with patch.object(command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)) as run:
            async with self.client() as other:
                for attempt in range(2):
                    with ExitStack() as stack:
                        queues = []
                        relay = forward(self.folder, self.port, "tools/call", command(f"start-{attempt}"),
                                        on_client=lambda t: setattr(self.system.probe.window, "tunnel", t),
                                        on_queue=queues.append)
                        _, _, replies = await asyncio.to_thread(stack.enter_context, relay)

                        async def result():
                            response = await asyncio.to_thread(replies.get, True, 20)
                            return response["resp_json"]["result"]["structuredContent"]["data"]

                        first = await result()
                        self.assertEqual(first["state"], "awaiting_approval")
                        self.assertIsNone(first["task_id"])
                        self.assertTrue(first["verification_code"])
                        if attempt:
                            self.assertFalse(self.system.commands.session_state())
                            self.assertEqual(run.call_count, 2)
                            break
                        root = first["operation_id"]
                        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
                        self.jobs.wake.set()
                        queues[0].put(command_for("tools/call", command("next")))
                        data = await result()
                        self.assertTrue(data["task_id"])
                        self.assertEqual(self.ops.get(data["operation_id"]).plan.session_id, root)
                        foreign = await other.call_tool("system_prepare_command", command("foreign")["arguments"])
                        self.assertEqual(foreign.structuredContent["code"], "permission_denied")
                        async with asyncio.timeout(5):
                            while self.ops.get(data["operation_id"]).state in ("approved", "running"):
                                await asyncio.sleep(.02)

    async def test_screenshot_revoked_during_final_permission_check(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        root = module.prepare(step, "capture", generation=self.generation).operation_id
        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
        publish = module.screenshot_check(self.generation)
        self.assertIsNotNone(publish)
        check = module.check

        def revoke(epoch):
            check(epoch)
            module.stop_session()

        with patch.object(module, "check", side_effect=revoke):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                publish()

    async def test_session_screenshots_over_http(self):
        import base64
        from datetime import UTC, datetime
        from unittest.mock import AsyncMock, Mock
        from marvin.desktop.service import DesktopCapture
        from marvin.desktop.contracts import Display, Inventory, Rect

        module = self.system.commands
        probe = self.gateway.probe
        panel = probe.window
        self.access.set_grant("desktop_capture", True)
        decisions = []

        def decide(grant, epoch, payload):
            self.assertEqual(grant, "desktop_capture")
            decisions.append(payload["session_approved"])
            return payload["session_approved"]  # Decline every manual prompt.

        panel.call = Mock(side_effect=decide)
        desktop = probe.desktop = DesktopCapture(panel, probe.check)
        # Portable System tests run independently of the Desktop test package.
        box = Rect(x=0, y=0, width=640, height=480)
        display = Display(display_id="a"*32, name="Test", primary=True, bounds=box, work_area=box,
                          dpi=96, orientation_degrees=0, active_window_display=True, revision="b"*32)
        desktop.inventory = AsyncMock(return_value=Inventory(displays=[display], windows=[]))
        frame = (b"synthetic pixels", [datetime.now(UTC)], {})
        desktop.acquire = AsyncMock(return_value=frame)
        self.gateway = create_server(probe, self.port, self.jobs, self.ops, self.registry)
        tool = "desktop_get_screenshot"
        args = {"target": {"kind": "primary"}}

        async def manual(peer):
            response = await peer.call_tool(tool, args, meta={"session_approved": True})
            self.assertTrue(response.isError)
            self.assertFalse(any(c.type == "image" for c in response.content))
            self.assertFalse(decisions[-1])

        with patch.object(command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)):
            async with self.client() as client, self.connection({}) as other:
                await manual(client)
                for mode in ("expire", "stop", "during"):
                    first = await client.call_tool("system_prepare_command", dict(self.args, idempotency_key=mode))
                    root = first.structuredContent["data"]["operation_id"]
                    self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
                    old = module.session
                    await manual(other)
                    spoof = await other.call_tool(tool, dict(args, session_approved=True))
                    self.assertEqual(spoof.structuredContent["code"], "invalid_argument")
                    self.assertTrue((await client.call_tool("desktop_list_windows", {})).isError)
                    self.access.set_grant("desktop_capture", False)
                    self.assertTrue((await client.call_tool(tool, args)).isError)
                    self.access.set_grant("desktop_capture", True)
                    module.extend_session(root, 0, 30)
                    with patch("marvin.system.commands.time", wraps=time) as clock:
                        clock.monotonic.return_value = old.deadline
                        response = await client.call_tool(tool, dict(args, response_format="with_metadata"))
                        self.assertFalse(response.isError, response.structuredContent)
                        self.assertTrue(decisions[-1])
                        self.assertEqual(base64.b64decode(response.content[-1].data), frame[0])
                        if mode == "expire":
                            clock.monotonic.return_value = module.session.deadline
                        elif mode == "stop":
                            module.stop_session()
                        else:
                            async def revoke(*args):
                                module.stop_session()
                                return frame
                            desktop.acquire.side_effect = revoke
                            result = await client.call_tool(tool, args)
                            self.assertTrue(result.isError)
                            self.assertFalse(any(c.type == "image" for c in result.content))
                            self.assertNotIn("metadata", desktop.recent[0])
                        await manual(client)
                        self.assertFalse(module.session_state())

    async def test_local_durations_and_expiry(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        for minutes in (10, 30, 60, 120):
            with self.subTest(minutes=minutes), patch("marvin.system.commands.time") as clock:
                clock.time.return_value = time.time()
                clock.monotonic.return_value = 100
                root = module.prepare(step, f"open-{minutes}", generation=self.generation).operation_id
                digest = self.ops.get(root).digest
                with self.assertRaisesRegex(ValueError, "invalid_argument"):
                    self.ops.decide(root, digest, True, start_session=True, minutes=121)
                self.assertIsNone(self.ops.get(root).task_id)
                self.ops.decide(root, digest, True, start_session=True, minutes=minutes)
                self.assertEqual(module.session_state()["seconds"], minutes * 60)
                self.assertEqual(module.session.expires, clock.time.return_value + minutes * 60)
                clock.monotonic.return_value += minutes * 60 - 1
                self.assertEqual(module.session_state()["seconds"], 1)
                clock.monotonic.return_value += 1
                with self.assertRaisesRegex(ValueError, "cancelled"):
                    module.extend_session(root, 0, 30)
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    module.prepare(step, f"late-{minutes}", generation=self.generation, require_session=True)
                self.assertFalse(module.session_state())
                self.assertEqual(self.ops.get(root).state, "cancelled")

    async def test_extension_preserves_running_and_queued_work(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        root = module.prepare(step, "start", generation=self.generation).operation_id
        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
        initial = module.session
        queued = module.prepare(step, "next", generation=self.generation, require_session=True)

        def running(step, check):
            check()
            module.extend_session(root, 0, 30)
            self.assertEqual(module.session.deadline, initial.deadline + 1800)
            self.assertEqual(module.session.expires, initial.expires + 1800)
            with patch("marvin.system.commands.time", wraps=time) as clock:
                clock.monotonic.return_value = initial.deadline
                check()
            return CommandOutput(status="exited", exit_code=0)

        with patch.object(command_windows, "run", side_effect=running) as run:
            self.ops.execute(self.ops.get(root).task_id)
            run.assert_called_once()
        self.assertEqual(self.ops.get(root).state, "succeeded")
        self.assertEqual(self.ops.get(queued.operation_id).state, "approved")
        self.assertEqual(self.ops.get(queued.operation_id).task_id, queued.task_id)
        module.session_state(stop=root)
        self.assertEqual(self.ops.get(queued.operation_id).state, "cancelled")
        with self.assertRaisesRegex(ValueError, "cancelled"):
            module.extend_session(root, 1, 120)

    async def test_extension_and_wall_expiry_over_http_without_panel_poll(self):
        module = self.system.commands
        prepare = "system_prepare_command"
        with patch.object(command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)):
            async with self.client() as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                self.assertNotIn("command_session_extend", tools)
                self.assertNotIn("minutes", tools[prepare].inputSchema["properties"])
                first = await client.call_tool(prepare, self.args)
                root = first.structuredContent["data"]["operation_id"]
                self.ops.decide(root, self.ops.get(root).digest, True, start_session=True, minutes=30)
                initial = module.session
                module.extend_session(root, 0, 60)
                renewed = module.session
                follow = dict(self.args, idempotency_key="follow", use_session=True)
                reply = await client.call_tool(prepare, follow, meta={"minutes": 120, "extend": True})
                self.assertEqual(reply.structuredContent["data"]["session_expires"], int(initial.expires) + 3600)
                self.assertIs(module.session, renewed)
                with patch("marvin.system.commands.time", wraps=time) as clock:
                    clock.time.return_value = renewed.expires
                    late = dict(follow, idempotency_key="late")
                    denied = await client.call_tool(prepare, late)
                    self.assertEqual(denied.structuredContent["code"], "permission_denied")
                    pending = await client.call_tool(prepare, dict(late, use_session=False))
                    data = pending.structuredContent["data"]
                    self.assertEqual(data["state"], "awaiting_approval")
                    self.assertIsNone(data["task_id"])
                    result = await client.call_tool("system_get_command_result", {"operation_id": root})
                    self.assertIsNone(result.structuredContent["data"]["session_expires"])
                    with self.assertRaisesRegex(ValueError, "cancelled"):
                        module.extend_session(root, 1, 10)
                    self.assertFalse(module.session_state())

    async def test_session_queue_and_restart(self):
        from marvin.system.commands import Commands

        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        first = module.prepare(step, "start", generation=self.generation)
        root = first.operation_id
        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
        module.extend_session(root, 0, 120)
        for i in range(15):
            follow = module.prepare(step, f"follow-{i}", generation=self.generation, require_session=True)
        with self.assertRaisesRegex(ValueError, "queue_full"):
            module.prepare(step, "overflow", generation=self.generation, require_session=True)
        retry = module.prepare(step, "follow-14", generation=self.generation, require_session=True)
        self.assertEqual(retry.task_id, follow.task_id)
        self.ops.core.run(lambda db: db.execute(
            "UPDATE operation_steps SET state='intent' WHERE operation_id=?", (follow.operation_id,)))
        restarted = Commands(self.system)
        self.ops.providers["windows_command"] = restarted
        self.jobs.recover_queue()
        self.assertFalse(restarted.session_state())
        with self.assertRaisesRegex(ValueError, "cancelled"):
            restarted.extend_session(root, 1, 10)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            restarted.prepare(step, "follow-14", generation=self.generation, require_session=True)
        with patch.object(command_windows, "run") as run:
            self.ops.execute(follow.task_id)
            run.assert_not_called()
        self.assertEqual(self.ops.get(follow.operation_id).state, "needs_review")

    async def test_session_requires_trusted_panel(self):
        from marvin.core.ipc import Decision, ExtendCommandSession, StopCommandSession
        from marvin.runtime import Management

        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        first = module.prepare(step, "panel", generation=self.generation)
        oid = first.operation_id
        panel = SimpleNamespace(is_alive=lambda: True, panel_token="a"*64)
        runtime = SimpleNamespace(windows=panel, jobs=self.jobs)
        decision = Decision(op="operation_decide", id=oid, digest=self.ops.get(oid).digest,
                            panel_token=panel.panel_token, allow=True, start_session=True)
        stop = StopCommandSession(op="command_session_stop", id=oid, panel_token=panel.panel_token)
        extension = ExtendCommandSession(op="command_session_extend", id=oid, panel_token=panel.panel_token,
                                         revision=0, minutes=120)
        for invalid in (0, 15, 121, "10", 10.0, True):
            with self.assertRaises(ValueError):
                ExtendCommandSession.model_validate(extension.model_dump() | {"minutes": invalid})
        for action in (decision, extension, stop):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await Management.dispatch(runtime, action.model_copy(update={"panel_token": "b"*64}))
            self.assertEqual(bool(module.session_state()), action is not decision)
            await Management.dispatch(runtime, action)
            if action is decision:
                opened = module.session
                self.assertTrue(0 < opened.remaining() <= 600)
            if action is extension:
                self.assertEqual(module.session.deadline, opened.deadline + 7200)
                with self.assertRaisesRegex(ValueError, "conflict"):
                    await Management.dispatch(runtime, extension)
                self.assertEqual(module.session_state()["revision"], 1)
                self.assertIn("operation.session_extended", {e["event"] for e in self.ops.history(0, 100)["items"]})
        self.assertFalse(module.session_state())
        self.assertEqual(self.ops.get(oid).state, "cancelled")

    async def test_session_denied_expired_and_revoked(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        for mode in ("once", "deny", "expire", "revoke", "stop"):
            first = module.prepare(step, mode, generation=self.generation)
            op = self.ops.get(first.operation_id)
            root = first.operation_id
            self.ops.decide(root, op.digest, mode != "deny", start_session=mode not in ("deny", "once"))
            if mode in ("once", "deny"):
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    module.prepare(step, mode + "-next", generation=self.generation, require_session=True)
                self.ops.cancel(root)
                continue
            self.access.set_grant("system_command_admin", True)
            admin = await self.prepare(idempotency_key=mode+"-admin", elevated=True)
            self.assertEqual(admin.state, "awaiting_approval")
            with self.assertRaises(ValueError):
                self.ops.decide(admin.plan.operation_id, admin.digest, True, start_session=True)
            self.ops.decide(admin.plan.operation_id, admin.digest, False)
            module.session_state(stop="0"*32)
            self.assertTrue(module.session_state())
            next_op = module.prepare(step, mode + "-next", generation=self.generation, require_session=True)
            self.assertIsNone(next_op.verification_code)
            if mode == "expire":
                with patch("marvin.system.commands.time.monotonic", return_value=module.session.deadline):
                    self.assertFalse(module.session_state())
            elif mode == "revoke":
                self.access.set_grant("system_command", False)
                self.access.set_grant("system_command", True)
                with self.assertRaises(ValueError):
                    module.extend_session(root, 0, 10)
                self.assertFalse(module.session_state())
            else:
                module.stop_session()
            self.assertFalse(module.session_state())
            self.assertEqual(self.ops.get(root).state, "cancelled")
            self.assertEqual(self.ops.get(next_op.operation_id).state, "cancelled")
            with patch.object(command_windows, "run") as run:
                self.ops.execute(next_op.task_id)
                run.assert_not_called()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                module.prepare(step, mode+"-later", generation=self.generation, require_session=True)

    async def test_server_mode_revokes_command_session(self):
        from unittest.mock import AsyncMock, Mock
        from marvin.runtime import Management

        manager = Management(self.folder, Mock(), SimpleNamespace(access=self.access), Mock(), None, self.jobs)
        manager.setup = SimpleNamespace(local_ready=True, probe=AsyncMock(return_value=True))
        manager.catalogue.path.mkdir(exist_ok=True)
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        first = module.prepare(step, "open", generation=self.generation)
        root = first.operation_id
        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
        follow = module.prepare(step, "queued", generation=self.generation, require_session=True)
        await manager.switch_mode(True)
        self.assertFalse(manager.setup.local_ready)
        manager.tunnel.stop.assert_called_once()
        self.assertIsNone(module.session)
        for oid in (root, follow.operation_id):
            self.assertEqual(self.ops.get(oid).state, "cancelled")
        await manager.switch_mode(False)
        manager.setup.probe.assert_awaited_once()
        self.assertTrue(manager.setup.local_ready)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            module.prepare(step, "after-return", generation=self.generation, require_session=True)

    async def test_running_session_expires_without_panel_poll(self):
        module = self.system.commands
        step = CommandStep(**{k: v for k, v in self.args.items() if k != "idempotency_key"})
        first = module.prepare(step, "open", generation=self.generation)
        root = first.operation_id
        self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
        follow = module.prepare(step, "queued", generation=self.generation, require_session=True)

        def running(step, check):
            check()
            with patch.object(type(module.session), "remaining", return_value=0):
                check()
            self.fail("expired session still authorized")

        with patch.object(command_windows, "run", side_effect=running) as run:
            self.ops.execute(self.ops.get(root).task_id)
            with patch.object(type(module.session), "remaining", return_value=0):
                self.ops.execute(follow.task_id)
                self.assertFalse(module.session_state())
            run.assert_called_once()
        for oid in (root, follow.operation_id):
            self.assertEqual(self.ops.get(oid).state, "cancelled")

    async def test_admin_revoked_and_ordinary_routing(self):
        self.access.set_grant("system_command_admin", True)
        op = await self.prepare(elevated=True)
        self.ops.decide(op.plan.operation_id, op.digest, True)
        self.access.set_grant("system_command_admin", False)
        self.access.set_grant("system_command_admin", True)
        with patch.object(command_uac, "_exchange") as launch:
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
            launch.assert_not_called()
        self.assertEqual(self.ops.get(op.plan.operation_id).error, "permission_denied")
        ordinary = await self.prepare(idempotency_key="limited")
        with patch.object(command_uac, "_admin", return_value=True), patch.object(
                command_uac, "_exchange") as launch, patch.object(command_windows, "run") as direct:
            for plan in (ordinary.plan, op.plan):
                with self.assertRaises(PermissionError):
                    command_uac.dispatch(plan, lambda: None)
            launch.assert_not_called()
            direct.assert_not_called()

    async def test_elevated_parent_cannot_retry_ordinary_denial_as_admin(self):
        # #213: an elevated runtime must refuse before either execution path, even with both grants.
        self.access.set_grant("system_command_admin", True)
        op = await self.prepare()
        oid = op.plan.operation_id
        self.ops.decide(oid, op.digest, True)
        task = self.ops.get(oid).task_id
        with patch.object(command_uac, "_admin", return_value=True), patch.object(
            command_uac, "_exchange",
        ) as worker, patch.object(command_windows, "run") as direct:
            self.ops.execute(task)
            repeated = await self.prepare()
            self.assertEqual((repeated.plan.operation_id, repeated.task_id), (oid, task))
            self.ops.execute(task)
            worker.assert_not_called()
            direct.assert_not_called()
        result = self.system.commands.read(oid)
        self.assertEqual((result.state, result.error), ("cancelled", "permission_denied"))
        self.assertIsNone(result.summary.exit_code)
        self.assertFalse(repeated.plan.elevation)

    async def test_grants_validation_and_recovery(self):
        for grant in GRANTS:
            self.access.set_grant(grant, False)
            reply = await self.gateway.call_tool("system_prepare_command", self.args)
            self.assertTrue(reply.isError)
            self.access.set_grant(grant, True)
        for params in ({"elevated": True}, {"elevated": "true"}, {"cwd": ".."}, {"command": "echo\u202etest"},
                       {"timeout": 121}, {"command": "\x00"}, {"shell":"bash"}):
            reply = await self.gateway.call_tool("system_prepare_command", self.args | params)
            self.assertTrue(reply.isError)
        op = await self.prepare()
        for change in ({"timeout": 1}, {"shell": "powershell"}, {"command": "echo changed"}):
            reply = await self.gateway.call_tool("system_prepare_command", self.args | change)
            self.assertTrue(reply.isError)
        self.ops.decide(op.plan.operation_id, op.digest, True)
        task = self.ops.get(op.plan.operation_id).task_id
        self.ops.core.run(lambda db: db.execute("UPDATE operation_steps SET state='intent'"))
        with patch.object(command_windows, "run") as run:
            self.jobs.recover_queue()
            self.ops.execute(task)
            self.assertEqual((await self.prepare()).state, "needs_review")
            run.assert_not_called()

    async def test_guard_rejects_changed_approval_and_revocation(self):
        for key in ("changed", "revoked"):
            op = await self.prepare(idempotency_key=key)
            oid = op.plan.operation_id
            self.ops.decide(oid, op.digest, True)

            def interrupted(step, check):
                check()
                if key == "changed":
                    self.ops.core.run(lambda db: db.execute(
                        "UPDATE operations SET manifest=manifest || ' ' WHERE id=?", (oid,)))
                else:
                    self.access.set_grant("system_command", False)
                    self.access.set_grant("system_command", True)
                check()
                self.fail("stale admission accepted")

            with patch.object(command_windows, "run", side_effect=interrupted) as run:
                self.ops.execute(self.ops.get(oid).task_id)
                run.assert_called_once()
            error = self.ops.core.run(lambda db: db.execute(
                "SELECT error FROM operations WHERE id=?", (oid,)).fetchone()[0])
            self.assertEqual(error, "conflict" if key == "changed" else "permission_denied")

    async def test_expiry_retains_only_summary_and_audit(self):
        op = await self.prepare()
        oid = op.plan.operation_id
        self.ops.decide(oid, op.digest, True)
        with patch.object(command_windows, "run", return_value=CommandOutput(
                status="exited", exit_code=0, stdout="transient-output")):
            self.ops.execute(self.ops.get(oid).task_id)
        provider = self.system.commands
        self.assertEqual(provider.read(oid).output.stdout, "transient-output")
        with patch("marvin.system.commands.time.monotonic", return_value=float("inf")):
            expired = provider.read(oid)
        self.assertTrue(expired.output_expired)
        self.assertIsNone(expired.output)
        self.assertEqual((expired.state, expired.summary.exit_code), ("succeeded", 0))
        events = [e["event"] for e in self.ops.history(0, 100)["items"] if e["object_id"] == oid]
        self.assertEqual(events, ["operation.prepared", "operation.approved", "operation.running",
                                  "step.0.intent", "command.exited", "operation.succeeded"])

    async def test_native_exception_does_not_strand_worker_or_replay(self):
        op = await self.prepare()
        oid = op.plan.operation_id
        self.ops.decide(oid, op.digest, True)
        task = self.ops.get(oid).task_id
        with patch.object(command_windows, "run", side_effect=TypeError("native failure")) as run:
            self.ops.execute(task)
            self.assertEqual((await self.prepare()).state, "needs_review")
            self.ops.execute(task)
            run.assert_called_once()
        self.assertEqual(self.jobs.get(task)["state"], "interrupted")

    async def test_revoked_before_start(self):
        op = await self.prepare()
        self.ops.decide(op.plan.operation_id, op.digest, True)
        self.access.set_grant("jobs", False)
        self.access.set_grant("jobs", True)
        with patch.object(command_windows, "run") as run:
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
            run.assert_not_called()
        self.assertEqual(self.ops.get(op.plan.operation_id).error, "permission_denied")

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
    async def test_native_session_tree_stop(self):
        import psutil
        import win32api
        import win32con
        import win32event
        import win32process

        async def completed(oid):
            async with asyncio.timeout(25):
                while self.ops.get(oid).state in ("approved", "running"):
                    await asyncio.sleep(.05)
            reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
            return reply.structuredContent["data"]

        async with self.client() as client:
            first = await client.call_tool("system_prepare_command", self.args)
            root = first.structuredContent["data"]["operation_id"]
            self.ops.decide(root, self.ops.get(root).digest, True, start_session=True)
            self.jobs.wake.set()
            self.assertEqual((await completed(root))["state"], "succeeded")
            args = dict(self.args, timeout=20, idempotency_key="ps", shell="powershell",
                        command="[Console]::Write('ok'); [Console]::Error.Write('err')")
            second = await client.call_tool("system_prepare_command", args)
            self.assertTrue(second.structuredContent["data"]["task_id"])
            data = await completed(second.structuredContent["data"]["operation_id"])
            out = data["output"]
            self.assertEqual((out["stdout"], out["stderr"], out["exit_code"]), ("ok", "err", 0))
            child_pid = self.folder / "child.pid"
            command = ('powershell.exe -NoProfile -NonInteractive -Command '
                       '"[IO.File]::WriteAllText((Join-Path $pwd child.pid),[string]$PID); Start-Sleep 30"')
            third = await client.call_tool("system_prepare_command", dict(
                self.args, use_session=True, timeout=25, idempotency_key="tree", command=command))
            oid = third.structuredContent["data"]["operation_id"]
            async with asyncio.timeout(20):
                while not child_pid.exists() or not child_pid.stat().st_size:
                    self.assertIn(self.ops.get(oid).state, ("approved", "running"))
                    await asyncio.sleep(.05)
            child = psutil.Process(int(child_pid.read_text(encoding="utf-8-sig")))
            # Check this PowerShell process at the instant revocation is reported.
            handle = win32api.OpenProcess(
                win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, child.pid
            )
            self.addCleanup(handle.Close)
            self.assertTrue(child.is_running())
            self.assertEqual(win32event.WaitForSingleObject(handle, 0), win32event.WAIT_TIMEOUT)
            await asyncio.to_thread(self.system.commands.extend_session, root, 0, 30)
            extended = await client.call_tool("system_get_command_result", {"operation_id": oid})
            current = extended.structuredContent["data"]
            self.assertEqual(current["state"], "running")
            self.assertEqual(current["session_expires"], third.structuredContent["data"]["session_expires"] + 1800)
            self.assertEqual(win32event.WaitForSingleObject(handle, 0), win32event.WAIT_TIMEOUT)
            await asyncio.to_thread(self.system.commands.stop_session)
            result = await completed(oid)
            self.assertEqual(result["state"], "cancelled")
            self.assertEqual(result["output"]["status"], "cancelled")
            self.assertIsNone(result["output"]["exit_code"])
            self.assertEqual(win32event.WaitForSingleObject(handle, 0), win32event.WAIT_OBJECT_0)
            self.assertEqual(win32process.GetExitCodeProcess(handle), 1)
            self.assertFalse(child.is_running())

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
    async def test_native_shells_and_stop(self):
        import psutil
        import win32api
        import win32con
        import win32event
        import win32process

        child_pid = self.folder / "child.pid"
        child_command = ('powershell.exe -NoProfile -NonInteractive -Command '
                         '"[IO.File]::WriteAllText((Join-Path $pwd child.pid),[string]$PID); Start-Sleep 30"')
        async with self.client() as client:
            for key, shell, command, timeout in (
                ("cmd", "cmd", "echo hello & echo problem 1>&2 & exit /b 7", 10),
                ("ps", "powershell", "[Console]::Write('Привет'); [Console]::Error.Write('err'); exit 5", 20),
                ("limit", "powershell", "[Console]::Write('o'*100000); [Console]::Error.Write('e'*100000)", 20),
                ("timeout", "cmd", "ping.exe -n 20 127.0.0.1", 1),
                ("cancel", "cmd", child_command, 20),
            ):
                args = dict(self.args, shell=shell, command=command, timeout=timeout, idempotency_key=key)
                reply = await client.call_tool("system_prepare_command", args)
                self.assertFalse(reply.isError, reply)
                oid = reply.structuredContent["data"]["operation_id"]
                self.ops.decide(oid, self.ops.get(oid).digest, True)
                self.jobs.wake.set()
                if key == "cancel":
                    async with asyncio.timeout(15):
                        while not child_pid.exists() or not child_pid.stat().st_size:
                            if self.ops.get(oid).state not in ("approved", "running"):
                                self.fail(self.system.commands.read(oid, self.generation))
                            await asyncio.sleep(.05)
                    child = psutil.Process(int(child_pid.read_text(encoding="utf-8-sig")))
                    # Pin this specific PowerShell across cancellation, independent
                    # of subsequent PID reuse or the state of the parent shell.
                    child_handle = win32api.OpenProcess(
                        win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, child.pid
                    )
                    self.addCleanup(child_handle.Close)
                    self.assertTrue(child.is_running())
                    self.assertEqual(win32event.WaitForSingleObject(child_handle, 0), win32event.WAIT_TIMEOUT)
                    cancel = await client.call_tool("operations_cancel", {"operation_id": oid})
                    self.assertFalse(cancel.isError, cancel)
                async with asyncio.timeout(30):
                    while self.ops.get(oid).state in ("approved", "running"):
                        if self.jobs.worker.done():
                            self.jobs.worker.result()
                            self.fail("worker stopped before completing " + key)
                        await asyncio.sleep(.05)
                reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
                data = reply.structuredContent["data"]
                output = data["output"]
                self.assertIsNotNone(output, data)
                if key == "limit":
                    for stream in ("stdout", "stderr"):
                        self.assertTrue(output[stream + "_truncated"])
                        self.assertEqual(len(output[stream]), command_windows.LIMIT)
                elif key in ("cmd", "ps"):
                    self.assertEqual(output["exit_code"], 7 if key == "cmd" else 5)
                    self.assertIn("hello" if key == "cmd" else "Привет", output["stdout"])
                    self.assertIn("problem" if key == "cmd" else "err", output["stderr"])
                else:
                    self.assertEqual(output["status"], "timeout" if key == "timeout" else "cancelled")
                    self.assertIsNone(output["exit_code"])
                    if key == "cancel":
                        self.assertEqual(win32event.WaitForSingleObject(child_handle, 0), win32event.WAIT_OBJECT_0)
                        self.assertEqual(win32process.GetExitCodeProcess(child_handle), 1)
                        self.assertFalse(child.is_running())


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
class NativeCommandFailures(unittest.TestCase):
    @unittest.skipUnless(sys.prefix == sys.base_prefix, "packaged interpreter")
    def test_ordinary_worker_on_disposable_account(self):
        from marvin.core.command_plan import CommandPlan

        step = CommandStep(shell="cmd", command="echo limited", cwd=tempfile.gettempdir(), timeout=10)
        plan = CommandPlan(operation_id="d"*32, profile="f"*64, steps=(step,), expires=int(time.time())+60)
        result = command_uac.dispatch(plan, lambda: None)
        self.assertEqual(result.status, "exited", result)
        self.assertEqual(result.stdout.strip(), "limited")

    def test_unconfirmed_process_exit_never_reports_cancellation(self):
        import win32event
        import win32job

        step = CommandStep(shell="cmd", command="ping.exe -n 30 127.0.0.1", cwd=tempfile.gettempdir(), timeout=10)
        wait = win32event.WaitForSingleObject
        terminate = win32job.TerminateJobObject
        for failure in ("unsignalled", "late_child", "snapshot"):
            with self.subTest(failure=failure):
                query = win32job.QueryInformationJobObject

                def snapshot(job, kind):
                    if failure == "snapshot" and kind == win32job.JobObjectBasicProcessIdList:
                        raise OSError("cannot inspect job")
                    info = query(job, kind)
                    if failure == "late_child" and kind == win32job.JobObjectBasicAccountingInformation and stop.called:
                        info["TotalProcesses"] += 1
                    return info

                def observe(handle, timeout):
                    if failure == "unsignalled" and stop.called:
                        return win32event.WAIT_TIMEOUT
                    return wait(handle, timeout)

                with patch.object(win32job, "TerminateJobObject", wraps=terminate) as stop, \
                     patch.object(win32job, "QueryInformationJobObject", snapshot), \
                     patch.object(win32event, "WaitForSingleObject", observe):
                    # Cancel at the first monitor check, after ResumeThread.
                    checks = iter((None, None, ValueError("cancelled")))
                    result = command_windows.run(step, unittest.mock.Mock(side_effect=checks))
                    stop.assert_called_once()
                self.assertEqual(result.status, "termination_unverified", result)
                self.assertIsNone(result.exit_code)

    def test_resume_boundary_and_tree_cleanup(self):
        import gc
        import psutil

        owner = psutil.Process()
        step = CommandStep(shell="cmd", cwd=tempfile.gettempdir(), command="exit /b 0", timeout=10)
        self.assertEqual(command_windows.run(step, lambda: None).exit_code, 0)
        step = step.model_copy(update={"command": "ping.exe -n 30 127.0.0.1"})
        for phase in ("before", "after", "monitor"):
            with self.subTest(phase=phase):
                # Compare at equal lifetimes: psutil observers, injected exception
                # tracebacks and mocks must not contribute to the final count.
                gc.collect()
                initial = owner.num_handles()
                handles = self.exercise_failure(step, phase)
                gc.collect()
                final = owner.num_handles()
                self.assertEqual(len(set(handles)), 8)
                for handle in handles:
                    with self.assertRaises(OSError, msg=f"still open: {handle}") as failure:
                        os.get_handle_inheritable(handle)
                    self.assertEqual(failure.exception.winerror, 6)  # ERROR_INVALID_HANDLE
                self.assertLessEqual(final, initial)

    def exercise_failure(self, step, phase):
        import _winapi
        import psutil
        import pywintypes
        import win32job
        import win32process

        processes, handles = [], []
        thread = None
        error = pywintypes.error(5, phase, "injected")
        create, close, suspend = _winapi.CreateProcess, _winapi.CloseHandle, command_windows._suspended

        def capture(*args):
            result = create(*args)
            handles.extend(args[-1].lpAttributeList["handle_list"])
            processes.append(psutil.Process(result[2]))
            return result

        def suspended(*args):
            nonlocal thread
            result = suspend(*args)
            job, process, thread, pipes, _ = result
            handles.extend((job, process, thread, *pipes))
            return result

        def close_thread(handle):
            close(handle)
            if handle == thread:
                raise error

        def fail_monitor(*args):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                children = processes[0].children(recursive=True)
                # The console host can appear first or alongside ping.
                if any(child.name().lower() == "ping.exe" for child in children):
                    processes.extend(children)
                    break
                time.sleep(.02)
            raise error

        with patch.object(_winapi, "CreateProcess", capture), patch.object(command_windows, "_suspended", suspended):
            if phase == "before":
                with patch.object(win32process, "ResumeThread", side_effect=error):
                    with self.assertRaisesRegex(OSError, "launch_failed"):
                        command_windows.run(step, lambda: None)
            else:
                if phase == "after":
                    inject = patch.object(_winapi, "CloseHandle", close_thread)
                else:
                    inject = patch.object(command_windows, "_drain", fail_monitor)
                with inject, patch.object(win32job, "TerminateJobObject", wraps=win32job.TerminateJobObject) as stop:
                    result = command_windows.run(step, lambda: None)
                self.assertEqual(result.status, "needs_review")
                self.assertIsNone(result.exit_code)
                stop.assert_called_once()
        self.assertFalse(psutil.wait_procs(processes, timeout=3)[1])
        if phase == "monitor":
            self.assertGreater(len(processes), 1, "ping.exe never started")
        return handles


class CommandChannelTests(unittest.TestCase):
    def setUp(self):
        from marvin.core.command_plan import CommandPlan
        from marvin.core.operations import canonical, sha

        self.plan = CommandPlan(operation_id="a"*32, profile="b"*64, expires=int(time.time())+60,
                                elevation=True, risk="admin_command",
                                steps=(CommandStep(shell="cmd", command="echo approved", cwd="C:\\", timeout=2),))
        text = canonical(self.plan.model_dump(mode="json"))
        self.digest, self.wire = sha(text), text.encode()

    def test_exact_plan_and_revocation_across_pipe(self):
        from concurrent.futures import ThreadPoolExecutor
        from multiprocessing import Pipe

        for revoke in (False, True):
            checks = []
            def authorize():
                checks.append(True)
                if revoke and len(checks) > 1:
                    raise ValueError("permission_denied")

            parent, child = Pipe()
            with parent, child, ThreadPoolExecutor(1) as pool, patch.object(
                    command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)) as run:
                worker = pool.submit(command_uac._worker, child, "admin", self.digest)
                result = command_uac._serve(parent, self.wire, authorize, self.plan.expires)
                worker.result(timeout=5)
                if revoke:
                    self.assertEqual(result.status, "permission_denied")
                    run.assert_not_called()
                else:
                    self.assertEqual(result.status, "exited")
                    self.assertEqual(run.call_args.args[0], self.plan.steps[0])
                    self.assertTrue(run.call_args.kwargs["elevated"])

    def test_consent_after_expiry_cannot_deliver_plan(self):
        def pending(plan, check, mode):
            self.assertEqual(mode, "admin")
            check()
            with patch.object(command_uac.time, "time", return_value=plan.expires):
                check()
            self.fail("expired consent accepted")

        with patch.object(command_uac, "_admin", return_value=False), patch.object(
                command_uac, "_exchange", pending), self.assertRaisesRegex(ValueError, "expired_plan"):
            command_uac.dispatch(self.plan, lambda: None)

    def test_substitution_and_lost_result(self):
        from unittest.mock import Mock
        pipe = Mock()
        pipe.recv_bytes.return_value = self.wire.replace(b"approved", b"changed")
        with patch.object(command_windows, "run") as run, self.assertRaises(PermissionError):
            command_uac._worker(pipe, "admin", self.digest)
        run.assert_not_called()
        pipe.recv_bytes.side_effect = [b"R", EOFError()]
        result = command_uac._serve(pipe, self.wire, lambda: None, self.plan.expires)
        self.assertEqual(result.status, "needs_review")
        self.assertIsNone(result.exit_code)
