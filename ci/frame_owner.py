"""Own the packaged app and its private IPC under the disposable non-admin CI login.

Only Explorer's own desktop user can operate its taskbar and Snap UI. The
recorder sees the two observed panel PIDs, never the application's IPC token.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.core.component import MSI_SHA256


def wait_signal(name):
    until = time.monotonic() + 180
    while not (trace / name).exists():
        if (trace / "stop").exists() or time.monotonic() > until:
            raise TimeoutError(name)
        time.sleep(.1)


def report_pid(name):
    pid = ipc.request(profile, "status")["ui_pid"]
    if pid:
        tmp = trace / "pid.tmp"
        tmp.write_text(str(pid))
        tmp.replace(trace / name)
    return pid


app = QCoreApplication([])
if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
    raise RuntimeError("Disposable runner required")
trace = Path(sys.argv[1])
launcher = Path(sys.executable).parents[1] / "Marvin.exe"
with tempfile.TemporaryDirectory() as tmp:
    profile = Path(tmp)
    (profile / "helper-install-declined").write_text(MSI_SHA256)
    (profile / "appearance.json").write_text(json.dumps({"assistant": sys.argv[2]}))
    with subprocess.Popen([str(launcher), "--profile", str(profile), "--port", sys.argv[3]],
                          env=dict(os.environ, MARVIN_QA_PANEL_TRACE=str(trace)),
                          creationflags=subprocess.CREATE_NO_WINDOW) as child:
        try:
            until = time.monotonic() + 60
            while child.poll() is None and time.monotonic() < until:
                try:
                    if report_pid("started"):
                        break
                except (FileNotFoundError, ConnectionError):
                    pass
                time.sleep(.1)
            else:
                raise RuntimeError("Packaged app failed to start")
            wait_signal("reopen")
            report_pid("hidden")
            ipc.request(profile, "open_ui")
            wait_signal("stop")
        finally:
            try:
                ipc.request(profile, "shutdown")
                child.wait(20)
            finally:
                if child.poll() is None:
                    subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(child.pid)], check=True)
