"""Record Explorer and the packaged control centre in a disposable Windows 11 session."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import threading
import time

# The portable distribution keeps the optional recorder out of the app's imports.
recorder_lib = Path(__file__).resolve().with_name("recorder_lib")
if recorder_lib.is_dir():
    sys.path.insert(0, str(recorder_lib))

sys.path.insert(0, str(recorder_lib.parent))
from frame_target import PanelTarget, first_open_complete, owner
import imageio_ffmpeg
import psutil
import pywintypes
import win32process
from PIL import ImageGrab
import win32api
import win32con as wc
import win32gui
from pywinauto import Desktop
from pywinauto import win32functions, win32structures
from pywinauto.keyboard import INPUT_KEYBOARD, KEYEVENTF_SCANCODE

from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.core.component import MSI_SHA256


def until(predicate, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = predicate()
        if result:
            return result
        time.sleep(.05)
    raise TimeoutError(predicate.__name__)


def click(point):
    win32api.SetCursorPos(point)
    win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN, 0, 0)
    win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP, 0, 0)


def chord(first, second):
    for key in (first, second):
        win32api.keybd_event(key, 0, 0, 0)
    win32api.keybd_event(second, 0, wc.KEYEVENTF_KEYUP, 0)
    win32api.keybd_event(first, 0, wc.KEYEVENTF_KEYUP, 0)


def alt_tab(origin, destination, evidence):
    # Test one quick physical LAlt+Tab. Holding Alt until an asynchronous XAML
    # host appears instead makes the timing of the gesture depend on Explorer.
    assert win32gui.GetForegroundWindow() == origin, "Unexpected Alt+Tab origin"
    keys = {"Alt": wc.VK_MENU, "Tab": wc.VK_TAB, "Ctrl": wc.VK_CONTROL,
            "Shift": wc.VK_SHIFT, "LWin": wc.VK_LWIN, "RWin": wc.VK_RWIN}
    def pressed():
        return [name for name, key in keys.items() if win32api.GetAsyncKeyState(key) & 0x8000]

    evidence["pressed_before"] = pressed()
    assert not evidence["pressed_before"], evidence
    inputs = (win32structures.INPUT * 4)()
    keys_in_order = ((wc.VK_LMENU, 0), (wc.VK_TAB, 0),
                     (wc.VK_TAB, wc.KEYEVENTF_KEYUP), (wc.VK_LMENU, wc.KEYEVENTF_KEYUP))
    for event, (key, release) in zip(inputs, keys_in_order):
        event.type = INPUT_KEYBOARD
        event.ki.wScan = win32functions.MapVirtualKeyW(key, 0)
        assert event.ki.wScan, key
        event.ki.dwFlags = KEYEVENTF_SCANCODE | release
    count = win32functions.SendInput(len(inputs), ctypes.byref(inputs), ctypes.sizeof(inputs[0]))
    evidence["inserted"] = count
    if 0 < count < len(inputs):
        # Leave the disposable desktop usable for the other theme. Release
        # only keys we pressed, and still report the incomplete gesture.
        releases = inputs[2:] if count == 2 else inputs[3:]
        cleanup = (win32structures.INPUT * len(releases))(*releases)
        win32functions.SendInput(len(cleanup), ctypes.byref(cleanup), ctypes.sizeof(cleanup[0]))
    assert count == len(inputs), evidence
    try:
        until(lambda: win32gui.GetForegroundWindow() == destination)
    finally:
        evidence["pressed_after"] = pressed()
    assert not evidence["pressed_after"], evidence


def visible_windows():
    rows = []
    def add(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            rows.append(hwnd)
        return True
    win32gui.EnumWindows(add, None)
    return rows


def prepare_hosted_desktop():
    """Complete the stock image's first-run privacy page on the disposable VM."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    desktop = Desktop(backend="uia")
    for _ in range(5):
        front = win32gui.GetForegroundWindow()
        if not front or win32gui.GetWindowText(front) != "Microsoft account":
            return
        window = desktop.window(handle=front)
        def page_controls():
            controls = window.descendants()
            names = [c.window_text().strip() for c in controls]
            buttons = [c for c in controls if c.element_info.control_type == "Button"]
            return (names, buttons) if buttons else None
        names, buttons = until(page_controls, 15)
        print("Provisioning buttons:", [b.window_text() for b in buttons], flush=True)
        if not (any("privacy settings" in name.lower() for name in names)
                or any(b.window_text() == "Learn more" for b in buttons)):
            raise RuntimeError("Unexpected first-run page on the hosted Windows image")
        advance = next((b for b in buttons if b.window_text().startswith(("Next", "Accept"))), None)
        if advance is None:
            raise RuntimeError("The privacy page has no Next or Accept button")
        advance.click_input()
        time.sleep(1.5)


def wait_for_hosted_wsl_prompt():
    """Let an existing Windows Terminal provisioning prompt expire before launching the app."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    title = str(Path(os.environ["SystemRoot"]) / "System32" / "wsl.exe").casefold()

    def prompts():
        result = []
        for handle in visible_windows():
            try:
                if (win32gui.GetWindowText(handle).casefold() == title
                        and win32gui.GetClassName(handle) == "CASCADIA_HOSTING_WINDOW_CLASS"):
                    result.append(handle)
            except pywintypes.error as exc:
                if exc.winerror not in (6, 1400):
                    raise
        return result

    existing = prompts()
    if existing:
        print("Waiting for pre-existing WSL provisioning windows:", existing, flush=True)
        # The hosted image's prompt advertises a 60-second timeout. Leave it
        # and the foreground untouched, and require a clear desktop to proceed.
        until(lambda: not prompts(), 75)


def film(path, stop, ready):
    image = ImageGrab.grab().convert("RGB")
    size = tuple(value // 2 * 2 for value in image.size)
    writer = imageio_ffmpeg.write_frames(str(path), size, fps=24, codec="libx264",
                                         quality=8, macro_block_size=1, ffmpeg_log_level="error")
    writer.send(None)
    try:
        started = time.monotonic()
        written = 0
        while not stop.is_set():
            image = ImageGrab.grab().convert("RGB").crop((0, 0, *size))
            pixels = image.tobytes()
            target = max(written + 1, round((time.monotonic() - started) * 24))
            while written < target:
                writer.send(pixels)
                written += 1
            ready.set()
            stop.wait(max(0, started + written / 24 - time.monotonic()))
    finally:
        writer.close()


def check_monitors(target):
    """Check the real HWND against the work area on each attached display."""
    monitors = win32api.EnumDisplayMonitors()
    if len(monitors) < 2:
        return []
    origin = win32gui.GetWindowRect(target.require())
    results = []
    try:
        for monitor, _, _ in monitors:
            left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Work"]
            win32gui.SetWindowPos(target.require(), 0, left + 30, top + 30,
                                  min(right - left - 60, 850), min(bottom - top - 60, 560),
                                  wc.SWP_NOZORDER | wc.SWP_NOACTIVATE)
            until(lambda: win32api.MonitorFromWindow(target.require(), 2) == monitor)
            time.sleep(.25)
            dpi = ctypes.windll.user32.GetDpiForWindow(wintypes.HWND(target.require()))
            before = win32gui.GetWindowRect(target.require())
            _, _, width, _ = win32gui.GetClientRect(target.require())
            point = win32gui.ClientToScreen(target.require(), (width - round(67.5 * dpi / 96), round(23 * dpi / 96)))
            result = win32gui.SendMessage(target.require(), wc.WM_NCHITTEST, 0, win32api.MAKELONG(*point))
            assert result == wc.HTMAXBUTTON, (dpi, point, result)
            win32gui.PostMessage(target.require(), wc.WM_SYSCOMMAND, wc.SC_MAXIMIZE, 0)
            until(lambda: win32gui.GetWindowPlacement(target.require())[1] == wc.SW_SHOWMAXIMIZED)
            assert win32api.MonitorFromWindow(target.require(), 2) == monitor
            win32gui.PostMessage(target.require(), wc.WM_SYSCOMMAND, wc.SC_RESTORE, 0)
            until(lambda: win32gui.GetWindowRect(target.require()) == before)
            results.append({"work": [left, top, right, bottom], "dpi": dpi, "restored": before})
    finally:
        left, top, right, bottom = origin
        win32gui.SetWindowPos(target.require(), 0, left, top, right - left, bottom - top, wc.SWP_NOZORDER)
    return results


def record(profile, output, assistant, peer, peer_hwnd):
    (profile / "helper-install-declined").write_text(MSI_SHA256)
    (profile / "appearance.json").write_text(json.dumps({"assistant": assistant}))
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    started = time.monotonic()
    # The acceptance ZIP contains the shipped GUI launcher. It configures
    # pythonw.exe for multiprocessing children, unlike a console "python -m marvin".
    fixture = Path(__file__).resolve().parent
    if fixture.name == "recording":
        command = [str(fixture.parent / "Marvin.exe")]
    else:
        command = [sys.executable, "-I", "-m", "marvin"]
    trace_dir = (output / f"{assistant}-startup").resolve()
    trace_dir.mkdir(exist_ok=True)
    hosted = os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    if hosted:
        # Keep UI Automation in Explorer's logon. Only the ordinary child owns
        # the profile and can issue the two fixed lifecycle commands.
        process = subprocess.Popen([sys.executable, "-I", "ci/ordinary.py", "ci/frame_owner.py",
                                    str(trace_dir), assistant, str(port)], creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        process = subprocess.Popen([*command, "--profile", str(profile), "--port", str(port)],
                                   env={**os.environ, "MARVIN_QA_PANEL_TRACE": str(trace_dir)},
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    stop, ready = threading.Event(), threading.Event()
    camera = threading.Thread(target=film, args=(output / f"{assistant}.mp4", stop, ready))
    info = {"os": platform.platform(), "monitors": [r[2] for r in win32api.EnumDisplayMonitors()],
            "launch_monotonic_ns": round(started * 1e9)}
    pid = None
    try:
        info["phase"] = "panel_pid"
        def panel_pid():
            if process.poll() is not None:
                raise RuntimeError(f"App owner exited early: {process.returncode}")
            try:
                if hosted:
                    return json.loads((trace_dir / "started").read_text())
                value = ipc.request(profile, "status").get("ui_pid")
                if value and value > 0:
                    return [value, psutil.Process(value).create_time()]
            except (FileNotFoundError, ConnectionError):
                return None

        pid, created = until(panel_pid, 60)
        info["ui_pid_after_s"] = round(time.monotonic() - started, 3)
        target = PanelTarget(psutil.Process(pid), created, process, win32gui, win32process, info)
        info["phase"] = "first_open"

        def caption_interactive(handle):
            if info["phase"] == "first_open":
                if not first_open_complete(trace_dir, pid, info["launch_monotonic_ns"]):
                    return False
                info["phase"] = "caption_interactive"
                info["first_open_s"] = round(time.monotonic() - started, 3)
            point = win32gui.ClientToScreen(handle, (50, 23))
            return (target.current(handle) and
                    win32gui.SendMessage(handle, wc.WM_NCHITTEST, 0, win32api.MAKELONG(*point)) == wc.HTCAPTION)

        title = assistant.upper() + " · Центр управления"
        hwnd = until(lambda: target.ready(visible_windows(), title, caption_interactive), 45)
        info["interactive_s"] = round(time.monotonic() - started, 3)
        info["phase"] = "monitor_checks"
        style = win32gui.GetWindowLong(target.require(), wc.GWL_STYLE)
        info["style"] = hex(style & 0xffffffff)
        assert style & wc.WS_OVERLAPPEDWINDOW == wc.WS_OVERLAPPEDWINDOW
        assert not win32gui.GetWindowLong(target.require(), wc.GWL_EXSTYLE) & wc.WS_EX_TOOLWINDOW
        animation = (wintypes.UINT * 2)(8, 0)
        ctypes.windll.user32.SystemParametersInfoW(0x0048, 8, animation, 0)
        info["system_minimize_animation"] = bool(animation[1])
        info["dpi"] = ctypes.windll.user32.GetDpiForWindow(wintypes.HWND(target.require()))
        info["monitor_transitions"] = check_monitors(target)
        work = win32api.GetMonitorInfo(win32api.MonitorFromWindow(target.require(), 2))["Work"]
        left, top, right, bottom = work
        win32api.keybd_event(wc.VK_MENU, 0, 0, 0)
        win32api.keybd_event(wc.VK_MENU, 0, wc.KEYEVENTF_KEYUP, 0)
        ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(target.require()))
        win32gui.SetWindowPos(target.require(), wc.HWND_TOPMOST, left + 50, top + 50,
                              min(960, right-left-120), min(660, bottom-top-90), wc.SWP_SHOWWINDOW)
        # Once the monitor checks start, the selected HWND must remain valid.
        if not caption_interactive(target.require()):
            raise AssertionError("Caption lost interactivity after positioning")
        def panel_click(point):
            handle = target.require()
            if ctypes.windll.user32.GetAncestor(win32gui.WindowFromPoint(point), 2) != handle:
                raise AssertionError(f"Panel occluded at {point}")
            click(point)
        info["phase"] = "activate"
        # A real caption click gives the app foreground activation. Drop the
        # temporary test z-order before exercising the taskbar and shell.
        panel_click((left + 100, top + 72))
        win32gui.SetWindowPos(target.require(), wc.HWND_NOTOPMOST, 0, 0, 0, 0,
                              wc.SWP_NOSIZE | wc.SWP_NOMOVE)
        time.sleep(.4)
        original = win32gui.GetWindowRect(target.require())
        scale = info["dpi"] / 96
        def button(slot):
            l, t, r, b = win32gui.GetWindowRect(target.require())
            return (r - round((slot + .5) * 45 * scale), t + round(23 * scale))
        def hit(point):
            return win32gui.SendMessage(target.require(), wc.WM_NCHITTEST, 0, win32api.MAKELONG(*point))
        maximize, minimize = button(1), button(2)
        info["caption_hits"] = {"maximize": hit(maximize), "minimize": hit(minimize)}
        assert info["caption_hits"] == {"maximize": wc.HTMAXBUTTON, "minimize": wc.HTCLIENT}, info
        camera.start()
        assert ready.wait(12)
        time.sleep(.7)
        info["minimize_point"] = minimize
        info["under_pointer"] = win32gui.GetWindowText(win32gui.WindowFromPoint(minimize))
        info["foreground_class"] = win32gui.GetClassName(win32gui.GetForegroundWindow())
        print(json.dumps(info, ensure_ascii=True), flush=True)
        assert ctypes.windll.user32.GetAncestor(win32gui.WindowFromPoint(minimize), 2) == hwnd, "Window occluded"
        info["phase"] = "minimize"
        panel_click(minimize)
        until(lambda: win32gui.IsIconic(target.require()))
        assert win32gui.IsWindowVisible(target.require())
        time.sleep(.9)
        # Give Explorer a known previous application for the Alt+Tab round trip.
        # Click the real peer while Marvin is minimized, then restore via the taskbar.
        win32gui.ShowWindow(peer_hwnd, wc.SW_RESTORE)
        win32gui.SetWindowPos(peer_hwnd, wc.HWND_TOPMOST, left + 80, top + 100, 360, 220, wc.SWP_SHOWWINDOW)
        # Establish the peer as Explorer's previous foreground app. A hosted
        # first-run terminal can take focus between showing the peer and the click.
        # This is fixture setup. Taskbar restore and Alt+Tab below use single gestures.
        peer_left, peer_top, _, _ = win32gui.GetWindowRect(peer_hwnd)
        peer_point = (peer_left + 60, peer_top + 60)
        activated = False
        def peer_active():
            nonlocal activated
            if peer.poll() is not None or owner(peer_hwnd, win32gui, win32process) != peer.pid:
                raise RuntimeError("Companion window lost before activation")
            if win32gui.GetForegroundWindow() == peer_hwnd:
                return True
            if not activated and ctypes.windll.user32.GetAncestor(win32gui.WindowFromPoint(peer_point), 2) == peer_hwnd:
                activated = True
                win32api.keybd_event(wc.VK_MENU, 0, 0, 0)
                win32api.keybd_event(wc.VK_MENU, 0, wc.KEYEVENTF_KEYUP, 0)
                ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(peer_hwnd))
                if win32gui.GetForegroundWindow() != peer_hwnd:
                    click(peer_point)
            return win32gui.GetForegroundWindow() == peer_hwnd
        try:
            until(peer_active)
        except TimeoutError:
            front = win32gui.GetForegroundWindow()
            info["peer_foreground_timeout"] = {"hwnd": front, "expected": peer_hwnd,
                                               "title": win32gui.GetWindowText(front) if front else None,
                                               "class": win32gui.GetClassName(front) if front else None}
            raise
        win32gui.SetWindowPos(peer_hwnd, wc.HWND_NOTOPMOST, 0, 0, 0, 0,
                              wc.SWP_NOSIZE | wc.SWP_NOMOVE | wc.SWP_NOACTIVATE)
        info["phase"] = "taskbar"
        taskbar = Desktop(backend="uia").window(class_name="Shell_TrayWnd")
        candidates = []
        for item in taskbar.descendants():
            title = item.window_text()
            app_id = item.element_info.automation_id
            if app_id.casefold() == "appid: troyevv.marvin.controlcenter":
                candidates.append(item)
        info["taskbar_items"] = [(item.window_text(), item.element_info.automation_id) for item in candidates]
        if len(candidates) != 1:
            raise AssertionError(f"Expected one Marvin taskbar item: {info['taskbar_items']}")
        target.require()
        candidates[0].click_input()
        until(lambda: not win32gui.IsIconic(target.require()) and win32gui.GetForegroundWindow() == hwnd)
        info["taskbar_restore"] = True
        info["phase"] = "alt_tab"
        info["switch_to_peer"] = {}
        alt_tab(target.require(), peer_hwnd, info["switch_to_peer"])
        time.sleep(.65)
        info["switch_to_marvin"] = {}
        alt_tab(peer_hwnd, target.require(), info["switch_to_marvin"])
        info["alt_tab"] = True
        info["phase"] = "maximize"
        panel_click(maximize)
        until(lambda: win32gui.GetWindowPlacement(target.require())[1] == wc.SW_SHOWMAXIMIZED)
        info["maximized"] = True
        time.sleep(.9)
        panel_click(button(1))
        until(lambda: win32gui.GetWindowRect(target.require()) == original)
        info["restored_rect"] = original
        win32api.SetCursorPos((original[0] + 20, original[1] + 100))
        time.sleep(.8)
        # Explorer reuses a cloaked XAML host. Inspect the UI that actually
        # occupies a point inside the flyout rather than enumerating new HWNDs.
        info["phase"] = "snap"
        layout_point = (maximize[0] - round(86 * scale), maximize[1] + round(60 * scale))
        def shell_at(point):
            handle = win32gui.WindowFromPoint(point)
            if not handle:
                return None
            try:
                pid = owner(handle, win32gui, win32process)
                if pid is None:
                    return None
                exe = psutil.Process(pid).name().casefold()
                window_class = win32gui.GetClassName(handle)
                if win32gui.WindowFromPoint(point) != handle or owner(handle, win32gui, win32process) != pid:
                    return None
            except psutil.NoSuchProcess:
                return None
            except pywintypes.error as exc:
                if exc.winerror not in (6, 1400):  # Invalid or destroyed window handle.
                    raise
                return None
            return {"process": exe, "class": window_class} if exe in {
                "explorer.exe", "shellexperiencehost.exe", "shellhost.exe",
                "shellexperiencehostbridge.exe"} else {}
        # Only a stable observation of a non-shell window confirms the popup is absent.
        until(lambda: shell_at(layout_point) == {})
        win32api.SetCursorPos(maximize)
        info["hover_layout"] = until(lambda: shell_at(layout_point))
        time.sleep(1.1)
        win32api.SetCursorPos((original[0] + 25, original[1] + 90))
        panel_click((original[0] + 150, original[1] + 25))
        until(lambda: shell_at(layout_point) == {})
        chord(wc.VK_LWIN, ord("Z"))
        info["keyboard_layout"] = until(lambda: shell_at(layout_point))
        time.sleep(1.1)
        win32api.SetCursorPos(layout_point)
        info["shell_at_selection"] = until(lambda: shell_at(layout_point))
        click(layout_point)
        until(lambda: win32gui.GetWindowRect(target.require()) != original)
        time.sleep(1)
        selected = info["layout_selection"] = win32gui.GetWindowRect(target.require())
        mid = (left + right) / 2
        left_half = abs(selected[0] - left) < 30 and abs(selected[2] - mid) < 40
        right_half = abs(selected[0] - mid) < 40 and abs(selected[2] - right) < 30
        assert left_half or right_half, selected
        # A suggested group may already have placed a companion. The shell
        # offers the remaining space when the user selects an unpaired zone.
        adjacent = (mid, right) if left_half else (left, mid)
        def visible_companions():
            result = []
            for other in visible_windows():
                if other == hwnd or win32gui.IsIconic(other):
                    continue
                rect = win32gui.GetWindowRect(other)
                if (abs(rect[0] - adjacent[0]) < 30 and abs(rect[2] - adjacent[1]) < 30
                        and abs(rect[1] - top) < 30 and abs(rect[3] - bottom) < 30):
                    result.append(win32gui.GetClassName(other))
            return result
        info["adjacent_windows"] = visible_companions()
        # Restore the initial test geometry before the separate keyboard snap.
        win32api.keybd_event(wc.VK_ESCAPE, 0, 0, 0)
        win32api.keybd_event(wc.VK_ESCAPE, 0, wc.KEYEVENTF_KEYUP, 0)
        l, t, r, b = original
        win32gui.SetWindowPos(target.require(), wc.HWND_TOP, l, t, r-l, b-t, wc.SWP_SHOWWINDOW)
        panel_click((l + 150, t + 25))
        time.sleep(.5)
        chord(wc.VK_LWIN, wc.VK_LEFT)
        until(lambda: win32gui.GetWindowRect(target.require()) != original)
        time.sleep(1.2)
        info["win_left"] = win32gui.GetWindowRect(target.require())
        rect = info["win_left"]
        assert abs(rect[0] - left) < 30 and abs(rect[2] - mid) < 40, rect
        win32api.keybd_event(wc.VK_ESCAPE, 0, 0, 0)
        win32api.keybd_event(wc.VK_ESCAPE, 0, wc.KEYEVENTF_KEYUP, 0)
        time.sleep(.5)
        info["phase"] = "reopen"
        panel_click(button(0))
        until(lambda: not win32gui.IsWindowVisible(target.require()))
        assert not win32gui.IsIconic(target.require())
        if hosted:
            (trace_dir / "reopen").touch()
            until(lambda: (trace_dir / "hidden").exists())
            assert json.loads((trace_dir / "hidden").read_text()) == [pid, created]
        else:
            assert ipc.request(profile, "status")["ui_pid"] == pid
            ipc.request(profile, "open_ui")
        until(lambda: win32gui.IsWindowVisible(target.require()) and not win32gui.IsIconic(target.require()))
        info["hide_and_reopen"] = True
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # Exercise both system settings only on the disposable VM.
            saved = bool(animation[1])
            try:
                for enabled in (False, True):
                    animation[1] = enabled
                    assert ctypes.windll.user32.SystemParametersInfoW(0x0049, 8, animation, 2)
                    check = (wintypes.UINT * 2)(8, 0)
                    assert ctypes.windll.user32.SystemParametersInfoW(0x0048, 8, check, 0)
                    assert bool(check[1]) == enabled
                    win32gui.PostMessage(target.require(), wc.WM_SYSCOMMAND, wc.SC_MINIMIZE, 0)
                    until(lambda: win32gui.IsIconic(target.require()))
                    time.sleep(.7)
                    win32gui.PostMessage(target.require(), wc.WM_SYSCOMMAND, wc.SC_RESTORE, 0)
                    until(lambda: not win32gui.IsIconic(target.require()))
                    time.sleep(.7)
                info["native_animation_settings_exercised"] = [False, True]
            finally:
                animation[1] = saved
                ctypes.windll.user32.SystemParametersInfoW(0x0049, 8, animation, 2)
    except Exception as error:
        info.update(error=type(error).__name__, winerror=getattr(error, "winerror", None),
                    operation=getattr(error, "funcname", None), owner_exit=process.poll(),
                    elapsed_s=round(time.monotonic() - started, 3))
        front = win32gui.GetForegroundWindow()
        info["desktop"] = []
        for handle in visible_windows():
            try:
                observed = owner(handle, win32gui, win32process)
                if observed:
                    info["desktop"].append(dict(hwnd=handle, pid=observed, foreground=handle == front,
                                                window_class=win32gui.GetClassName(handle)))
            except pywintypes.error as exc:
                info["desktop"].append(dict(hwnd=handle, winerror=exc.winerror))
        if pid:
            try:
                ui = psutil.Process(pid)
                info["ui_at_failure"] = dict(created=ui.create_time(), threads=ui.num_threads(),
                                             rss_mib=ui.memory_info().rss // (1024 * 1024))
            except psutil.Error:
                info["ui_at_failure"] = "exited"
        raise
    finally:
        stop.set()
        if camera.ident:
            camera.join(15)
        # Keep the same assertion and deadline. Read only the QA child's fixed
        # stage names and stack locations, including on a first-window timeout.
        if pid:
            for path in (trace_dir / f"{pid}.jsonl", trace_dir / f"{pid}.stack.txt"):
                if path.is_file():
                    print(f"{assistant} {path.name}\n{path.read_bytes()[-16384:].decode('utf-8', 'replace')}", flush=True)
        print(json.dumps(info, ensure_ascii=True), flush=True)
        (output / f"{assistant}.json").write_text(json.dumps(info, indent=2))
        try:
            if hosted:
                (trace_dir / "stop").touch()
                if process.wait(30) and sys.exc_info()[0] is None:
                    raise RuntimeError("Ordinary app owner failed")
            else:
                ipc.request(profile, "shutdown")
                process.wait(20)
        finally:
            if process.poll() is None:
                # The packaged EXE owns a bootstrap child and a separate UI.
                # A failed IPC shutdown must not leave them on the next desktop.
                try:
                    children = psutil.Process(process.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    children = []
                process.kill()
                for child in reversed(children):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                process.wait()


if __name__ == "__main__":
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    app = QCoreApplication([])
    assert sys.getwindowsversion().product_type == 1 and sys.getwindowsversion().build >= 22000
    output = Path(sys.argv[1])
    if os.environ.get("GITHUB_ACTIONS") != "true":
        output = output / time.strftime("%Y%m%d-%H%M%S")
    output.mkdir(exist_ok=True, parents=True)
    print("Recording folder:", output, flush=True)
    prepare_hosted_desktop()
    # A second ordinary app gives Alt+Tab and Snap Assist a real peer.
    peer = subprocess.Popen([sys.executable, "-I", "-c",
        "from PySide6.QtWidgets import QApplication,QWidget; "
        "a=QApplication([]); w=QWidget(); w.setWindowTitle('R1.8 companion window'); "
        "w.setGeometry(80,100,360,220); w.show(); a.exec()"],
        creationflags=subprocess.CREATE_NO_WINDOW)
    def peer_ready():
        if peer.poll() is not None:
            raise RuntimeError(f"Companion window exited with code {peer.returncode}")
        return next((h for h in visible_windows() if owner(h, win32gui, win32process) == peer.pid and win32gui.GetWindowText(h) == "R1.8 companion window"), None)
    peer_hwnd = until(peer_ready, 60)
    errors = []
    for assistant in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                wait_for_hosted_wsl_prompt()
                record(Path(tmp), output, assistant, peer, peer_hwnd)
            except Exception as error:
                import traceback
                traceback.print_exc()
                errors.append(error)
    peer.terminate()
    peer.wait(10)
    if errors:
        raise ExceptionGroup("Windows shell evidence", errors)
