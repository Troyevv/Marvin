"""Opt-in first-window evidence for a disposable packaged acceptance run."""

import faulthandler
import json
import os
import time
from pathlib import Path

_events = None
_stacks = None


def begin(directory):
    """Called from the spawned executable before multiprocessing unpickles the UI."""
    global _events, _stacks
    base = Path(directory) / str(os.getpid())
    _events = base.with_suffix(".jsonl").open("a", encoding="utf-8", buffering=1)
    _stacks = base.with_suffix(".stack.txt").open("a", encoding="utf-8")
    mark("spawn.bootstrap")
    # The C watchdog can capture a thread stalled inside Qt with the GIL held.
    # Only call stacks are recorded, without locals or exception messages.
    faulthandler.dump_traceback_later(20, repeat=True, file=_stacks)


def mark(stage):
    if _events is not None:
        print(json.dumps({"stage": stage, "monotonic_ns": time.monotonic_ns()}), file=_events)


def observe_window(window):
    if _events is None:
        return
    from PySide6.QtCore import QEvent, QObject, Qt

    class Exposure(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Expose and watched.isExposed():
                mark("window.exposed")
                watched.removeEventFilter(self)
            return False

    def first_frame():
        mark("window.first_frame")
        faulthandler.cancel_dump_traceback_later()

    window.installEventFilter(Exposure(window))
    window.frameSwapped.connect(first_frame, Qt.ConnectionType.SingleShotConnection)
