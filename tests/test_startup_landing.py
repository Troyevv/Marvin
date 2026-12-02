"""Observe the same QQuickItem in the moving layer and the overview layout."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


class LandingTest(unittest.TestCase):
    def test_profiles_and_lifecycle(self):
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, __file__, str(Path(temp) / "measure.json")],
                           env=os.environ | {"QT_QPA_PLATFORM":"offscreen","QT_QUICK_BACKEND":"software"},
                           check=True, timeout=55)


def measure(destination):
    import psutil
    from unittest.mock import Mock, patch
    from PySide6.QtCore import QPointF, QRectF, QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from control_center_capture import visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    def spin(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
    def rect(item):
        return item.mapRectToScene(QRectF(0, 0, item.width(), item.height()))
    report = {}
    for index, name in enumerate(("marvin", "covas")):
        with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda p: None):
            path = Path(tmp)
            (path / "appearance.json").write_text(json.dumps({"assistant":name, "scale":100+index*25}))
            p = RuntimePanel(Mock(), LocalAccess(), path, Mock(), Mock(), "")
            try:
                window = p.window
                window.resize(930 + index*160, 700)
                window.firstOpen()
                spin(200)
                art = visual_item(window, "openingScreen").property("item")
                # Exercise the real intro and native first-exposure lifecycle in the BAT recording.
                # For geometry sampling, move just this isolated intro clock near its last frames.
                art.setProperty("start", time.time()*1000 - (art.property("duration")-.5)*1000)
                spin(190)
                wave = visual_item(window, "liveAssistant")
                assert window.property("booting") and wave.property("formation") > .98
                parent = wave.parentItem()
                assert abs(rect(wave).width()-rect(parent).width()) < 1 and abs(rect(wave).height()-rect(parent).height()) < 1, (rect(wave), rect(parent), window.property("landing"))
                samples, swaps = [], []
                process = psutil.Process()
                cpu_start = process.cpu_times()
                start = time.perf_counter()
                def frame():
                    if 0 < window.property("landing") < 1:
                        swaps.append(time.perf_counter())
                window.frameSwapped.connect(frame)
                resized = False
                while window.property("booting") and time.perf_counter()-start < 3.5:
                    spin(22)
                    progress = window.property("landing")
                    if not 0 < progress < 1:
                        continue
                    if progress > .22 and not resized:
                        window.resize(window.width()-110, window.height()+40)
                        resized = True
                    if wave.parentItem() == parent:
                        samples.append([progress, rect(wave).width(), rect(wave).height()])
                window.frameSwapped.disconnect(frame)
                cpu_end = process.cpu_times()
                assert not window.property("booting") and len(samples) >= 3 and resized, samples
                assert wave == visual_item(window, "liveAssistant")
                slot = visual_item(window, "assistantWaveSlot")
                assert wave.parentItem() == slot and rect(wave) == rect(slot)
                assert not art or not visual_item(window, "openingScreen").property("active")
                window.hide()
                spin(40)
                p.reveal()
                window.firstOpen()
                assert not window.property("booting")
                window.setProperty("firstExposure", True)
                window.firstOpen()
                spin(70)
                window.finishStartup()
                assert not window.property("booting") and rect(wave) == rect(slot)
                window.setProperty("firstExposure", True)
                window.firstOpen()
                p.preference("animations", False)
                assert not window.property("booting") and rect(wave) == rect(slot)
                timings = sorted((b-a)*1000 for a,b in zip(swaps,swaps[1:]))
                def percentile(f):
                    return round(timings[round((len(timings)-1)*f)],2) if timings else None
                report[name] = dict(renderer=window.rendererInterface().graphicsApi().name, samples=samples,
                    frame_intervals=len(timings), p50_ms=percentile(.5), p95_ms=percentile(.95), p99_ms=percentile(.99),
                    process_cpu_seconds=round(cpu_end.user+cpu_end.system-cpu_start.user-cpu_start.system,3),
                    dock_rect=list(rect(slot).getRect()), scale=p.prefs.scale)
            finally:
                p.close()
    destination.write_text(json.dumps(report,indent=2))


if __name__ == "__main__":
    measure(Path(sys.argv[1]))
