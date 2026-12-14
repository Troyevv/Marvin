"""Rebuild the three Kadr grain layers offline, never in the render loop."""
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter


def grain(width, height):
    """Same seed, speck count, positions and alpha as the original Canvas."""
    if not (0 < width <= 1536 and 0 < height <= 3400):
        return QImage()
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    seed = 113
    rects = ([], [])
    for i in range(min(19000, (width*height+13)//14)):
        seed = (seed*16807) % 2147483647
        x = seed/2147483647
        seed = (seed*16807) % 2147483647
        rects[i%2].append(QRectF(x*width, seed/2147483647*height, 1.4, 1.4))
    with QPainter(image) as painter:
        painter.setPen(Qt.NoPen)
        for group, color in zip(rects, ("#0b000000", "#06ffffff")):
            painter.setBrush(QColor(color))
            painter.drawRects(group)
    return image


if __name__=="__main__":
    folder=Path(__file__).resolve().parents[1]/"src/marvin/ui/qml/media"
    for name,w,h in [("toast",368,90),("player",820,346),("page",1536,1024)]:
        path=folder/f"grain-{name}.png"
        assert grain(w,h).save(str(path))
        assert QImage(str(path)).convertToFormat(QImage.Format_ARGB32_Premultiplied)==grain(w,h)
