"""On the disposable Windows desktop, send a fresh append through the normal runtime.

The stand-in game window records mouse presses. Test input is restricted to that
window after checking its foreground handle, geometry and the expected overlay.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from test_game_projections import LOGIN, journal


def target(mode, marker):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication([])

    class Target(QWidget):
        def mousePressEvent(self, event):
            marker.write_text("received", encoding="ascii")

    w = Target()
    w.setWindowTitle("R2.4 flight fixture")
    w.setStyleSheet("background: #102030")
    if mode == "borderless":
        w.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        w.setGeometry(app.primaryScreen().geometry())
    else:
        area = app.primaryScreen().availableGeometry()
        w.setGeometry(area.adjusted(35, 40, -35, -40))
    w.show()
    w.raise_()
    w.activateWindow()
    app.exec()


def until(check, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if value := check():
                return value
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"Timed out: {check}")


def observed_runtime():
    """Observe the subscription handshake without substituting a producer or consumer."""
    from unittest.mock import patch

    from marvin import runtime

    profile = Path(sys.argv[sys.argv.index("--profile") + 1])
    dispatch = runtime.Management.dispatch

    async def observe(manager, cmd):
        value = await dispatch(manager, cmd)
        if cmd.op == "edgpt_cockpit":
            with (profile / "flight-trace.jsonl").open("a", encoding="utf-8") as file:
                print(
                    json.dumps(
                        {
                            "after": cmd.after,
                            "revision": value["revision"],
                            "cards": len(value["cards"]),
                        }
                    ),
                    file=file,
                )
            if value.get("context") and cmd.after == value["revision"]:
                (profile / "flight-ready").touch()
        return value

    del sys.argv[1]
    with patch.object(runtime.Management, "dispatch", observe):
        runtime.main()


def exercise(root, profile_name, mode, output):
    import win32api
    import win32con
    import win32gui as gui
    import win32process
    from PIL import ImageGrab
    from PySide6.QtCore import QCoreApplication

    from marvin.core import ipc
    from marvin.core.config import prepare_profile
    from marvin.core.storage import Store

    qt_app = QCoreApplication.instance() or QCoreApplication([])
    qt_app.processEvents()
    profile, logs = root / "profile", root / "journal"
    prepare_profile(profile)
    logs.mkdir()
    with closing(Store(profile, "core")) as store:
        store.run(
            lambda db: db.executemany(
                "INSERT OR REPLACE INTO module_policy VALUES (?,?)",
                [("edgpt", 1), ("dot", 0), ("codex", 0)],
            )
        )
        store.run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO local_preferences VALUES ('journal_folder',?)",
                (str(logs),),
            )
        )
    (profile / "appearance.json").write_text(
        json.dumps(
            {
                "assistant": profile_name,
                "startHidden": True,
                "gameplaySeconds": 10,
                "gameplayAnchor": 4,
            }
        ),
        encoding="utf-8",
    )
    file = logs / "Journal.cockpit.log"
    file.write_text(
        journal(LOGIN + [("Location", {"StarSystem": "Sol", "SystemAddress": 1})]),
        encoding="utf-8",
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    env.pop("CONTROL_PLANE_API_KEY", None)
    with (root / "runtime.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                __file__,
                "runtime",
                "--profile",
                str(profile),
                "--port",
                str(port),
            ],
            env=env,
            stdout=log,
            stderr=log,
        )
        peer = None
        try:

            def ready():
                status = ipc.request(profile, "status")
                modules = {m["name"]: m for m in status["modules"]}
                return modules["edgpt"].get("collector", {}).get(
                    "inventory_ready"
                ) and not any(
                    modules[n]["state"] == "running"
                    for n in ("dot", "codex")
                    if n in modules
                )

            until(ready, 45)
            until((profile / "flight-ready").exists, 45)
            marker = root / "clicked"
            peer = subprocess.Popen(
                [sys.executable, __file__, "target", mode, str(marker)]
            )
            hwnd = until(lambda: gui.FindWindow(None, "R2.4 flight fixture"))
            until(lambda: gui.GetForegroundWindow() == hwnd)
            with file.open("a", encoding="utf-8") as out:
                out.write(
                    json.dumps(
                        {
                            "timestamp": datetime.now(UTC).isoformat(),
                            "event": "MissionAccepted",
                            "MissionID": 71,
                            "LocalisedName": "Патруль в системе Sol",
                            "KillCount": 8,
                            "TargetFaction": "Raiders",
                            "Reward": 540000,
                        }
                    )
                    + "\n"
                )

            panel_pid = ipc.request(profile, "status")["ui_pid"]

            def panel_windows():
                windows = {}

                def collect(handle, _):
                    if (
                        gui.IsWindowVisible(handle)
                        and win32process.GetWindowThreadProcessId(handle)[1]
                        == panel_pid
                    ):
                        windows[handle] = gui.GetWindowText(handle)

                gui.EnumWindows(collect, None)
                return windows

            def notice():
                if gui.GetForegroundWindow() != hwnd:
                    raise AssertionError("Foreground lost during game notification")
                return next(
                    (
                        h
                        for h, title in panel_windows().items()
                        if title.startswith(profile_name.upper() + " · Полёт")
                    ),
                    None,
                )

            window = until(notice)
            time.sleep(0.3)
            box = gui.GetWindowRect(window)
            ImageGrab.grab(bbox=box, all_screens=True).save(
                output / f"{profile_name}-{mode}-native.png"
            )
            x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            left, top, right, bottom = gui.GetWindowRect(hwnd)
            assert (
                left < x < right
                and top < y < bottom
                and gui.GetForegroundWindow() == hwnd
            )
            win32api.SetCursorPos((x, y))
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
            until(marker.exists, 3)
            assert gui.GetForegroundWindow() == hwnd
            print(
                f"{profile_name} {mode}: Journal → local IPC → overlay; focus and click-through passed"
            )
        except Exception:
            trace = profile / "flight-trace.jsonl"
            if trace.exists():
                print(trace.read_text(encoding="utf-8")[-6000:])
            import pysqlite3

            db_path = profile / "edgpt.sqlite"
            if db_path.exists():
                with closing(pysqlite3.connect(str(db_path))) as db:
                    print(
                        "Observation and publication counts:",
                        db.execute("SELECT count(*) FROM observations").fetchone(),
                        db.execute(
                            "SELECT count(*) FROM live_observations WHERE published=1"
                        ).fetchone(),
                    )
            log.flush()
            print(
                (root / "runtime.log").read_text(encoding="utf-8", errors="replace")[
                    -3500:
                ]
            )
            raise
        finally:
            if peer:
                peer.terminate()
                peer.wait(10)
            try:
                ipc.request(profile, "shutdown")
                proc.wait(25)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(10)


if __name__ == "__main__":
    if sys.argv[1] == "runtime":
        observed_runtime()
    elif sys.argv[1] == "target":
        target(sys.argv[2], Path(sys.argv[3]))
    else:
        dest = Path(sys.argv[1])
        dest.mkdir(exist_ok=True, parents=True)
        for name, mode in [("marvin", "windowed"), ("covas", "borderless")]:
            with tempfile.TemporaryDirectory() as tmp:
                exercise(Path(tmp), name, mode, dest)
