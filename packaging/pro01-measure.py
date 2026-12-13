"""One real installed update per clean, disposable Windows 11 Actions VM."""
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import suppress

assert (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_REF") == "refs/heads/qa/165-window-lab")
sys.path.insert(0, str(Path(sys.executable).parents[1] / "observer"))
import psutil
from PIL import ImageGrab
import win32api
import win32file
import win32gui as gui
import win32process
import win32con as wc
import pywintypes
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.updates import transaction as tx
from marvin.updates.feed import digest

clock = time.monotonic_ns
case = sys.argv[1]
arm = "baseline" if case.startswith("base") else "instrumented"
trace = case.startswith(("on", "close", "min", "kill", "dnd"))
lab = Path(os.environ["RUNNER_TEMP"]) / "pro01"
out = lab / "evidence"
feed = lab / "feed"
control = feed / "control"
source = lab / arm
target = lab / "target"
expected = "4d82a22f9a314b065e2d4fc9835cc3865138585b"
baseline = "38a3a121153637e35d71ca6ee8c0876444e56807"
trace_dir = lab / "trace"
cmd = control / "panel-action"
receipt = tx.WORK / "panel-return.json"
events = []
pictures = {}
last = {}
seen = {}
ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
app = QCoreApplication([])


def event(kind, **data):
    entry = dict(ns=clock(), kind=kind, **data)
    events.append(entry)
    if kind != "sample":
        print("PRO01", json.dumps(entry), flush=True)


def wait(name, test, timeout=120):
    event("waiting", for_event=name)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            value = test()
            if value:
                return value
        except (OSError, ValueError, KeyError, RuntimeError, TimeoutError):
            pass
        time.sleep(.25)
    raise TimeoutError(name)


def read_status():
    s = ipc.request(tx.PROFILE, "status")
    phase = s.get("updates", {}).get("phase")
    if last.get("phase") != phase:
        last["phase"] = phase
        event("status", phase=phase, ui=s.get("ui_pid"), current=s.get("updates", {}).get("current"))
    return s


def press(name):
    tmp = cmd.with_suffix(".pending")
    tmp.write_text(name)
    tmp.replace(cmd)
    event("command", action=name)


def windows(old):
    result = []
    def visit(hwnd, _):
        try:
            title = gui.GetWindowText(hwnd)
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            cls = gui.GetClassName(hwnd)
            rect = gui.GetWindowRect(hwnd)
            large = rect[2]-rect[0] > 300 and rect[3]-rect[1] > 135
            if pid==old and gui.IsWindowVisible(hwnd) and "pid"+str(hwnd) not in last:
                last["pid"+str(hwnd)]=True
                event("old_native",hwnd=hwnd,cls=cls,rect=rect,title=title[:55])
            if "Обновление Marvin" in title:
                role = "viewer"
            elif "Центр управления" in title or (pid==old and large and gui.IsWindowVisible(hwnd) and cls.startswith("Qt")):
                role = "panel"
            else:
                if not large or not cls.startswith("Qt") or not gui.IsWindowVisible(hwnd):
                    return True
                proc = psutil.Process(pid)
                if Path(proc.exe()).is_relative_to(tx.WORK) and "marvin.updates.progress" in proc.cmdline():
                    role="viewer"
                elif Path(proc.exe()).is_relative_to(tx.CURRENT):
                    role="panel"
                else:
                    return True
            if role == "panel":
                role = "old" if pid == old else "new"
            result.append(dict(hwnd=hwnd, pid=pid, role=role, visible=bool(gui.IsWindowVisible(hwnd)),
                               iconic=bool(gui.IsIconic(hwnd)), rect=list(gui.GetWindowRect(hwnd))))
        except (pywintypes.error,psutil.Error):
            pass
        return True
    gui.EnumWindows(visit, None)
    return result


def shell_state():
    value = ctypes.c_int()
    code = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(value))
    return value.value if code == 0 else None


def capture(item, phase):
    # GDI screen pixels, never grabWindow or content from a hidden window.
    hwnd, role = item["hwnd"], item["role"]
    left, top = gui.ClientToScreen(hwnd, (0, 0))
    _, _, w, h = gui.GetClientRect(hwnd)
    x, y = max(left, 0), max(top, 0)
    right = min(left+w, win32api.GetSystemMetrics(0))
    bottom = min(top+h, win32api.GetSystemMetrics(1))
    if right-x < 120 or bottom-y < 90:
        return
    root = ctypes.windll.user32.GetAncestor(gui.WindowFromPoint(((x+right)//2, (y+bottom)//2)),2)
    if last.get("center-"+role) != root:
        last["center-"+role] = root
        if root:
            pid=win32process.GetWindowThreadProcessId(root)[1]
            with suppress(psutil.Error):
                event("center", role=role, match=root==hwnd, pid=pid,hwnd=root,
                      process=psutil.Process(pid).name(), cls=gui.GetClassName(root),
                      rect=gui.GetWindowRect(root), is_wsl=gui.GetWindowText(root).lower().endswith("wsl.exe"))
    if case=="onCover" and role in ("viewer","new"):
        if root!=hwnd and root and gui.GetClassName(root)=="ConsoleWindowClass":
            start = last.setdefault("blocked-"+role,clock())
            if clock()-start>3_000_000_000 and not last.get("clear-"+role):
                last["clear-"+role]=clock()
                owners = {}
                for ix in range(5):
                    for iy in range(5):
                        point=(x+int((ix+.5)*(right-x)/5),y+int((iy+.5)*(bottom-y)/5))
                        owner=ctypes.windll.user32.GetAncestor(gui.WindowFromPoint(point),2)
                        owners[owner]=owners.get(owner,0)+1
                event("covered_grid",role=role,hwnd=hwnd,owners=owners)
                clear_console()
    if root != hwnd:
        if role=="new" and "partial" not in seen and case.endswith("Free"):
            # Sample only an exposed strip of the test panel.
            for region in [(x+8,y+8,x+270,y+160),(x+8,bottom-130,x+310,bottom-25)]:
                x0,y0,x1,y1=region
                if not all(ctypes.windll.user32.GetAncestor(gui.WindowFromPoint((a,b)),2)==hwnd
                          for a in range(x0,x1,20) for b in range(y0,y1,20)):
                    continue
                part=ImageGrab.grab(bbox=region)
                small=part.resize((100,60))
                if sum(n for n,(r,g,b) in small.getcolors(6001) if abs(r-21)+abs(g-18)+abs(b-15)<8)>850:
                    seen["partial"]=last["partial"]=clock()
                    event("partial",role=role,region=region)
                    pictures["partial"]=part
                    break
        return
    start = clock()
    frame = ImageGrab.grab(bbox=(x, y, right, bottom))
    end = clock()
    small = frame.resize((100, 60))
    # Track the first painted surface independently from the first HWND.
    # Require both the product palette and text. Inspect the PNGs afterwards.
    hist = small.getcolors(6001)
    dark = sum(n for n,(r,g,b) in hist if (abs(r-21)+abs(g-30)+abs(b-41) < 12 or
                 abs(r-12)+abs(g-18)+abs(b-26) < 12 or abs(r-32)+abs(g-28)+abs(b-24) < 12 or
                 abs(r-21)+abs(g-18)+abs(b-15) < 12))
    light = sum(n for n,(r,g,b) in hist if min(r,g,b)>65)
    if "palette-"+role not in last:
        last["palette-"+role]=True
        event("palette",role=role,dark=dark,light=light)
    if dark < 850 or light < 4:
        return
    if role not in seen:
        seen[role] = end
        event("paint", role=role, pid=item["pid"], start=start, end=end, dark=dark, light=light)
        pictures[role+"-first"] = frame
    if end - seen[role] > 300_000_000:
        key = role + "-" + (phase or "initial")
        if key not in pictures:
            pictures[key] = frame
            event("capture", role=role, file=key, start=start, end=end)
    last[role] = end
    if role == "viewer":
        pictures["viewer-last"] = frame


def snapshot(path):
    # Observer handles must never block the updater's atomic renames.
    f = win32file.CreateFile(str(path),wc.GENERIC_READ,
            wc.FILE_SHARE_READ | wc.FILE_SHARE_WRITE | wc.FILE_SHARE_DELETE,
            None,wc.OPEN_EXISTING,0,None)
    try:
        return json.loads(win32file.ReadFile(f,65536)[1])
    finally:
        f.Close()


def prepare_desktop():
    # Exclude the two known windows of the disposable runner before starting.
    # No click, no system setting change, neither process is closed.
    def visit(hwnd,_):
        if gui.IsWindowVisible(hwnd):
            pid=win32process.GetWindowThreadProcessId(hwnd)[1]
            with suppress(psutil.Error,pywintypes.error):
                name=psutil.Process(pid).name().lower()
                if (name.startswith("hosted-compute-agent") and gui.GetClassName(hwnd)=="ConsoleWindowClass"
                        or name=="systempropertiesperformance.exe" and gui.GetClassName(hwnd)=="#32770"):
                    event("clear_desktop",name=name,hwnd=hwnd)
                    gui.ShowWindow(hwnd,wc.SW_HIDE)
        return True
    gui.EnumWindows(visit,None)


def clear_console():
    # Minimize only the VM's own agent console, never close or stop the agent.
    def visit(hwnd,_):
        if (gui.GetClassName(hwnd)=="ConsoleWindowClass" and gui.IsWindowVisible(hwnd)
                and not gui.IsIconic(hwnd)):
            pid=win32process.GetWindowThreadProcessId(hwnd)[1]
            if psutil.Process(pid).name().lower().startswith("hosted-compute-agent"):
                event("minimize_console",hwnd=hwnd,pid=pid)
                gui.ShowWindow(hwnd,wc.SW_MINIMIZE)
        return True
    gui.EnumWindows(visit,None)


def observe(old, env):
    start = clock()
    before = None
    phase = None
    has_journal = False
    committed = None
    acted = None
    restored = False
    retry = None
    visible_since = None
    manual = None
    last_txn = None
    button = control / "qa-button-ns"
    button.unlink(missing_ok=True)
    while clock()-start < 180_000_000_000:
        tick = clock()
        rows = windows(old)
        fg = gui.GetForegroundWindow()
        fg_pid = None
        with suppress(pywintypes.error):
            if fg:
                fg_pid = win32process.GetWindowThreadProcessId(fg)[1]
        shell = shell_state()
        state = [rows,fg,fg_pid,shell]
        if state != before:
            with suppress(psutil.Error):
                if fg_pid:
                    event("foreground_app",name=psutil.Process(fg_pid).name())
            event("desktop", windows=rows, foreground=fg, foreground_pid=fg_pid, shell=shell)
            before = state
        if tx.JOURNAL.exists():
            with suppress(OSError, ValueError, pywintypes.error):
                state = snapshot(tx.JOURNAL)
                if state["id"] != last_txn:
                    last_txn = state["id"]
                    event("transaction_seen")
                if phase != state["phase"]:
                    phase = state["phase"]
                    event("journal", phase=phase)
                    has_journal = True
        elif has_journal and not committed and (tx.WORK / "result.json").is_file():
            committed = clock()
            event("journal_gone", timestamp=committed)
        if "error_kind" not in last and (tx.WORK/"error.json").exists():
            with suppress(OSError,ValueError,pywintypes.error):
                detail=snapshot(tx.WORK/"error.json").get("message","")
                code=re.search(r"(WinError|Errno|exit status) (\d+)",detail)
                known=["Старая версия", "Установлена неожиданная", "Новая версия", "Координатор", "Истекло время"]
                category=next((prefix for prefix in known if detail.startswith(prefix)), "unclassified")
                last["error_kind"]=code.group(0) if code else category
                event("error_kind",code=last["error_kind"],phase=phase,profile_exists=tx.PROFILE.is_dir())
        if receipt.exists():
            with suppress(OSError, ValueError, pywintypes.error):
                got = snapshot(receipt)
                if got["state"] != last.get("return"):
                    last["return"] = got["state"]
                    event("return", state=got["state"], pid=got["pid"], version=got["version"])
        for item in rows:
            if item["visible"] and not item["iconic"]:
                with suppress(pywintypes.error, OSError):
                    capture(item, phase)
            if item["role"] == "viewer" and "viewer" in seen and clock()-seen["viewer"] > 400_000_000:
                if not acted and case in ("min","close","kill"):
                    proc = psutil.Process(item["pid"])
                    if not Path(proc.exe()).is_relative_to(tx.WORK) or 'marvin.updates.progress' not in proc.cmdline():
                        raise RuntimeError("Unverified viewer")
                    acted = clock()
                    event("action", name=case, pid=proc.pid)
                    if case == "min":
                        gui.ShowWindow(item["hwnd"], wc.SW_MINIMIZE)
                    elif case == "close":
                        gui.PostMessage(item["hwnd"], wc.WM_CLOSE, 0, 0)
                    else:
                        proc.kill()
                if case == "min" and acted and not restored and clock()-acted>800_000_000:
                    event("action", name="restore")
                    gui.ShowWindow(item["hwnd"], wc.SW_RESTORE)
                    restored = True
        if any(item["role"]=="new" and item["visible"] for item in rows) and not visible_since:
            visible_since=clock()
        if case.endswith("Desk") and visible_since and not manual and "new" not in seen and tick-visible_since>5_000_000_000:
            event("inspect_cover")
            clear_console()
            manual=True
        if (case.endswith("Access") and visible_since and not manual and "new" not in seen
                and tick-visible_since>5_000_000_000 and committed):
            event("manual_reopen")
            manual = subprocess.Popen([str(tx.CURRENT/"Marvin.exe")],env=env)
        if case in ("min","close","kill") and acted and not retry and tick-acted>600_000_000 and tx.JOURNAL.exists():
            try:
                retry = subprocess.Popen([str(tx.CURRENT/"Marvin.exe")],env=env)
                event("relaunch",phase=phase,pid=retry.pid)
            except OSError as err:
                retry = True
                event("relaunch_failed",phase=phase,code=err.winerror)
        event("sample", start=tick, visible=[r["role"] for r in rows if r["visible"] and not r["iconic"]],
              painted=[role for role in seen if last[role] >= tick])
        if "restart" not in last and "old" in seen and tick-start > 400_000_000:
            press("restart-package")
            last["restart"] = tick
        if "button" not in last and button.exists():
            with suppress(OSError,ValueError):
                last["button"] = int(button.read_text())
                event("button", timestamp=last["button"])
        if committed and (("new" in seen and tick-seen["new"]>2_500_000_000) or tick-committed>60_000_000_000):
            break
        if not has_journal and tick-start>40_000_000_000:
            raise RuntimeError("No transaction after restart request")
        time.sleep(max(.001,.035-(clock()-tick)/1e9))
    if isinstance(retry,subprocess.Popen):
        event("relaunch_exit",code=retry.poll())
    event("observed", first=seen, last=last)
    assert committed and "button" in last
    return committed


def main():
    assert not tx.ROOT.exists() and not tx.DATA.exists()
    assert os.environ.get("QT_QPA_PLATFORM","windows")=="windows"
    out.mkdir()
    feed.mkdir()
    control.mkdir()
    trace_dir.mkdir()
    (lab / "qa").mkdir()
    (feed / "v0.1.0").mkdir()
    for path in source.glob("*.json*"):
        shutil.copy(path,feed / "v0.1.0")
    target.rename(feed / "v0.1.2")
    (control / "offer").write_text("v0.1.2")
    env = dict(os.environ,MARVIN_QA_RELEASES=str(feed),MARVIN_QA_EVIDENCE=str(lab/"qa"))
    if trace:
        env["MARVIN_QA_PANEL_TRACE"]=str(trace_dir)
    setup, = source.glob("*-Setup.exe")
    checksum = tx.read(feed/"v0.1.2/marvin-update.json")["sha256"]
    event("lab",case=case, os_arch=os.environ.get("PROCESSOR_ARCHITEW6432",os.environ.get("PROCESSOR_ARCHITECTURE")), trace=trace, build=sys.getwindowsversion().build,
          arch=platform.machine(), screen=[win32api.GetSystemMetrics(i) for i in (0,1)],
          monitors=len(win32api.EnumDisplayMonitors()), dpi=ctypes.windll.user32.GetDpiForSystem(),
          shell=shell_state(),setup=digest(setup),target=checksum)
    subprocess.run([str(setup),"--silent"],check=True,timeout=180,env=env)
    rev=(tx.CURRENT/"REVISION.txt").read_text().strip()
    assert rev==(baseline if arm=="baseline" else expected)
    event("installed",source=rev)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    from marvin.core.component import MSI_SHA256
    tx.prepare_profile(tx.PROFILE)
    (tx.PROFILE/"helper-install-declined").write_text(MSI_SHA256,encoding="ascii")
    if case.endswith("Free"):
        prepare_desktop()
    child=subprocess.Popen([str(tx.CURRENT/"Marvin.exe"),"--port",str(port)],env=env)
    wait("first setup",lambda:read_status()["onboarding"]["mode"]=="new")
    press("finish-local")
    wait("local profile",lambda:read_status()["onboarding"]["mode"]=="local" and not cmd.exists())
    if case.startswith("dnd"):
        ipc.request(tx.PROFILE,"shutdown")
        child.wait(timeout=60)
        prefs=tx.PROFILE/"appearance.json"
        settings=tx.read(prefs) if prefs.exists() else dict(version=1)
        settings["dnd"]=True
        tx.write(prefs,settings)
        child=subprocess.Popen([str(tx.CURRENT/"Marvin.exe"),"--port",str(port)],env=env)
        wait("local profile with DND",lambda:read_status()["onboarding"]["mode"]=="local")
        press("check")
        wait("explicit update check",lambda:not cmd.exists())
    marker=tx.PROFILE/"pro01-test.txt"
    marker.write_text("QA-only")
    wait("signed offer",lambda:read_status()["updates"]["phase"]=="available")
    press("confirm")
    wait("package prepared",lambda:not cmd.exists() and read_status()["updates"]["phase"]=="ready",200)
    status=read_status()
    assert status["updates"]["consent"]==checksum and status["updates"]["enabled"]
    preferences = tx.read(tx.PROFILE/"appearance.json")
    event("preferences",theme=preferences.get("assistant"),dnd=preferences.get("dnd",False))
    assert preferences.get("dnd",False)==case.startswith("dnd")
    old=status["ui_pid"]
    event("ready",pid=old,version=status["updates"]["current"],shell=shell_state())
    assert child.poll() is None
    # Simulate only the user's physical input on their current panel before
    # agreement. Never activate or reveal either successor.
    for row in windows(old):
        if row["role"]=="old" and row["visible"]:
            x,y,r,b=row["rect"]
            with suppress(pywintypes.error):
                gui.SetForegroundWindow(row["hwnd"])
            time.sleep(.4)
            point=((x+r)//2,y+12)
            if gui.WindowFromPoint(point)==row["hwnd"]:
                win32api.SetCursorPos(point)
                win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN,0,0)
                win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP,0,0)
                event("title_input",shell=shell_state())
    if case.endswith("Desk"):
        clear_console()
    committed=observe(old, env)
    state=wait("updated runtime",lambda:read_status())
    current=state["updates"]["current"]
    event("outcome",version=current,revision=(tx.CURRENT/"REVISION.txt").read_text().strip(),
          marker=marker.read_text()=="QA-only",local=state["onboarding"]["mode"]=="local",
          ui=state["ui_pid"],result=tx.read(tx.WORK/"result.json")["message"],
          duration_ms=(committed-last["button"])/1e6)
    assert current=="v0.1.2" and (tx.CURRENT/"REVISION.txt").read_text().strip()==expected
    assert marker.read_text()=="QA-only" and state["onboarding"]["mode"]=="local"
    assert tx.read(tx.WORK/"installed.json")["sha256"]==checksum
    ipc.request(tx.PROFILE,"shutdown")


if __name__=="__main__":
    try:
        main()
    finally:
        if out.exists():
            (out/"observer.json").write_text(json.dumps(events,ensure_ascii=False),encoding="utf-8")
            for key,image in pictures.items():
                image.save(out/(key+".png"))
            for path in trace_dir.glob("*.jsonl"):
                shutil.copy(path,out)
