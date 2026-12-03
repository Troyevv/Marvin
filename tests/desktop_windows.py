"""Interactive Windows CI on a disposable desktop. Only timing/size leave memory."""

import base64
from io import BytesIO
import json
import time

from PIL import Image
from PySide6.QtCore import Qt

from marvin.desktop.windows import inventory


def visual_code(png):
    # Read the two fiducials and 32 cells painted next to the human-readable code.
    image = Image.open(BytesIO(png)).convert("RGB")
    raw = image.tobytes()
    left = bytes.fromhex("fa14ce")
    right = bytes.fromhex("12e5cf")
    for y in range(image.height):
        row = raw[y*image.width*3:(y+1)*image.width*3]
        a, b = row.find(left), row.find(right)
        if a >= 0 and a % 3 == 0 and b > a and b % 3 == 0:
            start, step = a / 3, (b-a) / (3*33)
            if step < 2:
                continue
            bits = [image.getpixel((int(start+(i+1.5)*step), y))[0] > 128 for i in range(32)]
            return f"{int(''.join('1' if bit else '0' for bit in bits),2):08X}"
    raise AssertionError("Код тестового окна отсутствует в пикселях")


def run(panel, out, spin, wait, call, remote, click):
    panel.grant("desktop_capture", True)
    panel.grant("desktop_metadata", True)
    panel.fixture.setFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    panel.showCaptureFixture()
    panel.fixture.requestActivate()
    spin(.5)
    state, _, handles = inventory()
    hwnd = int(panel.fixture.winId())
    if hwnd not in handles.values():
        import ctypes as c
        from ctypes import wintypes as wt
        import win32gui
        from marvin.desktop.windows import physical_pixels, window_row
        with physical_pixels():
            _, monitors_by_id, _ = inventory(False)
            direct = window_row(hwnd, win32gui.GetForegroundWindow(), {v:k for k,v in monitors_by_id.items()})
            cloak, rect, affinity = wt.DWORD(), wt.RECT(), wt.DWORD()
            attr = c.windll.dwmapi.DwmGetWindowAttribute
            cloak_hr = attr(hwnd, 14, c.byref(cloak), c.sizeof(cloak))
            rect_hr = attr(hwnd, 9, c.byref(rect), c.sizeof(rect))
            affinity_ok = c.windll.user32.GetWindowDisplayAffinity(hwnd, c.byref(affinity))
            import win32api
            import win32process
            tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            prop = "Marvin.R17.CI.fixture"
            sample = 0x1234567812345678
            put = c.windll.user32.SetPropW(hwnd, prop, wt.HANDLE(sample))
            got = c.windll.user32.GetPropW(hwnd, prop)
            raise AssertionError(dict(listed=len(handles), direct=bool(direct),
                                      displays=len(monitors_by_id), monitor_match=int(win32api.MonitorFromWindow(hwnd,2)) in monitors_by_id.values(),
                                      pid_match=win32process.GetWindowThreadProcessId(hwnd)==(tid,pid),
                                      dpi=c.windll.user32.GetDpiForWindow(hwnd),
                                      property_set=put, property_matches=got==sample, property_low_match=got==0x12345678,
                                      generation_exists=bool(c.windll.user32.GetPropW(hwnd, "Marvin.Desktop.WindowGeneration.v1")),
                                      fixture_visible=win32gui.IsWindowVisible(hwnd),
                                      cloak_hr=cloak_hr, cloak=cloak.value, rect_hr=rect_hr,
                                      affinity_ok=affinity_ok, affinity=affinity.value,
                                      dimensions=(rect.right-rect.left, rect.bottom-rect.top)))
    wid = next(k for k,v in handles.items() if v == hwnd)
    window = next(w for w in call("desktop_list_windows", {}) if w["window_id"] == wid)
    assert call("desktop_get_active_window", {})["window_id"] == wid
    displays = call("desktop_list_displays", {})
    display = next(d for d in displays if d["display_id"] == window["display_id"])
    target = {"kind":"window", "window_id":wid}
    measurements = []
    codes = set()

    def screenshot(selector, fmt="image", action="approve"):
        begin = time.monotonic()
        job = remote("desktop_get_screenshot", {"target":selector, "response_format":fmt})
        wait(lambda: job.done() or panel.dialog.get("kind") == "capture" and panel.presented)
        assert not job.done(), job.result().get("structuredContent") if job.done() else None
        code = panel.fixture.property("code")
        assert code not in codes
        codes.add(code)
        assert panel.dialog["recipient"].startswith("Неизвестный получатель")
        consent = time.monotonic()
        if action == "hide":
            panel.fixture.hide()
        if action == "revoke":
            panel.grant("desktop_capture", False)
        elif action != "timeout":
            click(panel.consent, "declineDecision" if action == "deny" else "approveDecision")
        wait(job.done, 36)
        reply = job.result()
        if action != "approve":
            assert reply["isError"] and all(b["type"] != "image" for b in reply["content"])
            assert reply["structuredContent"]["code"] in {
                "deny":{"permission_denied"}, "revoke":{"permission_denied"},
                "timeout":{"permission_denied","timeout"}, "hide":{"stale_target"}
            }[action]
            return
        assert not reply["isError"], reply.get("structuredContent")
        blocks = reply["content"]
        png = base64.b64decode(blocks[-1]["data"], validate=True)
        assert visual_code(png) == code
        metadata = call("desktop_get_snapshot_metadata", {
            "snapshot_id": reply["_meta"]["snapshot_id"] if fmt == "image" else reply["structuredContent"]["data"]["snapshot_id"]
        })
        assert code not in json.dumps(metadata)
        assert [b["type"] for b in blocks] == (["image"] if fmt=="image" else ["text","image"])
        assert (Image.open(BytesIO(png)).size == (metadata["bounds"]["width"], metadata["bounds"]["height"]))
        wait(lambda: any(e["snapshot_id"] == metadata["snapshot_id"] for e in panel.desktop_info["history"]))
        entry = next(e for e in panel.desktop_info["history"] if e["snapshot_id"] == metadata["snapshot_id"])
        measurements.append(dict(kind=selector["kind"], png_bytes=len(png),
                                 to_consent_ms=round((consent-begin)*1000),
                                 **{k:entry[k] for k in ("worker_ms","cpu_ms","peak_rss_bytes","elapsed_ms")}))

    screenshot({"kind":"foreground_window"})
    screenshot(target, "with_metadata")
    screenshot({"kind":"display","display_id":display["display_id"],"revision":display["revision"]})
    screenshot({"kind":"region","bounds":window["bounds"],"revision":display["revision"]})
    screenshot(target, action="deny")
    screenshot(target, action="timeout")
    screenshot(target, action="revoke")
    panel.grant("desktop_capture", True)
    screenshot(target, action="hide")
    (out / "metrics.json").write_text(json.dumps(measurements, indent=2), encoding="utf8")
