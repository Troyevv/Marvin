"""Bounded local image decoding and deterministic, population-weighted median cut."""

import colorsys
import hashlib

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageReader


def split_colors(image):
    small = image.scaled(48, 48, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    pixels = []
    for y in range(48):
        for x in range(48):
            r, g, b, a = small.pixelColor(x, y).getRgb()
            if a >= 128:
                pixels.append((r, g, b))
    if not pixels:
        return []

    def box(points):
        ranges = [max(ch) - min(ch) for ch in zip(*points)]
        return max(ranges) * len(points)**.5, ranges.index(max(ranges)), points

    boxes = [box(pixels)]
    while len(boxes) < 12:
        biggest = max(boxes, key=lambda group: group[0])
        score, axis, points = biggest
        if not score:
            break
        boxes.remove(biggest)
        points.sort(key=lambda p: p[axis])
        mid = len(points) // 2
        boxes.extend((box(points[:mid]), box(points[mid:])))
    return sorted(((len(p), tuple(sum(ch)/len(p)/255 for ch in zip(*p)))
                   for _, _, p in boxes), reverse=True)


def tones(image):
    groups = split_colors(image)
    if not groups:
        return {}
    base = groups[0][1]

    def distance(rgb):
        return sum((x-y)**2 for x, y in zip(rgb, base))**.5

    second = max(groups, key=lambda g: distance(g[1])*g[0]**.3)[1]
    # Sum similar hues across luminance buckets. A small sunset can supply
    # secondary light without taking the entire accent away from a blue coast.
    def weight(candidate):
        hue = colorsys.rgb_to_hls(*candidate)[0]
        score = 0
        for population, rgb in groups:
            difference = abs(hue - colorsys.rgb_to_hls(*rgb)[0])
            if min(difference, 1-difference) < .085:
                score += population * (max(rgb)-min(rgb))
        return score, max(candidate)-min(candidate)

    vivid = max((rgb for _, rgb in groups if max(rgb)-min(rgb) > .035),
                key=weight, default=base)

    def tone(rgb, light, saturation):
        h, _, s = colorsys.rgb_to_hls(*rgb)
        chroma = max(rgb)-min(rgb)
        s = 0 if chroma < .035 else min(saturation, s*1.65)
        return "#" + "".join(f"{round(c*255):02x}" for c in colorsys.hls_to_rgb(h, light, s))

    return dict(base=tone(base, .105, .68), light=tone(second, .48, .85),
                glow=tone(vivid, .44, .85), accent=tone(vivid, .79, .95))


def decode(data):
    if not data or len(data) > 8 * 1024**2:
        return "", b"", {}
    source = QBuffer()
    source.setData(data)
    source.open(QIODevice.ReadOnly)
    reader = QImageReader(source)
    if bytes(reader.format()) not in {b"jpeg", b"png", b"webp", b"bmp"}:
        return "", b"", {}
    size = reader.size()
    if size.isEmpty() or max(size.width(), size.height()) > 4096:
        return "", b"", {}
    reader.setScaledSize(size.scaled(512, 512, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return "", b"", {}
    output = QBuffer()
    output.open(QIODevice.WriteOnly)
    for quality in (91, 80, 68, 50):
        output.seek(0)
        if image.save(output, "JPEG", quality) and output.pos() < 85000:
            jpeg = bytes(output.data()[:output.pos()])
            return hashlib.sha256(jpeg).hexdigest(), jpeg, tones(image)
    return "", b"", {}
