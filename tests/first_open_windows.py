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
from PIL import ImageGrab
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc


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

    def visible():
        hwnd = win32gui.FindWindow(None, assistant.upper() + " · Центр управления")
        return hwnd if hwnd and win32gui.IsWindowVisible(hwnd) else None

    try:
        end = time.monotonic() + 55
        while time.monotonic() < end:
            try:
                if ipc.request(profile, "status").get("ui_pid"):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.15)
        time.sleep(7)
        assert not visible(), "Hidden launch unexpectedly exposed the centre"

        def frame():
            image = ImageGrab.grab().convert("RGB")
            image.thumbnail((850, 560))
            return image

        shots = [frame()]
        subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
        end = time.monotonic() + 25
        while not visible() and time.monotonic() < end:
            time.sleep(0.04)
        hwnd = visible()
        assert hwnd
        start = time.monotonic()
        for i in range(78):
            time.sleep(max(0, start + i * 0.1 - time.monotonic()))
            shots.append(frame())
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        time.sleep(0.45)
        assert not visible()
        shots.append(frame())
        ipc.request(profile, "open_ui")
        time.sleep(0.55)
        assert visible()
        shots.extend(frame() for _ in range(2))
        shots[0].save(
            target / (assistant + "-first-open.gif"),
            save_all=True,
            append_images=shots[1:],
            duration=100,
            loop=0,
        )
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
