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
        and os.environ.get("GITHUB_REF") == "refs/heads/qa/166-stability")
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
mode = case.removesuffix("Free").removesuffix("switch")
trace = not case.startswith("off")
theme = "marvin" if mode.startswith(("repeat","fixed","natural5","mixed")) or mode in {"keyboard","migratekill","on02","on04","on06","on08","on10","min","kill","rollback","auto","off2"} else "covas"
reenter = mode in {"close","min","kill","missing","probe","early","restore","main","cover","copy","migrate","killonly","keyboard","migratekill","killretry"}
rollback = mode in {"rollback","restore"}
lab = Path(os.environ["RUNNER_TEMP"]) / "pro01"
out = lab / "evidence" if case.startswith("pair") else lab / "evidence" / case
feed = lab / "feed"
control = feed / "control"
source = lab / arm
target = lab / "target"
expected = "3e39de175de6e89731a4c1070754453922ef2b40"
baseline = "4d82a22f9a314b065e2d4fc9835cc3865138585b"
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
    # An open modal dims the MARVIN palette below the initial threshold.
    if role=="old" and phase=="waiting" and "old-handoff" not in pictures:
        if end-last.setdefault("waiting_start",end) > 1_800_000_000:
            pictures["old-handoff"]=frame
            event("handoff_capture",end=end)
    if dark < 850 or light < 4:
        return
    if arm!="baseline" and role=="viewer" and role not in seen:
        # HWND can already own the hit-test while DWM shows the old panel.
        # Require the text and exact header surface of the visible viewer.
        header=frame.crop((10,5,193,42)).convert("RGB").getcolors(7000)
        white=sum(n for n,c in header if min(c)>135)
        titlebar=sum(n for n,c in header if c in ((51,43,34),(34,46,62)))
        if white < 300 or titlebar < 4400:
            if "pre-viewer" not in pictures:
                pictures["pre-viewer"]=frame
                event("pre_viewer",start=start,end=end,white=white,titlebar=titlebar)
            return
        event("viewer_title",start=start,end=end,white=white,titlebar=titlebar)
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
        if last.get("error_kind") and "viewer-rollback" not in pictures:
            if end-last.setdefault("error_time",end) > 2_000_000_000:
                pictures["viewer-rollback"]=frame
                event("recovery_capture",end=end)
        if last.get("acted") and end-last["acted"]>1_000_000_000 and "viewer-reopened" not in pictures:
            pictures["viewer-reopened"]=frame
            event("reopened",pid=item["pid"],end=end)
    if role=="viewer" and phase=="apply" and "viewer-install" not in pictures:
        if end-last.setdefault("apply_time",end)>2_000_000_000:
            pictures["viewer-install"]=frame
            event("install_capture",end=end)
    if role=="new" and end-seen[role]>2_000_000_000:
        sec=(end-seen[role])//1_000_000_000
        key="new-after-"+str(sec)
        if key not in pictures:
            pictures[key]=frame
            event("after_launch",file=key,start=start,end=end)
        pictures["new-post"]=frame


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


import threading
children = {}
triggered = set()
def burst(phase, env):
    triggered.add(phase)
    group = children[phase] = []
    for i in range(3):
        start = clock()
        try:
            proc = subprocess.Popen([str(tx.CURRENT/"Marvin.exe")], env=env)
            group.append(proc)
            event("launch", phase=phase, start=start, pid=proc.pid)
        except OSError as e:
            event("launch_error",phase=phase, start=start, code=e.winerror)
    if mode.startswith("mixed"):
        from win32com.shell import shell, shellcon
        programs=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_PROGRAMS,None,0))
        for i in range(2):
            os.startfile(str(programs/"Восстановление Marvin.lnk"))
            event("shortcut",phase=phase)

def trigger(env):
    path = None
    limit = time.monotonic()+220
    while time.monotonic()<limit and len(triggered)<2:
        for p in ([path] if path else trace_dir.glob("*.jsonl")):
            with suppress(OSError,ValueError):
                data=p.read_bytes()
                if b'worker.viewer_started' not in data:
                    continue
                path=p
                for line in data.splitlines():
                    e=json.loads(line)
                    if e["stage"]=="worker.journal" and e["phase"] in ("switch","commit") and e["phase"] not in triggered:
                        burst(e["phase"],env)
        time.sleep(.003 if path else .2)

def instrument(txn):
    src, = (txn/"runner/python").rglob("marvin/updates/transaction.py")
    code=src.read_text(encoding="utf-8")
    key='startup_trace.mark("worker.install_failed", error=type(error).__name__)'
    assert key in code
    code=code.replace(key,key[:-1]+', winerror=getattr(error,"winerror",None), stack=[(x.name,x.lineno) for x in __import__("traceback").extract_tb(error.__traceback__)])')
    if mode.startswith(("fixed","mixed")):
        key='    show_phase(phase)\n    return state'
        assert key in code
        code=code.replace(key,'''    show_phase(phase)
    if phase in ("switch","commit"):
        startup_trace.mark("qa.pause",phase=phase)
        limit=time.monotonic()+36
        while not (WORK/("release-"+phase)).exists() and time.monotonic()<limit:
            time.sleep(.05)
        startup_trace.mark("qa.resume",phase=phase)
    return state''')
    compile(code,str(src),"exec")
    src.write_text(code,encoding="utf-8")

def identify(txn, hwnd):
    def check(test, p=txn):
        found=tx.viewer_window(p)
        event("lookup",test=test,hwnd=hwnd,found=found,iconic=gui.IsIconic(hwnd),visible=gui.IsWindowVisible(hwnd))
        assert found==(None if test in ("wrong","renamed-decoy","hidden-decoy") else hwnd), test
    check("original")
    check("case",Path(str(txn).upper()))
    check("wrong",txn.parent/"different")
    check("dotdot",txn/"runner"/"..")
    with suppress(Exception):
        short=Path(win32api.GetShortPathName(str(txn)))
        if short!=txn: check("short",short)
    orig=gui.GetWindowText(hwnd)
    clone=gui.CreateWindowEx(0,"EDIT",orig,wc.WS_OVERLAPPEDWINDOW,0,0,400,250,0,0,0,None)
    try:
        gui.ShowWindow(clone,wc.SW_SHOWNOACTIVATE)
        check("decoy")
        gui.ShowWindow(hwnd,wc.SW_MINIMIZE)
        time.sleep(.35)
        check("minimized")
        gui.ShowWindow(hwnd,wc.SW_HIDE)
        time.sleep(.25)
        check("hidden-decoy")
        gui.ShowWindow(hwnd,wc.SW_RESTORE)
        time.sleep(.45)
        gui.SendMessage(hwnd,wc.WM_SETTEXT,0,"QA alternate")
        if gui.GetWindowText(hwnd)=="QA alternate": check("renamed-decoy")
    finally:
        gui.SendMessage(hwnd,wc.WM_SETTEXT,0,orig)
        gui.DestroyWindow(clone)
        gui.ShowWindow(hwnd,wc.SW_RESTORE)
    check("restored")

def relocated(txn):
    other=tx.WORK/"Марвин сборка Ω 166"/"пример пути"
    other.mkdir(parents=True)
    shutil.copytree(txn/"runner",other/"runner")
    exe=other/"runner/python/python.exe"
    p=subprocess.Popen([str(exe),"-I","-m","marvin.updates.progress","covas","apply"],stdin=subprocess.PIPE,creationflags=tx.CREATE_FLAGS)
    try:
        hwnd=wait("relocated",lambda:tx.viewer_window(other),35)
        time.sleep(.8)
        identify(other,hwnd)
        assert tx.viewer_window(txn) is None
    finally:
        p.stdin.close()
        p.wait(timeout=15)
    event("stale",hwnd=hwnd,exists=gui.IsWindow(hwnd),found=tx.viewer_window(other))
    sh=Path(win32api.GetShortPathName(str(other)))
    for key,alias in (("short",sh),("dotdot",other/"runner"/"..")):
        launch=alias/"runner/python/python.exe"
        p=subprocess.Popen([str(launch),"-I","-m","marvin.updates.progress","covas","apply"],stdin=subprocess.PIPE,creationflags=tx.CREATE_FLAGS)
        try:
            w=wait("alias",lambda:next((w for w in windows(-1) if w["pid"]==p.pid and w["visible"]),None),35)
            time.sleep(.65)
            event("alias_launch",name=key,hwnd=w["hwnd"],actual_long=Path(psutil.Process(p.pid).exe())==exe,
                    by_canonical=tx.viewer_window(other),by_alias=tx.viewer_window(alias))
            assert tx.viewer_window(other)==tx.viewer_window(alias)==w["hwnd"]
        finally:
            p.stdin.close()
            p.wait(timeout=15)
    snippet="""import win32gui as g,win32con as w
h=g.CreateWindowEx(0,'EDIT','Обновление Marvin',w.WS_VISIBLE|w.WS_OVERLAPPEDWINDOW,0,0,400,250,0,0,0,None)
print(h,flush=True)
g.PumpMessages()"""
    p=subprocess.Popen([str(exe),"-I","-c",snippet,"marvin.updates.progress"],stdout=subprocess.PIPE,creationflags=tx.CREATE_FLAGS)
    try:
        h=int(p.stdout.readline())
        event("same_exe_decoy",hwnd=h,visible=gui.IsWindowVisible(h),found=tx.viewer_window(other))
        assert not tx.viewer_window(other)
        gui.PostMessage(h,wc.WM_CLOSE,0,0)
    finally:
        if p.poll() is None: p.terminate()
        p.wait(10)

def check_input(pid):
    item=next((r for r in windows(-1) if r["pid"]==pid and r["visible"] and not r["iconic"]),None)
    if not item: return
    h=item["hwnd"]
    x,y=gui.ClientToScreen(h,(0,0))
    _,_,w,height=gui.GetClientRect(h)
    # Production What’s new dialog, Continue button at lower left.
    pt=(x+w//2-276,y+height-66)
    if gui.GetForegroundWindow()==h and gui.WindowFromPoint(pt)==h:
        box=(x,y,x+w,y+height)
        frame=ImageGrab.grab(bbox=box)
        pictures["input-before"]=frame
        r,g,b=frame.getpixel((w//2-352,height-66))
        if r>190 and g>100 and b<160:
            win32api.SetCursorPos(pt)
            win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN,0,0)
            win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP,0,0)
            event("click_continue",hwnd=h,pid=pid)
            time.sleep(1.2)
            pictures["input-after"]=ImageGrab.grab(bbox=box)
            event("after_input",foreground=gui.GetForegroundWindow(),hwnd=h)


def observe(old, env):
    if mode.startswith("natural"): threading.Thread(target=trigger,args=(env,),daemon=True).start()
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
    while clock()-start < 300_000_000_000:
        gui.PumpWaitingMessages()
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
        if mode=="background" and "button" in last and tick-last["button"]>1_000_000_000 and not manual:
            manual=gui.CreateWindowEx(0,"EDIT","QA foreground",wc.WS_VISIBLE|wc.WS_OVERLAPPEDWINDOW,5,5,995,700,0,0,0,None)
            with suppress(pywintypes.error):
                gui.SetForegroundWindow(manual)
            event("foreground_control",hwnd=manual,foreground=gui.GetForegroundWindow())
        if tx.JOURNAL.exists():
            with suppress(OSError, ValueError, pywintypes.error):
                state = snapshot(tx.JOURNAL)
                if state["id"] != last_txn:
                    last_txn = state["id"]
                    event("transaction_seen",txn=last_txn)
                    assert sum(x["kind"]=="transaction_seen" for x in events)==1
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
                location=next((n for n in ["transaction.json", "installed.json", "runtime.lock", "stage", "profile", "MarvinApp", "updates"] if n in detail),"other")
                event("error_kind",location=location,code=last["error_kind"],phase=phase,profile_exists=tx.PROFILE.is_dir())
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
            if item["role"]=="viewer":
                with suppress(pywintypes.error):
                    assert not gui.GetWindowLong(item["hwnd"],wc.GWL_EXSTYLE) & wc.WS_EX_TOPMOST
                if item["iconic"] and not last.get("iconic"):
                    event("iconic",pid=item["pid"])
                    last["iconic"]=True
        viewers=[r for r in rows if r["role"]=="viewer" and r["visible"]]
        if len(viewers)>1: event("duplicate",rows=viewers)
        if mode.startswith("paths") and phase=="apply" and not acted and viewers:
            acted=True
            identify(tx.WORK/last_txn,viewers[0]["hwnd"])
        if mode.startswith("repeat") and phase=="apply" and not acted and viewers:
            v=viewers[0]
            p=psutil.Process(v["pid"])
            assert Path(p.exe()).is_relative_to(tx.WORK) and "marvin.updates.progress" in p.cmdline()
            acted=clock()
            event("kill",pid=v["pid"],phase=phase)
            psutil.Process(v["pid"]).kill()
        if mode.startswith("repeat") and acted and not retry and tick-acted>800_000_000:
            from win32com.shell import shell, shellcon
            programs=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_PROGRAMS,None,0))
            os.startfile(str(programs/"Восстановление Marvin.lnk"))
            retry=True
            event("shortcut",phase=phase)
        if mode.startswith(("fixed","mixed")) and phase in ("switch","commit"):
            if phase not in last and viewers:
                v=viewers[0]
                assert tx.viewer_window(tx.WORK/last_txn)==v["hwnd"]
                gui.PostMessage(v["hwnd"],wc.WM_CLOSE,0,0)
                last[phase]=tick
                event("close",phase=phase,hwnd=v["hwnd"])
            elif phase not in triggered and phase in last and tick-last[phase]>500_000_000:
                event("before_burst",phase=phase,viewers=viewers)
                burst(phase,env)
            elif phase in children and "done-"+phase not in last:
                if all(p.poll() is not None for p in children[phase]):
                    if tick-last.setdefault("exited-"+phase,tick)>1_500_000_000:
                        last["done-"+phase]=tick
                        event("release",phase=phase,viewers=viewers,foreground=fg,center=last.get("center-viewer"),paint=last.get("viewer"))
                        if "viewer-last" in pictures: pictures["back-"+phase]=pictures["viewer-last"]
                        (tx.WORK/("release-"+phase)).touch()
        event("sample", start=tick, visible=[r["role"] for r in rows if r["visible"] and not r["iconic"]],
              painted=[role for role in seen if last[role] >= tick])
        if "restart" not in last and "old" in seen and tick-start > 400_000_000:
            press("restart-package")
            last["restart"] = tick
        if "button" not in last and button.exists():
            with suppress(OSError,ValueError):
                last["button"] = int(button.read_text())
                event("button", timestamp=last["button"])
        if committed and (("new" in seen and tick-seen["new"]>10_500_000_000) or tick-committed>60_000_000_000):
            break
        if not has_journal and tick-start>40_000_000_000:
            raise RuntimeError("No transaction after restart request")
        period=.18 if "new" in seen and tick-seen["new"]>1_000_000_000 else .035
        time.sleep(max(.001,period-(clock()-tick)/1e9))
    if isinstance(retry,subprocess.Popen):
        event("relaunch_exit",code=retry.poll())
    event("observed", first=seen, last=last)
    assert committed and "button" in last
    return committed


def main():
    assert not tx.ROOT.exists() and not tx.DATA.exists()
    assert os.environ.get("QT_QPA_PLATFORM","windows")=="windows"
    out.mkdir(parents=True)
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
    env["QA_THEME"]=theme
    if rollback:
        env["QA_FAIL_PROBE"]="1"
    if mode=="damaged":
        package,=(feed/"v0.1.2").glob("*.nupkg")
        with package.open("r+b") as file:
            file.seek(65536)
            value=file.read(1)[0]
            file.seek(65536)
            file.write(bytes([value^1]))
    if mode=="signature":
        sig=feed/"v0.1.2/marvin-update.json.sig"
        body=sig.read_bytes()
        sig.write_bytes((b"A" if body[:1]!=b"A" else b"B")+body[1:])
    if trace:
        env["MARVIN_QA_PANEL_TRACE"]=str(trace_dir)
    setup, = source.glob("*-Setup.exe")
    checksum = tx.read(feed/"v0.1.2/marvin-update.json")["sha256"]
    event("lab",case=case,product=expected,observer=os.environ.get("GITHUB_SHA"),run=os.environ.get("GITHUB_RUN_ID"), os_arch=os.environ.get("PROCESSOR_ARCHITEW6432",os.environ.get("PROCESSOR_ARCHITECTURE")), trace=trace, build=sys.getwindowsversion().build,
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
    external=tx.DATA/"dev-a16600000000"
    sibling=tx.DATA/"pr-testing/session-166/profile"
    sibling.mkdir(parents=True)
    pr_guard=sibling/"pr-only.txt"
    pr_guard.write_text("PR")
    external.mkdir(parents=True)
    guard=external/"dev-only.txt"
    guard.write_text("dev-only")
    if mode in {"auto","rollback","on01"}:
        press("autostart")
        wait("HKCU startup enabled",lambda:not cmd.exists() and tx.autostart())
    startup=tx.autostart()
    event("startup_before",enabled=startup)
    if mode=="signature":
        wait("bad signature rejected", lambda:read_status()["updates"]["phase"]=="error")
        u=read_status()["updates"]
        event("signature_rejected",message=u["message"],version=u["current"],journal=tx.JOURNAL.exists())
        assert "подпис" in u["message"].lower() and u["current"]=="v0.1.0" and not tx.JOURNAL.exists()
        ipc.request(tx.PROFILE,"shutdown")
        return
    marker=tx.PROFILE/"pro01-test.txt"
    marker.write_text("QA-only")
    wait("signed offer",lambda:read_status()["updates"]["phase"]=="available")
    press("confirm")
    if mode=="damaged":
        wait("bad payload rejected",lambda:not cmd.exists() and read_status()["updates"]["phase"]=="error",200)
        u=read_status()["updates"]
        event("damaged_rejected",message=u["message"],version=u["current"],journal=tx.JOURNAL.exists())
        assert u["current"]=="v0.1.0" and not tx.JOURNAL.exists() and marker.read_text()=="QA-only"
        ipc.request(tx.PROFILE,"shutdown")
        return
    wait("package prepared",lambda:not cmd.exists() and read_status()["updates"]["phase"]=="ready",200)
    status=read_status()
    assert status["updates"]["consent"]==checksum and status["updates"]["enabled"]
    preferences = tx.read(tx.PROFILE/"appearance.json")
    event("preferences",theme=preferences.get("assistant"),dnd=preferences.get("dnd",False))
    assert preferences.get("dnd",False)==case.startswith("dnd")
    previous=tx.read(tx.WORK/"installed.json")
    assert preferences.get("assistant")==theme
    txn,=[p for p in tx.WORK.iterdir() if (p/"preparing").is_file()]
    if mode.startswith(("repeatDiag","fixed","mixed")): instrument(txn)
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
    assert current==("v0.1.0" if rollback else "v0.1.2") and (tx.CURRENT/"REVISION.txt").read_text().strip()==expected
    assert marker.read_text()=="QA-only" and state["onboarding"]["mode"]=="local"
    installed=tx.read(tx.WORK/"installed.json")
    assert installed["sha256"]==(previous["sha256"] if rollback else checksum)
    assert digest(tx.ROOT/"packages"/installed["filename"])==installed["sha256"]
    assert tx.read(tx.WORK/"result.json")["failed"]==(checksum if rollback else "")
    assert not tx.JOURNAL.exists()
    assert guard.read_text()=="dev-only" and not (tx.PROFILE/guard.name).exists() and list(external.iterdir())==[guard]
    assert pr_guard.read_text()=="PR" and list(sibling.iterdir())==[pr_guard]
    assert not (tx.PROFILE/pr_guard.name).exists()
    assert tx.autostart()==startup
    event("checks",sha256=installed["sha256"],startup=startup,isolated=True,transactions=sum(e["kind"]=="transaction_seen" for e in events))
    for phase,procs in children.items():
        for p in procs:
            event("launcher_exit",pid=p.pid,code=p.poll(),phase=phase)
    if mode.startswith(("fixed","mixed","natural")):
        assert len(triggered)==2 and all(len(ps)==3 and all(p.poll()==0 for p in ps) for ps in children.values())
        assert not any(v["kind"]=="duplicate" for v in events)
        if mode.startswith(("fixed","mixed")):
            a,b=[v for v in events if v["kind"]=="release"]
            assert a["viewers"][0]["hwnd"]==b["viewers"][0]["hwnd"] and all(not v["viewers"][0]["iconic"] for v in (a,b))
    if mode.startswith(("paths","repeat","mixed","fixed","natural","final")):
        check_input(state["ui_pid"])
    if reenter:
        action,=[e for e in events if e["kind"]=="action"]
        reopened,=[e for e in events if e["kind"]=="reopened"]
        assert (reopened["pid"]!=action["pid"])==(mode in ("kill","killonly","migratekill","killretry"))
        if mode not in ("kill","killonly","cover","migratekill","killretry"):
            assert last.get("iconic")
    if case.endswith("switchFree"):
        assert "new" in seen and "viewer" in seen
        assert win32process.GetWindowThreadProcessId(gui.GetForegroundWindow())[1]==state["ui_pid"]
        event("foreground_verified",pid=state["ui_pid"])
    if mode=="dnd":
        assert last.get("return")=="deferred" and "new" not in seen
    ipc.request(tx.PROFILE,"shutdown")
    if mode.startswith("paths"): relocated(txn)
    if mode=="auto":
        with suppress(psutil.NoSuchProcess):
            psutil.Process(state["pid"]).wait(60)
        assert not psutil.pid_exists(state["pid"])
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            command=winreg.QueryValueEx(key,"MarvinApp")[0]
        assert command==f'"{tx.ROOT / "Update.exe"}" start'
        subprocess.Popen(command,env=env)
        wait("registered startup",lambda:read_status()["ui_pid"])
        time.sleep(10)
        state=read_status()
        assert state["onboarding"]["mode"]=="local" and state["updates"]["current"]==current
        assert psutil.pid_exists(state["ui_pid"])
        hidden=not any(w["visible"] and w["pid"]==state["ui_pid"] for w in windows(state["ui_pid"]))
        event("autostart_result",hidden=hidden,ui=state["ui_pid"],version=current)
        ipc.request(tx.PROFILE,"shutdown")
        assert hidden


def pair():
    order=case[4:6]
    assert order in {"AB","BA"}
    assert not tx.DATA.exists() and not tx.ROOT.exists()
    out.mkdir()
    for index,arm_id in enumerate(order):
        label=("base" if arm_id=="A" else "current")+case[6:]+"Free"
        proc=subprocess.run([sys.executable,"-I","-u",__file__,label],timeout=620)
        assert proc.returncode==0, label
        if index: break
        def idle():
            return not any(p.info["exe"] and (Path(p.info["exe"]).is_relative_to(tx.ROOT)
                        or Path(p.info["exe"]).is_relative_to(tx.WORK))
                    for p in psutil.process_iter(["exe"],ad_value=None))
        wait("installed processes stopped", idle,90)
        time.sleep(3)
        assert idle() and not tx.JOURNAL.exists()
        for path in [tx.ROOT,tx.DATA,feed/"v0.1.2",feed,trace_dir,lab/"qa"]:
            dest=target if path==feed/"v0.1.2" else path.with_name(path.name+"-first")
            assert not dest.exists()
            path.rename(dest)
        assert not tx.DATA.exists() and not tx.ROOT.exists()


if __name__=="__main__":
    if case.startswith("pair"):
        pair()
        sys.exit(0)
    try:
        main()
    finally:
        if out.exists():
            (out/"observer.json").write_text(json.dumps(events,ensure_ascii=False),encoding="utf-8")
            for key,image in pictures.items():
                image.save(out/(key+".png"))
            for path in trace_dir.glob("*.jsonl"):
                shutil.copy(path,out)
