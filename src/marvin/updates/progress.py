"""Display coordinator milestones while the installed application's UI is closed."""
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Property, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine


class Progress(QObject):
    changed = Signal()
    received = Signal(str)
    finished = Signal()

    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.phase = "waiting"
        self.received.connect(self.display)

    def display(self, phase):
        self.phase = phase
        self.changed.emit()

    stage = Property(str, lambda s: s.phase, notify=changed)
    preferences = Property("QVariantMap", lambda s: {"assistant":s.theme, "animations":True}, constant=True)


def main():
    app = QGuiApplication([])
    progress = Progress("covas" if sys.argv[1:] == ["covas"] else "marvin")
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("panel", progress)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/InstallProgress.qml")))
    if not engine.rootObjects():
        return
    progress.finished.connect(app.quit)

    def listen():
        for line in sys.stdin.buffer:
            progress.received.emit(line.decode("ascii").strip())
        progress.finished.emit()

    threading.Thread(target=listen, daemon=True).start()
    app.exec()


if __name__ == "__main__":
    main()
