"""Record normal BAT / runtime / UI processes on the disposable Windows desktop.

The producer communicates only through the public HTTP MCP endpoint. Window
geometry and pixels are read by a separate process from the Windows desktop.
"""

import ctypes
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import win32api
import win32con
import win32gui

from marvin.mcp.access import LocalAccess


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("marvin_update_message", "marvin_get_stream_status", "marvin_show_message", "marvin_get_message_status")


def wait_for(condition, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(.06)
    raise AssertionError(f"Timed out waiting for {condition}")


class DesktopRecording:
    def __init__(self, profile, destination):
        self.title = profile.upper() + " · Ответ"
        self.destination = destination
        self.phase = "startup"
        self.samples = []
        self.stop = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.record)

    def window(self):
        visible = []
        def inspect(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd).startswith(self.title):
                visible.append(hwnd)
        win32gui.EnumWindows(inspect, None)
        return next(iter(visible), None)

    def record(self):
        import imageio_ffmpeg
        from PIL import ImageGrab

        writer = None
        try:
            work = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), 1))["Work"]
            right, bottom = work[2:]
            width = min(880, right - work[0]) // 2 * 2
            height = min(740, bottom - work[1]) // 2 * 2
            left, top = right - width, bottom - height
            rate = 24
            writer = imageio_ffmpeg.write_frames(str(self.destination), (width, height), fps=rate,
                                                  codec="libx264", quality=8, macro_block_size=1,
                                                  ffmpeg_log_level="error")
            writer.send(None)
            start = time.monotonic()
            written = 0
            while not self.stop.is_set():
                phase = self.phase
                hwnd = self.window()
                rect = win32gui.GetWindowRect(hwnd) if hwnd else None
                frame = ImageGrab.grab(bbox=(left, top, right, bottom)).convert("RGB")
                elapsed = time.monotonic() - start
                if rect:
                    x, y, end_x, end_y = rect
                    dpi = ctypes.windll.user32.GetDpiForWindow(hwnd) / 96
                    logical_width = (end_x-x)/dpi
                    # Sample only the middle of the signal, away from the title and actions.
                    inset = 25 if logical_width >= 610 else 17
                    band = frame.crop((x-left + round(75*dpi), y-top + round((inset+51)*dpi),
                                       end_x-left-round(75*dpi), y-top + round((inset+69)*dpi)))
                    self.samples.append(dict(t=round(elapsed, 3), phase=phase, rect=rect,
                                             wave=hashlib.sha256(band.tobytes()).hexdigest()[:16]))
                target = max(written+1, round(elapsed*rate))
                data = frame.tobytes()
                while written < target:
                    writer.send(data)
                    written += 1
                self.stop.wait(max(0, start + written/rate - time.monotonic()))
        except Exception as exc:
            self.error = exc
        finally:
            if writer is not None:
                writer.close()

    def close(self):
        self.stop.set()
        self.thread.join(12)
        assert not self.thread.is_alive()
        if self.error:
            raise self.error


def exercise(profile, out, name, *, smoke=False):
    # Only the private acceptance profile grants the non-sensitive message capability.
    LocalAccess(profile).set_policy("message", "always")
    (profile / "appearance.json").write_text(json.dumps(dict(assistant=name, startHidden=True, anchor=8,
        typingSpeed=64, offset=20, width=460, widthMode="adaptive", maxHeightPercent=76, duration=3, opacity=100)))
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    command = [str(ROOT / "start_dev.bat"), "--profile", str(profile), "--port", str(port)]
    env = os.environ | {"MARVIN_NO_PAUSE": "1"}
    camera = DesktopRecording(name, out / (name + "-external.mp4"))
    trace = []
    proc = subprocess.Popen(command, cwd=ROOT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15,
                          headers={"Accept": "application/json, text/event-stream"}) as client:
            def rpc(method, params):
                result = client.post("/mcp", json={"jsonrpc":"2.0","id":1,"method":method,"params":params})
                result.raise_for_status()
                return result.json()["result"]

            def connected():
                try:
                    return rpc("initialize", dict(protocolVersion="2025-03-26", capabilities={},
                                                  clientInfo=dict(name="external-overlay-check", version="1")))
                except httpx.TransportError:
                    return None

            wait_for(connected, 80)
            catalogue = {t["name"]: t["inputSchema"] for t in rpc("tools/list", {})["tools"] if t["name"] in TOOLS}
            published = ROOT / "docs/integration/message-tools.schema.json"
            assert set(catalogue) == set(TOOLS)
            assert catalogue == json.loads(published.read_text(encoding="utf8")), "Published tools/list schemas changed"
            (out/"tools-list.json").write_text(json.dumps(catalogue, ensure_ascii=False, indent=2), encoding="utf8")

            def call(tool, **args):
                result = rpc("tools/call", dict(name=tool, arguments=args))
                assert not result["isError"], result
                data = result["structuredContent"]["data"]
                trace.append(dict(tool=tool, arguments=args, receipt=data))
                return data

            def update(mid, rev, op, **fields):
                return call(TOOLS[0], message_id=mid, revision=rev, update=dict(op=op, **fields))

            def new(mid, title):
                return update(mid, 1, "create", title=title, source="Внешний MCP-клиент",
                              response={"version":1,"blocks":[{"type":"markdown","text":"Окно открыто. Ожидается следующий блок."}]})

            # HTTP starts before the UI supervisor restores this private profile's grant.
            # An absent message returns source_unavailable only after the real grant check.
            def ready_to_deliver():
                result = rpc("tools/call", dict(name=TOOLS[3], arguments={"message_id":"never-created"}))
                code = result["structuredContent"].get("code")
                if code == "permission_denied":
                    time.sleep(.25)
                    return False
                assert code == "source_unavailable", result
                return True

            wait_for(ready_to_deliver, 45)
            if smoke:
                mid = "ci-overlay-smoke"
                new(mid, "Проверка доставки")
                wait_for(camera.window)
                wait_for(lambda: call(TOOLS[1], message_id=mid)["delivery"] == "displayed")
                assert update(mid, 2, "finish")["stream_state"] == "complete"
                return
            # Hide the CI runner console on this disposable desktop before capturing pixels.
            def hide_console(hwnd, _):
                if win32gui.GetClassName(hwnd) in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
                    win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            win32gui.EnumWindows(hide_console, None)
            assert win32api.GetCursorPos() == (3, 3), "Pointer must stay outside the overlay"
            camera.thread.start()
            camera.phase = "ready"
            call(TOOLS[2], message_id="ready", title="Готовый ответ", source="Внешний MCP-клиент",
                 content_markdown="Ответ целиком доставлен одним вызовом. Текст раскрывается локально.\n\nСледующее сообщение будет поступать отдельными ревизиями.")
            wait_for(camera.window)
            wait_for(lambda: not camera.window(), 15)
            camera.phase = "create"
            mid = "external-stream"
            new(mid, "Проверка доставки")
            wait_for(lambda: call(TOOLS[1], message_id=mid)["delivery"] == "displayed")
            time.sleep(1.2)
            camera.phase = "open-no-updates"
            time.sleep(3.5)
            assert camera.window(), "An open stream expired before finish"
            camera.phase = "append"
            update(mid, 2, "append", blocks=[{"type":"heading","level":2,"text":"Последовательные обновления"},
                        {"type":"markdown","text":"Этот абзац пришёл вторым вызовом, уже после открытия окна."}])
            time.sleep(1.4)
            camera.phase = "structured"
            update(mid, 3, "append", blocks=[{"type":"table","columns":["Ревизия","Операция","Принятые блоки"],
                "rows":[[1,"Создание",1],[2,"Добавление",2],[3,"Добавление таблицы",1]]}])
            time.sleep(1.4)
            camera.phase = "replace"
            update(mid, 4, "replace", index=0, block={"type":"status","tone":"success","text":"Все блоки доставлены"})
            time.sleep(1.2)
            camera.phase = "finish"
            assert update(mid, 5, "finish")["stream_state"] == "complete"
            wait_for(lambda: not camera.window(), 15)
            # Finish while a newly appended paragraph still has several seconds to reveal.
            camera.phase = "typing-open"
            new("typing-tail", "Завершение во время печати")
            wait_for(lambda: call(TOOLS[1], message_id="typing-tail")["delivery"] == "displayed")
            time.sleep(1)
            camera.phase = "typing-append"
            paragraph = ("Этот абзац доставлен отдельной ревизией. "
                         "Отправитель уже может завершить поток, пока Marvin ещё раскрывает полученный текст. ")
            update("typing-tail", 2, "append", blocks=[{"type":"markdown","text":paragraph * 4}])
            time.sleep(.45)
            camera.phase = "typing-finished"
            assert update("typing-tail", 3, "finish")["stream_state"] == "complete"
            time.sleep(3.8)
            assert camera.window(), "The popup expired while locally revealing the final paragraph"
            wait_for(lambda: not camera.window(), 20)
            for end, state, label in (("error","error","Ошибка источника"), ("cancel","cancelled","Отмена отправителем")):
                camera.phase = end+"-open"
                new(end, label)
                wait_for(lambda: call(TOOLS[1], message_id=end)["delivery"] == "displayed")
                time.sleep(.6)
                camera.phase = end
                assert update(end, 2, end, detail=label)["stream_state"] == state
                wait_for(lambda: not camera.window(), 15)
    except Exception:
        # Include only Marvin window identities and this isolated profile's delivery receipt.
        def describe(hwnd, _):
            title = win32gui.GetWindowText(hwnd)
            if any(word in title.upper() for word in ("MARVIN", "COVAS")):
                print("Marvin window", repr(title), bool(win32gui.IsWindowVisible(hwnd)))
        win32gui.EnumWindows(describe, None)
        if trace:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              headers={"Accept":"application/json, text/event-stream"}) as client:
                print("Last one-shot receipt", rpc("tools/call", dict(name=TOOLS[3], arguments={"message_id":"ready"})).get("structuredContent"))
        raise
    finally:
        camera.stop.set()
        if camera.thread.ident:
            camera.thread.join(12)
        if proc.poll() is None:
            subprocess.run(command + ["--stop"], cwd=ROOT, env=env, timeout=25, check=False)
            proc.wait(timeout=20)
        (out/(name+"-receipts.json")).write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf8")
        (out/(name+"-frames.json")).write_text(json.dumps(camera.samples), encoding="utf8")
    camera.close()
    steady = [s for s in camera.samples if s["phase"] == "open-no-updates"]
    assert len({s["wave"] for s in steady}) >= 6, "Static wave in the actual overlay"
    assert len({tuple(s["rect"]) for s in steady}) == 1
    rects = [s["rect"] for s in camera.samples if s["phase"] in ("open-no-updates","append","structured")]
    assert len({(r[0],r[1]) for r in rects}) > 2 and len({(r[2],r[3]) for r in rects}) == 1
    assert all(any(s["phase"] == phase for s in camera.samples) for phase in ("ready","error","finish","cancel"))


if __name__ == "__main__":
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    smoke = "--smoke" in sys.argv[2:]
    for assistant in (("marvin",) if smoke else ("marvin", "covas")):
        with tempfile.TemporaryDirectory() as directory:
            exercise(Path(directory), output, assistant, smoke=smoke)
