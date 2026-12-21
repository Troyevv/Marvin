"""Interactive Windows CI on a disposable desktop. Only timing/size leave memory."""

import base64
from contextlib import contextmanager
import json
import time
from io import BytesIO

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from marvin.desktop.windows import inventory


def visual_code(png):
    # Read the two fiducials and 32 cells painted next to the human-readable code.
    image = Image.open(BytesIO(png)).convert("RGB")
    raw = image.tobytes()
    from desktop_marker import decode
    return decode(raw, image.width, image.height, image.width * 3)


def prepare_game(profile, binary):
    """Bind the observed Qt game process before enabling its disposable adapter."""
    from test_gaming import synthetic
    from marvin.gaming.profiles import load

    profiles = profile / "gaming-profiles"
    profiles.mkdir()
    spec = synthetic() | {"binaries": [binary]}
    (profiles / "synthetic.json").write_text(json.dumps(spec), encoding="utf-8")
    games, errors = load(profiles)
    assert not errors and "synthetic" in games, errors


@contextmanager
def dot_peer(port):
    """Only the disposable subscription and remote viewer are synthetic."""
    import httpx
    from unittest.mock import patch
    from marvin.desktop.assistant import Assistant
    from marvin.dot.events import Subscription

    import os
    import secrets
    transport = secrets.token_hex(32)

    def send(sub, body, key, check):
        try:
            return handle(body["data"], check)
        except Exception as exc:
            print("G11 Dot peer failed", type(exc).__name__, flush=True)
            raise ValueError("delivery") from exc

    def handle(invitation, check):
        assert invitation["game_assistant"] and "png" not in invitation
        auth = {k: invitation[k] for k in ("request_id", "device_id", "reply_token")}

        def invoke(name, **args):
            check()
            with httpx.Client(trust_env=False, timeout=10) as http:
                response = http.post(f"http://127.0.0.1:{port}/mcp",
                    headers={"Accept":"application/json, text/event-stream", "x-marvin-transport": transport},
                    json={"jsonrpc":"2.0", "id":1, "method":"tools/call",
                          "params":{"name":name, "arguments":args}})
                print("G11 Dot", name, response.status_code, flush=True)
                reply = response.json()["result"]
                assert not reply["isError"], reply.get("structuredContent", {}).get("code")
                return reply

        reply = invoke("desktop_get_screenshot", target=invitation["target"],
                       response_format="with_metadata", dot_request=auth)
        code = visual_code(base64.b64decode(reply["content"][-1]["data"], validate=True))
        context = reply["structuredContent"]["data"]["game_assistant"]
        follow = "урожай" in invitation["text"]
        assert len(context["history"]) == int(follow)
        if follow:
            game = context["game"]
            assert "gaming_query_view" in game["tools"] and "harvest" in game["views"]
            assert "corn" not in json.dumps(context)
            page = invoke("gaming_query_view", source_id=game["source_id"],
                          snapshot_id=game["snapshot_id"], view_id="harvest", limit=1)
            cells = page["structuredContent"]["data"]["items"][0]["cells"]
            value = next(c["value"] for c in cells if c["field_id"] == "yield")
            code += " / " + str(int(value))
        extra = {}
        if follow:
            extra["rich_response"] = {"version": 1, "blocks": [
                {"type": "metrics", "items": [{"label": "Урожай", "value": int(value), "unit": "т"}]}]}
        invoke("dot_answer_request", **auth, answer=code, **extra)
        return 202, b""

    original = Assistant.recipient

    def recipient(assistant, route, epoch):
        requests = assistant.requests
        if route == "dot" and requests and not requests.sub and requests.service:
            # Supply an isolated tunnel identity. The real Gateway must verify the hop.
            tunnel = assistant.desktop.panel.tunnel
            assert tunnel.child is None
            tunnel.transport_tag = transport
            # Stand in for the managed child only on this disposable loopback peer.
            tunnel._command_generation = secrets.token_hex(16)
            tunnel._command_live = lambda: True
            stamp = requests.permission_generation()
            requests.sub = Subscription("test", "https://example.org/callback", bytes(32),
                                        stamp, time.time()+300)
            requests.sender = send
        return original(assistant, route, epoch)
    with patch.object(Assistant, "recipient", recipient), patch.dict(os.environ, MARVIN_TEST_TRANSPORT=transport):
        yield


def run(panel, out, spin, wait, call, remote, click):
    import win32api
    import win32con
    import win32gui

    from PySide6.QtTest import QTest
    from PySide6.QtCore import QObject, QEvent
    from control_center_capture import visual_item
    from marvin.ui.preferences import Preferences

    host, center = panel.game_assistant, panel.window
    assert host.shortcut.active == "Ctrl+Shift+F8", host.error
    center.show()
    center.go("modules", "gaming", 0)
    wait(center.isExposed)
    click(center, "openAssistantSettings")
    click(center, "gameAssistantRoute-dot")
    click(center, "gameAssistantShortcut")
    assert panel.flightHotkeyCapturing
    QTest.keyClick(center, Qt.Key.Key_F7, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert host.shortcut.active == "Ctrl+Shift+F7", host.error
    click(center, "gameAssistantShortcut")
    panel.captureRegisteredFlightHotkey(panel.prefs.gameplayHotkey)
    assert host.error and host.shortcut.active == "Ctrl+Shift+F7"
    def persisted():
        if not panel.prefs_path.exists():
            return False
        saved = Preferences.model_validate_json(panel.prefs_path.read_bytes())
        return saved.gameAssistantKey == "Ctrl+Shift+F7" and saved.gameAssistantRoute == "dot"
    wait(persisted)
    click(center, "gameAssistantSingle")
    assert host.shortcut.active == panel.prefs.gameAssistantKey == "F8", host.error
    print("G11 Gaming: shortcut, registration conflict, saved default and single F8", flush=True)
    center.go("overview", "", 0)
    panel.consent.setColor(QColor("#13f7a1"))
    panel.grant("desktop_capture", True)
    panel.grant("desktop_metadata", True)
    panel.fixture.setFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    panel.showCaptureFixture()
    wait(panel.fixture.isExposed)
    hwnd = int(panel.fixture.winId())

    def focus_fixture():
        panel.fixture.requestActivate()
        spin(0.04)
        if win32gui.GetForegroundWindow() != hwnd:
            # Foreground lock can reject programmatic activation on the shared
            # desktop. Give input only to the exposed disposable marker window.
            point = win32gui.ClientToScreen(hwnd, (32, 32))
            win32api.SetCursorPos(point)
            assert win32gui.WindowFromPoint(point) == hwnd, "Marker is covered"
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        try:
            wait(lambda: win32gui.GetForegroundWindow() == hwnd and panel.fixture.isActive())
        except AssertionError as error:
            raise AssertionError((hwnd, win32gui.GetForegroundWindow(), panel.fixture.isExposed())) from error

    wait(lambda: not panel.access_pending)
    _state, _, handles = inventory()
    wid = next(k for k, v in handles.items() if v == hwnd)
    window = next(w for w in call("desktop_list_windows", {}) if w["window_id"] == wid)
    focus_fixture()
    active = call("desktop_get_active_window", {})["window_id"]
    assert active == wid, (active, wid, hwnd, win32gui.GetForegroundWindow())
    displays = call("desktop_list_displays", {})
    display = next(d for d in displays if d["display_id"] == window["display_id"])
    target = {"kind": "window", "window_id": wid}
    measurements = []
    codes = set()
    presented_requests = set()

    def screenshot(selector, fmt="image", action="approve"):
        begin = time.monotonic()
        job = remote(
            "desktop_get_screenshot", {"target": selector, "response_format": fmt}
        )
        wait(
            lambda: (
                job.done()
                or (
                    panel.dialog.get("kind") == "capture"
                    and panel.presented == panel.dialog.get("requestId")
                    and panel.presented not in presented_requests
                )
            )
        )
        assert not job.done(), (
            job.result().get("structuredContent") if job.done() else None
        )
        presented_requests.add(panel.presented)
        code = panel.fixture.property("code")
        assert code not in codes
        codes.add(code)
        assert panel.dialog["recipient"].startswith("Неизвестный получатель")
        consent = time.monotonic()
        if action == "minimize":
            panel.fixture.showMinimized()
        if action == "close":
            panel.fixture.close()
            panel.fixture.destroy()
        if action == "revoke":
            panel.grant("desktop_capture", False)
        elif action != "timeout":
            click(
                panel.consent,
                "declineDecision" if action == "deny" else "approveDecision",
            )
        wait(job.done, 36)
        reply = job.result()
        if action != "approve":
            assert reply["isError"] and all(
                b["type"] != "image" for b in reply["content"]
            )
            assert (
                reply["structuredContent"]["code"]
                in {
                    "deny": {"permission_denied"},
                    "revoke": {"permission_denied"},
                    "timeout": {"permission_denied", "timeout"},
                    "minimize": {"stale_target"},
                    "close": {"stale_target"},
                }[action]
            )
            return
        assert not reply["isError"], reply.get("structuredContent")
        blocks = reply["content"]
        png = base64.b64decode(blocks[-1]["data"], validate=True)
        assert visual_code(png) == code
        metadata = call(
            "desktop_get_snapshot_metadata",
            {
                "snapshot_id": reply["_meta"]["snapshot_id"]
                if fmt == "image"
                else reply["structuredContent"]["data"]["snapshot_id"]
            },
        )
        assert code not in json.dumps(metadata)
        public_fields = {key: value for key, value in reply.items() if key != "content"}
        assert code not in json.dumps(public_fields)
        assert all(
            code not in block["text"] for block in blocks if block["type"] == "text"
        )
        assert [b["type"] for b in blocks] == (
            ["image"] if fmt == "image" else ["text", "image"]
        )
        assert Image.open(BytesIO(png)).size == (
            metadata["bounds"]["width"],
            metadata["bounds"]["height"],
        )
        wait(
            lambda: any(
                e["snapshot_id"] == metadata["snapshot_id"]
                for e in panel.desktop_info["history"]
            )
        )
        entry = next(
            e
            for e in panel.desktop_info["history"]
            if e["snapshot_id"] == metadata["snapshot_id"]
        )
        measurements.append(
            dict(
                kind=selector["kind"],
                width=metadata["bounds"]["width"],
                height=metadata["bounds"]["height"],
                png_bytes=len(png),
                to_consent_ms=round((consent - begin) * 1000),
                **{
                    k: entry[k]
                    for k in (
                        "worker_ms",
                        "cpu_ms",
                        "peak_rss_bytes",
                        "after_consent_ms",
                        "elapsed_ms",
                    )
                },
            )
        )

    # Run each target independently; a missing capability must not hide a
    # working target or prevent the failure-path checks on this runner.
    failures = []
    for selector, fmt in (
        ({"kind": "foreground_window"}, "image"),
        (target, "with_metadata"),
        ({"kind": "active_window_display"}, "image"),
        ({"kind": "primary"}, "image"),
        (
            {
                "kind": "display",
                "display_id": display["display_id"],
                "revision": display["revision"],
            },
            "image",
        ),
        (
            {
                "kind": "region",
                "bounds": window["bounds"],
                "revision": display["revision"],
            },
            "image",
        ),
    ):
        if selector["kind"] in ("foreground_window", "active_window_display"):
            focus_fixture()
        try:
            screenshot(selector, fmt)
        except AssertionError as error:
            failures.append((selector["kind"], str(error)))
    # Only the paid model is replaced. Desktop Capture, recipient, task manager,
    # stdio protocol, native capture and the local consent dialog are production paths.
    panel.module("codex", True)
    wait(lambda: panel.access.enabled("codex"))
    panel.grant("codex", True)
    wait(lambda: call("codex_get_availability", {})["ready"], 30)
    def codex_frame(selector, action="approve"):
        focus_fixture()
        receipt = call("codex_analyze_screenshot", {"idempotency_key": "native-" + selector["kind"] + action,
                       "prompt": "Read the visual marker", "target": selector})
        args = {"task_id": receipt["task_id"]}
        wait(lambda: panel.dialog.get("kind") == "capture" and panel.presented == panel.dialog.get("requestId"))
        assert "OpenAI Codex" in panel.dialog["recipient"]
        code = panel.fixture.property("code")
        if action == "cancel":
            call("codex_cancel_task", args)
        else:
            click(panel.consent, "approveDecision" if action == "approve" else "declineDecision")
        wait(lambda: call("codex_get_task", args)["state"] in {"failed", "succeeded", "cancelled"}, 30)
        view = call("codex_get_task", args)
        if action == "approve":
            assert view["state"] == "succeeded", view["diagnostic"]
            assert view["result"]["text"] == code
            measurements.append({"provider": "stdio-marker-decoder", "kind": selector["kind"],
                                 "bounds": view["result"]["snapshot"]["bounds"], "verified": True})
        else:
            assert view["error"] == ("cancelled" if action == "cancel" else "permission_denied"), view
        wait(lambda: panel.dialog.get("kind") != "capture")
    for selector in (target, {"kind": "foreground_window"}, {"kind": "primary"},
                     {"kind": "display", "display_id": display["display_id"], "revision": display["revision"]},
                     {"kind": "region", "bounds": window["bounds"], "revision": display["revision"]}):
        codex_frame(selector)
    codex_frame(target, "deny")
    codex_frame(target, "cancel")
    text = call("codex_start_task", {"idempotency_key": "after-native", "prompt": "Return fixture text"})
    wait(lambda: call("codex_get_task", {"task_id": text["task_id"]})["state"] == "succeeded")
    # Real hotkey, panel IPC, overlay, WGC and independent marker decoders.
    import secrets
    if not panel.access.enabled("dot"):
        panel.module("dot", True)
        wait(lambda: panel.access.enabled("dot"))
    panel.grant("dot_events", True)
    wait(lambda: not panel.access_pending)
    import os
    from pathlib import Path
    # A virtual environment can launch a different image from sys.executable.
    # Match the actual child HWND owner as reported by Desktop.
    assert not panel.access.enabled("gaming")
    prepare_game(panel.profile, window["process"])
    wait(lambda: not panel.busy)
    panel.module("gaming", True)
    wait(lambda: panel.access.enabled("gaming"))
    panel.grant("gaming_read", True)
    panel.grant("jobs", True)
    wait(lambda: not panel.access_pending)

    from marvin.core import ipc
    saves = Path(os.environ["MARVIN_FIXTURE_SAVES"])

    def gaming(action, **fields):
        return ipc.request(panel.profile, "gaming", panel_token=panel.token, action=action, **fields)

    source = gaming("allow", folder=str(saves), game_id="synthetic")["source_id"]
    amount = 100 + secrets.randbelow(900)
    (saves / "file.garden").write_text(
        '<garden><meta><version>7</version></meta><beds>'
        f'<bed plant="corn"><tons>{amount}</tons></bed></beds></garden>')
    gaming("refresh", source_id=source)

    # Wait for the ordinary Jobs import via authenticated local IPC. No remote
    # access to the source is necessary for preparing the test.
    def imported():
        data = gaming("read", game_id="synthetic", source_id=source)
        return data.get("latest_snapshot") and data["freshness"] == "latest_known"

    wait(imported)

    class GameKeys(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.KeyPress:
                pressed.append(event.key())
            return False

    pressed = []
    observer = GameKeys()
    panel.fixture.installEventFilter(observer)
    # A modifier may already have reached the game. Keep focus there
    # until release, even if the primary key was released first.
    panel.preference("gameAssistantKey", "Ctrl+Shift+F7")
    assert host.shortcut.active == "Ctrl+Shift+F7"
    focus_fixture()
    held = []
    try:
        for key in (win32con.VK_CONTROL, win32con.VK_SHIFT, win32con.VK_F7):
            win32api.keybd_event(key, 0, 0, 0)
            held.append(key)
        wait(lambda: host.shortcut.pending is not None, 1)
        win32api.keybd_event(held.pop(), 0, win32con.KEYEVENTF_KEYUP, 0)
        spin(0.06)
        assert host.shortcut.pending and win32gui.GetForegroundWindow() == hwnd
        assert Qt.Key.Key_Shift in pressed and Qt.Key.Key_F7 not in pressed, pressed
    finally:
        for key in reversed(held):
            win32api.keybd_event(key, 0, win32con.KEYEVENTF_KEYUP, 0)
    wait(lambda: host.composer and host.composer.isActive())
    assert not any(win32api.GetAsyncKeyState(k) & 0x8000 for k in held)
    host.hide()
    wait(lambda: not host.composer.isVisible() and not host.closing)
    panel.preference("gameAssistantKey", "F8")
    assert host.shortcut.active == "F8"
    print("G11 chord: Shift delivered, F7 reserved, focus moved after release", flush=True)

    for route, theme in (("codex", "marvin"), ("dot", "covas")):
        panel.preference("assistant", theme)
        for index in range(2):
            marker = secrets.token_hex(4).upper()
            panel.fixture.setProperty("code", marker)
            focus_fixture()
            if index:
                assert win32gui.GetForegroundWindow() == hwnd
                click(host.card, "gameFollow")
            else:
                if host.last:
                    # Reopen the previous result, then start a new conversation.
                    host.toggle()
                    wait(host.card.isVisible)
                    assert not host.card.isActive() and win32gui.GetForegroundWindow() == hwnd
                pressed.clear()
                win32api.keybd_event(win32con.VK_F8, 0, 0, 0)
                try:
                    wait(lambda: host.shortcut.pending is not None, 1)
                    assert win32gui.GetForegroundWindow() == hwnd
                finally:
                    win32api.keybd_event(win32con.VK_F8, 0, win32con.KEYEVENTF_KEYUP, 0)
            wait(lambda: host.composer and host.composer.isVisible() and host.composer.isActive())
            assert host.target() == wid
            if not index:
                assert Qt.Key.Key_F8 not in pressed and Qt.Key.Key_Shift not in pressed, pressed
                assert not any(win32api.GetAsyncKeyState(k) & 0x8000 for k in
                               (win32con.VK_F8, win32con.VK_SHIFT, win32con.VK_CONTROL))
                assert host.shortcut.pending is None
            if route == "codex" and not index:
                assert host.state["route"] == "dot"  # New conversation uses the saved default.
            host.select(host.state["index"], route)
            assert panel.prefs.gameAssistantRoute == "dot"
            assert not host.state["reasons"][route], host.state["reasons"]
            question = host.composer.findChild(QObject, "gameQuestion")
            assert question.property("activeFocus")
            if index:
                wait(lambda: host.composer.property("reveal") == 1)
                question.setProperty("text", "Какой маркер и какой урожай?")
            else:
                QTest.keyClick(host.composer, Qt.Key.Key_A)
            start = time.monotonic()
            if index:
                click(host.composer, "gameSend")
            else:
                QTest.keyClick(host.composer, Qt.Key.Key_Return)
            assert win32gui.GetForegroundWindow() == hwnd, "Game must regain focus on submit"
            released = round(1000 * (time.monotonic()-start))
            assert not host.card.isVisible()
            wait(lambda: not host.composer.isVisible())
            try:
                wait(lambda: host.state.get("done") or panel.dialog.get("kind") == "capture", 25)
            except AssertionError as exc:
                raise AssertionError((route, index, host.state["stage"], host.state["sent"])) from exc
            assert win32gui.GetForegroundWindow() == hwnd, "Reply stole focus"
            assert panel.dialog.get("kind") != "capture"
            failure = panel.profile / "fixture-failure"
            assert host.state["stage"] == "done", (
                route, index, host.state.get("text"), host.state.get("details"),
                failure.read_text() if failure.exists() else None,
            )
            assert host.state["details"].startswith("Gaming"), host.state["details"]
            if route == "codex":
                assert ("gaming_query_view" in host.state["details"]) == bool(index)
            assert host.card.isVisible() and not host.card.isActive()
            expected = marker + (f" / {amount}" if index else "")
            assert host.state["text"] == expected
            assert host.card.findChild(QObject, "gameResponse").property("markdown") == expected
            assert expected in visual_item(host.card, "responseText-0").property("text")
            if index:
                assert host.state["rich"]["blocks"][0]["items"][0]["value"] == amount
                assert visual_item(host.card, "responseBlock-1").isVisible()
                print("G11", route, "MCP value rendered as a metric", flush=True)
            elapsed = round(1000 * (time.monotonic()-start))
            measurements.append(dict(provider=route, question=index, elapsed_ms=elapsed, focus_ms=released, verified=True))
            print("G11", route, index, "marker verified in", elapsed, "ms, focus", released, "ms", flush=True)
            if index:
                host.hide()
                wait(lambda: not host.card.isVisible())
    panel.fixture.removeEventFilter(observer)
    gaming("revoke", source_id=source)
    panel.grant("gaming_read", False)
    # One painted decision, two actual WGC captures on the same local hop,
    # then the very same request must go back to manual consent.
    for grant in ("system_command", "operations", "jobs"):
        panel.grant(grant, True)
    wait(lambda: not panel.access_pending)
    tag = os.environ["MARVIN_TEST_TRANSPORT"]
    first = remote("system_prepare_command", dict(shell="cmd", command="echo marker",
                   cwd=str(panel.profile), timeout=10, idempotency_key="capture-session"), transport=tag)
    wait(first.done)
    plan = first.result()["structuredContent"]["data"]
    assert plan["state"] == "awaiting_approval" and plan["verification_code"]
    wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented == panel.dialog["digest"])
    click(panel.consent, "approveCommandSession")
    wait(lambda: panel.command_session.get("id") == plan["operation_id"])
    wait(lambda: panel.dialog.get("kind") == "result")
    panel.closeDialog()
    for revision in (0, 1):
        if revision:
            bar = visual_item(center, "commandSessionBar")
            collapsed = bar.height()
            click(center, "extendCommandSession")
            # The second row becomes visible before Qt lays it out inside the bar.
            wait(lambda: bar.property("extending") and bar.height() > collapsed)
            click(center, "confirmCommandExtension")
            assert not bar.property("extending")
            wait(lambda: panel.command_session.get("revision") == 1)
        previous = panel.fixture.property("code")
        job = remote("desktop_get_screenshot", {"target": target}, transport=tag)
        wait(lambda: job.done() or panel.dialog.get("kind") == "capture")
        assert job.done() and not job.result()["isError"], "Expected automatic WGC frame"
        marker = panel.fixture.property("code")
        assert marker != previous
        png = base64.b64decode(job.result()["content"][-1]["data"], validate=True)
        assert visual_code(png) == marker
        print("Session WGC marker verified over HTTP MCP, revision", revision, flush=True)
    click(center, "stopCommandSession")
    wait(lambda: not panel.command_session)
    job = remote("desktop_get_screenshot", {"target": target}, transport=tag)
    wait(lambda: job.done() or panel.dialog.get("kind") == "capture")
    assert not job.done()
    click(panel.consent, "declineDecision")
    wait(job.done)
    assert job.result()["isError"] and all(b["type"] != "image" for b in job.result()["content"])
    panel.grant("system_command", False)
    panel.grant("operations", False)
    wait(lambda: not panel.access_pending)
    # A different window from the same PID covers every pixel of the selected one.
    cover = QWidget(
        None,
        Qt.WindowType.Window
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint,
    )
    cover.setStyleSheet("background-color: #4fd721")
    cover.setGeometry(panel.fixture.frameGeometry().adjusted(-5, -5, 5, 5))
    cover.show()
    cover.raise_()
    cover.activateWindow()

    wait(lambda: win32gui.GetForegroundWindow() == int(cover.winId()))
    assert call("desktop_get_active_window", {})["window_id"] != wid
    try:
        screenshot(target)
    finally:
        cover.close()
    screenshot(target, action="deny")
    screenshot(target, action="timeout")
    screenshot(target, action="revoke")
    panel.grant("desktop_capture", True)
    screenshot(target, action="minimize")
    panel.fixture.showNormal()
    spin(0.4)
    screenshot(target, action="close")
    assert all(w["window_id"] != wid for w in call("desktop_list_windows", {}))
    assert not list(panel.profile.rglob("*.png")), "PNG обнаружен в профиле"

    (out / "metrics.json").write_text(
        json.dumps(measurements, indent=2), encoding="utf8"
    )
    assert not failures, failures
