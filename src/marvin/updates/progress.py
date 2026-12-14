"""Read-only presentation of milestones from the independent update coordinator."""
import json
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from marvin.ui import startup_trace
from marvin.ui.placement import foreground_screen, present_without_focus


def trace_phase(event, phase):
    known = {"waiting", "copy", "apply", "migrate", "switch", "probe", "commit", "recovery",
             "returning", "restored"}
    startup_trace.mark(event, phase=phase if phase in known else "unknown")


class Progress(QObject):
    changed = Signal()
    received = Signal(str)
    eof = Signal()
    finished = Signal()

    def __init__(self, theme, phase, options=None, since=None):
        super().__init__()
        self.theme = theme
        self.phase = phase
        self.before_recovery = ""
        self.options = options or {}
        self.since = since or time.monotonic()
        self.exiting = False
        self.received.connect(self.display)
        self.eof.connect(self.complete)
        self.receipt = Path(self.options["receipt"]) if self.options.get("receipt") else None
        self.previous = self.stamp()

    def stamp(self):
        try:
            return self.receipt.stat().st_mtime_ns if self.receipt else None
        except OSError:
            return None

    @Slot(str)
    def display(self, phase):
        if phase != self.phase:
            if phase == "recovery":
                self.before_recovery = self.phase
            self.since = time.monotonic()
            self.phase = phase
        trace_phase("viewer.received", phase)
        self.changed.emit()

    @Slot()
    def complete(self):
        if not self.receipt or self.phase not in ("returning", "restored"):
            self.finish()
            return
        # Keep the last window through startup, but never hold the worker or
        # its lock. The installed panel already publishes visible/deferred.
        self.watcher = QFileSystemWatcher([str(self.receipt.parent)], self)
        self.watcher.directoryChanged.connect(self.check_return)
        QTimer.singleShot(30000, self.finish)
        self.check_return()

    def check_return(self):
        stamp = self.stamp()
        if stamp is None or stamp == self.previous:
            return
        try:
            data = json.loads(self.receipt.read_bytes())
            expected = self.options.get("target" if self.phase == "returning" else "current")
            if data.get("version") == expected and data.get("state") in ("visible", "deferred"):
                startup_trace.mark("viewer.return", state=data["state"])
                self.finish()
        except (OSError, ValueError, AttributeError):
            pass

    def finish(self):
        if not self.exiting:
            self.exiting = True
            self.finished.emit()

    @Slot(result=bool)
    def mayClose(self):
        return self.exiting

    @Slot(result=int)
    def elapsed(self):
        return max(0, int(time.monotonic() - self.since))

    previousStage = Property(str, lambda s: s.before_recovery, notify=changed)
    stage = Property(str, lambda s: s.phase, notify=changed)
    preferences = Property("QVariantMap", lambda s: {
        "assistant": s.theme, "animations": s.options.get("animations", True)}, constant=True)
    release = Property("QVariantMap", lambda s: {
        key: s.options.get(key, "") for key in ("current", "target", "channel", "interrupted")}, constant=True)


def main():
    startup_trace.begin_update()
    startup_trace.mark("viewer.start")
    app = QGuiApplication([])
    from marvin.ui.language import install
    from marvin.core.language import LOCALES, current, resolve
    from .transaction import PROFILE
    install(resolve(PROFILE))
    theme, phase, *extra = sys.argv[1:]
    progress = Progress(theme, phase, json.loads(extra[0]) if extra else {},
                        float(extra[1]) if extra else None)
    engine = QQmlApplicationEngine()
    engine.setUiLanguage(LOCALES[current()])
    engine.rootContext().setContextProperty("panel", progress)
    trace_phase("viewer.loading", phase)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/InstallProgress.qml")))
    if not engine.rootObjects():
        startup_trace.mark("viewer.no_root")
        return
    startup_trace.mark("viewer.root")
    window: QQuickWindow = engine.rootObjects()[0]
    startup_trace.observe_window(window)
    progress.finished.connect(app.quit)
    screen = foreground_screen(app) or app.primaryScreen()
    window.setScreen(screen)
    area = screen.availableGeometry()
    window.setPosition(area.center().x() - window.width() // 2, area.center().y() - window.height() // 2)
    window.setProperty("_q_showWithoutActivating", True)
    window.show()
    present_without_focus(window)

    def listen():
        for line in sys.stdin.buffer:
            progress.received.emit(line.decode("ascii").strip())
        startup_trace.mark("viewer.eof")
        progress.eof.emit()

    threading.Thread(target=listen, daemon=True).start()
    app.exec()
    startup_trace.mark("viewer.exit")


if __name__ == "__main__":
    main()
