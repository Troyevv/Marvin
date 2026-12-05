"""Capture production System QML in both profiles; only the management IPC supplies a fixture."""
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

# Installed PR Testing uses isolated Python; these two helpers live alongside this driver.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from control_center_capture import visual_item
from marvin.mcp.access import LocalAccess
from marvin.system.index_status import snapshot
from marvin.ui.panel import RuntimePanel


def wait_for(check, description):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        try:
            matched = check()
        except AssertionError:
            matched = None
        if matched:
            return matched
        QTest.qWait(30)
    raise AssertionError(description)


def capture(directory):
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        access = LocalAccess()
        access.module("system", True)
        access.configure({"system_file_metadata"})
        panel = RuntimePanel(Mock(), access, Path(tmp), Mock(), Mock(), "")
        window = panel.window
        try:
            data = snapshot({"state": "waiting"})

            def request(command, fields=None, callback=None, **kwargs):
                if callback and command in ("file_index", "system_inspection"):
                    response = data if command == "file_index" else {"state": "empty"}
                    QTimer.singleShot(0, lambda: callback(response))

            panel.request = request
            drive = "T:" + chr(92)
            panel.display({"modules": [{"name": "system", "state": "running",
                            "file_scopes": [{"id": "a"*32, "path": drive, "default": True}]}]})
            panel.update_metrics({"disks": [{"path": drive, "used": 20000, "total": 60000}]})
            panel.sync_grants()
            panel.preference("animations", False)
            panel.preference("systemCategory", "files")
            window.setMaximumWidth(4096)
            window.setMaximumHeight(2160)
            window.resize(1920, 1080)
            window.showNormal()
            window.go("modules", "system", 0)
            detail = wait_for(lambda: visual_item(window, "moduleDetail"), "System page did not load")
            detail.setProperty("tab", 1)
            view = wait_for(lambda: visual_item(window, "fileIndexAnalytics"), "Index page did not load")

            states = [
                ({"state": "waiting"}, "Ожидание построения"),
                ({"state": "indexing", "stage": "enumerate", "processed": 4898684,
                  "entries_per_second": 28.0, "file_count": 278626, "logical_bytes": 64170844,
                  "directory_count": 39693}, "Идёт индексация"),
                ({"state": "partial", "skipped": 2, "stage": "idle", "directory_count": 45,
                  "categories": [{"category": "Архивы", "bytes": 51412586, "count": 120}],
                  "files": [{"path": "reports.zip", "bytes": 51412586}]}, "Неполный индекс"),
                ({"state": "error", "reason": "sqlite_busy", "error": "sqlite_busy",
                  "stage": "open_index", "system_code": 5, "retry_at": 1796512200}, "Ошибка индекса"),
                ({"state": "paused", "paused": True, "reason": "manual_pause"}, "На паузе"),
                ({"state": "ready", "updated": 1796512200, "directory_count": 5,
                  "categories": [{"category": "Документы", "bytes": 6200000, "count": 54}],
                  "files": [{"path": "analysis.pdf", "bytes": 5120000, "allocated": 5124096}],
                  "folders": [{"path": "analysis", "bytes": 6200000}]}, "Индекс готов"),
            ]
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                for width, height in ((1920, 1080), (470, 350)):
                    window.resize(width, height)
                    for fields, phase in states:
                        data = snapshot(fields)
                        view.fetch("read")
                        wait_for(lambda: visual_item(window, "indexPhase").property("text") == phase, phase)
                        if fields["state"] == "indexing":
                            progress = visual_item(window, "indexProgress")
                            rate = visual_item(window, "indexRate")
                            assert progress.property("text").startswith("Перечисление файлов")
                            assert rate.isVisible() and rate.property("text") == "Скорость · 28 зап./с"
                            assert rate.height() >= rate.property("contentHeight")
                            for reading, expected in ((None, "Идёт замер скорости"),
                                                      (0, "Скорость · 0 зап./с"),
                                                      (0.2, "Скорость · 0,2 зап./с")):
                                data = snapshot({**fields, "stage": "prune", "entries_per_second": reading})
                                view.fetch("read")
                                wait_for(lambda: rate.property("text") == expected, expected)
                                assert rate.isVisible() and rate.height() >= rate.property("contentHeight")
                            data = snapshot(fields)
                            view.fetch("read")
                            wait_for(lambda: rate.property("text") == "Скорость · 28 зап./с", "rate restoration")
                        if fields["state"] == "error":
                            assert "Код 5" in visual_item(window, "indexDiagnosis").property("message")
                        if fields["state"] == "paused":
                            assert visual_item(window, "indexPause").property("text") == "Продолжить"
                            assert not rate.isVisible()
                        if fields["state"] == "ready":
                            assert visual_item(window, "indexFiles").property("value") == "54"
                        scroll = visual_item(window, "pageScroll")
                        scroll.setProperty("contentY", min(max(0, scroll.property("contentHeight") - scroll.height()),
                            max(0, scroll.property("contentY") + view.mapToScene(QPointF()).y()
                                - scroll.mapToScene(QPointF()).y() - 6)))
                        QTest.qWait(30)
                        assert window.grabWindow().save(str(directory / f"{theme}-{fields['state']}-{width}.png"))
        finally:
            window.hide()
            panel.close()
    assert app


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
