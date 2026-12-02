"""Drive production QML controls and observe the separate popup on two Qt screens."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class OverlayGeometryTests(unittest.TestCase):
    def test_controls_move_render_and_restore_popup(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            screens = [
                dict(
                    name=name,
                    x=x,
                    y=0,
                    width=w,
                    height=h,
                    logicalDpi=96,
                    logicalBaseDpi=96,
                    dpr=1,
                )
                for name, x, w, h in [
                    ("Primary", 0, 1440, 1080),
                    ("Second", 1440, 1024, 768),
                ]
            ]
            config = directory / "screens.json"
            config.write_text(json.dumps(dict(screens=screens)), encoding="utf8")
            for stage in ("apply", "reopen", "height", "height125"):
                run = subprocess.run(
                    [sys.executable, __file__, stage, temp],
                    cwd=directory,
                    capture_output=True,
                    text=True,
                    timeout=35,
                    env=os.environ
                    | {
                        "QT_QPA_PLATFORM": "offscreen:configfile=screens.json",
                        "QT_QUICK_BACKEND": "software",
                        "PYTHONFAULTHANDLER": "1",
                        "QT_SCALE_FACTOR": "1.25" if stage == "height125" else "1",
                    },
                )
                self.assertEqual(
                    run.returncode, 0, stage + "\n" + run.stdout + run.stderr
                )


def exercise(stage, directory):
    from unittest.mock import Mock, patch
    from PySide6.QtCore import QObject, QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import click, visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel
    from marvin.ui.preferences import Preferences

    app = QApplication([])
    with patch.object(RuntimePanel, "tick", lambda self: None):
        p = RuntimePanel(Mock(), LocalAccess(), directory, Mock(), Mock(), "")
    w, pop = p.window, p.overlay
    w.resize(1380, 1050)
    w.go("settings", "", 2)
    QTest.qWait(100)

    def position(key, fraction):
        item = visual_item(w, "overlay-" + key)
        return item.mapToScene(
            QPointF(14 + fraction * (item.width() - 28), item.height() / 2)
        ).toPoint()

    def drag(key, fractions, check):
        button = Qt.MouseButton.LeftButton
        modifier = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(w, button, modifier, position(key, fractions[0]))
        rendered = set()
        for fraction in fractions[1:]:
            QTest.mouseMove(w, position(key, fraction))
            QTest.qWait(25)
            check()
            if key == "width":
                rendered.add(pop.width())
        if key == "width":
            assert len(rendered) == len(fractions) - 1, rendered
        QTest.mouseRelease(w, button, modifier, position(key, fractions[-1]))

    try:
        click(w, "previewOverlay")
        QTest.qWait(170)
        assert pop.isVisible()
        markdown = visual_item(pop, "answerMarkdown")
        inline = visual_item(w, "inlineAnswerPreview")
        entrance = pop.findChild(QObject, "answerEntrance")
        timer = pop.findChild(QObject, "answerTimer")
        if stage.startswith("height"):
            from PySide6.QtCore import QPoint, QCoreApplication
            from PySide6.QtGui import QWheelEvent

            click(w, "resetOverlay")
            p.setNumber("maxHeightPercent", 90)
            p.previewAnswer()
            QTest.qWait(100)
            small_height = pop.height()
            assert pop.screen() == app.primaryScreen()
            click(w, "toggleLongPreview")
            click(w, "previewOverlay")
            QTest.qWait(180)
            assert pop.height() > small_height and inline.height() == pop.height()
            click(w, "pinAnswer")
            assert inline.property("pinned")
            p.preference("screen", "Second")
            QTest.qWait(100)
            assert pop.screen().name() == "Second", (
                p.prefs.screen,
                pop.screen().name(),
                pop.geometry(),
                p.placement,
                [(s.name(), s.availableGeometry()) for s in app.screens()],
            )
            visual_item(w, "pageScroll").setProperty("contentY", 0)
            QTest.qWait(100)
            actual_area = pop.screen().availableGeometry()
            assert (
                abs(pop.devicePixelRatio() - (1.25 if stage == "height125" else 1))
                < 0.01
            )
            # The settings slider is a production control. Inspect a real second window
            # while the mouse is still down and cross-check the embedded card.
            seen = set()

            def check_height():
                expected = round(actual_area.height() * p.prefs.maxHeightPercent / 100)
                assert pop.height() == expected and inline.height() == expected, (
                    pop.height(),
                    inline.height(),
                    expected,
                )
                seen.add(p.prefs.maxHeightPercent)

            drag("maxHeightPercent", [1, 0.55, 0, 0.85, 1], check_height)
            assert min(seen) == 20 and max(seen) == 90, seen
            p.setNumber("maxHeightPercent", 20)
            QTest.qWait(80)
            header, footer = (
                visual_item(pop, x) for x in ("answerHeader", "answerFooter")
            )

            def bounds(item):
                return (
                    item.mapToScene(QPointF(0, 0)).y(),
                    item.mapToScene(QPointF(0, item.height())).y(),
                )

            before = bounds(header), bounds(footer)
            assert (
                before[0][0] >= 0
                and before[1][1] <= pop.height() + 1
                and markdown.height() > 0
            ), (before, pop.height())

            def scroll(window, body):
                pos = body.mapToScene(QPointF(body.width() / 2, body.height() / 2))
                event = QWheelEvent(
                    pos,
                    window.mapToGlobal(pos.toPoint()),
                    QPoint(),
                    QPoint(0, -600),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.ScrollUpdate,
                    False,
                )
                QCoreApplication.sendEvent(window, event)
                QTest.qWait(200)
                assert body.property("contentY") > 0, (
                    body.height(),
                    body.property("contentHeight"),
                )

            scroll(pop, markdown)
            assert before == (bounds(header), bounds(footer))
            click(pop, "pinAnswer")
            assert pop.property("pinned")
            click(pop, "copyAnswer")
            assert "Параметры окна" in app.clipboard().text()
            # Reveal the preview on the scrollable settings page before sending a wheel event.
            click(w, "pinAnswer")
            scroll(w, visual_item(w, "answerMarkdown"))
            return

        if stage == "reopen":
            expected = json.loads((directory / "expected.json").read_text())
            assert p.prefs.model_dump() == expected
            assert pop.width() == expected["width"] and pop.screen().name() == "Second"
            assert (
                pop.x() == 1440 + expected["offset"] and pop.y() == expected["offset"]
            )
            assert abs(pop.opacity() - expected["opacity"] / 100) < 0.01
            assert markdown.property("textSize") == expected["font"]
            click(w, "resetOverlay")
            QTest.qWait(100)
            defaults = Preferences()
            assert p.prefs == defaults and pop.width() == defaults.width
            assert (pop.x(), pop.y()) == (defaults.offset, defaults.offset)
            assert (
                pop.screen() == app.primaryScreen()
                and timer.property("interval") == defaults.duration * 1000
            )
            return

        def check_width():
            assert pop.width() == p.prefs.width == inline.width()

        drag("width", [0.30, 0.85, 0.67, 0.73], check_width)
        assert pop.width() > 600

        def check_offset():
            assert (pop.x(), pop.y()) == (p.prefs.offset, p.prefs.offset)

        drag("offset", [0.18, 0.56, 0.37], check_offset)
        assert pop.x() > 30
        before = markdown.property("naturalHeight")
        drag("font", [0.2, 0.7, 0.95], lambda: None)
        assert markdown.property("textSize") == p.prefs.font >= 23
        assert markdown.property("naturalHeight") > before
        drag("opacity", [0.8, 0.3, 0.55], lambda: None)
        assert abs(pop.opacity() - p.prefs.opacity / 100) < 0.01 and pop.opacity() < 0.9
        click(w, "overlay-animations")
        assert entrance.property("duration") == 0
        monitor = visual_item(w, "overlay-monitor")
        monitor.forceActiveFocus()
        click(w, "overlay-monitor")
        QTest.qWait(100)
        click(w, "overlay-monitor-option-2")
        QTest.qWait(80)
        assert pop.screen().name() == "Second" and pop.x() == 1440 + p.prefs.offset, (
            monitor.property("currentIndex"),
            p.prefs.screen,
            pop.screen().name(),
            pop.x(),
        )
        click(w, "overlay-dnd")
        QTest.qWait(50)
        assert p.prefs.dnd and not pop.isVisible()
        click(w, "overlay-dnd")
        click(w, "previewOverlay")
        drag("duration", [0.15, 0.03, 0], lambda: None)
        assert timer.property("interval") == 3000 and timer.property("running")
        QTest.qWait(3420)
        assert not pop.isVisible()
        (directory / "expected.json").write_text(p.prefs.model_dump_json())
    finally:
        p.close()


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
