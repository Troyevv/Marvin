"""Display coordinator milestones while the installed application's UI is closed."""
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Property, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from marvin.ui import startup_trace


def trace_phase(event, phase):
    known = {"waiting", "copy", "apply", "migrate", "switch", "probe", "commit", "recovery"}
    startup_trace.mark(event, phase=phase if phase in known else "unknown")


class Progress(QObject):
    changed = Signal()
    received = Signal(str)
    finished = Signal()

    def __init__(self, theme, phase):
        super().__init__()
        self.theme = theme
        self.phase = phase
        self.received.connect(self.display)

    def display(self, phase):
        self.phase = phase
        trace_phase("viewer.received", phase)
        self.changed.emit()

    stage = Property(str, lambda s: s.phase, notify=changed)
    preferences = Property("QVariantMap", lambda s: {"assistant":s.theme, "animations":True}, constant=True)


def main():
    startup_trace.begin_update()
    startup_trace.mark("viewer.start")
    app = QGuiApplication([])
    theme, phase = sys.argv[1:]
    progress = Progress(theme, phase)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("panel", progress)
    trace_phase("viewer.loading", phase)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/InstallProgress.qml")))
    if not engine.rootObjects():
        startup_trace.mark("viewer.no_root")
        return
    startup_trace.mark("viewer.root")
    startup_trace.observe_window(engine.rootObjects()[0])
    progress.finished.connect(app.quit)

    def listen():
        for line in sys.stdin.buffer:
            progress.received.emit(line.decode("ascii").strip())
        startup_trace.mark("viewer.eof")
        progress.finished.emit()

    threading.Thread(target=listen, daemon=True).start()
    app.exec()
    startup_trace.mark("viewer.exit")


if __name__ == "__main__":
    main()
