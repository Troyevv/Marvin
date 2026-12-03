"""Capture the production settings panel using authenticated, disposable QA history."""
import base64
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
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
                button = visual_item(window, "openOfferHistory")
                button.click()
                save(theme + "-interval")
                page = visual_item(window, "releaseHistory")
                assert len(stories["offer"]) == 14
                assert len(panel.snapshot["updates"]["historyPage"]["rows"]) == 12
                page.request(target, "edgpt", 0, 0)
                save(theme + "-edgpt")
                assert panel.snapshot["updates"]["historyPage"]["module"] == "edgpt"
                page.select(target)
                assert not page.property("expanded")
                page.request(target, "", 0, 0)
                QTest.qWait(120)
                page.select(VERSIONS[2])
                QTest.qWait(120)
                assert panel.snapshot["updates"]["historyPage"]["version"] == VERSIONS[2]
                from PySide6.QtCore import Qt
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
