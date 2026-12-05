"""On the disposable Windows desktop, send a fresh append through the normal runtime.

Declared game and non-game windows record mouse presses. Test input is restricted
to these fixtures and the exact runtime UI PID/title after checking foreground
and geometry. No real Elite process or user application is driven by this test.
"""

import json
import ctypes
import os
import platform
import socket
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

GAME_TITLE = "R2.4 flight fixture"
OTHER_TITLE = "R2.4 flight other fixture"
FOCUS_FIXTURE = 0x8000 + 110


def target(mode, marker, role="game"):
    from ctypes import wintypes

    # The game fixture runs the real base interpreter with the controller's
    # dependency paths, so venv .pth files are not processed automatically.
    # This is the same DLL bootstrap imported by the installed pywin32.pth.
    import pywin32_bootstrap  # noqa: F401
    import win32gui as gui
    import win32process
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication([])

    class Target(QWidget):
        def nativeEvent(self, kind, pointer):
            event = wintypes.MSG.from_address(int(pointer))
            if event.message == FOCUS_FIXTURE:
                # The foreground fixture switches to the other declared fixture.
                # This uses real Windows foreground events without depending on
                # the runner's Alt-Tab order or bypassing product focus policy.
                destination = int(event.wParam)
                if (gui.GetForegroundWindow() == int(self.winId())
                        and gui.IsWindow(destination)
                        and gui.GetWindowText(destination) in {GAME_TITLE, OTHER_TITLE}
                        and win32process.GetWindowThreadProcessId(destination)[1] == int(event.lParam)):
                    try:
                        gui.SetForegroundWindow(destination)
                    except Exception as exc:
                        self.record("fixture_focus_error:" + repr(exc))
                else:
                    self.record("fixture_focus_rejected")
                return True, 0
            return super().nativeEvent(kind, pointer)

        def record(self, kind):
            with marker.open("a", encoding="utf-8") as stream:
                stream.write(kind + "\n")

        def mousePressEvent(self, event):
            self.record("down")

        def mouseReleaseEvent(self, event):
            self.record("up")

        def wheelEvent(self, event):
            self.record("wheel")

    w = Target()
    w.setWindowTitle(GAME_TITLE if role == "game" else OTHER_TITLE)
    w.setStyleSheet("background: #102030" if role == "game" else "background: #302018")
    if mode == "borderless":
        w.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        w.setGeometry(app.primaryScreen().geometry())
    else:
        area = app.primaryScreen().availableGeometry()
        w.setGeometry(area.adjusted(35, 40, -35, -40))
    if role == "other":
        w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        w.show()
        w.lower()
    else:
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
            flight = value.get("flight") or {}
            primary = flight.get("primary") or {}
            route = flight.get("route") or {}
            with (profile / "flight-trace.jsonl").open("a", encoding="utf-8") as file:
                print(
                    json.dumps(
                        {
                            "after": cmd.after,
                            "revision": value["revision"],
                            "cards": len(value["cards"]),
                            "flight_revision": flight.get("revision"),
                            "flight_status": flight.get("status"),
                            "flight_reason": flight.get("reason"),
                            "flight_active": flight.get("active"),
                            "flight_primary": bool(primary),
                            "primary_kind": (primary.get("instrument") or {}).get("kind"),
                            "route_status": route.get("status"),
                            "route_node_count": route.get("node_count"),
                            "route_returned_count": len(route.get("nodes") or []),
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
    import psutil
    import win32api
    import win32con
    import win32gui as gui
    import win32process
    from PIL import ImageGrab
    from PySide6.QtCore import QCoreApplication

    from marvin.core import ipc
    from marvin.core.config import prepare_profile
    from marvin.core.storage import Store
    from test_game_projections import LOGIN, journal

    # Win32 rectangles/cursor positions and ImageGrab use one physical coordinate
    # space. This changes only the runner thread, not monitor settings or product.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.GetDoubleClickTime.restype = ctypes.c_uint
    if not user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise OSError(ctypes.get_last_error(), "Cannot establish fixture DPI coordinate space")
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
        peer = other = None
        alias = None
        owns_alias = False
        input_trace = []
        performance = []
        marker, other_marker = root / "clicked", root / "other-clicked"
        panel_pid = None
        hwnd = other_hwnd = None
        button_held = False

        def left_button(pressed):
            nonlocal button_held
            button_held = pressed
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN if pressed else win32con.MOUSEEVENTF_LEFTUP, 0, 0)

        def events(path):
            return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

        def trace(stage, **details):
            input_trace.append({"stage": stage, "time": time.monotonic(),
                                "foreground": gui.GetForegroundWindow(),
                                "left_async_state": win32api.GetAsyncKeyState(win32con.VK_LBUTTON),
                                "game_events": events(marker), "other_events": events(other_marker), **details})

        def identity(pid):
            process = psutil.Process(pid)
            with process.oneshot():
                value = {"pid": pid, "name": process.name().casefold(),
                         "exe": os.path.normcase(os.path.realpath(process.exe())),
                         "parent_pid": process.ppid()}
            try:
                value["parent_name"] = psutil.Process(value["parent_pid"]).name().casefold()
            except psutil.Error as exc:
                value["parent_error"] = str(exc)
            return value

        def fixture_window(process, title):
            if process.poll() is not None:
                raise AssertionError(f"Fixture {title!r} exited before creating its window: {process.returncode}")
            return gui.FindWindow(None, title)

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
            # A venv redirector may spawn python.exe, whose HWND would correctly
            # fail the product executable-name check. Copy the real interpreter
            # beside its existing DLLs; no product allow-list is changed.
            interpreter = Path(getattr(sys, "_base_executable", sys.executable)).resolve(strict=True)
            controller = Path(sys.executable).resolve(strict=True)
            alias = interpreter.with_name("EliteDangerous64.exe")
            dependency_paths = list(dict.fromkeys(str(Path(path or os.getcwd()).resolve()) for path in sys.path))
            fixture_env = dict(env, PYTHONPATH=os.pathsep.join(dependency_paths))
            fixture_env.pop("__PYVENV_LAUNCHER__", None)
            trace("fixture_interpreters", controller_executable=str(controller),
                  base_executable=str(interpreter), alias=str(alias),
                  same_interpreter=controller.samefile(interpreter), import_path_count=len(dependency_paths))
            if alias.exists():
                raise AssertionError("The fixture executable already exists")
            assert not gui.FindWindow(None, GAME_TITLE) and not gui.FindWindow(None, OTHER_TITLE), "A fixture window from another run already exists"
            shutil.copy2(interpreter, alias)
            owns_alias = True
            peer = subprocess.Popen(
                [str(alias), str(Path(__file__).resolve()), "target", mode, str(marker)],
                env=fixture_env, stdout=log, stderr=log,
            )
            hwnd = until(lambda: fixture_window(peer, GAME_TITLE))
            owner = identity(win32process.GetWindowThreadProcessId(hwnd)[1])
            trace("fixture_window_identity", launched_pid=peer.pid, hwnd=hwnd, owner=owner)
            assert owner["name"] == "elitedangerous64.exe", f"Wrong game-fixture HWND owner: {owner}"
            assert Path(owner["exe"]).name.casefold() == "elitedangerous64.exe", owner
            until(lambda: gui.GetForegroundWindow() == hwnd)
            # This executable is ordinary Python, so production must not admit it
            # as Elite even though it uses the same small mouse-recording QWidget.
            other = subprocess.Popen([sys.executable, __file__, "target", "windowed", str(other_marker), "other"], env=env, stdout=log, stderr=log)
            other_hwnd = until(lambda: fixture_window(other, OTHER_TITLE))
            assert gui.GetForegroundWindow() == hwnd, "The background fixture stole focus on show"
            trace("fixtures_ready")
            stamp = datetime.now(UTC).isoformat()
            (logs / "Status.json").write_text(json.dumps({"timestamp": stamp, "event": "Status", "Flags": 0}), encoding="utf-8")
            with file.open("a", encoding="utf-8") as out:
                for event in [
                    {"event": "Shutdown"},
                    {"event": "LoadGame", "FID": "F-TEST", "Commander": "Pilot", "Ship": "python", "ShipID": 42},
                    {"event": "Location", "StarSystem": "Sol", "SystemAddress": 1, "StarPos": [0, 0, 0]},
                    {"event": "NavRoute", "Route": [
                        {"StarSystem": "Sol", "SystemAddress": 1, "StarPos": [0, 0, 0], "StarClass": "G"},
                        {"StarSystem": "Sirius", "SystemAddress": 2, "StarPos": [4, 2, 1], "StarClass": "A"},
                        {"StarSystem": "Epsilon Eridani", "SystemAddress": 3, "StarPos": [9, 3, 2], "StarClass": "K"},
                    ]},
                ]:
                    out.write(json.dumps(dict(timestamp=stamp, **event)) + "\n")

            runtime_status = ipc.request(profile, "status")
            runtime_pid, panel_pid = runtime_status["pid"], runtime_status["ui_pid"]

            def panel_windows():
                windows = {}

                def collect(handle, _):
                    if (
                        gui.IsWindowVisible(handle)
                        and win32process.GetWindowThreadProcessId(handle)[1]
                        == panel_pid
                    ):
                        # Qt's Windows platform appends the application display
                        # name to some exposed top-level titles. Keep the exact
                        # surface title after only this known decoration; PID,
                        # visibility and foreground checks remain mandatory.
                        windows[handle] = gui.GetWindowText(handle).removesuffix(" - " + profile_name.upper())

                gui.EnumWindows(collect, None)
                return windows

            def fixture_contains(handle, point):
                left, top = gui.ClientToScreen(handle, (0, 0))
                _, _, width, height = gui.GetClientRect(handle)
                return left <= point[0] < left + width and top <= point[1] < top + height

            def focus_fixture(source, destination):
                assert source in {hwnd, other_hwnd} and destination in {hwnd, other_hwnd}
                assert gui.GetForegroundWindow() == source, "Unexpected foreground before fixture transition"
                pid = win32process.GetWindowThreadProcessId(destination)[1]
                gui.PostMessage(source, FOCUS_FIXTURE, destination, pid)
                until(lambda: gui.GetForegroundWindow() == destination, 3)

            def measure_processes(state, expected, *, pointer_load=False):
                """Current-build cost of the unchanged live UI/runtime lifecycle.

                The observer and declared fixture are separate processes. This
                includes normal product timers, IPC, collector and native probes;
                it does not estimate game frame time, GPU load, or a base delta.
                """
                if (profile_name, mode) != ("covas", "borderless"):
                    return
                assert expected(), f"Wrong state before CPU/RSS sample: {state}"
                time.sleep(.6)  # Finite opening and double-click tail have settled.
                traffic = None
                if pointer_load:
                    from covas_pointer_load import PointerLoad
                    foreground = gui.GetForegroundWindow()
                    assert foreground in (hwnd, other_hwnd)
                    left, top, right, bottom = gui.GetWindowRect(foreground)
                    point = ((left + right) // 2, (top + bottom) // 2)
                    assert fixture_contains(foreground, point)
                    win32api.SetCursorPos(point)
                    traffic = PointerLoad()
                processes = {"runtime": psutil.Process(runtime_pid), "ui": psutil.Process(panel_pid)}
                logical_cpus = psutil.cpu_count(logical=True) or 1
                initial = {name: process.cpu_times() for name, process in processes.items()}
                rss = {name: [] for name in processes}
                started = time.perf_counter()
                if traffic:
                    traffic.start()
                input_sample = None
                try:
                    while time.perf_counter() - started < 8.0:
                        assert expected(), f"Foreground/visibility changed during sample: {state}"
                        for name, process in processes.items():
                            rss[name].append(process.memory_info().rss)
                        time.sleep(.5)
                finally:
                    if traffic:
                        input_sample = traffic.stop()
                elapsed = time.perf_counter() - started
                assert expected(), f"Wrong state at end of CPU/RSS sample: {state}"
                values = {}
                for name, process in processes.items():
                    after = process.cpu_times()
                    before = initial[name]
                    seconds = (after.user + after.system) - (before.user + before.system)
                    values[name] = {
                        "pid": process.pid,
                        "cpu_seconds": round(seconds, 6),
                        "cpu_percent_one_core": round(seconds / elapsed * 100, 3),
                        "cpu_percent_machine": round(seconds / elapsed / logical_cpus * 100, 3),
                        "rss_bytes_first": rss[name][0],
                        "rss_bytes_last": rss[name][-1],
                        "rss_bytes_peak_sampled": max(rss[name]),
                    }
                total_seconds = sum(value["cpu_seconds"] for value in values.values())
                performance.append({
                    "state": state, "duration_seconds": round(elapsed, 3),
                    "samples": len(rss["ui"]), "sample_interval_seconds": .5,
                    "logical_cpus": logical_cpus, "processes": values,
                    "pointer_load": input_sample,
                    "pair": {"cpu_percent_one_core": round(total_seconds / elapsed * 100, 3),
                             "cpu_percent_machine": round(total_seconds / elapsed / logical_cpus * 100, 3),
                             "rss_bytes_peak_sampled": max(sum(v) for v in zip(rss["runtime"], rss["ui"]))},
                })
                trace("measured_" + state)

            def notice():
                if gui.GetForegroundWindow() != hwnd:
                    raise AssertionError("Foreground lost during game notification")
                return next(
                    (
                        h
                        for h, title in panel_windows().items()
                        if title == profile_name.upper() + " · HUD"
                    ),
                    None,
                )

            window = until(notice, 50)
            time.sleep(0.3)
            box = gui.GetWindowRect(window)
            ImageGrab.grab(bbox=box, all_screens=True).save(
                output / f"{profile_name}-{mode}-native.png"
            )
            measure_processes("hud", lambda: gui.GetForegroundWindow() == hwnd and gui.IsWindowVisible(window))
            measure_processes("hud_pointer_traffic", lambda: gui.GetForegroundWindow() == hwnd and gui.IsWindowVisible(window), pointer_load=True)
            x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            left, top, right, bottom = gui.GetWindowRect(hwnd)
            assert (
                left < x < right
                and top < y < bottom
                and gui.GetForegroundWindow() == hwnd
            )
            win32api.SetCursorPos((x, y))
            left_button(True)
            time.sleep(.05)
            assert win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000, "Foreign down was suppressed"
            trace("foreign_down_through_hud")
            left_button(False)
            until(lambda: not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000), 3)
            until(marker.exists, 3)
            assert gui.GetForegroundWindow() == hwnd
            until(lambda: marker.read_text().splitlines() == ["down", "up"], 3)
            trace("hud_click_through")

            def named(suffix):
                return next((h for h, title in panel_windows().items() if title == profile_name.upper() + suffix), None)

            entry = until(lambda: named(" · Открыть Command"))
            ebox = gui.GetWindowRect(entry)
            ex, ey = (ebox[0] + ebox[2]) // 2, (ebox[1] + ebox[3]) // 2
            # Drag outside cancels without an orphan release/shot in the background.
            win32api.SetCursorPos((ex, ey))
            left_button(True)
            time.sleep(.1)
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000), "Entry down reached global async state"
            trace("owned_entry_down")
            win32api.SetCursorPos((ex, ebox[3] + 25))
            left_button(False)
            time.sleep(.15)
            assert gui.GetForegroundWindow() == hwnd
            assert marker.read_text().splitlines() == ["down", "up"]
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000), "Cancelled release left async down"
            trace("drag_cancel")
            # The cut corner belongs to the bounding rectangle, but not to the
            # native Entry hit region. Releasing there must cancel the gesture.
            corner = (ebox[0] + 1, ebox[1] + 1)
            assert gui.IsWindowVisible(entry) and gui.GetForegroundWindow() == hwnd
            assert fixture_contains(hwnd, (ex, ey)) and fixture_contains(hwnd, corner)
            win32api.SetCursorPos((ex, ey))
            left_button(True)
            time.sleep(.08)
            assert gui.GetForegroundWindow() == hwnd
            win32api.SetCursorPos(corner)
            left_button(False)
            time.sleep(.15)
            assert gui.GetForegroundWindow() == hwnd and not named(" · Command")
            assert events(marker) == ["down", "up"] and not events(other_marker)
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
            trace("cut_corner_release_cancel")
            # Opening is on completed release; the initial down never activates it.
            # A normal click immediately after the corner cancellation still works.
            win32api.SetCursorPos((ex, ey))
            left_button(True)
            time.sleep(.08)
            assert gui.GetForegroundWindow() == hwnd
            began = time.perf_counter()
            left_button(False)
            command = until(lambda: named(" · Command"), 3)
            until(lambda: gui.GetForegroundWindow() == command, 3)
            opening_ms = (time.perf_counter() - began) * 1000
            assert marker.read_text().splitlines() == ["down", "up"]
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000), "Opening release left async down"
            trace("command_open_on_release")
            cb = gui.GetWindowRect(command)
            time.sleep(.25)
            ImageGrab.grab(bbox=cb, all_screens=True).save(output / f"{profile_name}-{mode}-command-native.png")
            measure_processes("command", lambda: gui.GetForegroundWindow() == command and gui.IsWindowVisible(command))
            # Close via its real button, including the second click of a double click.
            dpi = ctypes.windll.user32.GetDpiForWindow(command) / 96
            cx, cy = cb[2] - round(65 * dpi), cb[1] + round(40 * dpi)
            win32api.SetCursorPos((cx, cy))
            for _ in range(2):
                left_button(True)
                left_button(False)
                time.sleep(.08)
            until(lambda: not gui.IsWindowVisible(command), 3)
            assert gui.GetForegroundWindow() == hwnd
            assert marker.read_text().splitlines() == ["down", "up"]
            trace("mouse_close_double_click")
            time.sleep(user32.GetDoubleClickTime() / 1000 + .08)

            # Reopen through the actual native entry, then close by the real
            # window-scoped Escape shortcut. No direct panel method is invoked.
            entry = until(lambda: named(" · Открыть Command"), 3)
            ebox = gui.GetWindowRect(entry)
            ex, ey = (ebox[0] + ebox[2]) // 2, (ebox[1] + ebox[3]) // 2
            assert fixture_contains(hwnd, (ex, ey)) and gui.GetForegroundWindow() == hwnd
            win32api.SetCursorPos((ex, ey))
            trace("fast_entry_before", entry_hwnd=entry, entry_rect=ebox)
            left_button(True)
            left_button(False)
            trace("fast_entry_sent")
            command = until(lambda: named(" · Command"), 3)
            until(lambda: gui.GetForegroundWindow() == command, 3)
            assert win32process.GetWindowThreadProcessId(command)[1] == panel_pid
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
            trace("fast_entry_opened")
            win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
            win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
            until(lambda: not gui.IsWindowVisible(command), 3)
            assert gui.GetForegroundWindow() == hwnd
            assert events(marker) == ["down", "up"] and not events(other_marker)
            until(lambda: named(" · Открыть Command"), 3)
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
            trace("escape_close")
            time.sleep(user32.GetDoubleClickTime() / 1000 + .08)

            # Escape during a normal window-owned Command press must wait for
            # that Command's own UP before returning the foreground to the game.
            entry = until(lambda: named(" · Открыть Command"), 3)
            ebox = gui.GetWindowRect(entry)
            win32api.SetCursorPos(((ebox[0] + ebox[2]) // 2, (ebox[1] + ebox[3]) // 2))
            left_button(True)
            left_button(False)
            command = until(lambda: named(" · Command"), 3)
            until(lambda: gui.GetForegroundWindow() == command, 3)
            cb = gui.GetWindowRect(command)
            win32api.SetCursorPos(((cb[0] + cb[2]) // 2, (cb[1] + cb[3]) // 2))
            left_button(True)
            time.sleep(.08)
            assert win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
            win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
            win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
            time.sleep(.15)
            assert gui.IsWindowVisible(command) and gui.GetForegroundWindow() == command
            trace("escape_waiting_command_up")
            left_button(False)
            until(lambda: not gui.IsWindowVisible(command), 3)
            assert gui.GetForegroundWindow() == hwnd
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
            assert events(marker) == ["down", "up"] and not events(other_marker)
            trace("escape_held_command_no_orphan_up")

            # A real foreground transition during the held entry gesture must
            # hide every flight surface and absorb its release in the other app.
            # This is the Alt-Tab focus path, without relying on desktop MRU order.
            entry = until(lambda: named(" · Открыть Command"), 3)
            ebox = gui.GetWindowRect(entry)
            ex, ey = (ebox[0] + ebox[2]) // 2, (ebox[1] + ebox[3]) // 2
            assert fixture_contains(hwnd, (ex, ey)) and gui.GetForegroundWindow() == hwnd
            win32api.SetCursorPos((ex, ey))
            left_button(True)
            time.sleep(.08)
            assert gui.GetForegroundWindow() == hwnd
            focus_fixture(hwnd, other_hwnd)
            until(lambda: not any(named(suffix) for suffix in (" · HUD", " · Открыть Command", " · Command")), 3)
            other_box = gui.GetWindowRect(other_hwnd)
            other_point = ((other_box[0] + other_box[2]) // 2, (other_box[1] + other_box[3]) // 2)
            assert fixture_contains(other_hwnd, other_point)
            win32api.SetCursorPos(other_point)
            left_button(False)
            time.sleep(.2)
            assert gui.GetForegroundWindow() == other_hwnd, "Cancelled Command stole another app's focus"
            assert not named(" · Command") and not named(" · Открыть Command")
            assert events(marker) == ["down", "up"] and not events(other_marker), input_trace
            assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000), "Foreign cancellation left async down"
            trace("foreground_cancel_no_orphan_up")
            time.sleep(user32.GetDoubleClickTime() / 1000 + .08)
            measure_processes("hidden_other_foreground", lambda: gui.GetForegroundWindow() == other_hwnd and not any(named(suffix) for suffix in (" · HUD", " · Открыть Command", " · Command")))
            measure_processes("hidden_pointer_traffic", lambda: gui.GetForegroundWindow() == other_hwnd and not any(named(suffix) for suffix in (" · HUD", " · Открыть Command", " · Command")), pointer_load=True)
            focus_fixture(other_hwnd, hwnd)

            # Disabling the owner through its real IPC command while a button is
            # held revokes both surfaces and the pending activation. Afterwards
            # both former rectangles must behave as ordinary game input areas.
            entry = until(lambda: named(" · Открыть Command"), 3)
            ebox = gui.GetWindowRect(entry)
            ex, ey = (ebox[0] + ebox[2]) // 2, (ebox[1] + ebox[3]) // 2
            assert fixture_contains(hwnd, (ex, ey)) and fixture_contains(hwnd, (x, y))
            assert gui.GetForegroundWindow() == hwnd
            win32api.SetCursorPos((ex, ey))
            left_button(True)
            time.sleep(.08)
            ipc.request(profile, "module", name="edgpt", running=False)
            until(lambda: not any(named(suffix) for suffix in (" · HUD", " · Открыть Command", " · Command")), 5)
            left_button(False)
            time.sleep(.2)
            assert gui.GetForegroundWindow() == hwnd
            assert events(marker) == ["down", "up"] and not events(other_marker)
            trace("module_disable_cancel_no_orphan_up")
            expected = ["down", "up"]
            for point in ((ex, ey), (x, y)):
                assert gui.GetForegroundWindow() == hwnd and fixture_contains(hwnd, point)
                win32api.SetCursorPos(point)
                left_button(True)
                left_button(False)
                expected.extend(("down", "up"))
                until(lambda: events(marker) == expected, 3)
            assert not named(" · Command") and not named(" · Открыть Command")
            trace("disabled_hit_zones_released")
            (output / f"{profile_name}-{mode}-input.json").write_text(json.dumps({
                "fixture": "declared stand-in, not Elite Dangerous", "profile": profile_name, "mode": mode,
                "click_through": True, "drag_cancel": True, "cut_corner_cancel": True,
                "activation_after_release": True, "owned_async_state_unchanged": True, "fast_click": True,
                "close_double_click_no_leak": True, "return_focus": True, "open_ms": opening_ms,
                "open_measurement": "release to observed visible foreground; polling interval 100 ms",
                "escape_close": True, "escape_held_command_no_orphan_up": True,
                "foreground_cancel_no_orphan_up": True,
                "module_disable_cancel_no_orphan_up": True, "disabled_hit_zones_released": True,
                "foreground_transition": "real SetForegroundWindow between declared fixtures; not Alt-Tab key injection",
                "mixed_dpi_tested": False,
                "dpi": dpi * 96, "game_rect": gui.GetWindowRect(hwnd), "command_rect": cb,
            }, indent=2), encoding="utf-8")
            print(
                f"{profile_name} {mode}: Journal → local IPC → native HUD/Command; mouse/focus passed; open {opening_ms:.1f}ms"
            )
        except Exception:
            diagnostics = {}
            try:
                status = ipc.request(profile, "status")
                diagnostic_pid = status.get("ui_pid")
                diagnostics["runtime"] = identity(status["pid"])
                diagnostics["ui"] = identity(diagnostic_pid) if diagnostic_pid else None
                diagnostics["ui_windows"] = []

                def inspect(handle, _):
                    if win32process.GetWindowThreadProcessId(handle)[1] == diagnostic_pid:
                        diagnostics["ui_windows"].append({"hwnd": handle, "title": gui.GetWindowText(handle),
                                                          "visible": bool(gui.IsWindowVisible(handle)),
                                                          "rect": gui.GetWindowRect(handle)})

                gui.EnumWindows(inspect, None)
                if hwnd and gui.IsWindow(hwnd):
                    diagnostics["game_window"] = {"hwnd": hwnd, "rect": gui.GetWindowRect(hwnd),
                                                  "owner": identity(win32process.GetWindowThreadProcessId(hwnd)[1])}
                edgpt = next((module for module in status["modules"] if module["name"] == "edgpt"), {})
                diagnostics["edgpt"] = {key: edgpt.get(key) for key in ("state", "collecting", "available")}
            except Exception as exc:
                diagnostics["diagnostic_error"] = str(exc)
            trace("failed", diagnostics=diagnostics)
            print("Native fixture diagnostics:", json.dumps(diagnostics, ensure_ascii=False))
            flight_trace = profile / "flight-trace.jsonl"
            if flight_trace.exists():
                print(flight_trace.read_text(encoding="utf-8")[-6000:])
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
            (output / f"{profile_name}-{mode}-input-trace.json").write_text(json.dumps(input_trace, indent=2), encoding="utf-8")
            if performance:
                (output / f"{profile_name}-{mode}-process-performance.json").write_text(json.dumps({
                    "fixture": "declared stand-in, not Elite Dangerous",
                    "scope": "actual UI + runtime processes, existing timers/IPC/native probes enabled",
                    "comparison": "current build only; no base/head or game FPS/GPU inference",
                    "complete": len(performance) == 3,
                    "platform": platform.platform(), "python": platform.python_version(),
                    "profile": profile_name, "mode": mode, "states": performance,
                }, indent=2), encoding="utf-8")
            # A failed assertion after our down must not leave the disposable
            # desktop with a held synthetic button. Release before killing the
            # owning runtime/fixture, while its normal gesture guard still runs.
            if button_held:
                left_button(False)
                time.sleep(.1)
            if other:
                other.terminate()
                other.wait(10)
            if peer:
                peer.terminate()
                peer.wait(10)
            if owns_alias:
                alias.unlink(missing_ok=True)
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
        target(sys.argv[2], Path(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else "game")
    else:
        dest = Path(sys.argv[1])
        dest.mkdir(exist_ok=True, parents=True)
        for name, mode in [("marvin", "windowed"), ("covas", "borderless")]:
            with tempfile.TemporaryDirectory() as tmp:
                exercise(Path(tmp), name, mode, dest)
