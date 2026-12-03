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
    assert bytes.fromhex("13f7a1") * 12 not in raw, (
        "В кадр попал индикатор диалога согласия"
    )
    assert bytes.fromhex("4fd721") * 12 not in raw, "В кадр попало перекрывающее окно"
    left = bytes.fromhex("fa14ce")
    right = bytes.fromhex("12e5cf")
    for y in range(image.height):
        row = raw[y * image.width * 3 : (y + 1) * image.width * 3]
        a, b = row.find(left), row.find(right)
        if a >= 0 and a % 3 == 0 and b > a and b % 3 == 0:
            start, step = a / 3, (b - a) / (3 * 33)
            if step < 2:
                continue
            bits = [
                image.getpixel((int(start + (i + 1.5) * step), y))[0] > 128
                for i in range(32)
            ]
            return f"{int(''.join('1' if bit else '0' for bit in bits), 2):08X}"
    raise AssertionError("Код тестового окна отсутствует в пикселях")


def run(panel, out, spin, wait, call, remote, click):
    panel.consent.setColor(QColor("#13f7a1"))
    panel.grant("desktop_capture", True)
    panel.grant("desktop_metadata", True)
    panel.fixture.setFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    panel.showCaptureFixture()
    panel.fixture.requestActivate()
    spin(0.5)
    _state, _, handles = inventory()
    hwnd = int(panel.fixture.winId())
    wid = next(k for k, v in handles.items() if v == hwnd)
    window = next(w for w in call("desktop_list_windows", {}) if w["window_id"] == wid)
    assert call("desktop_get_active_window", {})["window_id"] == wid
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
            panel.fixture.requestActivate()
            spin(0.2)
        try:
            screenshot(selector, fmt)
        except AssertionError as error:
            failures.append((selector["kind"], str(error)))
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
    import win32gui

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
