"""Local acceptance window, launched from the installed panel."""
from pathlib import Path
import os
import queue
import sys
import threading

import psutil
from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication, QMessageBox

from marvin.updates import transaction as tx
from . import artifacts, session


class Acceptance(QObject):
    changed = Signal()
    listed = Signal(object)
    prepared = Signal(object)
    message = Signal(str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, token, theme, workspace):
        super().__init__()
        self.token, self.workspace = token, workspace
        self.theme = {"assistant": theme, "animations": True}
        self.incoming = queue.Queue()
        self.rows = []
        self.loading = self.running = self.ended = False
        self.note = self.active_build = ""
        self.cleanup_note = ""
        self.sequence = 0
        self.threads = []
        self.listed.connect(self.set_rows)
        self.prepared.connect(self.switch)
        self.message.connect(self.display)
        self.failed.connect(self.failure)
        self.finished.connect(self.finish)

    preferences = Property("QVariantMap", lambda s: s.theme, constant=True)
    builds = Property("QVariantList", lambda s: s.rows, notify=changed)
    status = Property(str, lambda s: s.note, notify=changed)
    current = Property(str, lambda s: s.active_build, notify=changed)
    busy = Property(bool, lambda s: s.loading, notify=changed)
    active = Property(bool, lambda s: s.running, notify=changed)
    complete = Property(bool, lambda s: s.ended, notify=changed)
    hasReport = Property(bool, lambda s: session.REPORT.is_file(), notify=changed)

    def background(self, operation):
        def run():
            try:
                operation()
            except Exception as exc:
                self.failed.emit(str(exc) if isinstance(exc, ValueError) else
                                 "Не удалось выполнить операцию: " + type(exc).__name__)
        self.threads = [thread for thread in self.threads if thread.is_alive()]
        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()

    @Slot(str)
    def display(self, text):
        self.note = text
        if text.startswith("Тестовый режим"):
            self.active_build = text
        self.changed.emit()

    @Slot(str)
    def failure(self, text):
        if self.loading:
            self.rows = []
        self.loading = False
        self.display(text)

    @Slot(object)
    def set_rows(self, rows):
        self.rows, self.loading = rows, False
        self.display(self.cleanup_note or ("Выберите сборку" if rows else "Нет открытых PR из официального репозитория"))

    @Slot()
    def refresh(self):
        if self.loading or self.ended:
            return
        self.loading = True
        self.display("Чтение открытых PR и результатов CI…")
        def load():
            if not self.sequence:
                self.cleanup_note = ""
                for old in session.ROOT.glob("session-*"):
                    if old != self.workspace and (reason := session.cleanup(old)):
                        self.cleanup_note = f"Очистка прошлого сеанса отложена ({reason}). Можно выбрать сборку."
            self.listed.emit(artifacts.catalog(session.ROOT))
        self.background(load)

    @Slot(int)
    def accept(self, index):
        if self.loading or self.ended or not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        if not row.get("canLaunch"):
            return
        build = artifacts.Build.model_validate(row["build"])
        self.loading = True
        self.sequence += 1
        directory = self.workspace / str(self.sequence)
        self.display("Подготовка выбранной ревизии")
        def stage():
            if row["ready"]:
                artifacts.recheck(build)
            artifacts.prepare(build, session.ROOT, directory, self.message.emit, cached_only=not row["ready"])
            offline = session.local_only(directory)
            self.prepared.emit((build, directory, offline))
        self.background(stage)

    @Slot(object)
    def switch(self, selection):
        self.loading = False
        if self.ended:
            return
        build, directory, offline = selection
        if offline and QMessageBox.warning(
            None, "Только локальная проверка",
            f"PR #{build.pr} · {build.revision[:12]} не поддерживает изоляцию Dot Events. "
            "В копии будут доступны локальные функции и интерфейс. Туннель ChatGPT и Dot Events "
            "будут отключены до возврата к рабочей версии. Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            self.display("Запуск отменён. Выберите другую сборку.")
            return
        selection = build, directory
        if self.running:
            self.incoming.put(selection)
        else:
            self.running = True
            def supervise():
                try:
                    session.run_session(selection, self.incoming, self.token, self.message.emit)
                    self.finished.emit("Тестовая сессия закрыта. Запущен рабочий Marvin.")
                except Exception as exc:
                    detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    self.finished.emit("Сеанс завершён. " + detail)
            self.background(supervise)
        self.changed.emit()

    @Slot(str)
    def finish(self, text):
        self.running, self.ended, self.active_build = False, True, ""
        self.display(text)

    @Slot()
    def restore(self):
        if self.running:
            session.RETURN.touch()
            self.incoming.put(None)
            self.display("Возврат к рабочей версии…")

    @Slot()
    def report(self):
        if session.REPORT.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(session.REPORT)))


def main():
    app = QApplication([])
    if not tx.installed():
        raise SystemExit("Требуется установленный Marvin")
    token = sys.stdin.buffer.read(64).decode("ascii")
    with tx.exclusive(session.ROOT / "session.lock"):
        session.RETURN.unlink(missing_ok=True)
        with session.workspace() as temp:
            panel = Acceptance(token, sys.argv[1], Path(temp))
            engine = QQmlApplicationEngine()
            engine.rootContext().setContextProperty("panel", panel)
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/PrTesting.qml")))
            if not engine.rootObjects():
                raise RuntimeError("Не удалось открыть окно приёмки")
            # Release the installed interpreter when its panel closes for an
            # ordinary update. During handoff the supervisor must outlive it.
            parent = psutil.Process(os.getppid())
            lifetime = QTimer(app)
            lifetime.timeout.connect(lambda: app.quit() if not panel.running and not parent.is_running() else None)
            lifetime.start(4000)
            def ready():
                reply("ready")
                panel.refresh()
            QTimer.singleShot(0, ready)
            try:
                app.exec()
            finally:
                panel.restore()
                for thread in panel.threads:
                    thread.join()


def reply(status):
    if sys.stdout and not sys.stdout.closed:
        sys.stdout.buffer.write(status.encode("ascii") + b"\n")
        sys.stdout.buffer.flush()
        sys.stdout.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        detail = session.diagnostic("window", exc)
        reply("busy" if isinstance(exc, tx.UpdateError) else detail)
        sys.exit(1)
