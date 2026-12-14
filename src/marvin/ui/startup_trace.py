"""Opt-in first-window evidence for a disposable packaged acceptance run."""

import faulthandler
import json
import os
import time
from pathlib import Path

_events = None
_stacks = None


def begin_update():
    """Share the panel clock and PID files, without installing a worker watchdog."""
    directory = os.environ.get("MARVIN_QA_PANEL_TRACE")
    if directory and _events is None:
        _open_events(Path(directory))


def _open_events(directory):
    global _events
    try:
        _events = (directory / f"{os.getpid()}.jsonl").open("a", encoding="utf-8", buffering=1)
    except (OSError, ValueError):
        _events = None


def begin(directory):
    """Called from the spawned executable before multiprocessing unpickles the UI."""
    global _stacks
    base = Path(directory) / str(os.getpid())
    _open_events(base.parent)
    if _events is None:
        return
    try:
        _stacks = base.with_suffix(".stack.txt").open("a", encoding="utf-8")
    except (OSError, ValueError):
        return
    mark("spawn.bootstrap")
    # The C watchdog can capture a thread stalled inside Qt with the GIL held.
    # Only call stacks are recorded, without locals or exception messages.
    faulthandler.dump_traceback_later(20, repeat=True, file=_stacks)


def mark(stage, **fields):
    if _events is not None:
        try:
            print(json.dumps(dict(stage=stage, monotonic_ns=time.monotonic_ns(),
                                  pid=os.getpid(), **fields)), file=_events)
        except (OSError, ValueError):
            pass  # Evidence must never control installation or recovery.


def observe_window(window):
    if _events is None and (directory := os.environ.get("MARVIN_QA_PANEL_TRACE")):
        _open_events(Path(directory))
    if _events is None:
        return
    from PySide6.QtCore import QEvent, QObject, Qt

    def snapshot(stage):
        fields = dict(visible=window.isVisible(), exposed=window.isExposed(),
                      active=window.isActive(), visibility=window.visibility().name)
        # winId() can create a native window. Only query an already exposed one.
        if os.name == "nt" and window.isExposed() and window.screen() is not None:
            from PySide6.QtGui import QGuiApplication
            if QGuiApplication.platformName() == "windows":
                import ctypes
                hwnd = int(window.winId())
                fields.update(hwnd=hwnd, native_visible=bool(
                    ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(hwnd))))
        mark(stage, **fields)

    class Exposure(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Expose:
                snapshot("window.exposed" if watched.isExposed() else "window.unexposed")
            elif event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Close,
                                  QEvent.Type.FocusIn, QEvent.Type.FocusOut, QEvent.Type.WindowStateChange):
                snapshot("window." + event.type().name)
            return False

    def first_frame():
        mark("window.first_frame")
        if _stacks is not None:
            faulthandler.cancel_dump_traceback_later()

    # The control centre is exposed before its firstOpen() tick. At that
    # point booting is still false and Windows already advertises a caption.
    def opening_changed():
        if not window.property("firstExposure") and not window.property("booting"):
            mark("window.first_open_complete")

    if hasattr(window, "firstExposureChanged") and hasattr(window, "bootingChanged"):
        window.firstExposureChanged.connect(opening_changed)
        window.bootingChanged.connect(opening_changed)

    snapshot("window.observed")
    window.installEventFilter(Exposure(window))
    window.frameSwapped.connect(first_frame, Qt.ConnectionType.SingleShotConnection)
