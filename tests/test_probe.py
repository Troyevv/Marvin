"""Real Streamable HTTP and spawned Qt. Test-only input drives the local controls."""

import asyncio
import base64
import hashlib
import json
import multiprocessing as mp
import os
import socket
import struct
import tempfile
import threading
import unittest
from contextlib import ExitStack, asynccontextmanager
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox
from tunnel_loopback import forward

from marvin.mcp.access import LocalAccess
from marvin.mcp.fixture import Fixture
from marvin.mcp.probe import Probe, create_server
from marvin.mcp.window import LocalPanel, ProbeWindow


def drive_panel(driver, channel, access):
    app = QApplication([])
    with patch("marvin.mcp.window.secrets.token_hex", return_value="e4c7af"):
        panel = LocalPanel(channel, access)
    captures = Mock(wraps=panel.fixture.grab)
    panel.fixture.grab = captures

    snapshot = panel.snapshot
    captured = None

    def record_snapshot(request_id):
        nonlocal captured
        png, metadata = snapshot(request_id)
        captured = (hashlib.sha256(png).hexdigest(), metadata)
        return png, metadata

    panel.snapshot = record_snapshot

    def act():
        if not driver.poll():
            return
        command, value = driver.recv()
        if command == "grants":
            for name, box in panel.boxes.items():
                box.setChecked(name in value)
        elif command == "disable":
            panel.disable()
        elif command == "close_fixture":
            panel.fixture.close()
        elif command == "capture_count":
            driver.send(captures.call_count)
            return
        elif command == "captured":
            driver.send(captured)
            return
        elif command == "prompt":
            driver.send(panel.prompt.text() if panel.prompt else None)
            return
        elif command in {"allow", "deny"}:
            role = (
                QMessageBox.ButtonRole.AcceptRole
                if command == "allow"
                else QMessageBox.ButtonRole.RejectRole
            )
            next(
                b for b in panel.prompt.buttons() if panel.prompt.buttonRole(b) == role
            ).click()
        driver.send(True)

    timer = QTimer(panel)
    timer.timeout.connect(act)
    timer.start(10)
    app.exec()


class WireHarness(unittest.IsolatedAsyncioTestCase):
    runtime_jobs = False

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Mirror Runtime.main before constructing stores. On Windows TEMP may
        # be a short DOS alias, which is deliberately rejected by open_file.
        self.profile = Path(temp.name).resolve(strict=True)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.port = port
        self.access = LocalAccess()
        self.driver, child = mp.get_context("spawn").Pipe()
        with patch("marvin.mcp.window.run_window", partial(drive_panel, child)):
            self.window = ProbeWindow(self.access)
        child.close()
        self.addCleanup(self.driver.close)
        self.addCleanup(self.window.close)
        self.fixture = Fixture(self.profile)
        jobs = None
        probe = Probe(self.fixture, self.window, self.access)
        self.ops = self.registry = None
        if self.runtime_jobs:
            from test_operations import Markers

            from marvin.core.jobs import Jobs
            from marvin.core.modules import EventBus, Registry
            from marvin.core.operations import Operations
            from marvin.core.storage import SCHEMAS, Store

            stores = {name: Store(self.profile, name) for name in SCHEMAS}
            for store in stores.values():
                self.addCleanup(store.close)
            jobs = Jobs(stores, self.profile)
            self.registry = Registry(stores, EventBus(), self.access, jobs)
            await self.registry.change("system", True)
            self.ops = Operations(
                stores["core"],
                stores["system"],
                lambda e: probe.check("operations", e),
                Markers(),
            )
            jobs.operations = self.ops
            self.jobs = jobs
            await jobs.start()
            self.addAsyncCleanup(jobs.stop)
        app = create_server(
            probe, port, jobs=jobs, operations=self.ops, registry=self.registry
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
            streamable_http_client(self.url) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            handshake = await session.initialize()
            self.assertEqual(handshake.protocolVersion, "2025-11-25")
            self.assertFalse(handshake.capabilities.tools.listChanged)
            yield session

    async def ui(self, command, value=None):
        self.driver.send((command, value))
        self.assertTrue(await asyncio.to_thread(self.driver.poll, 5))
        return self.driver.recv()

    async def pending(self):
        async with asyncio.timeout(5):
            while not (prompt := await self.ui("prompt")):
                await asyncio.sleep(0.02)
        return prompt


class RuntimeJobWireTest(WireHarness):
    runtime_jobs = True

    async def test_steam_client_catalogue_and_revoke(self):
        from marvin.steam.descriptor import GRANTS
        from marvin.steam.profile import Connection, Profile
        from marvin.steam.sync import apply

        module = self.registry.modules["steam"]
        await self.registry.change("steam", True)
        self.addAsyncCleanup(self.registry.change, "steam", False)
        self.access.configure(set(GRANTS))
        connection = Connection(profile=Profile(steam_id="76561198000000001", library=True),
                                configured=1, scope="synthetic")
        module.connection = connection
        module.store.run(apply, connection, "library", 0, 1700000000,
                         {"response":{"game_count":2,"games":[{"appid":620},{"appid":730}]}}, module.grant)
        window = {"from":"2026-01-01T00:00:00Z","to":"2026-01-02T00:00:00Z"}
        examples = {"steam_status":{}, "steam_list_library":{"limit":1}, "steam_get_game":{"game_key":"steam:620"},
                    "steam_list_wishlist":{"include_display_estimate":True},
                    "steam_get_price_history":dict(window,app_id=620), "steam_list_sessions":window,
                    "steam_get_activity_stats":window, "steam_list_news":{"scope":"tracked"}}
        async with self.connect() as session:
            tools = {t.name:t for t in (await session.list_tools()).tools if t.name.startswith("steam_")}
            self.assertEqual(tools.keys(), examples.keys())
            for name,args in examples.items():
                self.assertTrue(tools[name].annotations.readOnlyHint)
                response = await session.call_tool(name,args)
                self.assertFalse(response.isError, response)
                self.assertEqual(response.structuredContent["schema_version"],1)
                if name == "steam_get_game":
                    game = response.structuredContent["data"]
                    self.assertEqual(game["metadata"]["app_id"], 620)
                    self.assertNotIn("metadata", game["library"])
                if name == "steam_list_library":
                    cursor = response.structuredContent["next_cursor"]
            page = await session.call_tool("steam_list_library", {"limit":1,"cursor":cursor})
            self.assertEqual(page.structuredContent["data"][0]["metadata"]["app_id"],730)
            self.access.set_grant("steam_library_read", False)
            denied = await session.call_tool("steam_list_library", {})
            self.assertEqual(denied.structuredContent["code"],"permission_denied")

    async def test_public_source_and_observation_times(self):
        module = self.registry.modules["edgpt"]
        folder = self.profile / "journals"
        folder.mkdir()
        module.source = folder / "Status.json"
        module.source.write_text('{"timestamp":"2026-01-01T14:24:03Z","event":"Status"}')
        await self.registry.change("edgpt", True)
        self.addAsyncCleanup(self.registry.change, "edgpt", False)
        self.access.configure({"edgpt_read"})
        async with self.connect() as session:
            async with asyncio.timeout(8):
                while True:
                    output = (await session.call_tool("edgpt_get_source_health", {})).structuredContent
                    if output["data"]["source_time"] and output["data"]["processed_at"]:
                        break
                    await asyncio.sleep(.1)
        data = output["data"]
        self.assertTrue(data["source_time"].startswith("2026-01-01T14:24:03"))
        self.assertTrue(data["source_available"])
        self.assertTrue(data["processed_at"])
        self.assertEqual(data["observed_at"], output["meta"]["observed_at"])
        self.assertEqual(data["source_time"], output["meta"]["source_time"])
        self.assertNotEqual(data["observed_at"], data["source_time"])

    async def test_module_gate_and_operation_over_mcp(self):
        async with self.connect() as session:
            args = {
                "scope": "user",
                "slots": ["A", "B"],
                "value": 1,
                "idempotency_key": "wire",
            }
            self.access.configure({"read", "operations", "jobs"})
            caps = (await session.call_tool("marvin_get_capabilities", {})).structuredContent["data"]
            rules = caps["conditional_permissions"]["marvin_show_message"]
            rule, = [r for r in rules if r["when"] == "notification supplied"]
            self.assertIn(("initiative supplied", "dot_proactive"), {(r["when"],r["grant"]) for r in rules})
            self.assertEqual((rule["grant"], rule["mode"]), ("dot_notify", "instead_of_primary"))
            schemas = {tool.name: tool for tool in (await session.list_tools()).tools}
            show = schemas["marvin_show_message"].inputSchema
            self.assertEqual(set(show["required"]), {"message_id", "title", "source"})
            for tool in schemas.values():
                self.assertEqual(tool.inputSchema["type"], "object")
                self.assertFalse({"anyOf", "allOf", "oneOf"} & tool.inputSchema.keys())
                self.assertNotIn('"$ref"', json.dumps(tool.inputSchema["properties"]))
            rich = show["properties"]["rich_response"]["anyOf"][0]
            self.assertIn("blocks", rich["properties"])
            self.assertTrue((await session.call_tool("marvin_show_message",
                {"message_id":"no-body","title":"Test","source":"Test"})).isError)
            self.assertTrue((await session.call_tool("marvin_list_tasks", {"limit": "2"})).isError)
            bad = await session.call_tool(
                "system_prepare_probe_markers",
                {**args, "slots": ["untrusted-secret-path"]},
            )
            self.assertTrue(bad.isError)
            self.assertNotIn("untrusted-secret-path", str(bad.content))
            extra = await session.call_tool(
                "system_prepare_probe_markers",
                {**args, "registry_path": "untrusted-secret-path"},
            )
            self.assertEqual(extra.structuredContent["code"], "invalid_argument")
            p = (
                await session.call_tool("system_prepare_probe_markers", args)
            ).structuredContent["data"]
            oid = p["plan"]["operation_id"]
            self.assertEqual(p["state"], "awaiting_approval")
            self.assertFalse(
                any("approve" in t.name for t in (await session.list_tools()).tools)
            )
            self.ops.decide(oid, p["digest"], True)
            self.jobs.wake.set()
            async with asyncio.timeout(4):
                while True:
                    reply = await session.call_tool(
                        "operations_get", {"operation_id": oid}
                    )
                    op = reply.structuredContent["data"]
                    if op["state"] == "succeeded":
                        break
                    await asyncio.sleep(0.02)
            task = await session.call_tool(
                "marvin_get_task", {"task_id": op["task_id"]}
            )
            self.assertEqual(task.structuredContent["data"]["total"], 2)

            # Pause the worker after the real conditional "operations" check and
            # before the result returns through MCP. Regranting cannot revive it.
            inspected, release = threading.Event(), threading.Event()
            get_job = self.jobs.get

            def delay_reply(*args):
                data = get_job(*args)
                inspected.set()
                if not release.wait(5):
                    raise TimeoutError
                return data

            with patch.object(self.jobs, "get", side_effect=delay_reply):
                pending = asyncio.create_task(session.call_tool("marvin_get_task", {"task_id": op["task_id"]}))
                try:
                    self.assertTrue(await asyncio.to_thread(inspected.wait, 5))
                    self.access.set_policy("operations", "denied")
                    self.access.set_policy("operations", "session")
                finally:
                    release.set()
                self.assertEqual((await pending).structuredContent["code"], "permission_denied")
            await self.registry.configure("system", False)
            self.assertFalse(self.registry.settings()["system"])
            self.assertNotIn(
                "operations_get", {t.name for t in (await session.list_tools()).tools}
            )
            for name, params in (
                ("system_prepare_probe_markers", args),
                ("operations_get", {"operation_id": oid}),
                ("marvin_get_task", {"task_id": op["task_id"]}),
            ):
                denied = await session.call_tool(name, params)
                self.assertTrue(denied.isError)
            page = await session.call_tool("marvin_list_tasks", {})
            self.assertEqual(page.structuredContent["data"]["items"], [])
            await self.registry.configure("system", True)
            self.assertTrue(
                (
                    await session.call_tool("operations_get", {"operation_id": oid})
                ).isError
            )
            self.access.set_grant("operations", True)
            self.assertFalse(
                (
                    await session.call_tool("operations_get", {"operation_id": oid})
                ).isError
            )

    async def test_remote_task_reconnect(self):
        params = {"idempotency_key": "wire-test"}
        async with self.connect() as session:
            self.assertTrue(
                (await session.call_tool("marvin_verify_storage", params)).isError
            )
            self.access.configure({"jobs"})
            created = await session.call_tool("marvin_verify_storage", params)
            self.assertFalse(created.isError)
            task_id = created.structuredContent["data"]["task_id"]
        async with self.connect() as session:
            repeat = await session.call_tool("marvin_verify_storage", params)
            self.assertEqual(repeat.structuredContent["data"]["task_id"], task_id)
            async with asyncio.timeout(4):
                while True:
                    answer = await session.call_tool(
                        "marvin_get_task", {"task_id": task_id}
                    )
                    if answer.structuredContent["data"]["state"] == "succeeded":
                        break
                    await asyncio.sleep(0.03)
            self.assertEqual(answer.structuredContent["data"]["checkpoint"], 8)
            self.access.configure(set())
            self.assertTrue(
                (
                    await session.call_tool("marvin_cancel_task", {"task_id": task_id})
                ).isError
            )


class WireTest(WireHarness):
    async def test_untrusted_caller_and_closed_panel(self):
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.url,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "X-OpenAI-Subject": "owner",
                    "Authorization": "Bearer local-owner",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "probe_get_state", "arguments": {}},
                },
            )
            self.assertTrue(response.json()["result"]["isError"])
        await self.ui("grants", ["read", "write", "image", "message"])
        self.window.close()
        async with self.connect() as session:
            for name, args in [
                ("probe_get_image", {}),
                ("probe_get_state", {}),
                ("probe_set_marker", {"idempotency_key": "dead", "marker": "blue"}),
                (
                    "marvin_show_message",
                    {
                        "message_id": "dead",
                        "title": "Test",
                        "content_markdown": "Test",
                        "source": "test",
                    },
                ),
                ("marvin_get_message_status", {"message_id": "dead"}),
            ]:
                self.assertTrue((await session.call_tool(name, args)).isError)
            self.assertEqual(self.fixture.read().revision, 0)

    async def test_local_access_and_consent(self):
        async with self.connect() as session:
            for name in ("probe_get_state", "probe_get_image"):
                self.assertTrue((await session.call_tool(name)).isError)
            await self.ui("grants", ["image"])
            first = asyncio.create_task(session.call_tool("probe_get_image"))
            prompt = await self.pending()
            self.assertEqual(await self.ui("capture_count"), 0)
            self.assertTrue((await session.call_tool("probe_get_image")).isError)
            await self.ui("deny")
            refused = await first
            self.assertTrue(refused.isError)
            self.assertFalse(any(c.type == "image" for c in refused.content))
            second = asyncio.create_task(session.call_tool("probe_get_image"))
            self.assertNotEqual(prompt, await self.pending())
            await self.ui("disable")
            await self.ui("grants", ["image"])
            self.assertTrue((await second).isError)
            with patch("marvin.mcp.window.CONSENT_SECONDS", 0.4):
                expired = await session.call_tool("probe_get_image")
                self.assertTrue(expired.isError)
                self.assertFalse(any(c.type == "image" for c in expired.content))
            self.assertEqual(await self.ui("capture_count"), 0)
            await self.ui("grants", ["read"])
            self.assertFalse((await session.call_tool("probe_get_state")).isError)
            await self.ui("disable")
            self.assertTrue((await session.call_tool("probe_get_state")).isError)
            self.assertFalse(
                any("approve" in t.name for t in (await session.list_tools()).tools)
            )

    async def capture(self, session):
        count = await self.ui("capture_count")
        task = asyncio.create_task(session.call_tool("probe_get_image"))
        prompt = await self.pending()
        await self.ui("allow")
        reply = await task
        self.assertEqual(await self.ui("capture_count"), count + 1)
        self.assertIn(reply.structuredContent["data"]["snapshot_id"], prompt)
        return reply

    async def test_unrelated_grant_preserves_pending_local_consent(self):
        async with self.connect() as session:
            await self.ui("grants", ["image"])
            task = asyncio.create_task(session.call_tool("probe_get_image"))
            prompt = await self.pending()
            await self.ui("grants", ["image", "read"])
            self.assertEqual(await self.ui("prompt"), prompt)
            await self.ui("allow")
            reply = await task
            self.assertFalse(reply.isError)
            self.assertEqual(await self.ui("capture_count"), 1)

    async def test_image_only_requires_consent(self):
        args = {"response_format": "image"}
        async with self.connect() as session:
            denied = await session.call_tool("probe_get_image", args)
            self.assertTrue(denied.isError)
            self.assertFalse(any(block.type == "image" for block in denied.content))
            await self.ui("grants", ["image"])
            invalid = await session.call_tool(
                "probe_get_image", {"response_format": "json"}
            )
            self.assertTrue(invalid.isError)
            task = asyncio.create_task(session.call_tool("probe_get_image", args))
            await self.pending()
            await self.ui("deny")
            denied = await task
            self.assertTrue(denied.isError)
            self.assertFalse(any(block.type == "image" for block in denied.content))
            self.assertEqual(await self.ui("capture_count"), 0)
            task = asyncio.create_task(session.call_tool("probe_get_image", args))
            prompt = await self.pending()
            await self.ui("allow")
            reply = await task
            self.assertFalse(reply.isError)
            self.assertIsNone(reply.structuredContent)
            self.assertEqual([block.type for block in reply.content], ["image"])
            digest, metadata = await self.ui("captured")
            self.assertIn(metadata["snapshot_id"], prompt)
            png = base64.b64decode(reply.content[0].data, validate=True)
            self.assertEqual(hashlib.sha256(png).hexdigest(), digest)

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
    )
    async def test_successful_forwarded_call_has_distinct_evidence(self):
        from marvin.core.config import Settings
        from tunnel_loopback import forward

        await self.ui("grants", ["read"])
        for use_proxy in (False, True):
            with self.subTest(http_proxy=use_proxy), ExitStack() as stack:
                relay = forward(
                    self.profile,
                    self.port,
                    "tools/call",
                    {"name": "probe_get_state", "arguments": {}},
                    proxy=use_proxy,
                    on_client=lambda client: setattr(self.window, "tunnel", client),
                )
                client, _, replies = await asyncio.to_thread(stack.enter_context, relay)
                result = await asyncio.to_thread(replies.get, True, 15)
                self.assertFalse(result["resp_json"]["result"].get("isError"))
                health = await asyncio.to_thread(
                    client.status, Settings(connect_at_start=True)
                )
                self.assertIsNotNone(health["last_remote_call"], health)
                self.assertEqual(result["resp_json"]["result"]["structuredContent"]["request_id"], health["last_remote_request_id"])
                self.assertIn(health["channel"], {"connected", "recent_activity"})
                previous = client.last_remote
                async with self.connect() as session:
                    await session.call_tool("probe_get_state", {})
                    await session.call_tool("probe_get_state", {"unexpected": True})
                self.assertEqual(previous, client.last_remote)
                client.stop()
                self.assertEqual(client.status(Settings())["process"], "stopped")
                self.assertEqual(client.status(Settings())["channel"], "unknown")

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
    )
    async def test_tunnel_forwards_approved_png_in_both_formats(self):
        await self.ui("grants", ["image"])
        for args in ({}, {"response_format": "image"}):
            with self.subTest(arguments=args), ExitStack() as stack:
                relay = forward(
                    self.profile,
                    self.port,
                    "tools/call",
                    {"name": "probe_get_image", "arguments": args},
                )
                client, _, replies = await asyncio.to_thread(stack.enter_context, relay)
                self.assertIsNone(client.error)
                prompt = await self.pending()
                await self.ui("allow")
                response = await asyncio.to_thread(replies.get, True, 12)
                self.assertEqual(response["request_id"], "tools/call")
                self.assertEqual(response["resp_json"]["id"], 42)
                result = response["resp_json"]["result"]
                self.assertFalse(result.get("isError"))
                blocks = result["content"]
                self.assertEqual(
                    [b["type"] for b in blocks],
                    ["image"] if args else ["text", "image"],
                )
                image = blocks[-1]
                self.assertEqual(image["mimeType"], "image/png")
                png = base64.b64decode(image["data"], validate=True)
                digest, metadata = await self.ui("captured")
                self.assertEqual(hashlib.sha256(png).hexdigest(), digest)
                self.assertEqual(
                    QImage.fromData(png, "PNG").size().toTuple(), (480, 260)
                )
                self.assertIn(metadata["snapshot_id"], prompt)
                if not args:
                    self.assertNotIn("E4C7AF", blocks[0]["text"].upper())
                    self.assertEqual(result["structuredContent"]["data"], metadata)
                    self.assertEqual(
                        json.loads(blocks[0]["text"]), result["structuredContent"]
                    )
                    self.assertEqual(
                        set(metadata),
                        {
                            "window_id",
                            "snapshot_id",
                            "captured_at",
                            "source",
                            "height",
                            "width",
                            "device_pixel_ratio",
                        },
                    )
                else:
                    self.assertNotIn("structuredContent", result)

    async def test_tools_and_reconnect(self):
        await self.ui("grants", ["read", "write", "image", "message"])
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
                self.assertEqual(bool(tool.outputSchema), name != "probe_get_image")
                if name == "probe_get_image":
                    mode = tool.inputSchema["properties"]["response_format"]
                    self.assertEqual(mode["default"], "with_metadata")
                    self.assertEqual(set(mode["enum"]), {"with_metadata", "image"})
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
            img = await self.capture(session)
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
            after = await self.capture(session)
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
            await self.ui("grants", ["read", "message"])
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
            await self.ui("close_fixture")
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
        persisted = Fixture(self.profile)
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
        await self.ui("grants", ["read", "write"])
        port = self.port
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        headers = [
            "POST /mcp HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Content-Type: application/json",
            "Accept: application/json, text/event-stream",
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
