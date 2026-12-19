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
from desktop_cursor import position as position_cursor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

GAME_TITLE = "R2.4 flight fixture"
OTHER_TITLE = "R2.4 flight other fixture"
FOCUS_FIXTURE = 0x8000 + 110


class GpuEngines:
    """Optional WDDM counters on the disposable runner, scoped to the test PIDs."""

    def __init__(self, processes):
        self.query = None
        self.handles = {}
        self.samples = {key: [] for key in processes}
        try:
            import win32pdh as pdh
            self.pdh = pdh
            _, engines = pdh.EnumObjectItems(None, None, "GPU Engine", pdh.PERF_DETAIL_WIZARD)
            self.query = pdh.OpenQuery()
            for key, process in processes.items():
                self.handles[key] = [
                    pdh.AddCounter(self.query, rf"\GPU Engine({engine})\Utilization Percentage")
                    for engine in engines if engine.startswith(f"pid_{process.pid}_")
                ]
            pdh.CollectQueryData(self.query)
        except Exception:
            self.close()

    def sample(self):
        if self.query is None:
            return
        try:
            pdh = self.pdh
            pdh.CollectQueryData(self.query)
            for key, counters in self.handles.items():
                if counters:
                    self.samples[key].append(max(pdh.GetFormattedCounterValue(c, pdh.PDH_FMT_DOUBLE)[1]
                                                 for c in counters))
        except Exception:
            self.close()

    def close(self):
        if self.query is not None:
            self.pdh.CloseQuery(self.query)
            self.query = None


class NativeKeys:
    """Real SendInput keyboard events, restricted to declared fixture journeys."""

    def __init__(self):
        from ctypes import wintypes

        class Mouse(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        class Keyboard(ctypes.Structure):
            _fields_ = [("key", wintypes.WORD), ("scan", wintypes.WORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("extra", ctypes.c_size_t)]

        class Data(ctypes.Union):
            _fields_ = [("mouse", Mouse), ("keyboard", Keyboard)]

        class Input(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("data", Data)]

        self.Input, self.Keyboard = Input, Keyboard
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
        self.api.SendInput.restype = wintypes.UINT
        self.held = []

    def key(self, value, down):
        event = self.Input(type=1)
        event.data.keyboard = self.Keyboard(value, 0, 0 if down else 2, 0, 0)
        if self.api.SendInput(1, ctypes.byref(event), ctypes.sizeof(event)) != 1:
            raise OSError(ctypes.get_last_error(), "Declared fixture keyboard injection failed")
        if down and value not in self.held:
            self.held.append(value)
        elif not down and value in self.held:
            self.held.remove(value)

    def chord(self, *values):
        for value in values:
            self.key(value, True)
        time.sleep(.05)
        for value in reversed(values):
            self.key(value, False)

    def release(self):
        for value in reversed(self.held[:]):
            self.key(value, False)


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


def timed_panel(*args):
    from marvin.ui.panel import RuntimePanel,run_panel
    from marvin.core.flight_feed import FlightFeed
    receive=FlightFeed.receive
    ipc_times={}
    def timed_receive(*a,**kw):
        msg=receive(*a,**kw)
        if msg:
            ipc_times[msg["serial"]]=time.perf_counter_ns()
        return msg
    FlightFeed.receive=timed_receive
    original=RuntimePanel.__init__
    def start(panel,*a,**kw):
        original(panel,*a,**kw)
        terminal=panel.terminal
        field=panel.flight_host.field
        sample=(panel.profile/'field-clocks.jsonl').open('w',encoding='utf8',buffering=1)
        panel._test_log=sample
        def visible():
            at=time.monotonic_ns()
            if terminal.delivery:
                sample.write(json.dumps(dict(shown=field.isVisible(),at=at,serial=terminal.delivery["serial"],
                    enqueue=int(terminal.delivery["enqueue_ns"]),dequeue=int(terminal.delivery["dequeue_ns"])))+"\n")
        series=[]
        def changed():
            m=terminal.delivery
            p=terminal.packet
            if m:
                series.append(dict(t=p.get("source_time"),q=p.get("quality"),distance=p.get("nearest"),
                                   vehicle=p.get("transport"),receive=int(m["received_ns"]),
                                   serial=m["serial"],ipc=ipc_times[m["serial"]],apply=time.perf_counter_ns()))
        def swapped():
            if series and "frame" not in series[-1] and not terminal.awaiting_frame:
                series[-1]["frame"]=time.perf_counter_ns()
        terminal.readingChanged.connect(changed)
        field.frameSwapped.connect(swapped)
        def flush():
            if not field.isVisible():
                (panel.profile/'field-motion.json').write_text(json.dumps(series))
        field.visibleChanged.connect(flush)
        field.visibleChanged.connect(visible)
    RuntimePanel.__init__=start
    run_panel(*args)

def observed_runtime():
    """Observe the subscription handshake without substituting a producer or consumer."""
    from unittest.mock import patch

    from marvin import runtime

    profile = Path(sys.argv[sys.argv.index("--profile") + 1])
    from marvin.edgpt import journal
    from marvin.core.flight_feed import FlightFeed
    runtime.run_panel=timed_panel
    parse=journal.parse
    timer={}
    def timed(raw):
        data=parse(raw)
        if data and data.get("event")=="ScanOrganic":
            timer[data.get("ScanType")]=time.monotonic_ns()
        return data
    journal.parse=timed
    from marvin.edgpt import collector
    marks, sends = {}, {}
    decode=collector.parse
    def observed_status(raw):
        data=decode(raw)
        if data and data.get("event")=="Status":
            marks[data["timestamp"]]=time.perf_counter_ns()
        return data
    collector.parse=observed_status
    send=FlightFeed.send
    def output(feed,*a,**kw):
        sent=time.perf_counter_ns()
        result=send(feed,*a,**kw)
        sends[str(feed.sequence)]=sent
        if timer.get("Analyse"):
            (profile/"source-motion.json").write_text(json.dumps([marks,sends]))
        if timer and result:
            (profile/"journal-clocks.json").write_text(json.dumps(timer),encoding="utf8")
        return result
    FlightFeed.send=output
    dispatch = runtime.Management.dispatch

    async def observe(manager, cmd):
        value = await dispatch(manager, cmd)
        if cmd.op == "edgpt_cockpit" and cmd.view == "cockpit":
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
    user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
    user32.GetDpiForWindow.restype = ctypes.c_uint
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
        keys = NativeKeys()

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
                                "ctrl_async_state": win32api.GetAsyncKeyState(win32con.VK_CONTROL),
                                "hotkey_async_state": win32api.GetAsyncKeyState(win32con.VK_F10),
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
            def append_game(*records, status=None):
                stamp = datetime.now(UTC).isoformat()
                snapshot = {"timestamp": stamp, "event": "Status", "Flags": 0}
                (logs / "Status.json").write_text(json.dumps(snapshot | (status or {})), encoding="utf-8")
                with file.open("a", encoding="utf-8") as out:
                    for event in records:
                        out.write(json.dumps(dict(timestamp=stamp, **event)) + "\n")

            append_game(
                {"event": "Shutdown"},
                {"event": "LoadGame", "FID": "F-TEST", "Commander": "Pilot", "Ship": "python", "ShipID": 42},
                {"event": "Location", "StarSystem": "Sol", "SystemAddress": 1, "StarPos": [0, 0, 0]},
            )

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
                if (profile_name, mode) not in (("covas", "borderless"), ("marvin","windowed")):
                    return
                assert expected(), f"Wrong state before CPU/RSS sample: {state}"
                time.sleep(.6)  # Finite reveal motion has settled.
                traffic = None
                if pointer_load:
                    from covas_pointer_load import PointerLoad
                    foreground = gui.GetForegroundWindow()
                    assert foreground in (hwnd, other_hwnd)
                    left, top, right, bottom = gui.GetWindowRect(foreground)
                    point = ((left + right) // 2, (top + bottom) // 2)
                    assert fixture_contains(foreground, point)
                    position_cursor(point)
                    traffic = PointerLoad()
                processes = {"runtime": psutil.Process(runtime_pid), "ui": psutil.Process(panel_pid)}
                logical_cpus = psutil.cpu_count(logical=True) or 1
                gpu = GpuEngines(processes)
                initial = {name: process.cpu_times() for name, process in processes.items()}
                initial_resources = {name: (process.num_threads(), process.num_handles())
                                     for name, process in processes.items()}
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
                        if state == 'motion':
                            for _ in range(4):
                                n=len(changes)
                                vehicle=(0,24,26)[min(n//16,2)]
                                move(286+n*4,vehicle)
                                time.sleep(.125)
                        else:
                            time.sleep(.5)
                        gpu.sample()
                finally:
                    gpu.close()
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
                        "gpu_busiest_engine_percent": gpu.samples[name] or None,
                        "cpu_seconds": round(seconds, 6),
                        "cpu_percent_one_core": round(seconds / elapsed * 100, 3),
                        "cpu_percent_machine": round(seconds / elapsed / logical_cpus * 100, 3),
                        "rss_bytes_first": rss[name][0],
                        "rss_bytes_last": rss[name][-1],
                        "rss_bytes_peak_sampled": max(rss[name]),
                        "threads_start": initial_resources[name][0],
                        "threads_end": process.num_threads(),
                        "handles_start": initial_resources[name][1],
                        "handles_end": process.num_handles(),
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

            def named(suffix):
                return next((h for h, title in panel_windows().items()
                             if title == profile_name.upper() + suffix), None)

            def notice():
                if gui.GetForegroundWindow() != hwnd:
                    raise AssertionError("Foreground lost during passive game HUD")
                return named(" · HUD")

            expected = []

            def passive_input(point, *, wheel=False, finish=None):
                assert gui.GetForegroundWindow() == hwnd and fixture_contains(hwnd, point)
                position_cursor(point)
                left_button(True)
                time.sleep(.05)
                assert win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000, "Passive HUD consumed game mouse-down"
                if finish:
                    assert fixture_contains(hwnd, finish)
                    position_cursor(finish)
                left_button(False)
                expected.extend(("down", "up"))
                until(lambda: events(marker) == expected, 3)
                if wheel:
                    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, 120, 0)
                    expected.append("wheel")
                    until(lambda: events(marker) == expected, 3)
                assert gui.GetForegroundWindow() == hwnd and not named(" · Command")
                assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)

            def released_command():
                command = until(lambda: named(" · Command"), 3)
                until(lambda: gui.GetForegroundWindow() == command, 3)
                assert win32process.GetWindowThreadProcessId(command)[1] == panel_pid
                assert events(marker) == expected and not events(other_marker)
                return command

            def open_command():
                assert gui.GetForegroundWindow() == hwnd
                position = gui.GetCursorPos()
                keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
                command = released_command()
                assert gui.GetCursorPos() == position, "Hotkey activation moved the cursor"
                return command

            def closed_command(command):
                until(lambda: not gui.IsWindowVisible(command), 3)
                until(lambda: gui.GetForegroundWindow() == hwnd, 3)
                assert events(marker) == expected and not events(other_marker)
                assert not (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)

            def current_flight():
                lines = (profile / "flight-trace.jsonl").read_text(encoding="utf-8").splitlines()
                return lines and json.loads(lines[-1])["flight_active"]

            until(current_flight, 50)
            time.sleep(.3)
            assert not notice(), "Unexpected always-on HUD"
            command = open_command()
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            closed_command(command)
            assert not notice()
            trace("hotkey_with_no_route_or_indicator")
            plan = {"event": "NavRoute", "Route": [
                {"StarSystem": "Sol", "SystemAddress": 1, "StarPos": [0, 0, 0], "StarClass": "G"},
                {"StarSystem": "Sirius", "SystemAddress": 2, "StarPos": [4, 2, 1], "StarClass": "A"},
                {"StarSystem": "Epsilon Eridani", "SystemAddress": 3, "StarPos": [9, 3, 2], "StarClass": "K"},
            ]}
            append_game(plan)
            window = until(notice, 3)
            style = gui.GetWindowLong(window, win32con.GWL_EXSTYLE)
            assert style & win32con.WS_EX_TRANSPARENT and style & win32con.WS_EX_NOACTIVATE
            time.sleep(.3)
            box = gui.GetWindowRect(window)
            ImageGrab.grab(bbox=box, all_screens=True).save(output / f"{profile_name}-{mode}-native.png")
            measure_processes("hud", lambda: gui.GetForegroundWindow() == hwnd and gui.IsWindowVisible(window))
            hint_point = (box[2] - 50, box[1] + 25)
            passive_input(hint_point, wheel=True)
            trace("contextual_hint_click_and_wheel_through", rect=box)
            x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            passive_input((x, y), wheel=True, finish=(x + 15, y + 12))
            trace("full_hud_click_drag_and_wheel_through", rect=box)

            # The 10 s preference gives 14 s for a plot. Exercise expiry
            # through repeated live IPC reads and measure a second real plot.
            until(lambda: not notice(), 15)
            assert not named(" · Command")
            trace("route_expired_with_game_foreground")
            if (profile_name, mode) in (("covas", "borderless"), ("marvin","windowed")):
                plan["Route"][1].update(StarSystem="Altair", SystemAddress=4, StarPos=[1, 4, 2])
                append_game(plan)
                window = until(notice, 3)
                measure_processes("hud_pointer_traffic", lambda: gui.GetForegroundWindow() == hwnd and gui.IsWindowVisible(window), pointer_load=True)
                until(lambda: not notice(), 15)
            measure_processes("hidden_game_foreground", lambda: gui.GetForegroundWindow() == hwnd and not named(" · HUD"))

            # Changed requirement: Entry gestures and their global mouse fence
            # are gone. Only a configured RegisterHotKey chord may open Command.
            assert not named(" · Открыть Command"), "Retired clickable Entry is still visible"
            cursor = gui.GetCursorPos()
            keys.key(win32con.VK_CONTROL, True)
            keys.key(win32con.VK_F10, True)
            for _ in range(3):
                time.sleep(.06)
                keys.key(win32con.VK_F10, True)
                assert not named(" · Command") and gui.GetForegroundWindow() == hwnd
            trace("hotkey_held_no_repeat_no_activation")
            began = time.perf_counter()
            keys.key(win32con.VK_F10, False)
            keys.key(win32con.VK_CONTROL, False)
            command = released_command()
            opening_ms = (time.perf_counter() - began) * 1000
            time.sleep(.15)
            assert gui.IsWindowVisible(command) and gui.GetForegroundWindow() == command
            assert gui.GetCursorPos() == cursor, "Hotkey activation moved the cursor"
            trace("command_open_after_chord_release", input="SendInput Ctrl+F10 → WM_HOTKEY")
            cb = gui.GetWindowRect(command)
            dpi = user32.GetDpiForWindow(command) / 96
            time.sleep(.5)
            origin = gui.ClientToScreen(hwnd, (0, 0))
            client = gui.GetClientRect(hwnd)
            work = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Work"]
            for axis in (0, 1):
                start = max(work[axis], origin[axis])
                end = min(work[axis+2], origin[axis] + client[axis+2])
                assert abs(cb[axis]+cb[axis+2]-start-end) <= 4, (cb, origin, client, work)
            ImageGrab.grab(bbox=cb, all_screens=True).save(output / f"{profile_name}-{mode}-command-native.png")
            measure_processes("command", lambda: gui.GetForegroundWindow() == command and gui.IsWindowVisible(command))
            keys.key(win32con.VK_CONTROL, True)
            keys.key(win32con.VK_F10, True)
            for _ in range(3):
                time.sleep(.06)
                keys.key(win32con.VK_F10, True)
                assert gui.IsWindowVisible(command) and gui.GetForegroundWindow() == command
            trace("close_hotkey_held_no_repeat_no_focus_transfer")
            keys.key(win32con.VK_F10, False)
            keys.key(win32con.VK_CONTROL, False)
            closed_command(command)
            assert gui.GetCursorPos() == cursor
            trace("hotkey_toggle_return_focus")

            # A game-owned mouse gesture completes in the game before the
            # pending hotkey can transfer focus to Command.
            assert not named(" · HUD")
            position_cursor((x, y))
            left_button(True)
            expected.append("down")
            until(lambda: events(marker) == expected, 3)
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            time.sleep(.15)
            assert not named(" · Command") and gui.GetForegroundWindow() == hwnd
            left_button(False)
            expected.append("up")
            until(lambda: events(marker) == expected, 3)
            command = released_command()
            trace("game_mouse_pair_completes_before_open")
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            closed_command(command)

            # Mouse close owns only its already-received pair. A later second
            # down after closure is a new game gesture, not globally swallowed.
            command = open_command()
            cb = gui.GetWindowRect(command)
            position_cursor((cb[2] - round(65 * dpi), cb[1] + round(40 * dpi)))
            left_button(True)
            time.sleep(.05)
            assert gui.GetForegroundWindow() == command
            left_button(False)
            closed_command(command)
            trace("mouse_close_received_pair_no_orphan_up")

            for close_kind in ("escape", "hotkey"):
                command = open_command()
                cb = gui.GetWindowRect(command)
                position_cursor((cb[0] + round(80 * dpi), cb[1] + round(180 * dpi)))
                left_button(True)
                time.sleep(.08)
                assert win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
                if close_kind == "escape":
                    keys.chord(win32con.VK_ESCAPE)
                else:
                    keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
                time.sleep(.15)
                assert gui.IsWindowVisible(command) and gui.GetForegroundWindow() == command
                left_button(False)
                closed_command(command)
                trace(close_kind + "_close_waits_for_command_owned_up")

            # The immediately previous foreground is the declared game window.
            # Exercise real Alt+Tab, then a separately controlled other-app focus.
            command = open_command()
            # Alt+Tab is handled by the hosted desktop shell, which runs
            # outside the app logon. Only the recorder can send that gesture.
            gesture = output / "alt-tab"
            gesture.touch()
            until(lambda: not gesture.exists(), 3)
            until(lambda: gui.GetForegroundWindow() == hwnd, 3)
            until(lambda: gui.IsWindowVisible(command), 3)
            assert events(marker) == expected and not events(other_marker)
            trace("command_alt_tab_does_not_restore_over_foreground")
            focus_fixture(hwnd, other_hwnd)
            until(lambda: not any(named(suffix) for suffix in (" · HUD", " · Command")), 3)
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            time.sleep(.2)
            assert gui.GetForegroundWindow() == other_hwnd and not named(" · Command")
            trace("hotkey_ignored_in_other_application")
            measure_processes("hidden_other_foreground", lambda: gui.GetForegroundWindow() == other_hwnd and not any(named(suffix) for suffix in (" · HUD", " · Command")))
            measure_processes("hidden_pointer_traffic", lambda: gui.GetForegroundWindow() == other_hwnd and not any(named(suffix) for suffix in (" · HUD", " · Command")), pointer_load=True)
            focus_fixture(other_hwnd, hwnd)
            assert not named(" · HUD")

            until(lambda: named(" · Command") == command, 3)
            time.sleep(.3)
            assert gui.GetForegroundWindow() == hwnd
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            closed_command(command)
            focus_fixture(hwnd, other_hwnd)
            focus_fixture(other_hwnd, hwnd)
            time.sleep(.3)
            assert not named(" · Command"), "Explicit close was undone on return"
            trace("restored_without_activation_and_explicit_close")

            # An immutable pending chord is cancelled by a real foreground
            # transition; releasing it in another app must not steal focus.
            keys.key(win32con.VK_CONTROL, True)
            keys.key(win32con.VK_F10, True)
            time.sleep(.08)
            focus_fixture(hwnd, other_hwnd)
            until(lambda: not any(named(suffix) for suffix in (" · HUD", " · Command")), 3)
            keys.release()
            time.sleep(.2)
            assert gui.GetForegroundWindow() == other_hwnd and not named(" · Command")
            trace("pending_hotkey_cancelled_on_foreground_change")
            focus_fixture(other_hwnd, hwnd)
            assert not named(" · HUD")

            # Exercise the actual inherited feed, not the command's polling path.
            # The input recipient is still the declared Windows fixture above.
            from test_edgpt_surface import event
            import math
            site = dict(BodyName="Sol 2", BodyID=2, SystemAddress=1)
            position = dict(site, Flags=1<<21, Flags2=17, Latitude=0, Longitude=0, PlanetRadius=1000000)
            field_suffix = " · HUD экзобиологии"
            def organic(stage):
                kind, data = event(stage)
                return dict(data, event=kind)

            started = time.monotonic()
            log_start=time.monotonic_ns()
            append_game(dict(site, event="Scan", Landable=True, Radius=1000000, PlanetClass="Icy body"),
                        organic("Log"), status=position)
            instrument = until(lambda: named(field_suffix), 6)
            trace("field_log", file_to_visible_ms=round((time.monotonic()-started)*1000))
            assert not named(" · Command") and not named(" · HUD")
            style = gui.GetWindowLong(instrument, win32con.GWL_EXSTYLE)
            assert style & win32con.WS_EX_TRANSPARENT and style & win32con.WS_EX_NOACTIVATE
            append_game(status=dict(position, Longitude=math.degrees(412.5/1000000)))
            time.sleep(1.6)
            bounds = gui.GetWindowRect(instrument)
            def capture_field(stage):
                assert named(field_suffix) and gui.GetForegroundWindow() == hwnd
                ImageGrab.grab(bbox=bounds, all_screens=True).save(output / f"{profile_name}-{mode}-field-{stage}.png")
            capture_field("412")
            passive_input(((bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2), wheel=True)
            command = open_command()
            assert not named(field_suffix)
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            closed_command(command)
            until(lambda: named(field_suffix), 3)
            focus_fixture(hwnd, other_hwnd)
            until(lambda: not named(field_suffix), 3)
            focus_fixture(other_hwnd, hwnd)
            until(lambda: named(field_suffix), 3)
            measure_processes("field", lambda: gui.GetForegroundWindow()==hwnd and named(field_suffix))
            capture_field("stationary")
            changes={}
            def move(distance,vehicle=26):
                t=datetime.now(UTC).isoformat()
                packet=dict(position,timestamp=t,event='Status',Flags=(1<<21)|((1<<vehicle) if vehicle else 0),
                            Flags2=17 if not vehicle else 0,Longitude=math.degrees((distance+.5)/1000000))
                raw=json.dumps(packet)
                changes[t]=dict(start=time.perf_counter_ns(),desired=distance)
                (logs / "Status.json").write_text(raw,encoding="utf-8")
                changes[t]["close"]=time.perf_counter_ns()
            measure_processes("motion",lambda: gui.GetForegroundWindow()==hwnd and named(field_suffix))
            move(535)
            time.sleep(6.6)
            capture_field("srv-stop")
            move(487)
            time.sleep(.5)
            capture_field("resumed")
            (logs / "Status.json").unlink()
            time.sleep(.5)
            capture_field("unavailable")
            move(497)
            time.sleep(1.2)
            capture_field("restored")
            started = time.monotonic()
            analyse_start=time.monotonic_ns()
            append_game(organic("Analyse"), status=position)
            until(lambda: not named(field_suffix), 5)
            trace("field_analyse", file_to_hide_ms=round((time.monotonic()-started)*1000))

            time.sleep(.25)
            series=json.loads((profile/"field-motion.json").read_text())
            marks,sends=json.loads((profile/"source-motion.json").read_text())
            for e in series:
                if e['t'] in marks:
                    e.update(receive=marks[e['t']],publish=sends[e["serial"]])
            (output/(profile_name+"-motion.json")).write_text(json.dumps(dict(writes=changes,events=series)))
            journal_times=json.loads((profile/"journal-clocks.json").read_text())
            clocks=[json.loads(line) for line in (profile/"field-clocks.jsonl").read_text().splitlines()]
            for stage,initial,shown in [("Log",log_start,True),("Analyse",analyse_start,False)]:
                t=journal_times[stage]
                win=next(c for c in clocks if c["at"]>=t and c["shown"]==shown)
                trace("lifecycle_"+stage,write_to_parse=(t-initial)/1e6,parse_to_send=(win["enqueue"]-t)/1e6,
                      send_to_receive=(win["dequeue"]-win["enqueue"])/1e6,receive_to_visibleChanged=(win["at"]-win["dequeue"])/1e6,
                      parse_to_visibleChanged=(win["at"]-t)/1e6)
            # Pausing the owner cancels an admitted hotkey. Passive mouse input
            # still completes normally in the game, including the old HUD area.
            # Start with a visible replan so the disappearance below proves
            # that the UI consumed the disable, even on a slow IPC cycle.
            plan["Route"][1].update(StarSystem="Vega", SystemAddress=5, StarPos=[3, 0, 1])
            append_game(plan)
            window = until(notice, 3)
            trace("fresh_route_before_module_disable")
            position_cursor((x, y))
            left_button(True)
            expected.append("down")
            until(lambda: events(marker) == expected, 3)
            keys.key(win32con.VK_CONTROL, True)
            keys.key(win32con.VK_F10, True)
            time.sleep(.08)
            assert gui.IsWindowVisible(window) and gui.GetForegroundWindow() == hwnd
            ipc.request(profile, "module", name="edgpt", running=False)
            until(lambda: not any(named(suffix) for suffix in (" · HUD", " · Command")), 5)
            keys.release()
            left_button(False)
            expected.append("up")
            until(lambda: events(marker) == expected, 3)
            time.sleep(.2)
            assert gui.GetForegroundWindow() == hwnd and not named(" · Command")
            for point in (hint_point, (x, y)):
                passive_input(point)
            keys.chord(win32con.VK_CONTROL, win32con.VK_F10)
            time.sleep(.2)
            assert not named(" · HUD") and not named(" · Command")
            assert not events(other_marker)
            trace("module_disable_cancels_hotkey_and_preserves_mouse_pairs")
            (output / f"{profile_name}-{mode}-input.json").write_text(json.dumps({
                "fixture": "declared stand-in, not Elite Dangerous", "profile": profile_name, "mode": mode,
                "journey": "configurable RegisterHotKey only; default Ctrl+F10; contextual passive HUD",
                "input": "real SendInput keyboard through Windows WM_HOTKEY, mouse_event for declared mouse pairs",
                "contextual_hint_click_wheel_through": True, "hud_click_drag_wheel_through": True,
                "hotkey_hold_no_repeat": True, "activation_after_chord_release": True,
                "toggle_return_focus": True, "cursor_position_preserved": True,
                "game_mouse_pair_before_open": True, "mouse_close_owned_pair_no_orphan_up": True,
                "escape_close_owned_pair_no_orphan_up": True, "hotkey_close_owned_pair_no_orphan_up": True,
                "command_alt_tab": True, "other_foreground_ignored": True,
                "pending_foreground_change_cancelled": True, "module_disable_cancels_hotkey": True,
                "open_ms": opening_ms,
                "open_measurement": "chord release to observed visible foreground; polling interval 100 ms; not comparable to old mouse-release timing",
                "changed_requirements": "Entry click/drag/corner and global double-click swallowing removed: activation is keyboard-only and future mouse gestures belong to the game.",
                "mixed_dpi_tested": False, "dpi": dpi * 96,
                "game_rect": gui.GetWindowRect(hwnd), "hint_point": hint_point,
                "hud_rect": box, "command_rect": cb,
            }, indent=2), encoding="utf-8")
            print(f"{profile_name} {mode}: Journal → local IPC → passive HUD → RegisterHotKey Command; open {opening_ms:.1f}ms")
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
                    "complete": {sample["state"] for sample in performance} == {
                        "field", "hud", "hud_pointer_traffic", "command", "hidden_game_foreground",
                        "hidden_other_foreground", "hidden_pointer_traffic"
                    },
                    "platform": platform.platform(), "python": platform.python_version(),
                    "profile": profile_name, "mode": mode, "states": performance,
                }, indent=2), encoding="utf-8")
            # A failed assertion after our down must not leave the disposable
            # desktop with a held synthetic button. Release before killing the
            # owning runtime/fixture, while its normal gesture guard still runs.
            if button_held:
                left_button(False)
                time.sleep(.1)
            keys.release()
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
    elif sys.argv[2:] == ["--exercise"]:
        dest = Path(sys.argv[1])
        for name, mode in [("marvin", "windowed"), ("covas", "borderless")]:
            with tempfile.TemporaryDirectory() as tmp:
                exercise(Path(tmp), name, mode, dest)
    elif sys.argv[1] == "target":
        target(sys.argv[2], Path(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else "game")
    else:
        dest = Path(sys.argv[1])
        dest.mkdir(exist_ok=True, parents=True)
        for name in ("marvin", "covas"):
            subprocess.run([sys.executable, str(Path(__file__).with_name("covas_hotkey_windows.py")),
                            name, str(dest.resolve())], check=True, timeout=90)
        import win32gui
        import win32con
        helper = Path(__file__).resolve().parents[1] / "ci" / "ordinary.py"
        gesture = dest / "alt-tab"
        with subprocess.Popen([sys.executable, str(helper), __file__, str(dest.resolve()), "--exercise"]) as child:
            while child.poll() is None:
                if gesture.exists():
                    title = win32gui.GetWindowText(win32gui.GetForegroundWindow())
                    assert title in {"MARVIN · Command", "COVAS · Command"}, title
                    NativeKeys().chord(win32con.VK_MENU, win32con.VK_TAB)
                    gesture.unlink()
                time.sleep(.025)
            sys.exit(child.returncode)
