"""Capture the production settings panel using authenticated, disposable QA history."""
import base64
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from marvin import release_notes as notes
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.updates.history import History, history_page, page_rows
from control_center_capture import visual_item
from release_history_fixture import VERSIONS, build


def capture(output):
    output.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        root = Path(tmp)
        key = Ed25519PrivateKey.generate()
        history = History(root, base64.b64encode(key.public_key().public_bytes_raw()))
        history.directory.mkdir()
        for version in VERSIONS[:4]:
            doc = build(root, version, "1" * 40)
            raw = notes.encode(doc)
            (history.directory / (version + ".json")).write_bytes(raw)
            (history.directory / (version + ".sig")).write_bytes(base64.b64encode(key.sign(raw)))
        initial, target = VERSIONS[0], VERSIONS[3]
        doc = history.read(target)
        panel = RuntimePanel(Mock(), LocalAccess(), root, Mock(), Mock(), "")
        panel.timer.stop()
        window = panel.window
        stories = {}
        def request(op, args, **kwargs):
            if op == "update_action" and args["action"] == "news_seen":
                panel.snapshot["updates"]["whatsNew"]["pending"] = False
                panel.changed.emit()
            if op == "update_action" and args["action"] == "history":
                scope, version, module, page, offset = args["value"].split("|")
                panel.snapshot["updates"]["historyPage"] = history_page(stories[scope], scope, version, module, int(page), int(offset))
                panel.changed.emit()
        panel.request = request
        def state(scope):
            current = initial if scope == "offer" else target
            snapshot = dict(enabled=True, phase="available" if scope == "offer" else "current", channel="Preview",
                            current=current, target=target if scope == "offer" else "", consent="a" if scope == "offer" else "",
                            message="Доступно обновление" if scope == "offer" else "Доступных обновлений нет")
            rows = page_rows(history.interval(doc, initial if scope == "offer" else None, "Preview"), doc["dates"])
            from marvin.core.language import current, tr
            from marvin.updates.history import display_rows
            if current() == "en":
                snapshot["message"] = tr("updates.service", "Update available" if scope == "offer" else "No updates available")
                rows = display_rows(rows)
            stories[scope] = rows
            snapshot[scope + "Story"] = dict(rows=([r for r in rows if r.get("urgent")] or rows)[:2])
            snapshot["historyPage"] = history_page(rows, scope)
            panel.snapshot["updates"] = snapshot
            panel.changed.emit()
            QTest.qWait(180)
        def save(name):
            QTest.qWait(270)
            assert window.grabWindow().save(str(output / (name + ".png")))
        try:
            window.setMaximumWidth(8192)
            window.setMaximumHeight(8192)
            window.resize(1920, 1080)
            window.finishStartup()
            window.go("settings", "", 4)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                state("offer")
                save(theme + "-update")
                from marvin.ui.language import install
                install("en", panel.engine)
                panel.languageChanged.emit()
                state("offer")
                save(theme + "-update-en")
                install("ru", panel.engine)
                panel.languageChanged.emit()
                state("offer")
                panel.snapshot["updates"]["whatsNew"] = dict(id=theme, version=target, previous=initial,
                    date=doc["dates"][target], rows=stories["offer"][:12], pending=True, page=0, pages=2)
                window.requestActivate()
                panel.changed.emit()
                QTest.qWait(400)
                button = visual_item(window, "continueAfterUpdate")
                assert button and button.isVisible() and not panel.snapshot["updates"]["whatsNew"]["pending"]
                save(theme + "-whats-new")
                button.click()
                panel.changed.emit()
                QTest.qWait(200)
                assert not button.isVisible()
                button = visual_item(window, "openOfferHistory")
                button.click()
                save(theme + "-interval")
                page = visual_item(window, "releaseHistory")
                assert len(stories["offer"]) == 14
                assert len(panel.snapshot["updates"]["historyPage"]["rows"]) == 12
                assert visual_item(window, "historyWhatsNew")
                def verify_columns(expected):
                    QTest.qWait(200)
                    grids = [visual_item(window, name) for name in ("historyImportantGrid", "historyChangeGrid")]
                    assert all(g.property("columns") == expected for g in grids), [g.width() for g in grids]
                    assert all(g.mapToScene(QPointF(g.width(), 0)).x() <= window.width() + 1 for g in grids)
                verify_columns(2)
                scroll = visual_item(window, "pageScroll")
                pos = scroll.mapToScene(QPointF(scroll.width()*.6, scroll.height()*.5))
                QTest.wheelEvent(window, pos, QPoint(), QPoint(), Qt.NoModifier, Qt.ScrollBegin)
                for _ in range(40):
                    if scroll.property("atYEnd"):
                        break
                    QTest.wheelEvent(window, pos, QPoint(0,-120), QPoint(0,-140), Qt.NoModifier, Qt.ScrollUpdate)
                    QTest.qWait(60)
                QTest.wheelEvent(window, pos, QPoint(), QPoint(), Qt.NoModifier, Qt.ScrollEnd)
                QTest.qWait(300)
                assert scroll.property("contentY") > 0, (theme, scroll.property("contentY"), scroll.property("contentHeight"), scroll.height(), pos)
                assert scroll.property("contentY") + scroll.height() >= scroll.property("contentHeight") - 2, (
                    theme, scroll.property("contentY"), scroll.height(), scroll.property("contentHeight"), scroll.property("originY"),
                    scroll.property("atYEnd"), pos)
                save(theme + "-end")
                scroll.setProperty("contentY", 0)
                window.resize(1152,800)
                panel.preference("scale", 125)
                verify_columns(1)
                save(theme + "-125")
                window.resize(1920,1080)
                panel.preference("scale", 150)
                QTest.qWait(150)
                for name in ("historyChangeGrid", "historyImportantGrid"):
                    grid = visual_item(window, name)
                    assert grid.property("columns") == (2 if grid.width() >= 820 else 1)
                panel.preference("scale", 100)
                verify_columns(2)
                choice = visual_item(window, "historyModuleFilter")
                choice.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Space)
                QTest.qWait(140)
                index = sorted(panel.snapshot["updates"]["historyPage"]["modules"]).index("edgpt") + 1
                option = visual_item(window, "historyModuleFilter-option-" + str(index))
                pos = option.mapToScene(QPointF(option.width()/2, option.height()/2))
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos.toPoint())
                save(theme + "-edgpt")
                assert panel.snapshot["updates"]["historyPage"]["module"] == "edgpt"
                visual_item(window, "historyVersion-" + target).click()
                assert not page.property("expanded")
                page.request(target, "", 0, 0)
                QTest.qWait(120)
                visual_item(window, "historyVersion-" + VERSIONS[2]).click()
                QTest.qWait(120)
                assert page.property("expanded") and panel.snapshot["updates"]["historyPage"]["version"] == VERSIONS[2]
                QTest.keyClick(window, Qt.Key_Escape)
                state("installed")
                visual_item(window, "openInstalledHistory").click()
                save(theme + "-installed")
                window.resize(470,350)
                save(theme + "-compact")
                QTest.keyClick(window, Qt.Key_Escape)
                window.resize(1920,1080)
        finally:
            panel.close()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
