"""Local controls and the only widget the probe may capture."""

import multiprocessing as mp
import secrets
import threading
import time
from multiprocessing.connection import Connection
from uuid import uuid4

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .access import LocalAccess
from .fixture import now

MAX_PNG = 256 * 1024
CONSENT_SECONDS = 30


class MessageView(QPlainTextEdit):
    paints = 0

    def paintEvent(self, event):
        super().paintEvent(event)
        self.paints += 1


class LocalPanel(QWidget):
    def __init__(self, channel: Connection, access: LocalAccess):
        super().__init__()
        self.channel = channel
        self.access = access
        self.prompt = None
        self.window_id = uuid4().hex
        self.setWindowTitle("Marvin · Локальные разрешения")
        controls = QVBoxLayout(self)
        controls.addWidget(QLabel("Кто отправил запрос через туннель, неизвестно."))
        self.boxes = {}
        for grant, label in [
            ("read", "Чтение тестового маркера"),
            ("write", "Изменение тестового маркера"),
            ("message", "Доставка текста и чтение квитанций"),
            ("image", "Запрашивать снимок тестового окна"),
        ]:
            box = QCheckBox(label)
            self.boxes[grant] = box
            controls.addWidget(box)
            box.toggled.connect(self.apply_grants)
        stop = QPushButton("Отключить удалённый доступ")
        stop.clicked.connect(self.disable)
        controls.addWidget(stop)

        self.fixture = QWidget()
        self.fixture.setWindowTitle("Marvin R1.1 · Тестовое окно")
        self.fixture.setFixedSize(480, 260)
        layout = QVBoxLayout(self.fixture)
        badge = QLabel(f"Marvin R1.1  ·  {secrets.token_hex(3).upper()}")
        badge.setStyleSheet("font-size: 24px; font-weight: bold")
        layout.addWidget(badge)
        self.title = QLabel("Проверка доставки")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        self.body = MessageView()
        self.body.setReadOnly(True)
        layout.addWidget(self.body)
        self.fixture.move(24, 24)
        self.fixture.show()
        self.move(520, 24)
        self.show()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.dispatch)
        self.timer.start(30)

    def apply_grants(self):
        self.access.configure({g for g, box in self.boxes.items() if box.isChecked()})
        if self.prompt:
            self.prompt.reject()

    def disable(self):
        self.access.configure(set())
        for box in self.boxes.values():
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)
        if self.prompt:
            self.prompt.reject()

    def closeEvent(self, event):
        self.disable()
        self.timer.stop()
        self.fixture.close()
        super().closeEvent(event)

    def check(self, grant, epoch, deadline):
        self.access.require(grant, epoch)
        if time.monotonic() >= deadline:
            raise ValueError("timeout")
        if (
            not self.fixture.isVisible()
            or self.fixture.isMinimized()
            or not self.fixture.windowHandle().isExposed()
        ):
            raise ValueError("source_unavailable")

    def snapshot(self, request_id):
        bitmap = (
            self.fixture.grab()
            .toImage()
            .scaledToWidth(480, Qt.TransformationMode.SmoothTransformation)
        )
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if bitmap.isNull() or not bitmap.save(buffer, "PNG") or data.size() > MAX_PNG:
            raise ValueError("source_unavailable")
        return bytes(data), {
            "window_id": self.window_id,
            "snapshot_id": request_id,
            "captured_at": now(),
            "width": bitmap.width(),
            "height": bitmap.height(),
            "device_pixel_ratio": self.fixture.devicePixelRatioF(),
            "source": "marvin_probe_window",
        }

    def reply(self, request_id, value=None, error=None):
        try:
            self.channel.send((request_id, value, error))
        except (OSError, EOFError):
            self.close()

    def ask_capture(self, request_id, epoch, deadline):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Marvin · Разрешение на один снимок")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(
            f"Передать вызывающему клиенту снимок окна «Marvin R1.1 · Тестовое окно» "
            f"вместе с видимым текстом?\n\nЗапрос {request_id}\nРазрешение действует один раз."
        )
        allow = dialog.addButton(
            "Передать один снимок", QMessageBox.ButtonRole.AcceptRole
        )
        deny = dialog.addButton("Отказать", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(deny)
        dialog.setEscapeButton(deny)
        self.prompt = dialog

        def finish(_):
            self.prompt = None
            try:
                self.check("image", epoch, deadline)
                if dialog.clickedButton() != allow:
                    raise ValueError("permission_denied")
                value = self.snapshot(request_id)
                self.check("image", epoch, deadline)
                self.reply(request_id, value)
            except ValueError as exc:
                self.reply(request_id, error=str(exc))
            dialog.deleteLater()

        dialog.finished.connect(finish)
        timer = QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(dialog.reject)
        timer.start(max(1, int(1000 * (deadline - time.monotonic()))))
        dialog.show()  # Keep the separate local stop button usable.

    def dispatch(self):
        try:
            if not self.channel.poll():
                return
            request_id, deadline, grant, epoch, payload = self.channel.recv()
            try:
                self.check(grant, epoch, deadline)
                if grant == "image" and self.prompt is None:
                    self.ask_capture(request_id, epoch, deadline)
                elif grant == "message":
                    self.title.setText(payload["title"])
                    previous = self.body.paints
                    self.body.setPlainText(payload["content_markdown"])
                    self.body.viewport().repaint()
                    if self.body.paints == previous:
                        raise ValueError("source_unavailable")
                    self.reply(request_id, True)
                else:
                    raise ValueError("busy")
            except ValueError as exc:
                self.reply(request_id, error=str(exc))
        except (OSError, EOFError):
            self.close()


def run_window(channel, access):
    app = QApplication([])
    panel = LocalPanel(channel, access)
    try:
        app.exec()
    finally:
        panel.disable()
        channel.close()


class ProbeWindow:
    def __init__(self, access: LocalAccess):
        context = mp.get_context("spawn")
        self.channel, child = context.Pipe()
        self.process = context.Process(
            target=run_window, args=(child, access), daemon=True
        )
        self.process.start()
        child.close()
        self.lock = threading.Lock()

    def call(self, grant, epoch, payload=None):
        # Another request cannot queue behind or reuse an open confirmation.
        if not self.lock.acquire(blocking=False):
            raise ValueError("busy")
        try:
            request_id = uuid4().hex
            deadline = time.monotonic() + (CONSENT_SECONDS if grant == "image" else 3)
            self.channel.send((request_id, deadline, grant, epoch, payload))
            while self.channel.poll(max(0, deadline - time.monotonic())):
                reply_id, value, error = self.channel.recv()
                if reply_id == request_id:
                    if error:
                        raise ValueError(error)
                    return value
            raise ValueError("timeout")
        except (EOFError, OSError):
            raise ValueError("source_unavailable") from None
        finally:
            self.lock.release()

    def close(self):
        self.channel.close()
        self.process.join(timeout=2)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join()
