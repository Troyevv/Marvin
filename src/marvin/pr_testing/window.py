"""Local acceptance window, launched from the installed panel."""

from marvin.core.language import timestamp, entrypoint
from marvin.ui.language import qt_tr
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
        self.return_failed = False
        self.sequence = 0
        self.threads = []
        self.listed.connect(self.set_rows)
        self.prepared.connect(self.offer)
        self.validated.connect(self.switch)
        self.progress.connect(self.download)
        self.message.connect(self.display)
        self.failed.connect(self.failure)
        self.finished.connect(self.finish)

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
        about = f"PR #{build.pr} · {build.version} · {build.revision[:12]}" if build else qt_tr("pr_testing.window", "PR catalogue")
        stamp = timestamp(datetime.now(timezone.utc), "%d.%m.%Y %H:%M UTC")
        self.details = "\n".join(("Marvin · " + operation, stamp, about, qt_tr("pr_testing.window", "Step · ") + self.note,
                                  qt_tr("pr_testing.window", "Result · ") + outcome, qt_tr("pr_testing.window", "Next · ") + action))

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
        if text.startswith((qt_tr("pr_testing.window", "Copying"), qt_tr("pr_testing.window", "Starting test build"), qt_tr("pr_testing.window", "Test mode"), qt_tr("pr_testing.window", "Switching"), qt_tr("pr_testing.window", "Shutting down"))):
            self.last_stage = text
        self.note = text
        if text.startswith(qt_tr("pr_testing.window", "Test mode")) and not self.active_build:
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
            self.display(qt_tr("pr_testing.window", "Preparation cancelled. Current session retained."))
            return
        if self.return_failed:
            self.finish((qt_tr("pr_testing.window", "Return unconfirmed."), False, True))
            return
        if not self.build:
            self.rows = []
            self.catalogChanged.emit()
        # The clipboard only receives controlled labels. Never forward a path,
        # provider response, PR title or arbitrary exception message.
        if isinstance(exc, (session.StorageError, artifacts.SelectionChanged)):
            text = str(exc)
        elif isinstance(exc, tx.UpdateError) and str(exc).startswith(qt_tr("pr_testing.window", "Insufficient space")):
            text = qt_tr("pr_testing.window", "Not enough space. Free space and retry.")
        elif isinstance(exc, artifacts.GithubError):
            text = qt_tr("pr_testing.window", "{0} Current session retained.").format(exc)
        elif not self.build:
            text = qt_tr("pr_testing.window", "Could not list PRs. Check network, proxy and GitHub CLI sign-in.")
        else:
            text = qt_tr("pr_testing.window", "Preparation incomplete. Current session retained.")
        action = qt_tr("pr_testing.window", "Refresh list and choose a suitable build.")
        self.explain(qt_tr("pr_testing.window", "Preparing PR"), text, action)
        self.display(text)

    @Slot(object)
    def set_rows(self, rows):
        if self.ended:
            return
        if isinstance(rows, tuple):
            rows, loaded = rows
            self.review.update_rows(rows, loaded)
        self.rows, self.loading = rows, False
        self.catalogChanged.emit()
        self.display(self.active_build or self.cleanup_note or (qt_tr("pr_testing.window", "Choose build") if rows else qt_tr("pr_testing.window", "No open PRs from official repository")))

    @Slot()
    def refresh(self):
        if self.loading or self.ended or self.pending:
            return
        self.loading = True
        self.pending = self.build = None
        self.details = self.warning = ""
        self.display(qt_tr("pr_testing.window", "Reading open PRs and CI results…"))
        def load():
            if not self.sequence:
                self.cleanup_note = ""
                for old in session.ROOT.glob("session-*"):
                    if old != self.workspace and (reason := session.cleanup(old)):
                        self.cleanup_note = qt_tr("pr_testing.window", "Previous session cleanup deferred ({0}). You can select a build.").format(reason)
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
        if self.loading or self.ended or not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        if not row.get("canLaunch"):
            return
        if self.pending:
            return
        self.build = build = artifacts.Build.model_validate(row["build"])
        self.details = self.warning = ""
        self.loading = True
        self.sequence += 1
        self.transfer = transfer = artifacts.Transfer(build.size, self.progress.emit)
        directory = self.workspace / str(self.sequence)
        active = self.running
        self.display(qt_tr("pr_testing.window", "Verifying selected revision"))
        def stage():
            try:
                if row["ready"]:
                    artifacts.recheck(build)
                transfer.check()
                payload = artifacts.prepare(build, session.ROOT, directory, self.message.emit,
                                            cached_only=not row["ready"], transfer=transfer)
                transfer.check()
                self.message.emit(qt_tr("pr_testing.window", "Checking isolation and storage compatibility"))
                offline = session.local_only(directory)
                warning = session.check_profile(build, directory, active=active)
                transfer.check()
                self.prepared.emit((build, directory, offline, row["ready"], warning, payload, row.get("checklist")))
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
        self.display(qt_tr("pr_testing.window", "{0} ready to launch. ").format(self.build.version)
                     + (qt_tr("pr_testing.window", "Current test will stop.") if self.running else qt_tr("pr_testing.window", "Production Marvin will stop.")))

    @Slot()
    def cancel(self):
        if self.transfer:
            self.transfer.cancel()
            self.display(qt_tr("pr_testing.window", "Cancelling preparation…"))
        elif self.pending and not self.loading:
            directory = self.pending[1]
            self.background(lambda: shutil.rmtree(directory, ignore_errors=True))
            self.pending = None
            self.warning = ""
            self.display(qt_tr("pr_testing.window", "Launch cancelled. Current session retained."))

    @Slot()
    def confirm(self):
        if self.loading or self.ended or not self.pending:
            return
        build, directory, offline, online, warning = self.pending
        active = self.running
        self.loading = True
        self.display(qt_tr("pr_testing.window", "Rechecking revision and storage"))
        def validate():
            plan = artifacts.recheck(build) if online else self.plan
            cached = session.ROOT / "cache" / build.revision / (build.checksum[7:] + ".zip")
            if (cached.stat().st_size != build.size or "sha256:" + artifacts.digest(cached) != build.checksum
                    or (directory / "REVISION.txt").read_text(encoding="ascii").strip() != build.revision):
                raise artifacts.SelectionChanged(qt_tr("pr_testing.window", "Archive or revision changed. Prepare build again."))
            if (session.local_only(directory) != offline
                    or session.check_profile(build, directory, active=active) != warning):
                raise session.StorageError(qt_tr("pr_testing.window", "Launch conditions changed. Prepare build again."))
            self.validated.emit((build, directory, offline, plan))
        self.background(validate)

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
            None, qt_tr("pr_testing.window", "Local testing only"),
            qt_tr("pr_testing.window", "PR #{0} · {1} cannot isolate Dot Events. Local features and interface will be available in the copy. ChatGPT tunnel and Dot Events will remain disabled until you return to production. Continue?").format(build.pr, build.revision[:12]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            self.loading = False
            self.display(qt_tr("pr_testing.window", "Launch cancelled. Choose another build."))
            return
        self.loading = True
        self.live = None
        self.review.stop()
        self.active_build = ""
        self.display(qt_tr("pr_testing.window", "Switching to ") + build.version)
        selection = build, directory
        if self.running:
            self.incoming.put(selection)
        else:
            self.running = True
            def supervise():
                try:
                    session.run_session(selection, self.incoming, self.token, self.message.emit)
                    self.finished.emit((qt_tr("pr_testing.window", "Production Marvin started."), True, False))
                except session.ReturnError as exc:
                    self.finished.emit((str(exc), False, True))
                except Exception as exc:
                    text = str(exc) if isinstance(exc, (session.StorageError, session.LaunchError)) else qt_tr("pr_testing.window", "Test build failed to confirm readiness.")
                    self.finished.emit((text, session.product_ready(), True))
            self.background(supervise)
        self.changed.emit()

    @Slot(object)
    def finish(self, result):
        text, restored, error = result
        if self.transfer:
            self.transfer.cancel()
        self.transfer = self.pending = None
        self.running, self.ended, self.loading = False, True, False
        self.review.stop()
        self.build = self.live or self.build
        self.active_build = self.warning = self.details = ""
        self.return_failed = not restored
        if error:
            if restored:
                self.note = self.last_stage or self.note
                text += qt_tr("pr_testing.window", " Production Marvin available.")
                self.explain(qt_tr("pr_testing.window", "Starting test"), text, qt_tr("pr_testing.window", "Select another build in PR Testing."))
            else:
                text = qt_tr("pr_testing.window", "Open the standard Marvin shortcut and retry.")
                self.explain(qt_tr("pr_testing.window", "Returning to production"), text, qt_tr("pr_testing.window", "Open the standard shortcut and check the return."))
        self.display(text)

    @Slot()
    def retryReturn(self):
        if not self.return_failed or self.loading:
            return
        self.loading = True
        self.display(qt_tr("pr_testing.window", "Checking production Marvin"))
        def verify():
            session.confirm_product()
            if session.REPORT.is_file():
                report = tx.read(session.REPORT)
                report.update(product_ready=True, result=qt_tr("pr_testing.window", "Return confirmed via standard shortcut"))
                tx.write(session.REPORT, report)
            self.finished.emit((qt_tr("pr_testing.window", "Production Marvin started."), True, False))
        self.background(verify)

    @Slot()
    def restore(self):
        if self.running:
            self.review.flush()
            self.loading = True
            session.RETURN.touch()
            self.incoming.put(None)
            self.display(qt_tr("pr_testing.window", "Returning to production…"))

    @Slot()
    def report(self):
        if session.REPORT.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(session.REPORT)))


@entrypoint
def main():
    app = QApplication([])
    from marvin.ui.language import install
    from marvin.core.language import LOCALES, current, resolve
    install(resolve(tx.PROFILE))
    if not tx.installed():
        raise SystemExit(qt_tr("pr_testing.window", "Installed Marvin required"))
    token = sys.stdin.buffer.read(64).decode("ascii")
    with tx.exclusive(session.ROOT / "session.lock"):
        session.RETURN.unlink(missing_ok=True)
        with session.workspace() as temp:
            panel = Acceptance(token, sys.argv[1], Path(temp))
            engine = QQmlApplicationEngine()
            engine.setUiLanguage(LOCALES[current()])
            engine.rootContext().setContextProperty("panel", panel)
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/qml/PrTesting.qml")))
            if not engine.rootObjects():
                raise RuntimeError(qt_tr("pr_testing.window", "Could not open PR Testing"))
            # Release the installed interpreter when its panel closes for an
            # ordinary update. During handoff the supervisor must outlive it.
            parent = psutil.Process(os.getppid())
            lifetime = QTimer(app)
            lifetime.timeout.connect(lambda: app.quit() if not panel.running and not panel.ended and not parent.is_running() else None)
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
