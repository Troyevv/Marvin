"""Local controls and the only widget the probe may capture."""

from marvin.core.language import tr

import base64
import multiprocessing as mp
import secrets
import threading
import time
from multiprocessing.connection import Connection
from typing import Literal
from uuid import uuid4

from pydantic import Field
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

from marvin.core.config import Model

from .access import LocalAccess
from .fixture import now

MAX_PNG = 256 * 1024
CONSENT_SECONDS = 30


class PanelRequest(Model):
    version: Literal[1]
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    deadline: float
    grant: Literal["image", "message", "dot_image", "desktop_capture", "edgpt_knowledge", "system_file_read"]
    epoch: int
    payload: dict[str, str | bool | None] | None


class PanelReply(Model):
    version: Literal[1]
    id: str
    png: str | None = None
    metadata: dict | None = None
    error: str | None = None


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
        self.setWindowTitle(tr("mcp.window", "Marvin · Local permissions"))
        controls = QVBoxLayout(self)
        controls.addWidget(QLabel(tr("mcp.window", "The identity of the tunnel requester is unknown.")))
        self.boxes = {}
        for grant, label in [
            ("read", tr("mcp.window", "Read test marker")),
            ("write", tr("mcp.window", "Modify test marker")),
            ("message", tr("mcp.window", "Deliver text and read receipts")),
            ("image", tr("mcp.window", "Request test window screenshot")),
        ]:
            box = QCheckBox(label)
            self.boxes[grant] = box
            controls.addWidget(box)
            box.toggled.connect(self.apply_grants)
        stop = QPushButton(tr("mcp.window", "Disable remote access"))
        stop.clicked.connect(self.disable)
        controls.addWidget(stop)

        self.fixture = QWidget()
        self.fixture.setWindowTitle(tr("mcp.window", "Marvin R1.1 · Test window"))
        self.fixture.setFixedSize(480, 260)
        layout = QVBoxLayout(self.fixture)
        self.badge = badge = QLabel("Marvin R1.1")
        badge.setStyleSheet("font-size: 24px; font-weight: bold")
        layout.addWidget(badge)
        self.title = QLabel(tr("mcp.window", "Delivery check"))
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
        box = self.sender()
        grant = next(g for g, control in self.boxes.items() if control is box)
        self.access.set_grant(grant, box.isChecked())
        if self.prompt and grant == "image" and not box.isChecked():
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
            reply = PanelReply(version=1, id=request_id, error=error)
            if isinstance(value, tuple):
                reply.png = base64.b64encode(value[0]).decode("ascii")
                reply.metadata = value[1]
            self.channel.send_bytes(reply.model_dump_json().encode())
        except (ValueError, OSError, EOFError):
            self.close()

    def consent_dialog(self, title, text):
        dialog = QMessageBox(self)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(text)
        allow = dialog.addButton(tr("mcp.window", "Allow"), QMessageBox.ButtonRole.AcceptRole)
        deny = dialog.addButton(tr("mcp.window", "Deny"), QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(deny)
        dialog.setEscapeButton(deny)
        return dialog, allow

    def present_consent(self, dialog):
        if self.isMinimized():
            self.showNormal()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        QApplication.alert(dialog)

    def ask_capture(self, request_id, epoch, deadline):
        self.badge.setText("Marvin R1.1  ·  " + secrets.token_hex(6).upper())
        dialog, allow = self.consent_dialog(
            tr("mcp.window", "Marvin · One screenshot permission"),
            tr("mcp.window", "Share a screenshot of “Marvin R1.1 · Test window”, including visible text, with the requesting client? One PNG, 480 pixels wide, up to {0} KiB.\n\nRequest {1}\nPermission applies once. Respond within {2} s.").format(MAX_PNG // 1024, request_id, max(0, int(deadline - time.monotonic())))
        )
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
        self.present_consent(dialog)

    def dispatch(self):
        try:
            if not self.channel.poll():
                return
            request = PanelRequest.model_validate_json(
                self.channel.recv_bytes(8192 + 8192)
            )
            request_id, deadline, grant, epoch, payload = (
                request.id,
                request.deadline,
                request.grant,
                request.epoch,
                request.payload,
            )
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
        except (ValueError, OSError, EOFError):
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
    def __init__(self, access: LocalAccess, target=None, extra=()):
        context = mp.get_context("spawn")
        self.channel, child = context.Pipe()
        self.process = context.Process(
            target=target or run_window, args=(child, access, *extra), daemon=True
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
            deadline = time.monotonic() + (CONSENT_SECONDS if grant in {"image", "dot_image", "desktop_capture", "edgpt_knowledge", "system_file_read"} else 3)
            self.channel.send_bytes(
                PanelRequest(
                    version=1,
                    id=request_id,
                    deadline=deadline,
                    grant=grant,
                    epoch=epoch,
                    payload=payload,
                )
                .model_dump_json()
                .encode()
            )
            while self.channel.poll(max(0, deadline - time.monotonic())):
                reply = PanelReply.model_validate_json(self.channel.recv_bytes(360000))
                if reply.id == request_id:
                    if reply.error:
                        raise ValueError(reply.error)
                    if reply.png is not None:
                        return base64.b64decode(
                            reply.png, validate=True
                        ), reply.metadata
                    return True
            raise ValueError("timeout")
        except (EOFError, OSError):
            raise ValueError("source_unavailable") from None
        finally:
            self.lock.release()

    def close(self, grace=2):
        self.channel.close()
        self.process.join(timeout=grace)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join()
