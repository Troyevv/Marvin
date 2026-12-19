"""Native Windows audit through the production bootstrap, real IPC and QML.

Run with this checkout's Python: python tests/ui_responsiveness_probe.py --output DIR
Only newly created profiles are used. No network credentials or grants are seeded.
The launcher is re-imported by multiprocessing so instrumentation reaches the UI
without adding a test command, approval bypass or hook to the product.
"""
import argparse
import json
import os
import math
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

ROOT = Path(os.environ.get("MARVIN_RESPONSIVENESS_ROOT", Path(__file__).resolve().parents[1])).resolve()
sys.path.insert(0, str(ROOT / "src"))


def install_probe():
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtQml import QQmlExpression, qmlContext
    from marvin.ui.panel import RuntimePanel
    original = RuntimePanel.__init__

    def instrument(self, *args, **kwargs):
        begin = time.perf_counter()
        original(self, *args, **kwargs)
        output = Path(os.environ["MARVIN_RESPONSIVENESS_OUTPUT"])
        theme = os.environ["MARVIN_RESPONSIVENESS_THEME"]
        stream = (output / f"{theme}-ui.jsonl").open("w", encoding="utf-8", buffering=1)
        def log(kind, **fields):
            stream.write(json.dumps(dict(kind=kind, at=time.perf_counter(), **fields)) + "\n")
        self._audit_stream = stream
        log("constructed", ms=(time.perf_counter()-begin)*1000, platform=self.app.platformName(), pid=os.getpid())
        last = [time.perf_counter()]
        heartbeat = QTimer(self)
        heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
        heartbeat.setInterval(10)
        def beat():
            current = time.perf_counter()
            log("heartbeat", ms=(current-last[0])*1000)
            last[0] = current
        heartbeat.timeout.connect(beat)
        heartbeat.start()
        self._audit_heartbeat = heartbeat
        # Instrument the real dispatcher, without substituting requests or responses.
        schedule = self.schedule
        def timed_schedule(key, fn, callback=None, **kw):
            queued = time.perf_counter()
            def work():
                started = time.perf_counter()
                try:
                    return fn()
                finally:
                    log("request", key=key, queue_ms=(started-queued)*1000, work_ms=(time.perf_counter()-started)*1000)
            return schedule(key, work, callback, **kw)
        self.schedule = timed_schedule
        steps = [("overview", "", 0), ("modules", "", 0)]
        steps += [("modules", module, tab) for module, tabs in
                  [("system", 8), ("edgpt", 8), ("desktop", 1), ("codex", 1), ("dot", 1), ("steam", 1)]
                  for tab in range(tabs)]
        steps += [("tasks", "", 0), ("history", "", 0), ("media", "", 0)]
        steps += [("settings", "", i) for i in range(6)]
        steps += [("overview", "", 0), ("modules", "system", 0), ("settings", "", 5)]
        position = [0]
        pending_frame = [None]
        pending_ready_frame = [None]
        def frame():
            for pending, kind in ((pending_frame, "navigation_frame"),
                                  (pending_ready_frame, "navigation_ready_frame")):
                if pending[0]:
                    name, start = pending[0]
                    pending[0] = None
                    log(kind, screen=name, ms=(time.perf_counter()-start)*1000)
        self.window.frameSwapped.connect(frame, Qt.ConnectionType.QueuedConnection)
        def value(expression):
            query = QQmlExpression(qmlContext(self.window), self.window, expression)
            result, undefined = query.evaluate()
            if query.hasError() or undefined:
                raise RuntimeError(query.error().toString() or expression)
            return result
        def find(item, name):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                result = find(child, name)
                if result is not None:
                    return result
        def step():
            if position[0] >= len(steps):
                log("walk_complete", count=len(steps))
                self.window.go("overview", "", 0)
                def settle():
                    state = os.environ.get("MARVIN_RESPONSIVENESS_TAIL", "visible")
                    if state == "minimized":
                        self.window.showMinimized()
                    elif state == "hidden":
                        self.window.hide()
                    log("tail_begin", state=state, window_state=self.window.windowState().name,
                        visible=self.window.isVisible())
                QTimer.singleShot(2000, settle)
                return
            page, module, tab = steps[position[0]]
            position[0] += 1
            name = f"{page}-{module}-{tab}"
            start = time.perf_counter()
            self.window.go(page, module, tab if page != "modules" else 0)
            log("navigation_handler", screen=name, ms=(time.perf_counter()-start)*1000)
            pending_frame[0] = (name, start)
            self.window.requestUpdate()
            def loaded():
                expression = "overviewPage.item !== null" if page == "overview" else "mainLoader.item !== null"
                if not value(expression):
                    if time.perf_counter()-start > 10:
                        log("walk_failed", screen=name, reason="page construction timeout")
                    else:
                        QTimer.singleShot(5, loaded)
                    return
                if module in {"system", "edgpt"}:
                    detail = find(self.window.contentItem(), "moduleDetail")
                    if detail is None:
                        log("walk_failed", screen=name, reason="module page missing")
                        return
                    tab_start = time.perf_counter()
                    detail.setProperty("tab", tab)
                    detail.setProperty("categoryIndex", 0)
                    log("tab_handler", screen=name, ms=(time.perf_counter()-tab_start)*1000)
                log("navigation_ready", screen=name, ms=(time.perf_counter()-start)*1000)
                pending_ready_frame[0] = (name, start)
                self.window.requestUpdate()
                def capture():
                    if name in {"overview--0", "modules-system-0", "modules-steam-0", "settings--5", "modules-dot-0"}:
                        self.window.grabWindow().save(str(output / f"{theme}-{position[0]}-{name}.png"))
                    log("screen", screen=name, pending=len(self.pending), modules=len(self.snapshot.get("modules", [])))
                QTimer.singleShot(800, capture)
                QTimer.singleShot(1500, step)
            loaded()
        # Wait for real initial status, with a finite deadline. Preserve boot sequence.
        def ready():
            if self.snapshot.get("modules") and not self.window.property("booting"):
                self.window.resize(1920, 1080)
                log("walk_begin", dpi=self.window.devicePixelRatio(), width=self.window.width(), height=self.window.height())
                step()
            elif time.perf_counter()-begin < 35:
                QTimer.singleShot(200, ready)
            else:
                log("walk_failed", reason="runtime or opening not ready")
        QTimer.singleShot(500, ready)
    RuntimePanel.__init__ = instrument


if os.environ.get("MARVIN_RESPONSIVENESS_CHILD"):
    install_probe()


def run(output, seconds, gpu=False, tail_state="visible"):
    import psutil
    from PySide6.QtCore import QCoreApplication
    from marvin.core import ipc
    output.mkdir(parents=True, exist_ok=False)
    app = QCoreApplication([])
    for theme in ("marvin", "covas"):
        profile = output / f"profile-{theme}"
        profile.mkdir()
        (profile / "appearance.json").write_text(json.dumps(dict(assistant=theme, sound=False, startHidden=False)))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, MARVIN_RESPONSIVENESS_CHILD="1", MARVIN_RESPONSIVENESS_OUTPUT=str(output),
                   MARVIN_RESPONSIVENESS_ROOT=str(ROOT),
                   MARVIN_RESPONSIVENESS_THEME=theme, MARVIN_QA_PANEL_TRACE=str(output),
                   MARVIN_RESPONSIVENESS_TAIL=tail_state)
        env.pop("QT_QPA_PLATFORM", None)
        env.pop("QT_QUICK_BACKEND", None)
        started = time.perf_counter()
        with (output / f"{theme}-runtime.log").open("w", encoding="utf-8") as logfile:
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", "--dev", "--profile", str(profile), "--port", str(port)],
                                    env=env, stdout=logfile, stderr=subprocess.STDOUT)
            records = []
            gpu_proc = None
            gpu_log = None
            gpu_timed_out = False
            try:
                while time.perf_counter()-started < seconds and proc.poll() is None:
                    if gpu and gpu_proc is None:
                        ui_file = output / f"{theme}-ui.jsonl"
                        runtime_file = output / f"{theme}-runtime.log"
                        if ui_file.exists():
                            first = ui_file.read_text(encoding="utf-8").splitlines()
                            runtime_match = re.search(r"Runtime started pid=(\d+)",
                                                      runtime_file.read_text(encoding="utf-8", errors="replace"))
                            if first and runtime_match:
                                ui_pid = json.loads(first[0])["pid"]
                                gpu_log = (output / f"{theme}-gpu.log").open("w", encoding="utf-8")
                                gpu_proc = subprocess.Popen([
                                    "powershell.exe", "-NoProfile", "-File",
                                    str(Path(__file__).with_name("ui_responsiveness_gpu.ps1")),
                                    "-ProcessIds", f"{runtime_match.group(1)},{ui_pid}",
                                    "-OutputPath", str(output / f"{theme}-gpu.jsonl"),
                                    "-Seconds", str(max(2, math.ceil(seconds-(time.perf_counter()-started))))],
                                    stdout=gpu_log, stderr=subprocess.STDOUT)
                    for process in [psutil.Process(proc.pid), *psutil.Process(proc.pid).children(recursive=True)]:
                        try:
                            cpu = process.cpu_times()
                            records.append(dict(at=time.perf_counter(), pid=process.pid, rss=process.memory_info().rss,
                                                cpu=cpu.user+cpu.system, threads=process.num_threads(),
                                                private=process.memory_info().private, handles=process.num_handles()))
                        except psutil.Error:
                            pass
                    time.sleep(.25)
            finally:
                if gpu_proc is not None:
                    try:
                        gpu_proc.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        gpu_timed_out = True
                        gpu_proc.terminate()
                        gpu_proc.wait(timeout=10)
                    gpu_log.close()
                if proc.poll() is not None:
                    logfile.flush()
                    errors = (output / f"{theme}-runtime.log").read_text(encoding="utf-8", errors="replace")
                    print([line.split(":")[0] for line in errors.splitlines()
                           if re.match(r"[\w.]+(?:Error|Denied|Exception):", line)], flush=True)
                    raise RuntimeError(f"bootstrap failed with exit {proc.returncode}")
                try:
                    ipc.request(profile, "shutdown")
                    proc.wait(timeout=30)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    for process in psutil.Process(proc.pid).children(recursive=True):
                        process.terminate()
                    proc.terminate()
                    proc.wait(timeout=10)
                (output / f"{theme}-resources.json").write_text(json.dumps(dict(
                    started=started, exit=proc.returncode, samples=records, tail_state=tail_state,
                    gpu_exit=gpu_proc.returncode if gpu_proc is not None else None,
                    gpu_timed_out=gpu_timed_out)))
        rows = [json.loads(line) for line in (output / f"{theme}-ui.jsonl").read_text().splitlines()]
        assert proc.returncode == 0 and any(row["kind"] == "walk_complete" for row in rows)
        print(theme, "completed", proc.returncode, flush=True)


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.argv.remove("--child")
        from marvin.runtime import main
        main()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--output", type=Path, required=True)
        parser.add_argument("--seconds", type=int, default=100)
        parser.add_argument("--gpu", action="store_true", help="Sample Windows GPU counters for the audit PIDs")
        parser.add_argument("--tail-state", choices=("visible", "minimized", "hidden"), default="visible")
        args = parser.parse_args()
        run(args.output.resolve(), args.seconds, args.gpu, args.tail_state)
