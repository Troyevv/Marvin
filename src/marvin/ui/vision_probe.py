"""Render the exact synthetic PNG shown locally for one Dot Vision request."""

import base64

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from marvin.mcp.window import MAX_PNG


def render_challenge(code, profile):
    image = QImage(480, 260, QImage.Format.Format_RGB32)
    image.fill(QColor("#101419"))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QColor("#ffb55e" if profile == "covas" else "#a6d4ff"))
        font = QFont()
        font.setPixelSize(20)
        painter.setFont(font)
        painter.drawText(
            QRect(16, 30, 448, 52),
            Qt.AlignmentFlag.AlignCenter,
            profile.upper() + " · Dot Vision",
        )
        font.setPixelSize(38)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#f4f6fa"))
        painter.drawText(QRect(12, 85, 456, 85), Qt.AlignmentFlag.AlignCenter, code)
        font.setPixelSize(18)
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(
            QRect(16, 178, 448, 42),
            Qt.AlignmentFlag.AlignCenter,
            "Локальная проверка пикселей",
        )
    finally:
        painter.end()
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG") or raw.size() > MAX_PNG:
        raise ValueError("source_unavailable")
    return base64.b64encode(bytes(raw)).decode("ascii")
