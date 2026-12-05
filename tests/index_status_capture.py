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
from control_center_capture import click, visual_item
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
            acceleration_requests = []

            def request(command, fields=None, callback=None, **kwargs):
                if callback and command in ("file_index", "system_inspection"):
                    if command == "file_index" and fields.get("action") == "accelerate":
                        acceleration_requests.append(fields.copy())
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

            sample = {"coverage": "verified_sample", "verified_files": 2, "logical_bytes": 120,
                      "folders": [{"path": "reports", "bytes": 100}, {"path": ".", "bytes": 20}],
                      "files": [{"path": "reports/annual-report.bin", "bytes": 100},
                                {"path": "root.txt", "bytes": 20}]}
            work = dict(since=1796512200, pending_deep=147, pending_shallow=3, sweeps_pending=2,
                        inaccessible_directories=1, new_names=4, changed_names=5, unchanged_names=1000,
                        enumerate_seconds=1.2, apply_seconds=2.5, prune_seconds=.9, checkpoint_present=True)
            disk = dict(used=170 * 2**30, free=86 * 2**30, total=256 * 2**30)
            states = [
                ("waiting", {"state": "waiting", "volume_space": disk}, "Ожидание построения"),
                ("indexing", {"state": "indexing", "stage": "enumerate", "processed": 4898684,
                  "entries_per_second": 28.0, "file_count": 278626, "logical_bytes": 64170844,
                  "directory_count": 39693, "work": work, "preliminary": sample, "volume_space": disk,
                  "mechanism": "directory_changes", "acceleration": {"state": "available"}}, "Идёт индексация"),
                ("partial", {"state": "partial", "skipped": 2, "stage": "idle", "directory_count": 45,
                  "acceleration": {"state": "not_installed"},
                  "categories": [{"category": "Архивы", "bytes": 51412586, "count": 120}],
                  "files": [{"path": "reports.zip", "bytes": 51412586}]}, "Неполный индекс"),
                ("verified-sample", {"state": "partial", "reason": "ranking_changed", "withheld_paths": 2,
                                     "verified_folders": [{"path": "reports", "bytes": 520, "file_count": 4}],
                                     "files": [{"path": "root.txt", "bytes": 20}] + [
                                         {"path": f"independent-{i}.txt", "bytes": i} for i in range(1, 9)],
                                     "volume_space": disk, "preliminary": sample, "acceleration": {
                                         "state": "finished", "first_report_seconds": 1.25,
                                         "first_folder_seconds": 2.5, "size_seconds": 0}},
                 "Неполный индекс"),
                ("verified-zero", {"state": "indexing", "stage": "journal",
                                   "acceleration": {"state": "scanning"}, "preliminary": {
                    "coverage": "verified_sample", "verified_files": 1, "logical_bytes": 0,
                    "files": [{"path": "empty", "bytes": 0}], "folders": [{"path": ".", "bytes": 0}]}},
                 "Идёт индексация"),
                ("individual", {"state": "partial", "reason": "ranking_changed", "withheld_paths": 1,
                                "acceleration": {"state": "declined"},
                                "verified_folders": [{"path": "archive", "bytes": 0, "file_count": 0}],
                                "files": [{"path": "visible.txt", "bytes": 42}]}, "Неполный индекс"),
                ("awaiting", {"state": "indexing", "stage": "enumerate", "acceleration": {"state": "awaiting_uac"}},
                 "Идёт индексация"),
                ("unavailable", {"state": "unavailable", "stage": "attach", "reason": "access_denied"},
                 "Область недоступна"),
                ("error", {"state": "error", "reason": "sqlite_busy", "error": "sqlite_busy",
                  "stage": "open_index", "system_code": 5, "retry_at": 1796512200}, "Ошибка индекса"),
                ("paused", {"state": "paused", "paused": True, "reason": "manual_pause",
                            "acceleration": {"state": "available"}}, "На паузе"),
                ("ready", {"state": "ready", "updated": 1796512200, "directory_count": 5,
                  "categories": [{"category": "Документы", "bytes": 6200000, "count": 54}],
                  "files": [{"path": "analysis.pdf", "bytes": 5120000, "allocated": 5124096}],
                  "folders": [{"path": "analysis", "bytes": 6200000}]}, "Индекс готов"),
            ]
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                for width, height in ((1920, 1080), (470, 350)):
                    window.resize(width, height)
                    for case, fields, phase in states:
                        before = len(acceleration_requests)
                        data = snapshot(fields)
                        view.fetch("read")
                        wait_for(lambda: not view.property("ticket")
                                 and visual_item(window, "indexPhase").property("text") == phase, phase)
                        coverage = visual_item(window, "indexCoverage").property("text")
                        if case == "waiting":
                            volume = visual_item(window, "indexVolumeLine")
                            assert volume.property("text") == (
                                "Том Windows · занято 170,0 ГиБ из 256,0 ГиБ · свободно 86,0 ГиБ")
                        assert volume.isVisible() == bool(fields.get("volume_space"))
                        assert len(acceleration_requests) == before
                        assert view.property("canAccelerate") == (case in ("indexing", "verified-sample", "individual"))
                        if case in ("waiting", "unavailable", "individual"):
                            assert coverage == "Объём файлов области пока недоступен"
                        if case in ("indexing", "partial"):
                            assert "по учтённой части" in coverage
                        if case == "indexing":
                            progress = visual_item(window, "indexProgress")
                            rate = visual_item(window, "indexRate")
                            assert progress.property("text").startswith("Перечисление файлов")
                            assert rate.isVisible() and rate.property("text") == "Скорость · 28 зап./с"
                            assert rate.height() >= rate.property("contentHeight")
                            assert visual_item(window, "indexQueue").property("text") == (
                                "Каталогов в очереди: 150 · сверка прежних записей: 2")
                            assert "120 Б" in visual_item(window, "indexSampleCoverage").property("text")
                            fast_status = visual_item(window, "indexFastStatus")
                            assert "UAC" in fast_status.property("text")
                            click(window, "indexAccelerate")
                            wait_for(lambda: len(acceleration_requests) == before + 1, "local accelerate request")
                            assert acceleration_requests[-1] == {"scope_id": "a"*32, "action": "accelerate", "hours": 24}
                            details = visual_item(window, "indexDetails")
                            details.setProperty("expanded", True)
                            source = wait_for(lambda: visual_item(window, "indexChangeSource"), "change source")
                            assert source.property("text") == "Уведомления Windows · сверка после перезапуска"
                            details.setProperty("expanded", False)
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
                        if case in ("verified-sample", "verified-zero"):
                            assert "по проверенной выборке" in coverage
                            size = visual_item(window, "indexAreaSize")
                            assert size.property("title") == "Объём выборки"
                            assert size.property("value") == ("0 Б" if case == "verified-zero" else "120 Б")
                            assert visual_item(window, "indexFolderRanking").property("heading") == "Каталоги выборки"
                            if case == "verified-zero":
                                assert visual_item(window, "indexFolderRankingName").property("text") == "Файлы в корне"
                            else:
                                checked_folder = visual_item(window, "indexVerifiedFolders")
                                assert checked_folder.property("heading") == "Проверенные каталоги"
                                assert visual_item(window, "indexVerifiedFoldersName").property("text") == "reports"
                                assert visual_item(window, "indexVerifiedFoldersSize").property("text") == "Файлов: 4 · 520 Б"
                                assert visual_item(window, "indexFolderRankingSize").property("text") == "100 Б"
                                ranking = visual_item(window, "indexFileRanking")
                                assert len(ranking.property("entries").toVariant()) == 10
                                more = visual_item(window, "indexFileRankingMore")
                                assert more.property("text") == "Ещё 4"
                                click(window, "indexFileRankingMore")
                                assert ranking.property("expanded")
                                click(window, "indexFileRankingMore")
                                details = visual_item(window, "indexDetails")
                                details.setProperty("expanded", True)
                                first = wait_for(lambda: visual_item(window, "indexTime-0"), "first report duration")
                                assert first.property("label") == "До первого отчёта" and first.property("value") == "1,25 с"
                                folder_time = visual_item(window, "indexTime-1")
                                assert folder_time.property("label") == "До первой полностью проверенной папки"
                                assert folder_time.property("value") == "2,50 с"
                                assert visual_item(window, "indexTime-2").property("value") == "0,00 с"
                                details.setProperty("expanded", False)
                        if case == "partial":
                            assert "обычный индекс" in visual_item(window, "indexFastStatus").property("text")
                        if case == "awaiting":
                            assert "Ожидание подтверждения" in visual_item(window, "indexFastStatus").property("text")
                        if case == "individual":
                            assert not fields.get("preliminary")
                            assert visual_item(window, "indexVerifiedFoldersSize").property("text") == "Файлов: 0 · 0 Б"
                            ranking = visual_item(window, "indexFileRanking")
                            assert ranking.property("heading") == "Крупные проверенные файлы"
                            assert visual_item(window, "indexFileRankingName").property("text") == "visible.txt"
                        if fields["state"] == "error":
                            assert not checked_folder.isVisible()
                            assert "Код 5" in visual_item(window, "indexDiagnosis").property("message")
                        if fields["state"] == "paused":
                            assert visual_item(window, "indexPause").property("text") == "Продолжить"
                            assert not fast_status.isVisible()
                            assert not rate.isVisible()
                        if fields["state"] == "ready":
                            assert coverage == "Полная сверка доступной области"
                            assert visual_item(window, "indexFiles").property("value") == "54"
                        assert len(acceleration_requests) == before + int(case == "indexing")
                        scroll = visual_item(window, "pageScroll")
                        scroll.setProperty("contentY", min(max(0, scroll.property("contentHeight") - scroll.height()),
                            max(0, scroll.property("contentY") + view.mapToScene(QPointF()).y()
                                - scroll.mapToScene(QPointF()).y() - 6)))
                        QTest.qWait(30)
                        assert window.grabWindow().save(str(directory / f"{theme}-{case}-{width}.png"))
        finally:
            window.hide()
            panel.close()
    assert app


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
