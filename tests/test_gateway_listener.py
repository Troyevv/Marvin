"""Loopback regression for #249, including the native Windows Proactor boundary."""
import asyncio
import errno
import io
import logging
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from mcp.server.fastmcp import FastMCP
import uvicorn

from marvin.core.jobs import Jobs
from marvin.core.storage import Store
from marvin.core.onboarding import Onboarding
from marvin.core.tunnel import Tunnel
from marvin.mcp.listener import GatewayServer
from marvin.runtime import Management, RuntimeFormatter


def failed_accept(loop):
    future = loop.create_future()
    if os.name == "nt":
        import ctypes
        error = ctypes.WinError(64)
    else:
        error = ConnectionAbortedError(errno.ECONNABORTED, "aborted")
    future.set_exception(error)
    return future


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == "nt", "Windows Proactor only")
    async def test_stock_proactor_closes_listener_after_failed_accept(self):
        # The old Runtime delegated this socket to create_server via Uvicorn.
        loop = asyncio.get_running_loop()
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        errors = []
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(lambda _, ctx: errors.append(ctx))
        with patch.object(loop._proactor, "accept", lambda sock: failed_accept(loop)):
            server = await loop.create_server(asyncio.Protocol, sock=listener)
            try:
                await asyncio.sleep(0)
                self.assertEqual(errors[0]["exception"].winerror, 64)
                self.assertEqual(listener.fileno(), -1)
                self.assertTrue(server.is_serving())
            finally:
                server.close()
                await server.wait_closed()

    async def start(self, *, failures=1, catalog=True):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        app = FastMCP("fixture", port=port, stateless_http=True, json_response=True)
        if catalog:
            @app.tool()
            def marvin_get_status() -> str:
                return "fixture"

        server = GatewayServer(uvicorn.Config(app.streamable_http_app(), log_config=None, access_log=False), listener)
        self.host = Management(profile, server, None, Tunnel(profile, port, ""), None, None)
        self.host.setup = Onboarding(profile)
        loop = asyncio.get_running_loop()
        owner, method = (loop._proactor, "accept") if os.name == "nt" else (loop, "sock_accept")
        original = getattr(owner, method)
        self.inject = False

        def accept(sock):
            nonlocal failures
            if sock is listener and self.inject and failures:
                failures -= 1
                return failed_accept(loop)
            return original(sock)

        self.enterContext(patch.object(owner, method, accept))
        task = asyncio.create_task(server.serve_gateway(self.host.recover_gateway))

        async def stop():
            server.should_exit = True
            if self.host.gateway_check:
                self.host.gateway_check.cancel()
                await asyncio.gather(self.host.gateway_check, return_exceptions=True)
            await asyncio.wait_for(task, 5)

        self.addAsyncCleanup(stop)
        async with asyncio.timeout(5):
            while not server.accepting:
                await asyncio.sleep(.01)
        self.assertEqual(await self.host.refresh_gateway(), catalog)
        self.assertEqual(self.host.gateway_ready(), catalog)
        return listener

    async def interrupt(self):
        self.inject = True
        # Complete the pending real accept, then fail its successor.
        reader, writer = await asyncio.open_connection("127.0.0.1", self.host.tunnel.port)
        writer.close()
        await writer.wait_closed()
        async with asyncio.timeout(5):
            while not self.host.gateway_check:
                await asyncio.sleep(.005)

    async def test_accept_recovers_same_listener_under_worker_load(self):
        listener = await self.start()
        fd = listener.fileno()
        busy = threading.Event()
        release = threading.Event()

        def background():
            busy.set()
            release.wait(10)

        async def execute(job_id, plan, progress):
            await asyncio.to_thread(background)

        core = Store(self.host.profile, "core")
        self.addCleanup(core.close)
        jobs = Jobs({"core": core}, self.host.profile)
        jobs.register_handler("slow_module", execute)
        await jobs.start()
        self.addAsyncCleanup(jobs.stop)
        job = jobs.submit_provider("slow_module", "fixture", ["read"], None)
        jobs.wake.set()
        try:
            async with asyncio.timeout(5):
                while not busy.is_set():
                    await asyncio.sleep(.01)
            await self.interrupt()
            self.assertTrue(await self.host.gateway_check)
            self.assertTrue(self.host.gateway_ready())
            self.assertEqual(self.host.server.failures, 1)
            self.assertEqual(listener.fileno(), fd)
            self.assertTrue(await self.host.verify_gateway())
            self.assertEqual(jobs.provider_request("slow_module", job)["state"], "running")
        finally:
            release.set()

    async def test_burst_is_bounded_and_invalidates_readiness(self):
        await self.start(failures=10)
        await self.interrupt()
        async with asyncio.timeout(3):
            while self.host.server.accepting:
                await asyncio.sleep(.01)
        self.assertEqual(self.host.server.failures, 4)
        self.assertTrue(self.host.server.started)
        self.assertFalse(self.host.gateway_ready())

    async def test_wrong_catalog_cannot_claim_ready_or_reuse_connected_child(self):
        await self.start(catalog=False)
        host = self.host
        host.observed = dict(host.tunnel.initial_status(host.settings), process="running", control_plane="ok/polling")
        self.assertEqual(host.connection_view()["tunnel"]["channel"], "degraded")
        self.assertFalse(host.connection_view()["onboarding"]["local_ready"])
        host.observed = host.tunnel.describe(host.observed)
        host.connecting = asyncio.get_running_loop().create_future()
        host.tunnel.child = Mock()
        state = dict(host.tunnel.describe(host.observed), client_readiness="ready")
        with (patch.object(host.tunnel, "same_client", return_value=True),
              patch.object(host.tunnel, "status", return_value=state)):
            await host.check_connection(SimpleNamespace(settings=host.settings, sealed_key=""))
        self.assertEqual(host.trial_status["state"], "error")
        self.assertIn("Gateway", host.trial_status["message"])
        host.connecting.cancel()


class LogTests(unittest.TestCase):
    def test_signed_redirect_and_exception_are_redacted(self):
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        handler.setFormatter(RuntimeFormatter())
        logger = logging.getLogger("httpx")
        previous = logger.level
        self.enterContext(patch.object(logger, "propagate", False))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, previous)
        url = "https://assets.invalid/archive?jwt=private&name=owner's&sig=temporary%2B&se=tomorrow"

        def reply(request):
            if request.url.path == "/start":
                return httpx.Response(302, headers={"location": url})
            return httpx.Response(403)

        with httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True) as client:
            try:
                client.get("https://assets.invalid/start").raise_for_status()
            except httpx.HTTPStatusError:
                logger.exception("Update failed")
        text = output.getvalue()
        self.assertIn("403", text)
        self.assertGreaterEqual(text.count("https://assets.invalid/archive?[redacted]"), 2)
        for value in ("private", "temporary", "tomorrow"):
            self.assertNotIn(value, text)
