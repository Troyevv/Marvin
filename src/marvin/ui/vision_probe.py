"""Render the exact synthetic PNG shown locally for one Dot Vision request."""

from marvin.ui.language import qt_tr

import base64

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from marvin.mcp.window import MAX_PNG

# A small fixed glyph set keeps the challenge legible on headless Qt platforms
# as well as on desktops with different system fonts. Each row is five pixels.
GLYPHS = {
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (15, 16, 16, 16, 16, 16, 15),
    "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
}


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
        scale = 5
        start_x = (image.width() - (len(code) * 6 - 1) * scale) // 2
        ink = QColor("#f4f6fa")
        for index, char in enumerate(code):
            for row, bits in enumerate(GLYPHS[char]):
                for col in range(5):
                    if bits & (16 >> col):
                        painter.fillRect(
                            start_x + (6 * index + col) * scale,
                            110 + row * scale,
                            scale,
                            scale,
                            ink,
                        )
        painter.setPen(ink)
        font.setPixelSize(18)
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(
            QRect(16, 178, 448, 42),
            Qt.AlignmentFlag.AlignCenter,
            qt_tr("ui.vision_probe", "Local pixel check"),
        )
    finally:
        painter.end()
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG") or raw.size() > MAX_PNG:
        raise ValueError("source_unavailable")
    return base64.b64encode(bytes(raw)).decode("ascii")
