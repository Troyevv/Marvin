"""Record actual BAT launches on the disposable Windows acceptance desktop."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import win32con
import win32gui
import win32process
from pywinauto import Desktop
from PIL import ImageGrab
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc


def open_from_notification_area(assistant):
    desktop = Desktop(backend="uia")
    taskbars = desktop.windows(class_name="Shell_TrayWnd")
    if not taskbars:
        return False

    def activate(window):
        for button in window.descendants(control_type="Button"):
            if button.window_text().upper().startswith(assistant.upper()) and button.is_visible():
                button.double_click_input()
                return True
        return False

    if activate(taskbars[0]):
        return True
    for button in taskbars[0].descendants(control_type="Button"):
        if "hidden icons" in button.window_text().lower():
            button.click_input()
            time.sleep(.25)
            for klass in ("NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland"):
                if any(activate(window) for window in desktop.windows(class_name=klass)):
                    return True
            button.click_input()
            break
    return False


def record(profile, target, assistant):
    bat = Path(__file__).resolve().parents[1] / "start_dev.bat"
    (profile / "appearance.json").write_text(
        json.dumps({"assistant": assistant, "startHidden": True})
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    args = [str(bat), "--profile", str(profile), "--port", port]
    proc = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)

    ui_pid = None

    def windows():
        result = []
        def observe(hwnd, _):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == ui_pid:
                result.append((hwnd, win32gui.GetWindowText(hwnd), bool(win32gui.IsWindowVisible(hwnd))))
            return True
        win32gui.EnumWindows(observe, None)
        return result

    def visible():
        return next((hwnd for hwnd, title, shown in windows()
                     if shown and title.startswith(assistant.upper() + " · Центр управления")), None)

    try:
        end = time.monotonic() + 55
        while time.monotonic() < end:
            try:
                ui_pid = ipc.request(profile, "status").get("ui_pid")
                if ui_pid:
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.15)
        assert ui_pid, "BAT did not start the production UI"
        time.sleep(7)
        assert not visible(), "Hidden launch unexpectedly exposed the centre"

        def frame():
            image = ImageGrab.grab().convert("RGB")
            image.thumbnail((850, 560))
            return image

        shots = [frame()]
        tray_icon = open_from_notification_area(assistant)
        if not tray_icon:
            subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
        end = time.monotonic() + 25
        while not visible() and time.monotonic() < end:
            time.sleep(0.04)
        hwnd = visible()
        assert hwnd, (ui_pid, windows())
        start = time.monotonic()
        for i in range(78):
            time.sleep(max(0, start + i * 0.1 - time.monotonic()))
            shots.append(frame())
        assert len({shot.resize((96,64)).tobytes() for shot in shots[2:56]}) > 10
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        time.sleep(0.45)
        assert not visible()
        shots.append(frame())
        ipc.request(profile, "open_ui")
        time.sleep(0.55)
        assert visible()
        for _ in range(8):
            shots.append(frame())
            time.sleep(.1)
        (target / (assistant + "-scenario.json")).write_text(json.dumps({
            "entry": "explorer-notification-icon" if tray_icon else "second-BAT",
            "hidden_first_seconds": 7, "reopened": True
        }, indent=2))
        shots[30].save(target / (assistant + "-opening.png"))
        shots[0].save(
            target / (assistant + "-first-open.gif"),
            save_all=True,
            append_images=shots[1:],
            duration=100,
            loop=0,
        )
    except BaseException:
        ImageGrab.grab().save(target / (assistant + "-failure.png"))
        print("Owned windows", windows(), flush=True)
        raise
    finally:
        ipc.request(profile, "shutdown")
        proc.wait(timeout=25)


if __name__ == "__main__":
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Disposable Windows desktop required")
    app = QCoreApplication([])
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    for assistant in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as d:
            record(Path(d), dest, assistant)
