"""Capture only our Qt widget. The child has no MCP endpoint or database."""

import multiprocessing as mp
import secrets
import threading
import time
from multiprocessing.connection import Connection
from pathlib import Path
from uuid import uuid4

from .access import require_grant
from .fixture import now

MAX_PNG = 256 * 1024


def run_window(channel: Connection, grants: Path) -> None:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QTimer
    from PySide6.QtWidgets import (
        QApplication,
        QLabel,
        QPlainTextEdit,
        QVBoxLayout,
        QWidget,
    )

    class MessageView(QPlainTextEdit):
        paints = 0

        def paintEvent(self, event):
            super().paintEvent(event)
            self.paints += 1

    app = QApplication([])
    window_id = uuid4().hex
    window = QWidget()
    window.setWindowTitle("Marvin R1.1")
    window.setFixedSize(480, 260)
    layout = QVBoxLayout(window)
    badge = QLabel(f"Marvin R1.1  ·  {secrets.token_hex(3).upper()}")
    badge.setStyleSheet("font-size: 24px; font-weight: bold")
    layout.addWidget(badge)
    title = QLabel("Проверка доставки")
    title.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(title)
    body = MessageView()
    body.setReadOnly(True)
    layout.addWidget(body)
    window.move(24, 24)
    window.show()

    def dispatch():
        try:
            if not channel.poll():
                return
            request_id, deadline, grant, expiry, payload = channel.recv()
            try:
                if time.monotonic() >= deadline:
                    raise ValueError("timeout")
                require_grant(grants, grant, expiry)
                if (
                    not window.isVisible()
                    or window.isMinimized()
                    or not window.windowHandle().isExposed()
                ):
                    raise ValueError("source_unavailable")
                if grant == "image":
                    # QWidget.grab can only render this widget and its children.
                    bitmap = window.grab().toImage()
                    bitmap = bitmap.scaledToWidth(
                        480, Qt.TransformationMode.SmoothTransformation
                    )
                    data = QByteArray()
                    buffer = QBuffer(data)
                    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                    if (
                        bitmap.isNull()
                        or not bitmap.save(buffer, "PNG")
                        or data.size() > MAX_PNG
                    ):
                        raise ValueError("source_unavailable")
                    result = (
                        bytes(data),
                        {
                            "window_id": window_id,
                            "snapshot_id": uuid4().hex,
                            "captured_at": now(),
                            "width": bitmap.width(),
                            "height": bitmap.height(),
                            "device_pixel_ratio": window.devicePixelRatioF(),
                            "source": "marvin_probe_window",
                        },
                    )
                else:
                    title.setText(payload["title"])
                    previous = body.paints
                    body.setPlainText(payload["content_markdown"])
                    body.viewport().repaint()
                    if body.paints == previous:
                        raise ValueError("source_unavailable")
                    result = True
                channel.send((request_id, result, None))
            except ValueError as exc:
                channel.send((request_id, None, str(exc)))
        except (EOFError, OSError):
            app.quit()

    timer = QTimer(window)
    timer.timeout.connect(dispatch)
    timer.start(30)
    app.exec()
    channel.close()


class ProbeWindow:
    def __init__(self, grants: Path):
        context = mp.get_context("spawn")
        self.channel, child = context.Pipe()
        self.process = context.Process(
            target=run_window, args=(child, grants), daemon=True
        )
        self.process.start()
        child.close()
        self.lock = threading.Lock()

    def call(self, grant, expiry, payload=None):
        with self.lock:
            request_id = uuid4().hex
            deadline = time.monotonic() + 3
            try:
                self.channel.send((request_id, deadline, grant, expiry, payload))
                while self.channel.poll(max(0, deadline - time.monotonic())):
                    reply_id, value, error = self.channel.recv()
                    if reply_id == request_id:
                        if error:
                            raise ValueError(error)
                        return value
            except (EOFError, OSError):
                raise ValueError("source_unavailable") from None
            raise ValueError("timeout")

    def close(self):
        self.channel.close()
        self.process.join(timeout=2)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join()
