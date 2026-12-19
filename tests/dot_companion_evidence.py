"""Drive the production Qt window. All data and permissions belong to a temporary profile."""

import argparse
import itertools
import json
import math
import os
import queue
import statistics
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import psutil
from control_center_capture import click as click_control
from control_center_capture import visual_item
from PySide6.QtCore import QEvent, QEventLoop, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.core.storage import Store
from marvin.dot.contracts import Report
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def until(predicate, seconds=4):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        wait(10)
    assert predicate(), predicate


def rect(item):
    return item.mapRectToScene(QRectF(0, 0, item.width(), item.height()))


class Pointer(QObject):
    """QQuickWindow grabs exclude the system cursor. Record its actual window events."""

    def __init__(self, window):
        super().__init__(window)
        self.position = None
        window.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
        ):
            self.position = event.position()
        return False

    def draw(self, image):
        if self.position is None:
            return
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.position)
        painter.setPen(QColor("#26313a"))
        painter.setBrush(QColor("white"))
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(x, y)
                    for x, y in (
                        (0, 0),
                        (0, 18),
                        (5, 13),
                        (9, 21),
                        (12, 19),
                        (8, 12),
                        (15, 12),
                    )
                ]
            )
        )
        painter.end()


class Capture:
    """Capture native full window frames at wall-clock timestamps, retaining missed intervals."""

    def __init__(self, window, dest):
        self.window = window
        self.pointer = Pointer(window)
        self.fps = 30
        self.start = time.monotonic()
        self.last_enqueued = 0
        self.queue = queue.Queue(maxsize=3)
        self.process = subprocess.Popen(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "rawvideo",
                "-pixel_format",
                "bgra",
                "-video_size",
                "1920x1080",
                "-framerate",
                str(self.fps),
                "-i",
                "-",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                "-threads",
                "3",
                "-movflags",
                "+faststart",
                str(dest),
            ],
            stdin=subprocess.PIPE,
        )
        self.writer = threading.Thread(target=self.encode, name="evidence-encoder")
        self.writer.start()
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.grab)
        self.grab()
        self.timer.start(33)

    def grab(self):
        wanted = int((time.monotonic() - self.start) * self.fps) + 1
        if wanted <= self.last_enqueued or self.queue.full():
            return
        frame = self.window.grabWindow().convertToFormat(QImage.Format.Format_ARGB32)
        assert (frame.width(), frame.height()) == (1920, 1080)
        self.pointer.draw(frame)
        self.queue.put_nowait((wanted, bytes(frame.constBits())))
        self.last_enqueued = wanted

    def encode(self):
        frames = 0
        previous = None
        while (item := self.queue.get()) is not None:
            wanted, image = item
            while frames + 1 < wanted:
                self.process.stdin.write(previous or image)
                frames += 1
            self.process.stdin.write(image)
            frames += 1
            previous = image

    def close(self):
        self.timer.stop()
        self.grab()
        self.queue.put(None)
        self.writer.join()
        self.process.stdin.close()
        assert self.process.wait(timeout=30) == 0


def measure(window, action, duration):
    frames = []
    process = psutil.Process()
    cpu = process.cpu_times()
    start = time.perf_counter()

    def frame():
        frames.append(time.perf_counter())

    window.frameSwapped.connect(frame, Qt.ConnectionType.DirectConnection)
    try:
        action()
        wait(duration)
    finally:
        window.frameSwapped.disconnect(frame)
    elapsed = time.perf_counter() - start
    intervals = sorted((b - a) * 1000 for a, b in itertools.pairwise(frames))
    end = process.cpu_times()
    return {
        "seconds": round(elapsed, 2),
        "frames": len(frames),
        "fps": round((len(frames) - 1) / (frames[-1] - frames[0]), 1)
        if intervals
        else None,
        "p50_ms": round(statistics.median(intervals), 2) if intervals else None,
        "p95_ms": round(intervals[math.ceil(0.95 * len(intervals)) - 1], 2)
        if intervals
        else None,
        "process_cpu_cores": round(
            (end.user + end.system - cpu.user - cpu.system) / elapsed, 3
        ),
    }


def exercise(profile, directory, recording, benchmark):
    app = QApplication([])
    with ExitStack() as stack:
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(RuntimePanel, "tick", lambda self: None))
        dot_db, core = Store(path, "dot"), Store(path, "core")
        stack.callback(core.close)
        stack.callback(dot_db.close)
        service = Service(dot_db, core)
        service.configure({"allowed": ["system"], "frequency": "new"})
        (path / "appearance.json").write_text(
            json.dumps({"assistant": profile, "scale": 100, "petPresentation": "waveform" if benchmark else "pet"})
        )
        panel = RuntimePanel(Mock(), LocalAccess(), path, Mock(), Mock(), "")
        stack.callback(panel.close)
        window = panel.window
        # Render the full-size evidence surface even on a smaller CI monitor.
        window.setMaximumWidth(8192)
        window.setMaximumHeight(8192)
        actions = []

        def reply(op, fields, callback=None, **kwargs):
            if op == "dot_panel":
                action = fields["action"]
                actions.append(action)
                assert action in {"read", "seen", "briefing_displayed"}, action
                if action == "briefing_displayed":
                    service.briefing_displayed(fields["key"])
                    return
                if action == "seen":
                    service.seen(fields["key"])
                callback(
                    service.local_snapshot(fields["key"] if action == "read" else None)
                    | {"enabled": True}
                )

        panel.request = reply
        panel.display(
            {"pid": os.getpid(), "modules": [{"name": "dot", "state": "running"}]}
        )
        window.resize(1920, 1080)
        window.show()
        window.resize(1920, 1080)
        window.requestActivate()
        window.go("overview", "", 0)
        panel.dotAction("read", "", {})
        wait(220)
        avatar = visual_item(window, "sharedDot")
        passage = visual_item(window, "dotPassage")

        def point(dx=0, dy=0):
            return (rect(avatar).center() + QPointF(dx, dy)).toPoint()

        def move(dx=0, dy=0):
            QTest.mouseMove(window, point(dx, dy))

        def click():
            QTest.mouseClick(
                window,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                point(),
            )

        def docked(page):
            slot = visual_item(
                window, ("daily" if page == "briefing" else "overview") + "DotBerth"
            )
            assert window.property("page") == page
            assert avatar == visual_item(window, "sharedDot")
            assert avatar.parentItem() == slot and rect(avatar) == rect(slot), (
                rect(avatar),
                rect(slot),
            )

        def rested():
            return not passage.property("moving")

        def shot(name):
            if recording:
                assert window.grabWindow().save(
                    str(directory / (profile + "-" + name + ".png"))
                )

        def publish(key="morning-review"):
            stamp = datetime.now(UTC)
            memory = psutil.virtual_memory()
            report = Report(
                version=1,
                briefing_id=key,
                timezone="UTC",
                generated_at=stamp,
                valid_until=stamp + timedelta(hours=1),
                cards=[
                    {
                        "category": "system",
                        "title": "Память на устройстве",
                        "text": f"Во время наблюдения занято {memory.percent:g}% оперативной памяти.",
                        "provenance": "psutil · приёмочный стенд",
                        "observed_at": stamp,
                    }
                ],
            )
            service.publish(report, lambda: None)

        if directory:
            directory.mkdir(parents=True, exist_ok=True)
        if benchmark:
            result = {
                "renderer": window.rendererInterface().graphicsApi().name,
                "dpr": window.devicePixelRatio(),
                "resolution": [window.width(), window.height()],
            }
            # Same live overview including its own R1.4 assistant wave, with only the Dot module stopped.
            panel.display({"modules": [{"name": "dot", "state": "stopped"}]})
            wait(250)
            result["disabled_baseline"] = measure(window, lambda: None, 3500)
            panel.display({"modules": [{"name": "dot", "state": "running"}]})
            wait(250)
            result["idle"] = measure(window, lambda: None, 3500)
            result["opening"] = measure(window, window.openBriefing, 1560)
            until(rested)
            docked("briefing")
            result["return"] = measure(window, window.closeBriefing, 1170)
            until(rested)
            docked("overview")
            window.hide()
            wait(150)
            assert not avatar.property("motion")
            result["hidden"] = measure(window, lambda: None, 1000)
            (directory / (profile + "-performance.json")).write_text(
                json.dumps(result, indent=2) + "\n"
            )
            return

        movie = Capture(window, directory / (profile + ".mp4")) if recording else None
        markers = {}
        if movie:
            stack.callback(movie.close)
            service.configure({"frequency": "always", "wait_seconds": 10})
            window.setProperty("firstExposure", True)
            window.firstOpen()
            until(lambda: not window.property("booting"), seconds=20)
            until(lambda: not window.property("checkBriefing"))
            until(lambda: window.property("waitingBriefing"))
            markers["waiting"] = round(time.monotonic() - movie.start, 2)
            wait(1000)
            shot("waiting")
            publish("startup-reading")
            until(lambda: not window.property("waitingBriefing"))
            wait(550)
            shot("result")
            wait(750)
            window.closeBriefing()
            until(rested)
            markers["idle"] = round(time.monotonic() - movie.start, 2)
            wait(5400)
            shot("overview")
        docked("overview")
        assert avatar.property("activity") == "idle"
        move(24, -12)
        until(lambda: avatar.property("attentive"))
        if movie:
            markers["hover"] = round(time.monotonic() - movie.start, 2)
            wait(620)
            move(-22, 8)
            wait(520)
        for variant in range(3 if movie else 1):
            if movie:
                markers[f"joy_{variant + 1}"] = round(time.monotonic() - movie.start, 2)
            click()
            assert (
                passage.property("moving") and avatar.property("variation") == variant
            )
            until(lambda: avatar.property("smile") > 0.75)
            if variant == 0:
                shot("joy")
                click()
                assert passage.property("forward")
            until(lambda: passage.property("progress") > 0.18)
            assert avatar.parentItem() == passage
            if movie and variant == 1:
                until(lambda: passage.property("progress") > 0.44)
                shot("flight")
            if not movie:
                window.resize(1010, 740)
                panel.preference("scale", 125)
            until(rested)
            docked("briefing")
            if movie:
                wait(1150)
                markers[f"return_{variant + 1}"] = round(
                    time.monotonic() - movie.start, 2
                )
            QTest.keyClick(window, Qt.Key.Key_Escape)
            until(rested)
            docked("overview")
            if variant == 0:
                publish()
                # Allow the normal local overview poll to discover a new publication.
                until(lambda: avatar.property("activity") == "unread", seconds=6)
                if movie:
                    markers["unread"] = round(time.monotonic() - movie.start, 2)
                    wait(700)
                    shot("unread")
                    wait(750)
            elif movie:
                wait(460)
        if movie:
            markers["reduced_motion"] = round(time.monotonic() - movie.start, 2)
            window.go("settings", "", 2)
            wait(400)
            click_control(window, "overlay-animations")
            assert not panel.prefs.animations
            wait(620)
            window.go("overview", "", 0)
            wait(900)
            click()
            docked("briefing")
            wait(1100)
            window.closeBriefing()
            docked("overview")
            wait(1050)
            (directory / (profile + "-chapters.json")).write_text(
                json.dumps(markers, indent=2) + "\n"
            )
        else:
            window.resize(470, 650)
            panel.preference("scale", 150)
            wait(160)
            bounds = rect(avatar)
            assert 0 <= bounds.left() < bounds.right() <= window.width(), (
                bounds, window.width(), window.property("pageViewportWidth"), rect(avatar.parentItem()),
                rect(visual_item(window, "pageScroll")), window.property("zoom")
            )
            window.openBriefing()
            until(lambda: passage.property("progress") > 0.6)
            window.closeBriefing()
            until(lambda: passage.property("progress") < 0.44)
            assert passage.property("moving") and window.property("page") == "overview"
            window.openBriefing()
            panel.preference("animations", False)
            docked("briefing")
            assert not avatar.property("motion") and not window.property(
                "unreadBriefing"
            )
            window.closeBriefing()
            docked("overview")
            panel.preference("animations", True)
            window.openBriefing()
            window.go("tasks", "", 0)
            assert not passage.property("moving")
            window.go("overview", "", 0)
            docked("overview")
            window.openBriefing()
            window.hide()
            wait(50)
            assert not avatar.property("motion") and rested()
            window.show()
            docked("briefing")
            avatar.forceActiveFocus()
            QTest.keyClick(window, Qt.Key.Key_Space)
            until(rested)
            docked("overview")
            window.showMinimized()
            until(lambda: not avatar.property("motion"))
            window.showNormal()
            until(lambda: avatar.property("motion"))
            for request_state, expected in (
                ("pending", "pending"),
                ("sent", "sent"),
                ("running", "running"),
                ("answered", "answered"),
                ("failed", "error"),
            ):
                panel.dot_data["requests"] = [{"state": request_state}]
                panel.dotChanged.emit()
                assert avatar.property("activity") == expected
            panel.display({"modules": [{"name": "dot", "state": "stopped"}]})
            assert avatar.property("activity") == "disabled" and not avatar.property(
                "motion"
            )
            assert not app.closingDown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=["marvin", "covas"])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    exercise(args.profile, args.out, args.record, args.benchmark)
