"""Capture production windows on the Runtime acceptance runner. Pillow is a QA dependency."""

import json
import os
import time
from pathlib import Path
import psutil
from PIL import Image
from PySide6.QtCore import Qt, QPointF, QRect, QEventLoop, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from control_center_capture import click, visual_item


def bitmap(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombytes(
        "RGBA", (image.width(), image.height()), bytes(image.constBits())
    ).convert("RGB")


def frames(duration, capture, spin, rate=10):
    result = []
    started = time.monotonic()
    for index in range(round(duration * rate)):
        wait = started + index / rate - time.monotonic()
        spin(max(0.001, wait))
        result.append(capture())
    return result


def save_clip(images, path, ms=100):
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=ms,
        loop=0,
        optimize=False,
        disposal=2,
    )


class GpuCounters:
    """Read Windows per-process engine counters if the display driver publishes them."""

    def __init__(self, pids, only_3d=False):
        self.query = None
        self.counters = []
        if os.name != "nt":
            return
        import win32pdh as pdh

        try:
            _, instances = pdh.EnumObjectItems(
                None, None, "GPU Engine", pdh.PERF_DETAIL_WIZARD
            )
            matches = [
                i
                for i in set(instances)
                if any(i.startswith(f"pid_{pid}_") for pid in pids)
                and (not only_3d or "engtype_3D" in i)
            ]
            self.query = pdh.OpenQuery()
            for instance in matches:
                path = pdh.MakeCounterPath(
                    (None, "GPU Engine", instance, None, 0, "Utilization Percentage")
                )
                self.counters.append(pdh.AddCounter(self.query, path))
            pdh.CollectQueryData(self.query)
        except Exception:
            self.close()

    def read(self):
        if not self.query or not self.counters:
            return None
        import win32pdh as pdh

        try:
            pdh.CollectQueryData(self.query)
            return round(
                sum(
                    pdh.GetFormattedCounterValue(c, pdh.PDH_FMT_DOUBLE)[1]
                    for c in self.counters
                ),
                2,
            )
        except Exception:
            return None

    def close(self):
        if self.query:
            import win32pdh as pdh

            pdh.CloseQuery(self.query)
            self.query = None


def measure(panel, stage, seconds=5):
    # Runtime and native UI are separate processes. Capture both; frame recording is stopped.
    procs = [psutil.Process(pid) for pid in {os.getpid(), panel.state["pid"]}]
    gpu = GpuCounters([p.pid for p in procs])

    def cpu():
        return sum(p.cpu_times().user + p.cpu_times().system for p in procs)

    count = stage.property("paintedFrames")
    swaps = []

    def swapped():
        swaps.append(time.perf_counter())

    # Deliver the Python callback on the GUI thread. With the threaded Windows
    # renderer a direct callback can wait for the GIL while the GUI waits for sync.
    panel.window.frameSwapped.connect(swapped, Qt.ConnectionType.QueuedConnection)
    initial = cpu()
    started = time.monotonic()
    loop = QEventLoop()
    QTimer.singleShot(round(seconds * 1000), loop.quit)
    loop.exec()
    elapsed = time.monotonic() - started
    panel.window.frameSwapped.disconnect(swapped)
    result = dict(
        seconds=round(elapsed, 2),
        presented_fps=round(len(swaps) / elapsed, 1),
        mean_present_interval_ms=round(
            1000 * (swaps[-1] - swaps[0]) / (len(swaps) - 1), 2
        )
        if len(swaps) > 1
        else None,
        cpu_one_core_percent=round((cpu() - initial) / elapsed * 100, 1),
        rss_mib=round(sum(p.memory_info().rss for p in procs) / 2**20, 1),
        gpu_engine_percent=gpu.read(),
        painted_frames=stage.property("paintedFrames") - count,
    )
    intervals = sorted(1000 * (b-a) for a,b in zip(swaps, swaps[1:]))
    from math import ceil
    result["interval_ms"] = {
        f"p{p}": round(intervals[ceil(len(intervals)*p/100)-1], 2) if intervals else None
        for p in (50, 95, 99)
    }
    result["intervals_over_25_ms"] = sum(ms > 25 for ms in intervals)
    result["estimated_missed_60hz_slots"] = sum(max(0, round(ms*60/1000)-1) for ms in intervals)
    result["sample_count"] = len(intervals)
    gpu.close()
    return result


def capture(panel, folder, spin):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    w = panel.window
    w.resize(1120, 840)
    w.go("settings", "", 5)
    spin(0.35)
    stage = visual_item(w, "profilePreview")
    scroll = visual_item(w, "pageScroll")

    def bring_stage():
        top = stage.mapToItem(scroll, QPointF(0, 0)).y()
        scroll.setProperty("contentY", max(0, scroll.property("contentY") + top - 20))
        spin(0.05)

    def stage_image():
        top = stage.mapToScene(QPointF(0, 0))
        d = w.devicePixelRatio()
        rect = QRect(
            round(top.x() * d),
            round(top.y() * d),
            round(stage.width() * d),
            round(stage.height() * d),
        )
        return bitmap(w.grabWindow().copy(rect))

    for name in ("marvin", "covas"):
        click(w, "profile-" + name)
        spin(0.15)
        assert panel.prefs.assistant == name and name.upper() in w.title()
        click(w, "sample-boot")
        bring_stage()
        boot = frames(6.6, stage_image, spin, rate=10)
        for im in boot:
            im.thumbnail((650, 320))
        assert len({im.resize((20, 10)).tobytes() for im in boot}) > 15
        save_clip(boot, folder / (name + "-startup.gif"))
        boot[30].save(folder / (name + "-identity.png"))
        captures = []
        for state in [
            "idle",
            "listen",
            "work",
            "answer",
            "voice",
            "done",
            "alert",
            "offline",
        ]:
            click(w, "sample-" + state)
            assert stage.property("shownMode") == state
            bring_stage()
            spin(0.25)
            photo = stage_image()
            photo.thumbnail((650, 320))
            photo.save(folder / (name + "-" + state + ".png"))
            captures.extend(frames(0.5, stage_image, spin, rate=8))
        for im in captures:
            im.thumbnail((650, 320))
        save_clip(captures, folder / (name + "-states.gif"), 125)
    click(w, "profile-marvin")
    shots = []
    for page in ["overview", "modules", "tasks", "history", "settings"]:
        click(w, "nav-" + page)
        shots.extend(frames(0.45, lambda: bitmap(w.grabWindow()), spin, rate=12))
    for im in shots:
        im.thumbnail((740, 560))
    save_clip(shots, folder / "navigation.gif", 84)
    panel.preference("heightMode", "auto")
    panel.setNumber("maxHeightPercent", 75)
    panel.previewAnswer()
    pop = panel.overlay
    shots = frames(0.45, lambda: bitmap(pop.grabWindow()), spin, rate=12)
    short = pop.height()
    panel.previewLongAnswer()
    shots += frames(0.8, lambda: bitmap(pop.grabWindow()), spin, rate=12)
    panel.previewAnswer()
    shots += frames(0.55, lambda: bitmap(pop.grabWindow()), spin, rate=12)
    # Compose real window crops on a constant-size background for the resize recording.
    canvas = []
    for im in shots:
        bg = Image.new(
            "RGB",
            (max(x.width for x in shots) + 12, max(x.height for x in shots) + 12),
            "#0b1015",
        )
        bg.paste(im, (6, 6))
        canvas.append(bg)
    assert max(im.height for im in shots) > short
    save_clip(canvas, folder / "overlay.gif", 84)
    panel.closeAnswer("dismissed")
    panel.preference("petPresentation", "pet")
    panel.preference("animations", True)
    w.go("overview", "", 0)
    w.resize(1920, 1080)
    spin(.4)
    for theme, resident in (("marvin", "koda"), ("covas", "sei")):
        panel.preference("assistant", theme)
        panel.preference("petCharacter", resident)
        stage = visual_item(w, "petSurface")
        spin(.5)
        assert stage.property("ready"), resident
        bitmap(w.grabWindow()).save(folder / (theme + "-pets.png"))
        clip = frames(10, stage_image, spin, rate=20)
        save_clip(clip, folder / (theme + "-pets.gif"), 50)


def performance(panel, folder, spin):
    """Measure an independent, fresh UI and runtime without screenshot buffers."""
    w = panel.window
    w.resize(1120, 840)
    w.go("settings", "", 5)
    spin(0.45)
    perf = {
        "platform": panel.app.platformName(),
        "renderer": w.rendererInterface().graphicsApi().name,
        "dpi": w.devicePixelRatio(),
    }
    for name in ("marvin", "covas"):
        click(w, "profile-" + name)
        w.go("overview", "", 0)
        if w.metaObject().indexOfProperty("firstExposure") >= 0:
            w.setProperty("firstExposure", True)
            w.firstOpen()
            spin(0.18)
            opening = visual_item(w, "openingScreen").property("item")
            assert opening.width() == w.width() and opening.height() == w.height()
            perf["startup_surface"] = "window"
        else:
            # The previous release drew its opening inside the overview card.
            w.setProperty("booting", True)
            spin(0.18)
            opening = visual_item(w, "liveAssistant")
            perf["startup_surface"] = "card"
        perf[name + "-boot"] = measure(panel, opening)
        w.go("settings", "", 5)
        spin(0.35)
        stage = visual_item(w, "profilePreview")
        for mode in ("work", "idle"):
            click(w, "sample-" + mode)
            spin(0.3)
            result = measure(panel, stage)
            assert 0 < result["painted_frames"], result
            perf[name + "-" + mode] = result
    click(w, "profile-motion")
    spin(0.4)
    before = stage.property("paintedFrames")
    spin(0.6)
    assert stage.property("paintedFrames") == before
    perf["motion-disabled"] = measure(panel, stage)
    click(w, "profile-motion")
    w.go("overview", "", 0)
    spin(0.4)
    from pets_measure import compare
    perf["pets"] = compare(panel, spin, GpuCounters([os.getpid()], only_3d=True))
    stage = visual_item(w, "liveAssistant")
    perf["overview"] = measure(panel, stage)
    w.hide()
    spin(0.4)
    perf["tray"] = measure(panel, stage)
    assert perf["tray"]["painted_frames"] == 0
    (folder / "performance.json").write_text(
        json.dumps(perf, ensure_ascii=False, indent=2), encoding="utf8"
    )
