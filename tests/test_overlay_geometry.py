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
            for stage in (
                "apply",
                "reopen",
                "height",
                "height125",
                "height150",
                "adaptive",
                "adaptiveReopen",
                "typing",
                "typingRestore",
                "assistant",
            ):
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
                        "QT_SCALE_FACTOR": {
                            "height125": "1.25",
                            "height150": "1.5",
                        }.get(stage, "1"),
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
    from control_center_capture import click, visual_item, close_panel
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
        if key in {"width","maxHeightPercent","opacity","offset"} and not visual_item(w, "overlayDetails").property("expanded"):
            click(w, "overlayDetails-toggle")
            QTest.qWait(250)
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
        if stage == "assistant":
            host = p.game_assistant
            calls = []
            def request(action, callback, **fields):
                calls.append(action)
                if action == "open":
                    callback(dict(generation="a"*32, reasons=dict(codex="", dot=""),
                                  windows=[dict(id="b"*32, name="Game", active=True)]))
            host.request = request
            p.preference("animations", False)
            w.go("modules", "gaming", 0)
            QTest.qWait(80)
            click(w, "openAssistantSettings")
            QTest.qWait(80)
            assert visual_item(w, "gamingPage").property("assistantOpen")
            click(w, "gameAssistantRoute-dot")
            click(w, "gameAssistantShortcut")
            QTest.keyClick(w, Qt.Key.Key_Escape)
            assert not p.flightHotkeyCapturing and p.prefs.gameAssistantKey == "Ctrl+Shift+F8"
            with patch.object(host.shortcut, "install", return_value="") as install:
                click(w, "gameAssistantShortcut")
                QTest.keyClick(w, Qt.Key.Key_F7, Qt.KeyboardModifier.ControlModifier)
                install.assert_called_once_with("Ctrl+F7")
                p.flush_preferences(final=True)
                p.preference_write.result(timeout=4)
                saved = Preferences.model_validate_json(p.prefs_path.read_bytes())
                assert (saved.gameAssistantKey, saved.gameAssistantRoute) == ("Ctrl+F7", "dot")
                click(w, "gameAssistantShortcut")
                QTest.keyClick(w, Qt.Key.Key_F9)
                assert p.prefs.gameAssistantKey == "F9"
                click(w, "gameAssistantSingle")
                assert p.prefs.gameAssistantKey == "F8"
                click(w, "gameAssistantReset")
                assert p.prefs.gameAssistantKey == "Ctrl+Shift+F8"
            click(w, "gameAssistantRoute-codex")
            assert p.prefs.gameAssistantRoute == "codex"
            calls.clear()
            p.preference("gameAssistantAnchor", 8)
            p.preference("gameAssistantScale", 150)
            p.preference("gameAssistantSeconds", 0)
            host.toggle()
            QTest.qWait(50)
            assert calls == ["open"]
            click(host.composer, "gameRoute")
            QTest.qWait(50)
            popup = next(win for win in app.topLevelWindows() if win.isVisible()
                         and win.type() == Qt.WindowType.Popup)
            QTest.mouseClick(popup, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPointF(popup.width()/2, popup.height()*.75).toPoint())
            QTest.qWait(70)
            field = host.composer.findChild(QObject, "gameQuestion")
            assert host.state["route"] == "dot" and field.property("activeFocus")
            QTest.keyClick(host.composer, Qt.Key.Key_A)
            QTest.keyClick(host.composer, Qt.Key.Key_Return)
            QTest.qWait(20)
            assert calls.count("submit") == 1 and not host.composer.isVisible()
            host.started(dict(stage="waiting", revision=1, done=False, sent=True))
            assert not host.card.isVisible()
            host.update_turn(dict(stage="stream", revision=2, done=False, text="**Проверка**"))
            QTest.qWait(20)
            rendered = visual_item(host.card, "responseText-0").property("text")
            assert "Проверка" in rendered and "**" not in rendered, rendered
            assert "<strong>" in visual_item(host.card, "gameResponse").property("blocks")[0]["html"]
            body = visual_item(host.card, "gameResponse")
            long_text = "Текст ответа. " * 120
            host.update_turn(dict(stage="stream", revision=3, done=False, text=long_text))
            QTest.qWait(50)
            body.setProperty("contentY", 60)
            host.update_turn(dict(stage="stream", revision=4, done=False, text=long_text + "Ещё."))
            QTest.qWait(40)
            assert body.property("contentY") == 60
            host.update_turn(dict(stage="done", revision=5, done=True,
                                  text="## Ресурсы\n\n| Вид | Количество |\n| --- | --- |\n| Руда | 2 |",
                                  rich={"version": 1, "blocks": [
                                      {"type": "metrics", "items": [{"label": "Груз", "value": 2, "unit": "т"}]},
                                      {"type": "chart", "kind": "bar", "title": "Склад", "unit": "т",
                                       "labels": ["A", "B"], "series": [{"name": "Руда", "values": [3, 5]}]},
                                      {"type": "status", "tone": "warning", "text": "Мало топлива"}]}))
            QTest.qWait(50)
            body = visual_item(host.card, "gameResponse")
            assert body.property("contentHeight") > body.height()
            assert visual_item(host.card, "richChart-3").width() > 0
            assert host.card.isVisible() and host.card.width() == round(407*1.5)
            assert host.card.geometry().bottomRight() == host.card_area().bottomRight()
            host.hide()
            assert not host.card.isVisible()
            host.toggle()
            assert host.card.isVisible() and calls.count("submit") == 1
            return
        assert not any(child.property("realOverlay") for child in pop.contentItem().childItems()), (
            "An unused answer card blocked the initial control center"
        )
        click(w, "previewOverlay")
        QTest.qWait(170)
        assert sum(bool(child.property("realOverlay")) for child in pop.contentItem().childItems()) == 1
        assert pop.isVisible()
        markdown = visual_item(pop, "answerMarkdown")
        inline = visual_item(w, "inlineAnswerPreview")
        entrance = pop.findChild(QObject, "answerEntrance")
        timer = pop.findChild(QObject, "answerTimer")
        if stage == "typingRestore":
            assert p.prefs.typingSpeed == 45 and not p.prefs.typingEnabled
            p.resetOverlay()
            assert p.prefs.typingEnabled and p.prefs.typingSpeed == Preferences().typingSpeed
            return
        if stage == "typing":
            p.request = Mock()
            p.closeAnswer("dismissed")
            p.setNumber("typingSpeed", 45)
            p.preference("anchor", 8)
            def wait(check, seconds=2):
                import time
                deadline = time.monotonic() + seconds
                while not check() and time.monotonic() < deadline:
                    QTest.qWait(16)
                assert check()
            text = "Семья 👨‍👩‍👧‍👦 и текст. " * 12
            boundaries = p.typingText("A👨‍👩‍👧‍👦Б")["ends"]
            assert boundaries == [1, 12, 13], boundaries
            blocks = [{"type":"markdown", "text":text}]
            def snapshot(rev, state):
                return dict(id="typing-check", title="Проверка", source="MCP", delivery="queued",
                            rich_response=dict(version=1, blocks=list(blocks)),
                            stream=dict(revision=rev, state=state))
            p.show_message(snapshot(1, "open"))
            first = lambda: visual_item(pop, "responseBlock-0")
            wait(lambda: pop.property("presented") and 0 < first().property("cut") < 100)
            initial = first().property("cut")
            corner = pop.geometry().bottomRight()
            blocks.append({"type":"markdown", "text":"Второй блок. " * 30})
            p.events(dict(pending=None, message=snapshot(2, "open")))
            QTest.qWait(90)
            assert first().property("cut") >= initial and markdown.property("revealing")
            assert not timer.property("running") and pop.geometry().bottomRight() == corner
            click(pop, "revealAnswer")
            QTest.qWait(45)
            assert not markdown.property("revealing") and not timer.property("running")
            seen = visual_item(pop, "responseBlock-1").property("cut")
            blocks[1]["text"] += "Новые символы. " * 8
            p.events(dict(pending=None, message=snapshot(3, "open")))
            QTest.qWait(90)
            assert seen <= visual_item(pop, "responseBlock-1").property("cut") < seen + 70
            p.events(dict(pending=None, message=snapshot(4, "complete")))
            QTest.qWait(80)
            assert markdown.property("revealing") and not timer.property("running")
            p.preference("typingEnabled", False)
            QTest.mouseMove(w, QPointF(1,1).toPoint())
            wait(lambda: not markdown.property("revealing"))
            assert first().property("part") == 1
            p.closeAnswer("dismissed")
            p.preference("typingEnabled", True)
            p.show_message(dict(id="ready-type", title="Готовый текст", content_markdown=text))
            wait(lambda: pop.property("presented") and 0 < first().property("cut") < 150)
            p.preference("animations", False)
            wait(lambda: not markdown.property("revealing"))
            p.preference("animations", True)
            QTest.qWait(100)
            assert not markdown.property("revealing")
            p.closeAnswer("dismissed")
            p.set_dialog(dict(snapshot(4, "complete"), kind="message"))
            QTest.qWait(100)
            history = visual_item(p.consent, "historyResponseBody")
            assert history.isVisible() and not history.property("revealing")
            p.preference("typingEnabled", False)
            p.persist_preferences()
            return
        if stage.startswith("adaptive"):
            if stage == "adaptive":
                p.resetOverlay()
                click(w, "overlay-widthMode")
                QTest.qWait(100)
                click(w, "overlay-widthMode-option-1")
            assert p.prefs.widthMode == "adaptive"
            p.previewAnswer()
            QTest.qWait(240)
            compact = pop.width()
            assert compact == p.prefs.width
            example = json.loads(
                (
                    Path(__file__).parents[1] / "docs/integration/rich-example.json"
                ).read_text("utf8")
            )
            p.show_message(example)
            QTest.qWait(300)
            assert (
                compact
                < pop.width()
                <= pop.screen().availableGeometry().width() - 2 * p.prefs.offset
            )
            if stage == "adaptiveReopen":
                p.preference("widthMode", "fixed")
                QTest.qWait(200)
                assert pop.width() == compact
                p.resetOverlay()
                assert p.prefs.widthMode == "fixed"
            return
        if stage.startswith("height"):
            from PySide6.QtCore import QPoint, QCoreApplication
            from PySide6.QtGui import QWheelEvent

            click(w, "resetOverlay")
            p.setNumber("maxHeightPercent", 90)
            p.previewAnswer()
            QTest.qWait(100)
            for width, font in ((320, 24), (490, 16), (650, 19)):
                p.setNumber("width", width)
                p.setNumber("font", font)
                QTest.qWait(90)
                for win in (pop, w):
                    body = visual_item(win, "answerMarkdown")
                    foot = visual_item(win, "answerFooter")
                    assert body.height() + 1 >= body.property("contentHeight"), (
                        width,
                        font,
                        body.height(),
                        body.property("contentHeight"),
                    )
                    assert (
                        body.mapToScene(QPointF(0, body.height())).y()
                        <= foot.mapToScene(QPointF(0, 0)).y()
                    )
            p.setNumber("width", 490)
            p.setNumber("font", 16)
            QTest.qWait(80)
            small_height = pop.height()
            click(w, "overlay-heightMode")
            QTest.qWait(100)
            click(w, "overlay-heightMode-option-1")
            QTest.qWait(130)
            assert p.prefs.heightMode == "fixed"
            fixed = round(pop.screen().availableGeometry().height() * 0.9)
            assert pop.height() == fixed == inline.height() and fixed > small_height
            click(w, "toggleLongPreview")
            QTest.qWait(240)
            assert (
                pop.height() == fixed
                and "Параметры окна" in p.message["content_markdown"]
            )
            click(w, "toggleLongPreview")
            QTest.qWait(240)
            assert (
                pop.height() == fixed
                and "Параметры окна" not in p.message["content_markdown"]
            )
            click(w, "overlay-heightMode")
            QTest.qWait(100)
            click(w, "overlay-heightMode-option-0")
            QTest.qWait(120)
            assert p.prefs.heightMode == "auto" and pop.height() == small_height
            assert pop.screen() == app.primaryScreen()
            click(w, "toggleLongPreview")
            click(w, "previewOverlay")
            # The popup animates toward the embedded card's final height.
            for _ in range(100):
                QTest.qWait(10)
                if pop.height() > small_height and inline.height() == pop.height():
                    break
            assert pop.height() > small_height and inline.height() == pop.height(), (
                small_height, pop.height(), inline.height()
            )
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
                abs(pop.devicePixelRatio() - float(os.environ["QT_SCALE_FACTOR"]))
                < 0.01
            )
            # The settings slider is a production control. Inspect a real second window
            # while the mouse is still down and cross-check the embedded card.
            seen = set()

            def check_height():
                expected = round(actual_area.height() * p.prefs.maxHeightPercent / 100)
                expected = max(
                    expected,
                    int(inline.property("chromeHeight") + p.prefs.font * 1.45 + 0.999),
                )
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
            for _ in range(40):
                if markdown.property("atYEnd"):
                    break
                scroll(pop, markdown)
            assert (
                markdown.property("atYEnd")
                and markdown.property("contentY") + markdown.height()
                >= markdown.property("contentHeight") - 1
            ), [
                markdown.property(k)
                for k in ("contentY", "originY", "height", "contentHeight", "atYEnd")
            ]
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

        # Observe the animation itself on a newly shown real window.
        p.closeAnswer("dismissed")
        p.previewAnswer()
        assert entrance.property("running")
        QTest.qWait(210)
        assert not entrance.property("running")
        p.closeAnswer("dismissed")
        assert not timer.property("running")
        p.previewAnswer()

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
        close_panel(p)


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
