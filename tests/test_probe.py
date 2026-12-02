"""Real MCP/HTTP and Qt widget; only the external OAuth introspection endpoint is simulated."""

import asyncio
import base64
import json
import socket
import struct
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from marvin.mcp.access import Access, Settings
from marvin.mcp.fixture import Fixture
from marvin.mcp.probe import Probe, create_server
from marvin.mcp.window import ProbeWindow


class WireTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.settings = Settings.model_validate_json(
            (
                Path(__file__).resolve().parents[1]
                / "docs/integration/config.example.json"
            ).read_bytes()
        ).model_copy(update={"port": port})
        self.claims = {
            "active": True,
            "token_type": "Bearer",
            "client_id": self.settings.chatgpt_client_id,
            "sub": self.settings.subject,
            "scope": "marvin.probe",
            "exp": int(time.time()) + 3600,
            "aud": str(self.settings.resource),
            "iss": str(self.settings.issuer),
        }

        def introspect(request):
            assert request.url == str(self.settings.introspection_url)
            assert request.headers["Authorization"].startswith("Basic ")
            payload = (
                self.claims
                if b"token=fixture-owner&" in request.content
                else {"active": False}
            )
            return httpx.Response(200, json=payload)

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(introspect), auth=("fixture", "test-only")
        )
        self.addAsyncCleanup(client.aclose)
        self.grants = self.profile / "grants.json"
        self.grants.write_text('["read","image","write","message"]')
        access = Access(self.settings, self.grants, client)
        self.window = ProbeWindow(self.grants)
        self.addCleanup(self.window.close)
        self.owner = (
            str(self.settings.issuer),
            self.settings.subject,
            str(self.settings.resource),
        )
        self.fixture = Fixture(self.profile, self.owner)
        app = create_server(
            Probe(self.fixture, self.window, access)
        ).streamable_http_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))

        async def stop():
            server.should_exit = True
            await asyncio.wait_for(task, 5)

        self.addAsyncCleanup(stop)
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(0.02)

    @asynccontextmanager
    async def connect(self):
        async with (
            httpx.AsyncClient(
                headers={"Authorization": "Bearer fixture-owner"}
            ) as client,
            streamable_http_client(self.url, http_client=client) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            handshake = await session.initialize()
            self.assertEqual(handshake.protocolVersion, "2025-11-25")
            yield session

    async def test_http_authentication(self):
        async with httpx.AsyncClient() as client:
            denied = await client.post(self.url)
            self.assertEqual(denied.status_code, 401)
            self.assertIn("resource_metadata", denied.headers["WWW-Authenticate"])
            metadata = await client.get(
                self.url.replace("/mcp", "/.well-known/oauth-protected-resource/mcp")
            )
            self.assertEqual(metadata.json()["resource"], self.url)
            headers = {"Authorization": "Bearer fixture-owner"}
            for key, invalid in {
                "sub": "other",
                "exp": int(time.time()) - 1,
                "active": False,
                "token_type": "refresh_token",
                "aud": "elsewhere",
                "scope": "",
                "client_id": "other",
                "iss": "other",
            }.items():
                with self.subTest(key=key):
                    old = self.claims[key]
                    self.claims[key] = invalid
                    self.assertEqual(
                        (await client.post(self.url, headers=headers)).status_code, 401
                    )
                    self.claims[key] = old
            self.assertEqual(
                (
                    await client.post(
                        self.url, headers={"Authorization": "Bearer wrong"}
                    )
                ).status_code,
                401,
            )

    async def test_tools_and_reconnect(self):
        write = {"idempotency_key": "colour", "marker": "blue"}
        message = {
            "message_id": "message-1",
            "title": "R1.1",
            "source": "harness",
            "content_markdown": "Окно 123",
        }
        async with self.connect() as session:
            catalog = {t.name: t for t in (await session.list_tools()).tools}
            self.assertEqual(len(catalog), 5)
            for name, tool in catalog.items():
                self.assertTrue(tool.outputSchema)
                self.assertEqual(
                    tool.annotations.readOnlyHint,
                    name not in {"probe_set_marker", "marvin_show_message"},
                )
            initial = await session.call_tool("probe_get_state")
            self.assertEqual(initial.structuredContent["data"]["revision"], 0)
            writes = await asyncio.gather(
                *(session.call_tool("probe_set_marker", write) for _ in range(2))
            )
            for reply in writes:
                self.assertEqual(reply.structuredContent["data"]["revision"], 1)
            conflict = await session.call_tool(
                "probe_set_marker", {**write, "marker": "amber"}
            )
            self.assertTrue(conflict.isError)
            async with asyncio.timeout(8):
                while True:
                    img = await session.call_tool("probe_get_image")
                    if not img.isError:
                        break
                    await asyncio.sleep(0.1)
            block = next(c for c in img.content if c.type == "image")
            png = base64.b64decode(block.data, validate=True)
            self.assertEqual(
                (block.mimeType, png[:8]), ("image/png", b"\x89PNG\r\n\x1a\n")
            )
            self.assertEqual(struct.unpack(">II", png[16:24]), (480, 260))
            self.assertEqual(
                img.structuredContent["data"]["source"], "marvin_probe_window"
            )
            shown = await session.call_tool("marvin_show_message", message)
            self.assertEqual(shown.structuredContent["data"]["delivery"], "displayed")
            after = await session.call_tool("probe_get_image")
            self.assertNotEqual(
                next(c.data for c in after.content if c.type == "image"), block.data
            )
            self.assertEqual(
                after.structuredContent["data"]["window_id"],
                img.structuredContent["data"]["window_id"],
            )
            self.assertTrue(
                (
                    await session.call_tool(
                        "marvin_show_message", {**message, "title": "changed"}
                    )
                ).isError
            )
        async with self.connect() as session:
            replay = await session.call_tool("probe_set_marker", write)
            self.assertEqual(
                replay.structuredContent["data"], writes[0].structuredContent["data"]
            )
            self.grants.write_text('["read","message"]')
            self.assertTrue(
                (
                    await session.call_tool(
                        "probe_set_marker",
                        {"idempotency_key": "new", "marker": "amber"},
                    )
                ).isError
            )
            self.assertTrue((await session.call_tool("probe_get_image")).isError)
            self.assertEqual(
                (await session.call_tool("probe_get_state")).structuredContent["data"][
                    "revision"
                ],
                1,
            )
            self.window.close()
            replay = await session.call_tool("marvin_show_message", message)
            self.assertEqual(replay.structuredContent["data"]["delivery"], "displayed")
            queued = await session.call_tool(
                "marvin_show_message", {**message, "message_id": "message-2"}
            )
            self.assertEqual(
                queued.structuredContent["data"],
                {"message_id": "message-2", "status": "accepted", "delivery": "queued"},
            )
            status = await session.call_tool(
                "marvin_get_message_status", {"message_id": "message-2"}
            )
            self.assertEqual(status.structuredContent["data"]["delivery"], "queued")
        persisted = Fixture(self.profile, self.owner)
        self.assertEqual(persisted.status("message-2").delivery, "queued")
        self.assertEqual(persisted.read().revision, 1)

    async def test_lost_write_response(self):
        # Drop the first connection without reading a single response byte. The
        # server may already have committed; the safe retry must work either way.
        args = {"idempotency_key": "lost-reply", "marker": "blue"}
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 17,
                "method": "tools/call",
                "params": {"name": "probe_set_marker", "arguments": args},
            }
        ).encode()
        port = self.settings.port
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        headers = [
            "POST /mcp HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Content-Type: application/json",
            "Accept: application/json, text/event-stream",
            "Authorization: Bearer fixture-owner",
            "MCP-Protocol-Version: 2025-11-25",
            f"Content-Length: {len(body)}",
            "",
            "",
        ]
        writer.write("\r\n".join(headers).encode() + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        async with self.connect() as session:
            retry = await session.call_tool("probe_set_marker", args)
            self.assertEqual(retry.structuredContent["data"]["revision"], 1)
            self.assertEqual(
                (await session.call_tool("probe_get_state")).structuredContent["data"],
                retry.structuredContent["data"],
            )
