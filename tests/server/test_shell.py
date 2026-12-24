"""Actual Gateway, owner forms, Core, Jobs and /bin/sh. Only PID 1 and cgroup are simulated."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import os
import re
import secrets
import socket
import time
import unittest
from unittest.mock import patch

import httpx

from marvin.server import shell, shell_worker
from marvin.server.n8n.owner import ADMIN, Owner, derive
import test_transport

RUN = "marvin_server_run_command"
GET = "marvin_server_get_operation"
CANCEL = "marvin_server_cancel_operation"
ORIGIN = "https://owner.test"


class ShellFixture(unittest.IsolatedAsyncioTestCase):
    unified = False
    peer = test_transport.TransportTests.peer

    async def asyncSetUp(self):
        await test_transport.TransportTests.asyncSetUp(self)
        directory = self.profile.parent / "admin"
        directory.mkdir(mode=0o700)
        self.keyfile = directory / "admin-route"
        key = secrets.token_hex(32)
        self.keyfile.write_text(key)
        self.keyfile.chmod(0o600)
        self.shell = self.app.enable_shell() if self.unified else self.app.enable_admin(directory)
        await self.enterAsyncContext(self.core.registry.provider(self.shell))
        self.admin_key = key
        salt = os.urandom(16)
        self.owner = Owner(None, ORIGIN, None, salt + derive("test", salt), self.shell)
        self.browser = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.owner), base_url=ORIGIN, headers={"Origin": ORIGIN}))
        self.assertEqual((await self.browser.post(ADMIN, data={"secret": "test"})).status_code, 303)
        self.worker(directory / "test.sock", shell_worker, "SOCKET")

    def worker(self, filename, module, endpoint, group="/test"):
        directory = filename.parent
        path = str(filename)
        self.enterContext(patch.object(shell, endpoint, path))
        self.enterContext(patch.object(shell, "group_events", return_value=directory / "missing"))
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen()
        listener.setblocking(False)

        async def serve(conn):
            with conn:
                try:
                    await asyncio.to_thread(module.serve, conn, group)
                except OSError:
                    pass

        async def worker():
            # Match systemd Accept=yes: an owner may authorize a session while
            # another worker holds the one-time challenge for the first script.
            async with asyncio.TaskGroup() as workers:
                while True:
                    conn, _ = await asyncio.get_running_loop().sock_accept(listener)
                    workers.create_task(serve(conn))

        task = asyncio.create_task(worker())
        self.addAsyncCleanup(self.stop_worker, task)

    @asynccontextmanager
    async def clients(self):
        async with self.peer() as self.normal:
            self.auth = {test_transport.ORIGIN: self.admin_key}
            async with self.peer() as self.admin:
                yield

    async def stop_worker(self, task):
        self.shell.close()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def form(self, choice, minutes=60):
        page = await self.browser.get(ADMIN)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertIn('value="15" selected' if self.unified else 'value="60" selected', page.text)
        data = dict(choice=choice, minutes=str(minutes),
                    challenge=re.search('name="challenge" value="([^"]+)"', page.text)[1])
        reply = await self.browser.post(ADMIN, data=data)
        self.assertEqual(reply.status_code, 200 if choice == "logout" else 303, reply.text)
        return data

    async def call(self, name, **args):
        if self.unified and name in (GET, CANCEL):
            name = name.replace("_operation", "_shell_operation")
        reply = await self.admin.call_tool(name, args)
        self.assertFalse(reply.isError, reply.structuredContent)
        return reply.structuredContent["data"]

    def command(self, command, key="one", timeout=10):
        return dict(command=command, cwd=str(self.profile.parent), idempotency_key=key, timeout_seconds=timeout)

    async def wait(self, receipt, running=False):
        async with asyncio.timeout(6):
            while True:
                item = await self.call(GET, operation_id=receipt["operation_id"])
                if item["state"] not in ("approved", "running") or (running and item["state"] == "running"):
                    return item
                await asyncio.sleep(0.02)


class ShellTests(ShellFixture):
    async def test_route_browser_and_session_lifecycle(self):
        async with self.clients():
            self.assertFalse((await self.admin.list_tools()).tools)
            for duration in (15, 30, 60, 120):
                data = await self.form("open", duration)
                self.assertAlmostEqual(self.shell.deadline - time.monotonic(), duration * 60, delta=2)
                self.assertEqual((await self.browser.post(ADMIN, data=data)).status_code, 403)
                self.assertEqual({t.name for t in (await self.admin.list_tools()).tools}, {RUN, GET, CANCEL})
                self.assertFalse((await self.normal.list_tools()).tools)
                self.assertTrue((await self.normal.call_tool(RUN, self.command("true"))).isError)
                original = self.shell.session
                await self.form("extend", 120)
                self.assertEqual(self.shell.session, original)
                self.assertAlmostEqual(self.shell.deadline - time.monotonic(), 7200, delta=2)
                self.assertEqual((await self.browser.post(ADMIN, data=data,
                                 headers={"Origin": "https://wrong.test"})).status_code, 403)
                await self.form("close")
                self.assertTrue((await self.admin.call_tool(RUN, self.command("true"))).isError)
            await self.form("open")
            self.shell.deadline = time.monotonic() - 1
            self.shell.expire()
            self.assertTrue((await self.admin.call_tool(RUN, self.command("true"))).isError)
            self.assertIsNone(self.shell.session)

    async def test_streams_status_replay_and_no_durable_command(self):
        async with self.clients():
            await self.form("open")
            args = self.command("pwd; printf 'temporary-marker'; printf err >&2; exit 7")
            first = await self.call(RUN, **args)
            done = await self.wait(first)
            self.assertEqual((done["state"], done["job_state"], done["exit_code"]), ("failed", "failed", 7))
            self.assertEqual(done["stdout"], str(self.profile.parent) + "\ntemporary-marker")
            self.assertEqual(done["stderr"], "err")
            self.assertEqual((await self.call(RUN, **args))["job_id"], first["job_id"])
            self.assertTrue((await self.admin.call_tool(RUN, args | {"command": "true"})).isError)
            for path in self.profile.glob("core.sqlite*"):
                self.assertNotIn(b"temporary-marker", path.read_bytes())
            lookup = dict(operation_id=first["operation_id"])
            self.assertTrue((await self.normal.call_tool(GET, lookup)).isError)
            await self.form("close")
            await self.form("open")
            previous = await self.call(GET, **lookup)
            self.assertTrue(previous["output_expired"])
            self.assertIsNone(previous["stdout"])
            self.assertEqual(previous["exit_code"], 7)

    async def test_nonblocking_read_and_cancel_tree(self):
        async with self.clients():
            await self.form("open")
            ready = await self.wait(await self.call(RUN, **self.command("printf ready")))
            active = await self.call(RUN, **self.command("sleep 30 & echo $! > child; wait", "second", 40))
            path = self.profile.parent / "child"
            async with asyncio.timeout(4):
                while not path.exists() or not path.read_text():
                    await asyncio.sleep(0.01)
            child = int(path.read_text())
            async with asyncio.timeout(2):
                self.assertEqual((await self.wait(active, running=True))["job_state"], "running")
                self.assertEqual((await self.wait(ready))["stdout"], "ready")
                queued = await self.call(RUN, **self.command("touch unexpected", "third"))
                self.assertEqual(queued["job_state"], "queued")
                await self.call(CANCEL, operation_id=queued["operation_id"])
                await self.call(CANCEL, operation_id=active["operation_id"])
            self.assertEqual((await self.wait(active))["state"], "cancelled")
            self.assertEqual((await self.wait(queued))["state"], "cancelled")
            self.assertFalse((self.profile.parent / "unexpected").exists())
            stat = Path(f"/proc/{child}/stat")
            try:
                self.assertEqual(stat.read_text().split()[2], "Z")
            except FileNotFoundError:
                pass  # Already reaped by PID 1.

    async def test_bounded_streams_timeout_revoke(self):
        async with self.clients():
            await self.form("open")
            args = self.command("head -c 90000 /dev/zero; head -c 80000 /dev/zero >&2")
            done = await self.wait(await self.call(RUN, **args))
            for stream in ("stdout", "stderr"):
                self.assertTrue(done[stream + "_truncated"])
                self.assertEqual(len(done[stream]), 32768)
            timed = await self.wait(await self.call(RUN, **self.command("sleep 30", "timeout", 1)))
            self.assertEqual(timed["error"], "timeout")
            active = await self.call(RUN, **self.command("sleep 30", "close", 40))
            await self.wait(active, running=True)
            await self.form("close")
            async with asyncio.timeout(4):
                while self.core.jobs.get(active["job_id"])["state"] == "running":
                    await asyncio.sleep(0.02)
            self.assertEqual(self.core.jobs.get(active["job_id"])["state"], "cancelled")
            self.assertFalse(self.shell.outputs)

    async def test_revoking_route_stops_command_without_another_request(self):
        async with self.clients():
            await self.form("open")
            active = await self.call(RUN, **self.command("touch started; sleep 30", timeout=40))
            async with asyncio.timeout(5):
                while not (self.profile.parent / "started").exists():
                    await asyncio.sleep(0.02)
                self.keyfile.write_text(secrets.token_hex(32))
                while self.core.jobs.get(active["job_id"])["state"] == "running":
                    await asyncio.sleep(0.02)
            self.assertIsNone(self.shell.session)
            self.assertEqual(self.core.jobs.get(active["job_id"])["state"], "cancelled")
            response = await self.http.post("/mcp", headers=self.auth, json=test_transport.LIST)
            self.assertEqual(response.status_code, 403)

    async def test_lost_reply_requires_review_and_does_not_replay(self):
        async with self.clients():
            await self.form("open")
            args = self.command("echo once >> count")
            serve = shell_worker.serve

            def lose_reply(conn, group):
                with patch.object(shell_worker.Output, "model_dump_json", side_effect=OSError):
                    serve(conn, group)

            with patch.object(shell_worker, "serve", lose_reply):
                receipt = await self.call(RUN, **args)
                done = await self.wait(receipt)
            self.assertEqual((done["state"], done["status"]), ("needs_review", "needs_review"))
            self.assertEqual((await self.call(RUN, **args))["operation_id"], receipt["operation_id"])
            self.assertEqual((self.profile.parent / "count").read_text().splitlines(), ["once"])
