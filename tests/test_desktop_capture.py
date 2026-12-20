import asyncio
import base64
from datetime import UTC, datetime
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock

from pydantic import TypeAdapter, ValidationError

from marvin.desktop.contracts import Display, Inventory, Rect, Target, Window
from marvin.desktop.service import DesktopCapture
from marvin.desktop.targets import bind, verify
from marvin.mcp.access import LocalAccess
from marvin.mcp.desktop_tools import MCPRecipient
from marvin.mcp.probe import Probe, create_server

A, B, W, REV = [c * 32 for c in "abcd"]
BOX = Rect(x=-1280, y=0, width=1280, height=1024)


def fixture():
    def screen(key, x, primary):
        box = BOX.model_copy(update={"x": x})
        return Display(
            display_id=key,
            name=key[:3],
            primary=primary,
            bounds=box,
            work_area=box,
            dpi=96 if primary else 144,
            orientation_degrees=0,
            active_window_display=not primary,
            revision=REV,
        )

    window = Window(
        window_id=W,
        pid=9,
        process="editor.exe",
        display_id=A,
        bounds=BOX,
        visible=True,
        minimized=False,
        foreground=True,
        dpi=144,
    )
    return Inventory(
        displays=[screen(A, -1280, False), screen(B, 0, True)], windows=[window]
    )


def target(kind, **kwargs):
    return TypeAdapter(Target).validate_python(dict(kind=kind, **kwargs))


class Binding(TestCase):
    def test_selectors_and_cross_monitor_region(self):
        state = fixture()
        self.assertEqual(bind(target("primary"), state).source_id, B)
        self.assertEqual(bind(target("active_window_display"), state).source_id, A)
        self.assertEqual(bind(target("foreground_window"), state).source_id, W)
        self.assertEqual(
            bind(target("display", revision=REV, display_id=A), state).bounds, BOX
        )
        rect = Rect(x=-100, y=50, width=240, height=60)
        region = bind(target("region", bounds=rect, revision=REV), state)
        self.assertEqual(region.bounds, rect)
        self.assertEqual([d.display_id for d in region.displays], [A, B])
        with self.assertRaisesRegex(ValueError, "stale_target"):
            bind(target("display", revision=A, display_id=A), state)
        with self.assertRaisesRegex(ValueError, "size_limit"):
            bind(
                target(
                    "region",
                    revision=REV,
                    bounds=Rect(x=0, y=0, width=9000, height=9000),
                ),
                state,
            )

    def test_pin_survives_focus_but_rejects_geometry_lifetime_or_topology_changes(self):
        state = fixture()
        for selector in ["active_window_display", "foreground_window", "window"]:
            bound = bind(
                target(selector, **({"window_id": W} if selector == "window" else {})),
                state,
            )
            w = state.windows[0]
            verify(
                bound,
                state.model_copy(
                    update={"windows": [w.model_copy(update={"foreground": False})]}
                ),
            )
            for changes in [
                {"windows": []},
                {"windows": [w.model_copy(update={"minimized": True})]},
                {"windows": [w.model_copy(update={"window_id": A})]},
                {"windows": [w.model_copy(update={"dpi": 120})]},
                {"displays": []},
                {"displays": [state.displays[1].model_copy(update={"revision": B})]},
            ]:
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    verify(bound, state.model_copy(update=changes))

    def test_rejects_spoofed_and_overbroad_selectors(self):
        for fields in [
            {"kind": "primary", "source": "Dot"},
            {"kind": "window", "pid": 9},
            {"kind": "display", "display_id": A},
            {"kind": "all"},
        ]:
            with self.assertRaises(ValidationError):
                TypeAdapter(Target).validate_python(fields)


class CapturePolicy(IsolatedAsyncioTestCase):
    def setUp(self):
        self.access = LocalAccess()
        self.access.configure({"desktop_capture", "desktop_metadata"})
        self.panel = Mock(access=self.access)
        self.panel.call.return_value = True
        self.probe = Probe(Mock(), self.panel, self.access)
        self.service = self.probe.desktop = DesktopCapture(self.panel, self.probe.check)
        self.service.inventory = AsyncMock(return_value=fixture())
        self.png = b"synthetic test bytes"
        self.stamp = datetime.now(UTC)
        self.service.acquire = AsyncMock(return_value=(self.png, [self.stamp], {}))
        self.gateway = create_server(self.probe)
        self.args = {"target": {"kind": "foreground_window"}}

    async def test_assistant_error_stages_and_private_diagnostics(self):
        from marvin.core.ipc import AssistantCommand
        from marvin.desktop.assistant import Assistant, Turn
        from unittest.mock import patch

        self.access.module("codex", True)
        self.access.configure({"desktop_capture", "codex"})
        self.panel.panel_token = "a" * 64
        sol = Mock(state="running", assistant_account="owner")
        sol.sol_account.return_value = "owner"
        assistant = Assistant(self.service, {"codex": sol}, None)
        self.addAsyncCleanup(assistant.close)
        async def submit():
            cmd = AssistantCommand(op="game_assistant", action="open", panel_token=self.panel.panel_token)
            offer = await assistant.command(cmd)
            await assistant.command(cmd.model_copy(update=dict(action="submit", question="private question",
                                                               generation=offer["generation"], window_id=W)))
            await assistant.turn.task
            return assistant.turn

        async def send(turn):
            await turn.capture()
            await turn.gather_context()
            if phase == "context":
                with patch.object(turn, "context", side_effect=ValueError("private source")):
                    turn.prompt()
            if phase == "auth":
                raise ValueError("codex_login")
            if phase == "send":
                raise ValueError("codex_transport")
            turn.transferred()
            raise ValueError("codex_protocol")

        sol.ask_sol = send
        for phase, expected in (("capture", "захватить кадр"), ("context", "игрового контекста"),
                                ("auth", "Войдите в Codex"), ("send", "отправить запрос"),
                                ("response", "получить ответ")):
            self.service.acquire.side_effect = ValueError("private path") if phase == "capture" else None
            with self.assertLogs("marvin.desktop.assistant", "WARNING") as logs:
                turn = await submit()
            self.assertEqual(turn.stage, "error")
            self.assertEqual(turn.sent, phase == "response")
            self.assertIn(expected, turn.text)
            self.assertIn("phase=" + phase, logs.output[-1])
            self.assertNotIn("private", turn.text + str(logs.output))
            self.assertIsNone(turn.frame)

        async def without_context(turn):
            await turn.capture()
            await turn.gather_context()
            self.assertIn('"available":false', turn.prompt())
            turn.transferred()
            return "answer"

        sol.ask_sol = without_context
        with patch.object(Turn, "read_source", side_effect=TimeoutError()):
            turn = await submit()
        self.assertEqual(turn.stage, "done")
        self.assertIn("Контекст", turn.view()["contextNote"])
        self.assertEqual(self.service.acquire.await_count, 6)
        self.panel.call.assert_not_called()

    async def test_skipped_windows_are_partial(self):
        self.service.inventory.return_value = fixture().model_copy(update={"skipped_windows": 2})
        reply = await self.gateway.call_tool("desktop_list_windows", {})
        self.assertEqual(reply[1]["meta"]["completeness"], "partial")
        self.assertIn("windows_unavailable:2", reply[1]["meta"]["limitations"])

    async def test_response_modes_catalogue_and_private_history(self):
        schemas = {t.name: t for t in await self.gateway.list_tools()}
        self.assertIn("desktop_list_displays", schemas)
        from pathlib import Path
        import json
        import jsonschema
        from marvin.core.event_schema import REQUEST
        published = json.loads((Path(__file__).resolve().parents[1] /
            "docs/integration/Marvin-Gaming/assistant-mcp.json").read_text(encoding="utf-8"))
        contract = published["desktop_get_screenshot"]
        self.assertEqual(contract["inputSchema"], schemas["desktop_get_screenshot"].inputSchema)
        self.assertEqual(published["event"], REQUEST)
        jsonschema.validate(contract["example"], contract["inputSchema"])
        self.assertNotIn(
            "source", schemas["desktop_get_screenshot"].inputSchema["properties"]
        )
        for fmt in ("image", "with_metadata"):
            reply = await self.gateway.call_tool(
                "desktop_get_screenshot", dict(self.args, response_format=fmt)
            )
            self.assertFalse(reply.isError, reply)
            self.assertEqual(base64.b64decode(reply.content[-1].data), self.png)
            entry = self.service.recent[0]
            self.assertEqual(entry["recipient"], MCPRecipient.label)
            self.assertNotIn(self.png.decode(), str(entry))
            self.assertEqual(entry["metadata"]["source_id"], W)
            if fmt == "image":
                self.assertEqual([b.type for b in reply.content], ["image"])
                self.assertIsNone(reply.structuredContent)
                self.assertEqual(reply.meta["snapshot_id"], entry["snapshot_id"])
            else:
                self.assertEqual(
                    reply.structuredContent["data"]["snapshot_id"], entry["snapshot_id"]
                )
        self.assertEqual(self.panel.call.call_count, 2)
        self.assertNotEqual(
            self.service.recent[0]["snapshot_id"], self.service.recent[1]["snapshot_id"]
        )

    async def test_denial_timeout_closed_ui_and_spoofing(self):
        for code in ("permission_denied", "timeout", "source_unavailable"):
            self.panel.call.side_effect = ValueError(code)
            reply = await self.gateway.call_tool("desktop_get_screenshot", self.args)
            self.assertEqual(reply.structuredContent["code"], code)
            self.assertEqual([c.type for c in reply.content], ["text"])
        self.service.acquire.assert_not_called()
        reply = await self.gateway.call_tool(
            "desktop_get_screenshot", self.args | {"source": "Dot"}
        )
        self.assertEqual(reply.structuredContent["code"], "invalid_argument")

    async def test_revalidate_at_capture_and_at_transfer(self):
        for after in (1, 2, 3):
            changed = fixture().model_copy(update={"windows": []})
            self.service.inventory.side_effect = [fixture()] * after + [changed]
            reply = await self.gateway.call_tool("desktop_get_screenshot", self.args)
            self.assertEqual(reply.structuredContent["code"], "stale_target", reply)
            self.assertEqual([b.type for b in reply.content], ["text"])

    async def test_switching_the_provider_session_requires_new_consent(self):
        from marvin.desktop.contracts import Destination

        recipient = MCPRecipient("image")
        recipient.destination = Destination(
            "vision_provider", "session-one", "Local adapter"
        )

        async def switch(*_):
            recipient.destination = Destination(
                "vision_provider", "session-two", "Local adapter"
            )
            return self.png, [self.stamp], {}

        self.service.acquire.side_effect = switch
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.service.deliver(target("primary"), recipient)
        self.assertNotIn("metadata", self.service.recent[0])

    async def test_local_target_change_does_not_grant_capture_or_revoke_system_tickets(
        self,
    ):
        self.access.configure({"desktop_capture", "operations"})
        capture = self.access.require("desktop_capture")
        system = self.access.require("operations")
        self.access.invalidate_capture()
        self.access.require("operations", system)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_capture", capture)
        self.access.set_grant("desktop_capture", False)
        self.access.invalidate_capture()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_capture")

    async def test_revocation_cannot_be_repaired_by_regrant(self):
        async def revoke(*_):
            self.access.set_grant("desktop_capture", False)
            self.access.set_grant("desktop_capture", True)
            return self.png, [self.stamp], {}

        self.service.acquire.side_effect = revoke
        reply = await self.gateway.call_tool("desktop_get_screenshot", self.args)
        self.assertEqual(reply.structuredContent["code"], "permission_denied")
        self.assertNotIn("metadata", self.service.recent[0])

    async def test_inventory_has_separate_permission_and_never_captures(self):
        self.access.configure({"desktop_metadata"})
        for name in (
            "desktop_list_displays",
            "desktop_list_windows",
            "desktop_get_active_window",
        ):
            reply = await self.gateway.call_tool(name, {})
            self.assertFalse(getattr(reply, "isError", False))
        self.assertTrue(
            (await self.gateway.call_tool("desktop_get_screenshot", self.args)).isError
        )
        self.service.acquire.assert_not_called()
        self.panel.call.assert_not_called()

    async def test_parallel_request_cannot_share_consent(self):
        entered = asyncio.Event()

        async def hold(*_):
            entered.set()
            await asyncio.Future()

        self.service.acquire.side_effect = hold
        task = asyncio.create_task(
            self.service.deliver(target("primary"), MCPRecipient("image"))
        )
        await entered.wait()
        with self.assertRaisesRegex(ValueError, "busy"):
            await self.service.deliver(target("primary"), MCPRecipient("image"))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.service.phase, "idle")
        self.assertEqual(self.service.recent[0]["status"], "cancelled")
