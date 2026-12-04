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
        raise
    capture("unlink succeeded")
    return result
os.unlink = traced_unlink
def record_thread(args):
    capture("".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
threading.excepthook = record_thread
