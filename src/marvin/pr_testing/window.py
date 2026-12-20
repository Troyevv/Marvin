"""Local acceptance window, launched from the installed panel."""
from pathlib import Path
from datetime import datetime, timezone
import os
import shutil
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
from .review_panel import Reviews


class Acceptance(QObject):
    changed = Signal()
    listed = Signal(object)
    catalogChanged = Signal()
    prepared = Signal(object)
    validated = Signal(object)
    progress = Signal(float, float)
    message = Signal(str)
    finished = Signal(object)
    closeRequested = Signal()
    failed = Signal(object)

    def __init__(self, token, theme, workspace):
        super().__init__()
        self.token, self.workspace = token, workspace
        self.theme = {"assistant": theme, "animations": True}
        self.incoming = queue.Queue()
        self.review = Reviews(session.ROOT)
        self.payload = self.plan = None
        self.rows = []
        self.loading = self.running = self.ended = False
        self.note = self.active_build = ""
        self.cleanup_note = ""
        self.transfer = self.pending = self.build = None
        self.details = self.warning = ""
        self.live = None
        self.last_stage = ""
        self.received = self.total = 0
        self.launch_failed = self.return_failed = False
        self.unsaved_report = None
        self.sequence = 0
        self.threads = []
        self.listed.connect(self.set_rows)
        self.prepared.connect(self.offer)
        self.validated.connect(self.switch_validated)
        self.progress.connect(self.download)
        self.message.connect(self.display)
        self.failed.connect(self.failure)
        self.finished.connect(self.finish)
        self.review.saving.connect(self.close_if_saved)

    reviews = Property(QObject, lambda s: s.review, constant=True)
    preferences = Property("QVariantMap", lambda s: s.theme, constant=True)
    builds = Property("QVariantList", lambda s: s.rows, notify=catalogChanged)
    status = Property(str, lambda s: s.note, notify=changed)
    current = Property(str, lambda s: s.active_build, notify=changed)
    busy = Property(bool, lambda s: s.loading, notify=changed)
    active = Property(bool, lambda s: s.running, notify=changed)
    complete = Property(bool, lambda s: s.ended, notify=changed)
    hasReport = Property(bool, lambda s: session.REPORT.is_file(), notify=changed)

    canCancel = Property(bool, lambda s: s.transfer is not None, notify=changed)
    ready = Property(bool, lambda s: s.pending is not None, notify=changed)
    caution = Property(str, lambda s: s.warning, notify=changed)
    diagnostic = Property(str, lambda s: s.details, notify=changed)
    launchFailed = Property(bool, lambda s: s.launch_failed, notify=changed)
    unconfirmed = Property(bool, lambda s: s.return_failed, notify=changed)
    downloaded = Property(float, lambda s: s.received, notify=changed)
    length = Property(float, lambda s: s.total, notify=changed)

    @Slot(float, float)
    def download(self, received, total):
        if self.transfer:
            self.received, self.total = received, total
            self.changed.emit()

    @Slot(str, result=bool)
    def copyUpdateDiagnostic(self, report):
        try:
            clipboard = QApplication.clipboard()
            clipboard.setText(report)
            return clipboard.text() == report
        except (AttributeError, RuntimeError):
            return False

    def explain(self, operation, outcome, action):
        build = self.build
        about = f"PR #{build.pr} · {build.version} · {build.revision[:12]}" if build else "Каталог PR"
        stamp = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
        self.details = "\n".join(("Marvin · " + operation, stamp, about, "Этап · " + self.note,
                                  "Итог · " + outcome, "Дальше · " + action))

    def background(self, operation):
        def run():
            try:
                operation()
            except Exception as exc:
                self.failed.emit(exc)
        self.threads = [thread for thread in self.threads if thread.is_alive()]
        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()

    @Slot(str)
    def display(self, text):
        if text.startswith(("Копирование", "Запуск тестовой", "Тестовый режим", "Переключение", "Завершение работы")):
            self.last_stage = text
        self.note = text
        if text.startswith("Тестовый режим") and not self.active_build:
            self.live = self.build
            if self.live and self.payload:
                self.review.activate(self.live, self.payload, self.plan,
                                     self.review.freshness(self.live, self.payload))
            self.active_build = text
            self.loading = False
        self.changed.emit()

    @Slot(object)
    def failure(self, exc):
        if self.ended and not self.return_failed:
            return
        cancelled = self.transfer and self.transfer.cancelled.is_set()
        self.transfer = self.pending = None
        self.loading = False
        self.warning = ""
        self.received = self.total = 0
        if cancelled or isinstance(exc, artifacts.Cancelled):
            self.display("Подготовка отменена. Текущий сеанс сохранён.")
            return
        if self.return_failed:
            self.finish(("Возврат пока не подтверждён.", False, True))
            return
        if not self.build:
            self.rows = []
            self.catalogChanged.emit()
        # The clipboard only receives controlled labels. Never forward a path,
        # provider response, PR title or arbitrary exception message.
        if isinstance(exc, (session.StorageError, artifacts.SelectionChanged)):
            text = str(exc)
        elif isinstance(exc, tx.UpdateError) and str(exc).startswith("Недостаточно места"):
            text = "Недостаточно места для подготовки. Освободите место и повторите."
        elif isinstance(exc, artifacts.GithubError):
            text = f"{exc} Текущий сеанс сохранён."
        elif not self.build:
            text = "Не удалось получить список PR. Проверьте сеть, прокси и вход в GitHub CLI."
        else:
            text = "Подготовка не завершена. Текущий сеанс сохранён."
        action = "Обновите список и выберите подходящую сборку."
        self.explain("Подготовка PR", text, action)
        self.display(text)

    @Slot(object)
    def set_rows(self, rows):
        if self.ended or self.launch_failed and not self.loading:
            return
        if isinstance(rows, tuple):
            rows, loaded = rows
            self.review.update_rows(rows, loaded)
        self.rows, self.loading = rows, False
        self.catalogChanged.emit()
        self.display(self.active_build or self.cleanup_note or ("Выберите сборку" if rows else "Нет открытых PR из официального репозитория"))

    @Slot()
    def refresh(self):
        if self.loading or self.ended or self.pending:
            return
        self.loading = True
        self.pending = self.build = None
        self.details = self.warning = ""
        self.display("Чтение открытых PR и результатов CI…")
        def load():
            if not self.sequence:
                self.cleanup_note = ""
                for old in session.ROOT.glob("session-*"):
                    if old != self.workspace and (reason := session.cleanup(old)):
                        self.cleanup_note = f"Очистка прошлого сеанса отложена ({reason}). Можно выбрать сборку."
            loaded = None if self.review.loaded else self.review.archive.load()
            try:
                rows = artifacts.catalog(session.ROOT)
            except artifacts.READ_ERRORS:
                if not (loaded or self.review.books):
                    raise
                rows = []
            self.listed.emit((rows, loaded))
        self.background(load)

    @Slot(int)
    def accept(self, index):
        self._prepare(index, None)

    @Slot(int, str)
    def confirmReview(self, index, fingerprint):
        if not self.running and not self.launch_failed and fingerprint:
            self._prepare(index, fingerprint)

    def _prepare(self, index, approval):
        if self.loading or self.ended or not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        if self.pending:
            return
        if approval is not None:
            if row.get("ownerReview", {}).get("fingerprint") != approval:
                return
        elif not row.get("canLaunch") or not row.get("ready"):
            return
        self.build = build = artifacts.Build.model_validate(row["build"])
        self.details = self.warning = ""
        self.loading = True
        self.sequence += 1
        self.transfer = transfer = artifacts.Transfer(build.size, self.progress.emit)
        directory = self.workspace / str(self.sequence)
        active = self.running
        self.display("Проверка выбранной ревизии")
        def stage():
            try:
                artifacts.recheck(build, approval)
                transfer.check()
                payload = artifacts.prepare(build, session.ROOT, directory, self.message.emit,
                                            transfer=transfer)
                transfer.check()
                self.message.emit("Проверка изоляции и совместимости хранилищ")
                offline = session.local_only(directory)
                warning = session.check_profile(build, directory, active=active)
                if offline or warning:
                    raise session.StorageError(warning or "Не подтверждена изоляция тестовой копии.")
                transfer.check()
                self.prepared.emit((build, directory, offline, approval, warning, payload, row.get("checklist")))
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
        self.background(stage)

    @Slot(object)
    def offer(self, prepared):
        if self.ended or not self.transfer:
            return
        if self.transfer.cancelled.is_set():
            self.failure(artifacts.Cancelled())
            return
        self.transfer = None
        self.loading = False
        self.received = self.total = 0
        self.pending = prepared[:5]
        self.payload, self.plan = prepared[5:] if len(prepared) > 5 else (None, None)
        self.warning = self.pending[-1]
        self.display(f"{self.build.version} готова к запуску. "
                     + ("Текущий тест будет остановлен." if self.running else "Рабочий Marvin будет остановлен."))

    @Slot()
    def cancel(self):
        if self.transfer:
            self.transfer.cancel()
            self.display("Отмена подготовки…")
        elif self.pending and not self.loading:
            directory = self.pending[1]
            self.background(lambda: shutil.rmtree(directory, ignore_errors=True))
            self.pending = None
            self.warning = ""
            self.display("Запуск отменён. Текущий сеанс сохранён.")

    @Slot()
    def confirm(self):
        if self.loading or self.ended or not self.pending:
            return
        build, directory, offline, approval, warning = self.pending
        active = self.running
        self.loading = True
        self.display("Повторная сверка ревизии и хранилищ")
        def validate():
            cached = session.ROOT / "cache" / build.revision / (build.checksum[7:] + ".zip")
            if (cached.stat().st_size != build.size or "sha256:" + artifacts.digest(cached) != build.checksum
                    or (directory / "REVISION.txt").read_text(encoding="ascii").strip() != build.revision):
                raise artifacts.SelectionChanged("Архив или ревизия изменились. Подготовьте сборку заново.")
            if (session.local_only(directory) != offline
                    or session.check_profile(build, directory, active=active) != warning):
                raise session.StorageError("Условия запуска изменились. Подготовьте сборку заново.")
            if self.payload and artifacts.payload_digest(directory) != self.payload:
                raise artifacts.SelectionChanged("Файлы Portable изменились. Подготовьте сборку заново.")
            plan = artifacts.recheck(build, approval)
            self.validated.emit((build, directory, offline, plan))
        self.background(validate)

    @Slot(object)
    def switch_validated(self, selection):
        # A previous validation may finish after the candidate crashed.
        if self.pending and self.pending[:2] == selection[:2]:
            self.switch(selection)

    @Slot(object)
    def switch(self, selection):
        if self.ended:
            return
        self.pending = None
        self.warning = ""
        build, directory, offline = selection[:3]
        if len(selection) == 4:
            self.plan = selection[3]
        if offline and QMessageBox.warning(
            None, "Только локальная проверка",
            f"PR #{build.pr} · {build.revision[:12]} не поддерживает изоляцию Dot Events. "
            "В копии будут доступны локальные функции и интерфейс. Туннель ChatGPT и Dot Events "
            "будут отключены до возврата к рабочей версии. Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            self.loading = False
            self.display("Запуск отменён. Выберите другую сборку.")
            return
        self.loading = True
        self.live = None
        self.review.stop()
        self.active_build = ""
        self.display("Переключение на " + build.version)
        selection = build, directory
        if self.running:
            self.incoming.put(selection)
        else:
            self.running = True
            self.launch_failed = False
            self.incoming = queue.Queue()
            def supervise():
                try:
                    session.run_session(selection, self.incoming, self.token, self.message.emit)
                    self.finished.emit(("Рабочий Marvin запущен.", True, False))
                except session.ReturnError as exc:
                    self.finished.emit((exc, False, True))
                except Exception as exc:
                    text = str(exc) if isinstance(exc, (session.StorageError, session.LaunchError)) else "Тестовая сборка не подтвердила работу."
                    self.finished.emit((text, session.product_ready(), True))
            self.background(supervise)
        self.changed.emit()

    @Slot(object)
    def finish(self, result):
        text, restored, error = result
        if isinstance(text, session.ReceiptError):
            self.unsaved_report = text.report
        if self.transfer:
            self.transfer.cancel()
        self.transfer = self.pending = None
        self.running = self.loading = False
        self.launch_failed = restored and error
        self.return_failed = not restored
        self.ended = not self.launch_failed
        self.review.stop()
        self.build = self.live or self.build
        self.active_build = self.warning = self.details = ""
        if error:
            if restored:
                self.note = self.last_stage or self.note
                text += " Рабочий Marvin доступен. Выберите другую сборку или закройте окно для обновления."
                self.explain("Запуск теста", text, "Выберите другую сборку в окне приёмки.")
            elif self.unsaved_report is not None:
                text = "Не удалось сохранить отчёт. Проверьте доступ к папке приёмки и повторите проверку возврата."
            else:
                text = "Откройте штатный ярлык Marvin и повторите проверку."
                self.explain("Возврат к рабочей версии", text, "Откройте штатный ярлык и проверьте возврат.")
        self.display(text)
        self.close_if_saved()

    @Slot()
    def close_if_saved(self):
        # A failed write stays pending until the existing retry succeeds.
        if self.ended and not self.return_failed and not self.launch_failed and not self.review.pendingSave:
            self.closeRequested.emit()

    @Slot()
    def retryReturn(self):
        if not self.return_failed or self.loading:
            return
        self.loading = True
        self.display("Проверка рабочего Marvin")
        def verify():
            session.confirm_product()
            if self.unsaved_report is not None or session.REPORT.is_file():
                report = dict(self.unsaved_report) if self.unsaved_report is not None else tx.read(session.REPORT)
                if not report.get("product_ready"):
                    report.update(product_ready=True, result="Подтверждён возврат через штатный ярлык")
                tx.write(session.REPORT, report)
            self.finished.emit(("Рабочий Marvin запущен.", True, False))
        self.background(verify)

    @Slot()
    def restore(self):
        if self.running:
            self.review.flush()
            self.loading = True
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
    with session.window_admission():
        session.RETURN.unlink(missing_ok=True)
        with session.workspace() as temp:
            panel = Acceptance(token, sys.argv[1], Path(temp))
            engine = QQmlApplicationEngine()
            engine.rootContext().setContextProperty("panel", panel)
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/PrTesting.qml")))
            if not engine.rootObjects():
                raise RuntimeError("Не удалось открыть окно приёмки")
            panel.closeRequested.connect(engine.rootObjects()[0].close)
            # Release the installed interpreter when its panel closes for an
            # ordinary update. During handoff the supervisor must outlive it.
            parent = psutil.Process(os.getppid())
            lifetime = QTimer(app)
            lifetime.timeout.connect(lambda: app.quit() if not panel.running and not panel.ended and not panel.launch_failed and not parent.is_running() else None)
            lifetime.start(4000)
            def ready():
                reply("ready")
                panel.refresh()
            QTimer.singleShot(0, ready)
            try:
                app.exec()
            finally:
                panel.cancel()
                panel.restore()
                panel.review.close()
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
