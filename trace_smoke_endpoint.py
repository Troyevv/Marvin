"""Trace only process entry, exit and deletion of the disposable smoke IPC marker."""
import atexit
import os
import sys
import threading
import traceback
from pathlib import Path

def capture(event):
    root = os.environ.get("SMOKE_TRACE")
    if root:
        with (Path(root) / f"{os.getpid()}.txt").open("a", encoding="utf-8") as out:
            out.write(event + "\n")

capture("start " + " ".join(sys.orig_argv[1:]))
atexit.register(capture, "atexit")
original = os.unlink
def traced_unlink(path, *args, **kwargs):
    if not str(path).lower().endswith("instance.json"):
        return original(path, *args, **kwargs)
    capture("unlink instance.json")
    try:
        result = original(path, *args, **kwargs)
    except OSError as exc:
        capture(f"unlink failed {exc!r} winerror={exc.winerror}")
        (Path(os.environ["SMOKE_TRACE"]) / "release-reader").touch()
        raise
    capture("unlink succeeded")
    return result
os.unlink = traced_unlink
def record_thread(args):
    capture("".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
threading.excepthook = record_thread


# A second local reader uses the same ordinary Windows handle semantics as
# ipc.request. Hold the file until the server has attempted unlink once.
if "windows-package-smoke.py" in " ".join(sys.orig_argv) and os.environ.get("SMOKE_TRACE"):
    import time
    from threading import Thread
    def hold():
        marker = Path(os.environ["LOCALAPPDATA"]) / "Marvin/user/instance.json"
        signal = Path(os.environ["SMOKE_TRACE"]) / "release-reader"
        for _ in range(2400):
            try:
                with marker.open("rb") as opened:
                    opened.read(1)
                    capture("endpoint reader acquired")
                    for _ in range(2400):
                        if signal.exists():
                            break
                        time.sleep(.01)
                capture("endpoint reader closed")
                return
            except FileNotFoundError:
                time.sleep(.01)
    Thread(target=hold, daemon=True).start()
