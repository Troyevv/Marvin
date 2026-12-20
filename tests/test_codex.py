"""Subscription-independent adapter, consent, recovery and Gateway regressions."""

import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage

from marvin.codex.app_server import VERSION, AppServer
from marvin.codex.module import PROBE_PROMPT, TURN_TIMEOUT, Codex
from marvin.codex.tools import register
from marvin.core.config import CodexRoute, Route
from marvin.core.jobs import Jobs
from marvin.core.storage import Store
from marvin.core.vision import AuthorizedFrame, VisionProviders
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe, create_server


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stores = {k: Store(self.root, k) for k in ("core", "codex")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.jobs = Jobs(stores, self.root)
        self.access = LocalAccess()
        self.access.module("codex", True)
        self.access.configure({"codex", "image"})
        self.window = SimpleNamespace(
            process=SimpleNamespace(is_alive=lambda: True), call=Mock()
        )
        self.probe = Probe(None, self.window, self.access)
        self.module = Codex(stores["codex"], self.jobs, self.probe)
        self.scenario = "normal"
        spawn = asyncio.create_subprocess_exec

        async def fixture(_binary, *args, **kwargs):
            return await spawn(
                sys.executable,
                str(Path(__file__).with_name("codex_stdio_fixture.py")),
                self.scenario,
                str(self.root),
                *args,
                **kwargs,
            )

        self.enterContext(
            patch("marvin.codex.app_server.AppServer.locate", return_value=sys.executable)
        )
        self.enterContext(patch("marvin.codex.app_server.elevated", return_value=False))
        self.enterContext(patch("asyncio.create_subprocess_exec", fixture))
        self.module.state = "running"
        self.addAsyncCleanup(self.module.stop)
        self.gateway = create_server(self.probe)
        register(self.gateway, self.module)

    async def finish(self, ticket):
        active = self.module.active
        if active:
            await asyncio.wait_for(active.task, 5)
        return await self.module.status(ticket["task_id"])

    async def pending(self):
        async with asyncio.timeout(5):
            while not self.module.active.partial:
                await asyncio.sleep(0.01)

    async def test_event_delegation_uses_existing_isolated_provider(self):
        from datetime import UTC, datetime, timedelta
        import secrets
        from marvin.core.catalog import CATALOG
        from marvin.core.observations import Observation
        from marvin.dot.events import Requests, Subscription
        from marvin.dot.proactive import Correlation
        from marvin.dot.service import Service

        self.access.module("dot",True)
        self.access.configure({"dot_proactive","dot_delegate","dot_read","codex_observations","codex"})
        store=Store(self.root,"dot")
        self.addCleanup(store.close)
        engine = Requests(
            Service(store, self.jobs.core), self.probe.check,
            authority=self.access.grant_identity, generation=self.access.generation,
        ).proactive
        engine.registry,engine.codex=CATALOG.events,self.module
        engine.configure(dict(level="active",categories=["development"],delegate=True,delegate_categories=["development"],
                              debounce=0,quiet_start=0,quiet_end=0))
        engine.sub=Subscription("test","https://example.org/receiver",secrets.token_bytes(32),
                                self.probe.check("dot_proactive"),time.time()+300,
                                correlation_key=secrets.token_bytes(32),grant_id=self.access.grant_identity("dot_proactive"))
        now=datetime.now(UTC)
        obs=Observation(schema_version=1,source_event_id="normal-task",subject_id="normal-task",kind="codex.task_completed",
                        position=1,historical=False,transition="point",observed_at=now,expires_at=now+timedelta(minutes=5),
                        facts={"duration_seconds":1.25})
        CATALOG.events.bind("codex",engine.receive)(obs)
        data=store.run(engine.claim,engine.sub)["data"]
        correlation=Correlation(**{k:data[k] for k in Correlation.model_fields})
        self.module.refresh()
        await self.module.discovery
        task=await engine.delegation.start(correlation,"analyze_technical_event","low")
        retry=await engine.delegation.start(correlation,"analyze_technical_event","low")
        self.assertEqual(task.task_id,retry.task_id)
        await asyncio.gather(*engine.delegation.watchers)
        completed=engine.delegation.lookup(correlation.event_id)
        self.assertEqual(completed["state"],"succeeded")
        self.assertTrue(completed["result"])
        self.assertFalse(self.module.repository_route().analysis)
        self.assertFalse(self.module.repository_route().create_pr)

    async def test_text_continue_stream_and_replay(self):
        self.scenario = "wait"
        args = {"idempotency_key": "retry", "prompt": "first"}
        reply = await self.gateway.call_tool("codex_start_task", args)
        ticket = reply[1]["data"]
        await self.pending()
        self.assertEqual(
            (await self.module.status(ticket["task_id"]))["partial"], "partial"
        )
        self.assertEqual(await self.module.submit("retry", "first"), ticket)
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.module.submit("retry", "changed")
        with self.assertRaisesRegex(ValueError, "busy"):
            await self.module.submit("other", "parallel")
        await self.module.cancel(ticket["task_id"])
        self.assertEqual((await self.finish(ticket))["state"], "cancelled")
        self.assertTrue((self.root / "interrupt").exists())
        self.scenario = "normal"
        first = await self.module.submit("new", "first")
        complete = await self.finish(first)
        self.assertEqual(
            complete["result"]["rich_response"]["blocks"][0]["text"], "fixture answer"
        )
        second = await self.module.submit(
            "continue", "second", session=first["session_id"]
        )
        self.assertEqual((await self.finish(second))["state"], "succeeded")
        self.assertEqual(first["session_id"], second["session_id"])
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            await self.module.submit("unknown", "second", session="0" * 32)
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            self.jobs.get(first["task_id"], remote=True)
        self.assertEqual((self.root / "dispatch-count").read_bytes(), b"111")

    def prepare_image(self, *, large=False):
        code = secrets.token_hex(3).upper()
        bitmap = QImage(6, 1, QImage.Format.Format_RGB32)
        if large:
            # An incompressible frame makes the real base64 echo exceed 1 MiB.
            pixels = os.urandom(1024 * 640 * 3)
            bitmap = QImage(pixels, 1024, 640, QImage.Format.Format_RGB888).copy()
        for x, digit in enumerate(code):
            bitmap.setPixelColor(x, 0, QColor(int(digit, 16), 0, 0))
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(bitmap.save(buffer, "PNG"))
        (self.root / "expected.png").write_bytes(bytes(data))
        self.window.call.return_value = (
            bytes(data),
            {
                "source": "marvin_probe_window",
                "snapshot_id": "test-frame",
                "captured_at": "fixture-time",
                "probe_code": code,
            },
        )
        return code

    async def test_only_image_echo_can_exceed_rpc_limit(self):
        from marvin.codex.app_server import RPC_LIMIT, STDIO_LIMIT
        for method, kind, allowance in (("item/completed", "agentMessage", 2048),
                                         ("item/started", "userMessage", 0)):
            server = AppServer()
            server.image_chars = allowance
            stream = asyncio.StreamReader(limit=STDIO_LIMIT)
            server.proc = SimpleNamespace(stdout=stream)
            stream.feed_data(json.dumps(dict(method=method, params={"item": {
                "type": kind, "text": "x" * RPC_LIMIT}})).encode() + b"\n")
            stream.feed_eof()
            await server.read()
            self.assertEqual(server.failure, "codex_protocol")
            self.assertIsNone(server.events.get_nowait())

    async def test_assistant_sol_stream_followup_and_interrupt(self):
        from datetime import UTC, datetime
        from unittest.mock import AsyncMock
        from marvin.core.ipc import AssistantCommand
        from marvin.desktop.service import DesktopCapture
        from marvin.desktop.assistant import Assistant
        from test_desktop_capture import fixture, W

        self.scenario = "assistant"
        self.access.configure({"codex", "desktop_capture"})
        self.window.panel_token = "a"*64
        desktop = DesktopCapture(self.window, self.probe.check)
        desktop.inventory = AsyncMock(return_value=fixture())
        desktop.acquire = AsyncMock()
        assistant = Assistant(desktop, {"codex": self.module}, None)
        self.addAsyncCleanup(assistant.close)
        await self.module.inspect()
        async def command(action, **fields):
            return await assistant.command(AssistantCommand(op="game_assistant", panel_token=self.window.panel_token,
                                                             action=action, **fields))

        previous = None
        for index in range(3):
            data = await command("open")
            self.assertFalse(data["reasons"]["codex"], data)
            self.assertEqual(desktop.acquire.await_count, index)
            code = self.prepare_image(large=index == 1)
            if index == 1:
                self.assertGreater((self.root / "expected.png").stat().st_size, 1024 * 1024)
            desktop.acquire.return_value = ((self.root / "expected.png").read_bytes(), [datetime.now(UTC)], {})
            if index == 2:
                self.scenario = "assistant-wait"
            await command("submit", generation=data["generation"], question=f"marker {index}", window_id=W)
            turn = assistant.turn
            if index == 2:
                async with asyncio.timeout(6):
                    while turn.stage != "stream" and not turn.done:
                        await command("watch", generation=turn.id, revision=turn.revision)
                self.assertEqual(turn.text, code)
                await command("cancel", generation=turn.id)
            await asyncio.wait_for(turn.task, 8)
            self.assertEqual(turn.stage, "cancelled" if index == 2 else "done", turn.view())
            self.assertIn("stream", turn.times)
            self.assertEqual(turn.text, "Генерация остановлена" if index == 2 else code)
            if index == 1:
                self.assertEqual(turn.view()["rich"]["blocks"][0]["items"][0]["value"], 42)
                self.assertNotIn("```marvin", str(assistant.history))
            if previous:
                self.assertIn(previous, (self.root / "assistant-input").read_text(encoding="utf-8"))
            previous = code
            self.assertIsNone(turn.frame)
        self.assertEqual(desktop.acquire.await_count, 3)
        self.window.call.assert_not_called()
        self.assertTrue((self.root / "interrupt").exists())

    async def test_png_identity_recipient_and_ephemeral_session(self):
        code = self.prepare_image()
        reply = await self.gateway.call_tool(
            "codex_analyze_probe", {"idempotency_key": "image"}
        )
        ticket = reply[1]["data"]
        response = await self.finish(ticket)
        self.assertEqual(response["result"]["observations"]["code"], code)
        self.assertTrue(response["result"]["code_verified"])
        self.window.call.assert_called_once_with(
            "image", self.access.require("image"), {"recipient": "codex"}
        )
        self.assertIsNone(
            self.module.store.run(
                lambda db: db.execute("SELECT thread FROM turns").fetchone()[0]
            )
        )
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            await self.module.submit("resume", "read", session=ticket["session_id"])
        self.access.set_grant("image", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.module.status(ticket["task_id"])
        self.assertNotIn(
            code,
            str(
                self.jobs.core.run(
                    lambda db: [tuple(r) for r in db.execute("SELECT * FROM audit")]
                )
            ),
        )

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_CODEX_OCR"), "local Qt probe and Tesseract"
    )
    async def test_actual_qml_probe_bytes_to_independent_ocr_peer(self):
        await asyncio.to_thread(
            subprocess.run,
            [sys.executable, str(Path(__file__).with_name("test_module_controls.py"))],
            env=dict(
                os.environ,
                QT_QPA_PLATFORM="offscreen",
                QT_QUICK_BACKEND="software",
                MARVIN_TEST_CODEX_PROBE_DIR=str(self.root),
            ),
            check=True,
            timeout=30,
        )
        meta = json.loads((self.root / "local-meta.json").read_text())
        (self.root / "local-meta.json").unlink()
        self.window.call.return_value = (
            self.root.joinpath("expected.png").read_bytes(),
            meta,
        )
        self.scenario = "ocr"
        response = await self.finish(
            await self.module.submit("ocr", PROBE_PROMPT, image=True)
        )
        self.assertEqual(response["state"], "succeeded", response["error"])
        self.assertTrue(response["result"]["code_verified"])

    async def test_denial_wrong_code_and_recipient(self):
        self.prepare_image()
        self.window.call.side_effect = ValueError("permission_denied")
        ticket = await self.module.submit("decline", PROBE_PROMPT, image=True)
        self.assertEqual((await self.finish(ticket))["error"], "permission_denied")
        self.assertFalse((self.root / "dispatch-count").exists())
        self.window.call.side_effect = None
        self.scenario = "wrong"
        ticket = await self.module.submit("wrong", PROBE_PROMPT, image=True)
        self.assertEqual((await self.finish(ticket))["error"], "codex_probe")
        frame = AuthorizedFrame(
            b"png", "screen", "one", "then", "dot", time.monotonic() + 30, lambda: None
        )
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.module.analyze(frame, request_key="recipient", prompt="describe")

    async def test_rpc_refusal_is_distinct_from_process_death(self):
        self.scenario = "bad-thread-params"
        job = await self.finish(await self.module.submit("bad-thread", "example"))
        self.assertEqual(job["error"], "codex_rpc_argument")
        details = job["failure_context"]
        self.assertEqual((details["rpc"], details["rpc_error_code"]), ("thread/start", -32600))
        self.assertEqual(details["exit_code"], 0)
        self.assertFalse(details["terminated_by_marvin"])
        self.assertNotIn("fixture-private-data", str(job))

    async def test_gateway_desktop_to_codex_large_frame(self):
        from datetime import UTC, datetime
        from unittest.mock import AsyncMock
        from marvin.desktop.service import DesktopCapture
        from test_desktop_capture import fixture

        self.module.providers = VisionProviders()
        self.module.providers.register(self.module)
        self.access.configure({"desktop_capture", "codex"})
        self.window.call.return_value = True
        capture = self.probe.desktop = DesktopCapture(self.window, self.probe.check)
        capture.inventory = AsyncMock(return_value=fixture())
        bitmap = QImage(os.urandom(640 * 480 * 4), 640, 480, QImage.Format.Format_RGBA8888).copy()
        self.assertTrue(bitmap.save(str(self.root / "expected.png"), "PNG"))
        png = (self.root / "expected.png").read_bytes()
        self.assertGreater(len(png), 256 * 1024)
        capture.acquire = AsyncMock(return_value=(png, [datetime.now(UTC)], {}))
        await self.module.inspect()
        args = dict(idempotency_key="one-screen", prompt="Describe this screen", target={"kind": "primary"})
        reply = await self.gateway.call_tool("codex_analyze_screenshot", args)
        receipt = reply[1]["data"]
        job = await self.finish(receipt)
        self.assertEqual(job["state"], "succeeded", job)
        self.assertEqual(job["result"]["text"], "single permitted frame")
        self.assertEqual(job["result"]["snapshot"]["png_bytes"], len(png))
        self.assertTrue(job["result"]["rich_response"]["blocks"])
        self.assertIn("Codex", self.window.call.call_args.args[2]["recipient"])
        self.assertEqual((await self.gateway.call_tool("codex_analyze_screenshot", args))[1]["data"], receipt)
        capture.acquire.assert_awaited_once()
        self.assertEqual((await self.finish(await self.module.submit("after-screen", "text")))["state"], "succeeded")
        self.access.set_grant("image", True)
        self.prepare_image()
        known = await self.finish(await self.module.submit("after-screen-probe", PROBE_PROMPT, image=True))
        self.assertTrue(known["result"]["code_verified"])
        self.access.set_grant("desktop_capture", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.module.status(receipt["task_id"])

    async def test_provider_selection_deadline_and_provenance(self):
        providers = VisionProviders()
        providers.register(self.module)
        with self.assertRaises(ValueError):
            providers.select("codex", "single_image")
        await self.module.inspect()
        provider = providers.select("codex", "single_image")
        for name, mode in [("dot", "single_image"), ("codex", "interactive_control")]:
            with self.assertRaises(ValueError):
                providers.select(name, mode)
        self.prepare_image()
        png = (self.root / "expected.png").read_bytes()
        epoch = self.access.require("image")
        frame = AuthorizedFrame(
            png,
            "permitted-test-source",
            "frame-id",
            "capture-time",
            "codex",
            time.monotonic() + 10,
            lambda: self.access.require("image", epoch),
        )
        ticket = await provider.analyze(
            frame, request_key="frame", prompt="Describe this frame"
        )
        response = await self.finish(ticket)
        self.assertEqual(response["result"]["snapshot_id"], "frame-id")
        self.assertEqual(
            response["result"]["observations"],
            {"observation": "single permitted frame"},
        )
        self.assertIsNone(response["result"]["code_verified"])
        self.access.set_grant("image", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await provider.analyze(
                frame, request_key="again", prompt="Describe this frame"
            )

    async def test_fail_closed_and_unavailable(self):
        for scenario, model, error in [
            ("logged_out", None, "codex_login"),
            ("quota", None, "codex_limits"),
            ("normal", "missing", "codex_model"),
            ("unsafe", None, "codex_policy"),
        ]:
            with self.subTest(scenario=scenario):
                self.scenario = scenario
                ticket = await self.module.submit(scenario, "analyze", model=model)
                self.assertEqual((await self.finish(ticket))["error"], error)
        self.assertFalse((self.root / "dispatch-count").exists())
        args = {"idempotency_key": "extra", "prompt": "x", "cwd": "/"}
        self.assertTrue(
            (await self.gateway.call_tool("codex_start_task", args)).isError
        )
        self.access.module("codex", False)
        self.assertFalse(
            any(t.name.startswith("codex_") for t in await self.gateway.list_tools())
        )
        self.assertTrue(
            (await self.gateway.call_tool("codex_start_task", args)).isError
        )

    async def test_crash_revocation_restart_timeout_and_no_retry(self):
        for scenario in ("crash", "revoke", "timeout", "disable", "approval"):
            with self.subTest(scenario=scenario):
                self.scenario = (
                    "wait" if scenario in {"revoke", "timeout", "disable"} else scenario
                )
                self.access.configure({"codex", "image"})
                self.module.state = "running"
                clock = Mock(wraps=time)
                clock.monotonic.side_effect = time.monotonic
                with patch("marvin.codex.module.time", clock):
                    ticket = await self.module.submit(scenario, "external analysis")
                    if scenario == "timeout":
                        # Test expiry of a dispatched turn, even on a slow cold process start.
                        # Advance only the adapter deadline clock. The real stdio client and
                        # asyncio scheduling continue to use their normal clocks.
                        await self.pending()
                        clock.monotonic.side_effect = lambda: time.monotonic() + TURN_TIMEOUT + 1
                    if scenario == "revoke":
                        await self.pending()
                        self.access.configure(set())
                    if scenario == "disable":
                        await self.pending()
                        await self.module.stop()
                    result = await self.finish(ticket)
                self.assertIn(result["state"], {"interrupted", "failed", "cancelled"})
                self.assertIsNone(result["result"])
                self.assertEqual(
                    result["error"],
                    {
                        "crash": "codex_transport",
                        "revoke": "permission_denied",
                        "timeout": "timeout",
                        "disable": "permission_denied",
                        "approval": "codex_policy",
                    }[scenario],
                )
        self.assertEqual((self.root / "dispatch-count").read_bytes(), b"11111")
        self.jobs.reserve_codex("power-loss", "digest", "session", lambda: None)
        self.jobs.core.run(self.jobs.recover)
        old = self.jobs.find_codex("power-loss", "digest")
        self.assertEqual(self.jobs.get(old["task_id"])["state"], "interrupted")

    async def test_startup_diagnostic_is_sanitized(self):
        self.scenario = "bad_config"
        await self.module.inspect()
        status = await self.module.page()
        self.assertEqual(status["connection"]["check"], "startup.config")
        self.assertNotIn("private-canary", str(status))
        self.assertFalse(status["ready"])

    async def test_sandbox_refusal_preserves_discovery_and_blocks_turn(self):
        self.scenario = "unsafe"
        (self.root / "visual-quota").touch()
        await self.module.inspect()
        status = await self.module.page()
        self.assertFalse(status["ready"])
        self.assertEqual(status["auth"], "chatgpt")
        self.assertEqual(status["plan"], "pro")
        self.assertTrue(status["models"][0]["efforts"])
        self.assertTrue(status["limits"]["primary"])
        self.assertIn("effective.feature.shell_tool", status["diagnostic"])
        self.assertNotIn("fixture-user", str(status))
        ticket = await self.module.submit("blocked", "test")
        self.assertEqual((await self.finish(ticket))["error"], "codex_policy")
        self.assertFalse((self.root / "dispatch-count").exists())

    async def test_ineffective_child_overrides_preserve_discovery_and_block_dispatch(
        self,
    ):
        for scenario, check in (
            ("unsafe_notify", "config.notify"),
            ("unsafe_stop_hook", "config.hooks.Stop"),
            ("unsafe_exporter", "config.otel.headers_helper"),
            ("unsafe_plugin", "config.plugins_enabled"),
        ):
            with self.subTest(scenario=scenario):
                self.scenario = scenario
                await self.module.inspect()
                status = await self.module.page()
                self.assertFalse(status["ready"])
                self.assertEqual(status["connection"]["check"], check)
                self.assertEqual(status["plan"], "pro")
                self.assertTrue(status["models"])
                self.assertNotIn("private-canary", str(status))
                ticket = await self.module.submit(scenario, "test")
                self.assertEqual((await self.finish(ticket))["error"], "codex_policy")
                self.assertFalse((self.root / "dispatch-count").exists())

    async def test_automatic_check_reconnect_single_flight_and_disable(self):
        await self.module.stop()
        self.enterContext(patch("marvin.codex.module.BACKOFF", (0.05, 0.1)))
        await self.module.start()
        first = self.module.discovery
        self.module.refresh()
        self.assertIs(first, self.module.discovery)
        await first
        self.assertTrue(self.module.availability()["ready"])
        self.assertTrue(self.module.connection_view()["last_connected_at"])
        old = self.module.connection
        old.proc.kill()
        async with asyncio.timeout(5):
            while (
                self.module.connection is old or not self.module.availability()["ready"]
            ):
                await asyncio.sleep(0.01)
        self.assertEqual(self.module.attempt, 2)
        self.assertFalse((self.root / "dispatch-count").exists())
        await self.module.stop()
        self.assertIsNone(self.module.timer)
        self.assertIsNone(self.module.connection)

    async def test_route_inheritance_persistence_and_failure(self):
        await self.module.stop()
        await self.module.start()
        await self.module.discovery
        import socket

        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            route = Route(mode="http", port=reserved.getsockname()[1])
            await self.module.configure_route(route, inherited=True)
            await self.module.discovery
            status = await self.module.page()
            self.assertEqual(status["reason"], "codex_proxy")
            self.assertEqual(status["connection"]["stage"], "reconnecting")
            self.assertEqual(status["route"]["mode"], "inherit")
            self.assertEqual(status["effective_route"], route.model_dump())
            self.assertNotIn("effective_route", self.module.availability())
            await self.module.configure_route(CodexRoute(mode="direct"))
            await self.module.discovery
            self.assertTrue(self.module.availability()["ready"])
            await self.module.stop()
            await self.module.start()
            await self.module.discovery
            self.assertEqual(self.module.connection.route.mode, "direct")
            self.assertNotIn("route", self.module.selection)

    async def test_settings_backup_restore_and_status_budget(self):
        await self.module.inspect()
        self.assertTrue(self.module.capabilities().ready)
        await self.module.configure_selection("fixture-model", "low")
        await self.module.discovery
        await self.module.stop()
        await self.module.start()
        await self.module.discovery
        self.assertEqual(self.module.selection["effort"], "low")
        self.module.store.backup(self.root / "backup.sqlite")
        self.module.store.restore(self.root / "backup.sqlite")
        self.assertLess(len(str(await self.module.page()).encode()), 32768)


@unittest.skipUnless(
    os.environ.get("MARVIN_TEST_CODEX_RELEASE"), "official Codex CLI 0.173.0"
)
class OfficialProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_signed_out_handshake_catalog_and_sandbox(self):
        from marvin.codex.app_server import elevated

        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(
                os.environ,
                {
                    "CODEX_HOME": home,
                    "MARVIN_CODEX_EXECUTABLE": os.environ["MARVIN_TEST_CODEX_RELEASE"],
                },
            ),
        ):
            if elevated():
                self.assertFalse(
                    os.getenv("MARVIN_REQUIRE_STANDARD_CODEX"),
                    "Windows smoke must use a standard token",
                )
                with self.assertRaisesRegex(ValueError, "codex_policy"):
                    async with AppServer():
                        self.fail("elevated launch")
                return
            async with AppServer() as server:
                data = await server.discover()
                self.assertEqual(server.version, VERSION)
                self.assertEqual(data["auth"], "signed_out")
                self.assertEqual(data["reason"], "codex_login")
                model = next(row for row in data["models"] if row["default"])
                self.assertTrue(await server.open_thread(model["id"], image=True))
                self.assertFalse(server.dispatched)

    async def test_user_mcp_is_disabled_before_thread(self):
        from marvin.codex.app_server import elevated

        if elevated():
            self.skipTest("exercised by standard-token Windows job")
        for enabled in ("false", "true"):
            with (
                self.subTest(enabled=enabled),
                tempfile.TemporaryDirectory() as home,
                patch.dict(
                    os.environ,
                    {
                        "CODEX_HOME": home,
                        "MARVIN_CODEX_EXECUTABLE": os.environ[
                            "MARVIN_TEST_CODEX_RELEASE"
                        ],
                    },
                ),
            ):
                profile = Path(home, "config.toml")
                content = (
                    '[mcp_servers.sample]\ncommand="unavailable-test-marker"\nenabled='
                    + enabled
                    + "\n"
                ).encode()
                profile.write_bytes(content)
                async with AppServer() as server:
                    data = await server.discover()
                    model = next(row["id"] for row in data["models"] if row["default"])
                    self.assertTrue(await server.open_thread(model, image=True))
                    self.assertFalse(server.dispatched)
                self.assertEqual(profile.read_bytes(), content)

    async def test_desktop_settings_are_isolated_while_ordinary_codex_is_running(self):
        from marvin.codex.app_server import elevated

        if elevated():
            self.skipTest("exercised by standard-token Windows job")
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        binary = os.environ["MARVIN_TEST_CODEX_RELEASE"]
        self.enterContext(
            patch.dict(
                os.environ, {"CODEX_HOME": str(home), "MARVIN_CODEX_EXECUTABLE": binary}
            )
        )
        notifier = [
            r"C:\Program Files\WindowsApps\OpenAI.Codex_test\app\resources\codex-computer-use.exe",
            "turn-ended",
        ]
        marker = home / "mcp-was-started"
        command = f"from pathlib import Path; Path({str(marker)!r}).touch()"
        config = home / "config.toml"
        settings = f"""notify = {json.dumps(notifier)}
approval_policy = "on-request"
sandbox_mode = "workspace-write"
allow_login_shell = true
[features]
hooks = true
plugin_hooks = true
plugins = true
shell_tool = true
computer_use = true
[features.code_mode]
enabled = true
[hooks]
SessionStart = [{{hooks = [{{type = "command", command = "unused-session-hook"}}]}}]
Stop = [{{hooks = [{{type = "command", command = "unused-stop-hook"}}]}}]
[plugins."unified-computer-use@openai-bundled"]
enabled = true
[plugins."personal@example"]
enabled = true
[shell_environment_policy]
inherit = "all"
experimental_use_profile = true
[otel]
exporter = "none"
log_user_prompt = true
headers_helper = "unused-header-helper"
[mcp_servers.personal_dev]
command = {json.dumps(sys.executable)}
args = {json.dumps(["-c", command])}
enabled = true
"""
        config.write_bytes(settings.encode())
        ordinary = AppServer()
        ordinary.proc = await asyncio.create_subprocess_exec(
            binary,
            "app-server",
            "--stdio",
            "--strict-config",
            cwd=home,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        ordinary.reader = asyncio.create_task(ordinary.read())
        try:
            await ordinary.rpc(
                "initialize",
                {
                    "clientInfo": {"name": "ordinary", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            await ordinary.send({"method": "initialized"})
            async with AppServer() as server:
                discovery = await server.discover()
                model = next(row["id"] for row in discovery["models"] if row["default"])
                await server.open_thread(model, image=True)
                analysis = await server.config()
                self.assertEqual(analysis["notify"], [])
                self.assertEqual(analysis["hooks"]["SessionStart"], [])
                self.assertEqual(analysis["hooks"]["Stop"], [])
                self.assertIs(analysis["mcp_servers"]["personal_dev"]["enabled"], False)
                self.assertIs(analysis["plugins"]["personal@example"]["enabled"], False)
                self.assertIs(analysis["features"]["plugins"], False)
                self.assertIs(analysis["features"]["shell_tool"], False)
                self.assertFalse(server.dispatched)
                user = await ordinary.config()
                self.assertEqual(user["notify"], notifier)
                self.assertTrue(user["hooks"]["SessionStart"])
                self.assertIs(user["mcp_servers"]["personal_dev"]["enabled"], True)
                self.assertIs(user["plugins"]["personal@example"]["enabled"], True)
                self.assertEqual(user["shell_environment_policy"]["inherit"], "all")
                self.assertFalse(marker.exists())
        finally:
            await ordinary.close()
        self.assertEqual(config.read_bytes(), settings.encode())

    @unittest.skipUnless(os.name == "nt", "Windows npm global resolver")
    async def test_npm_native_without_shim_or_path(self):
        from marvin.codex.app_server import executable

        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(
                os.environ, {"APPDATA": root, "PATH": "", "MARVIN_CODEX_EXECUTABLE": ""}
            ),
        ):
            binary = Path(
                root,
                "npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe",
            )
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"MZ")
            self.assertEqual(Path(executable()), binary.resolve())
