"""Build Windows application icons and PCM cues from the approved profile sources."""

import math
import struct
import wave
from pathlib import Path
from xml.etree import ElementTree as ET

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src/marvin/ui/art"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def icon(profile):
    geometry = (
        ROOT / f"docs/design/r1.4/identity/approved/{profile}-icon.svg"
    ).read_bytes()
    images = []
    for size in SIZES:
        source = ET.fromstring(geometry)
        if size <= 32:
            inset = {16: 9, 20: 8, 24: 6, 32: 4}[size]
            source.set(
                "viewBox", f"{inset} {inset} {100 - 2 * inset} {100 - 2 * inset}"
            )
            # Preserve every vertex. At tray scale keep the finest edge visible.
            for path in source.iter():
                if "stroke-width" in path.attrib:
                    path.set(
                        "stroke-width",
                        str(max(float(path.get("stroke-width")), 94 / size)),
                    )
        svg = QSvgRenderer(QByteArray(ET.tostring(source)))
        assert svg.isValid()
        large = QImage(size * 4, size * 4, QImage.Format.Format_ARGB32_Premultiplied)
        large.fill(Qt.GlobalColor.transparent)
        with QPainter(large) as painter:
            svg.render(painter)
        sample = large.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        sample.save(buffer, "PNG")
        images.append(bytes(data))
        (OUT / f"{profile}-{size}.png").write_bytes(images[-1])
    offset = 6 + 16 * len(images)
    entries = []
    for size, data in zip(SIZES, images, strict=True):
        entries.append(
            struct.pack(
                "<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset
            )
        )
        offset += len(data)
    (OUT / f"{profile}.ico").write_bytes(
        struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries + images)
    )


def sound(profile):
    mar = profile == "marvin"
    cues = (
        [
            (0.1, 65, 130, 0.85, 0.045),
            (0.8, 185, 370, 1.1, 0.025),
            (1.65, 277, 415, 0.8, 0.024),
            (2.85, 520, 520, 0.2, 0.02),
            (3.65, 100, 380, 1.5, 0.045),
            (3.65, 210, 630, 1.35, 0.025),
            (5.6, 480, 480, 0.6, 0.025),
        ]
        if mar
        else [
            (0.1, 75, 145, 0.5, 0.045),
            (0.8, 240, 420, 0.22, 0.025),
            (1.65, 390, 520, 0.3, 0.024),
            (2.85, 660, 660, 0.2, 0.02),
            (3.65, 115, 640, 0.7, 0.045),
            (3.65, 210, 880, 0.6, 0.025),
            (5.35, 660, 660, 0.6, 0.025),
        ]
    )
    rate = 22050
    mix = [0.0] * round(rate * (6.4 if mar else 6.2))
    for start, lo, hi, duration, peak in cues:
        phase = 0.0
        for i in range(round(duration * rate)):
            u = i / (duration * rate)
            gain = (
                0.0001 * (peak / 0.0001) ** (u * 4)
                if u < 0.25
                else peak * (0.0001 / peak) ** ((u - 0.25) / 0.75)
            )
            mix[round(start * rate) + i] += math.sin(phase) * gain
            phase += 2 * math.pi * lo * (hi / lo) ** u / rate
    with wave.open(str(OUT / f"{profile}-startup.wav"), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(
            struct.pack("<" + "h" * len(mix), *(round(v * 32767) for v in mix))
        )


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name in ("marvin", "covas"):
        icon(name)
        sound(name)
