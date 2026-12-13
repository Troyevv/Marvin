"""Record actual BAT launches on the disposable Windows acceptance desktop."""

import ctypes
from ctypes import wintypes
import json
import imageio_ffmpeg
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import win32con
import win32gui
import win32process
from pywinauto import Desktop, mouse
from PIL import ImageGrab
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc


class NotificationId(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hwnd", wintypes.HWND),
                ("uID", wintypes.UINT), ("guid", ctypes.c_ubyte * 16)]


def click_registered_icon(windows):
    # QWindowsSystemTrayIcon registers ID 0 on its own message HWND.
    for hwnd, title, _ in windows():
        if title != "QTrayIconMessageWindow":
            continue
        ident = NotificationId(ctypes.sizeof(NotificationId), hwnd, 0)
        rect = wintypes.RECT()
        hr = ctypes.windll.shell32.Shell_NotifyIconGetRect(ctypes.byref(ident), ctypes.byref(rect))
        print("QA tray", hwnd,hr,(rect.left,rect.top,rect.right,rect.bottom), flush=True)
        if hr < 0 or rect.right <= rect.left or rect.bottom <= rect.top:
            continue
        point = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        under = win32gui.WindowFromPoint(point)
        root = ctypes.windll.user32.GetAncestor(under, 2)
        if not root:
            continue
        klass = win32gui.GetClassName(root)
        in_overflow = klass in ("NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland")
        if in_overflow or (klass == "Shell_TrayWnd" and hr == 0):
            mouse.double_click(coords=point)
            return True
    return False


def open_from_notification_area(assistant, windows):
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

    def overflow():
        return any(
            activate(window)
            for klass in ("NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland")
            for window in desktop.windows(class_name=klass) if window.is_visible()
        )

    if overflow() or click_registered_icon(windows) or activate(taskbars[0]):
        return True
    for button in taskbars[0].descendants(control_type="Button"):
        if "hidden icons" in button.window_text().lower():
            button.click_input()
            for _ in range(10):
                time.sleep(.12)
                if click_registered_icon(windows) or overflow():
                    return True
            break
    return False


def drive_explorer():
    # Explorer belongs to the hosted desktop account. Keep the application
    # and its IPC client under the separate ordinary test account. The only
    # two signals accepted here mean "click this known tray icon".
    def icons():
        result=[]
        win32gui.EnumWindows(lambda h,_: result.append((h,win32gui.GetWindowText(h),False)), None)
        return [r for r in result if r[1]=="QTrayIconMessageWindow"]
    dest = Path(sys.argv[3])
    with subprocess.Popen([sys.executable, "ci/ordinary.py", *sys.argv[2:]]) as child:
        while child.poll() is None:
            for name in ("marvin", "covas"):
                request = dest / (name + ".open")
                if request.exists():
                    clicked = open_from_notification_area(name, icons)
                    print("Explorer notification click", name, clicked, flush=True)
                    request.unlink(missing_ok=True)
            time.sleep(.05)
        return child.returncode


def record(profile, target, assistant, on_open=None):
    bat = Path(__file__).resolve().parents[1] / "start_dev.bat"
    (profile / "appearance.json").write_text(
        json.dumps({"assistant": assistant, "startHidden": True})
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    args = [str(bat), "--profile", str(profile), "--port", port]
    shots, ticks = [], []
    stop = threading.Event()

    def film():
        first = ImageGrab.grab().convert("RGB")
        size = tuple(v // 2 * 2 for v in first.size)
        writer = imageio_ffmpeg.write_frames(str(target / (assistant + "-first-open.mp4")),
            size, fps=24, codec="libx264", quality=8, macro_block_size=1, ffmpeg_log_level="error")
        writer.send(None)
        epoch = time.monotonic()
        written = 0
        try:
            while not stop.is_set():
                image = ImageGrab.grab().convert("RGB")
                now = time.monotonic()
                target_frame = max(written + 1, round((now - epoch) * 24))
                data = image.crop((0, 0, *size)).tobytes()
                while written < target_frame:
                    writer.send(data)
                    written += 1
                if not ticks or now - ticks[-1] >= .09:
                    image.thumbnail((850, 560))
                    shots.append(image)
                    ticks.append(now)
                stop.wait(max(0, epoch + written / 24 - time.monotonic()))
        finally:
            writer.close()

    camera = threading.Thread(target=film, daemon=True)
    camera.start()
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

    def open_and_wait():
        for attempt in range(3):
            if os.environ.get("MARVIN_CI_TRAY_DRIVER"):
                signal = target / (assistant + ".open")
                signal.touch()
                until = time.monotonic() + 5
                while signal.exists() and time.monotonic() < until:
                    time.sleep(.05)
                assert not signal.exists(), "Desktop driver failed to acknowledge the tray click"
            else:
                open_from_notification_area(assistant, windows)
            deadline = time.monotonic() + 1.3
            while time.monotonic() < deadline:
                if visible():
                    return visible()
                time.sleep(.04)
        raise AssertionError(("The Explorer icon did not open the centre", assistant, windows()))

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

        hwnd = open_and_wait()
        start = time.monotonic()
        if on_open:
            on_open(profile, port, hwnd, target, assistant)
        else:
            time.sleep(9.6)
        boot_frames = [shot for tick, shot in zip(ticks, shots) if start + .1 < tick < start + 5.6]
        assert len({shot.resize((96,64)).tobytes() for shot in boot_frames}) > 10
        boot_frames[len(boot_frames)//2].save(target / (assistant + "-opening.png"))
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        time.sleep(0.45)
        assert not visible()
        open_and_wait()
        time.sleep(1.3)
        assert visible()
        stop.set()
        camera.join(5)
        (target / (assistant + "-scenario.json")).write_text(json.dumps({
            "entry": "explorer-notification-icon", "restored_by": "explorer-notification-icon",
            "hidden_first_seconds": 7, "first_exposure_s": round(start - ticks[0], 2),
            "elapsed_s": round(ticks[-1] - ticks[0], 2), "reopened": True
        }, indent=2))
        shots[0].save(
            target / (assistant + "-first-open.gif"),
            save_all=True,
            append_images=shots[1:],
            duration=[max(10, round((b-a)*100)*10) for a,b in zip(ticks,ticks[1:])] + [150],
            loop=0,
        )
    except BaseException:
        ImageGrab.grab().save(target / (assistant + "-failure.png"))
        print("Owned windows", windows(), flush=True)
        raise
    finally:
        stop.set()
        camera.join(5)
        ipc.request(profile, "shutdown")
        proc.wait(timeout=25)


if __name__ == "__main__":
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Disposable Windows desktop required")
    # Keep unrelated runner console output out of the recording.
    def minimize_console(hwnd, _):
        if win32gui.GetClassName(hwnd) in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        return True
    win32gui.EnumWindows(minimize_console, None)
    app = QCoreApplication([])
    if sys.argv[1] == "--drive":
        os.environ["MARVIN_CI_TRAY_DRIVER"] = "1"
        raise SystemExit(drive_explorer())
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    for assistant in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as d:
            record(Path(d), dest, assistant)
