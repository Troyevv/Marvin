"""Interactive Windows CI on a disposable desktop. Only timing/size leave memory."""

import base64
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


def run(panel, out, spin, wait, call, remote, click):
    import win32api
    import win32con
    import win32gui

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
