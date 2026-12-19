"""A real search, tab switch and filter must change the rows a user sees."""

import base64
import json
import multiprocessing
import os
import time
from uuid import uuid4
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ModuleControlTests(unittest.TestCase):
    def test_visible_rows_and_module_navigation(self):
        run = subprocess.run(
            [sys.executable, __file__],
            env=os.environ
            | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def check():
    from unittest.mock import Mock, patch
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from control_center_capture import visual_item, click
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        test_channel, gui_channel = multiprocessing.Pipe()
        p = RuntimePanel(gui_channel, LocalAccess(), Path(directory), Mock(), Mock(), "")
        try:
            collector = {
                "done": 2,
                "total": 3,
                "records": 127,
                "inventory_ready": True,
                "storage_bytes": 4 * 2**20,
                "damaged": 1,
                "pending": 0,
                "recent_events": [
                    dict(
                        seq=128,
                        event="UnknownSyntheticEvent",
                        source_time="2026-01-01T04:12:33Z",
                        observed_at="2026-01-02T08:13:44Z",
                        filename="Journal.test.log",
                    )
                ],
                "activity": [[-4, -2, 0], [-2, 0, 4]],
            }
            scopes = [
                dict(id="c" * 32, path="C:/", default=True),
                dict(id="d" * 32, path="D:/", default=False),
            ]
            p.display(
                dict(
                    modules=[
                        dict(
                            name="system",
                            state="running",
                            file_scopes=scopes,
                        ),
                        dict(
                            name="edgpt",
                            state="running",
                            collecting=True,
                            collector=collector,
                        ),
                        dict(name="codex", state="stopped"),
                    ]
                )
            )
            p.access.configure({"system_inventory", "system_event_metadata", "system_file_metadata", "jobs", "edgpt_game"})
            p.sync_grants()
            original_request = p.request
            analysis_reads = []

            def request(op, args=None, callback=None, **options):
                if op == "system_inspection":
                    rows = [{"name": "Alpha", "level": 2}, {"name": "Beta", "level": 4}]
                    level = (args.get("events") or {}).get("level")
                    rows = [r for r in rows if (not level or r["level"] == level)
                            and args["query"].lower() in r["name"].lower()]
                    QTimer.singleShot(0, lambda: callback(dict(state="ready", items=rows, snapshot_id="test")))
                elif op == "file_analysis":
                    analysis_reads.append(dict(args))
                    QTimer.singleShot(0, lambda: callback(dict(state="empty", scope_id=args["scope_id"], items=[])))
                elif op == "game_projection" and args["tab"] == 5:
                    source = next(m for m in p.snapshot["modules"] if m["name"] == "edgpt")
                    QTimer.singleShot(0, lambda: callback({"stats": source["collector"]}))
                else:
                    return original_request(op, args, callback, **options)
            p.request = request
            w = p.window
            w.resize(1260, 940)
            w.go("modules", "system", 0)
            QTest.qWait(60)
            click(w, "tab-7")
            QTest.qWait(80)
            section = visual_item(w, "section-events")

            def visible_text(root):
                words = []
                for child in root.childItems():
                    if not child.isVisible():
                        continue
                    if child.metaObject().indexOfProperty("text") >= 0:
                        words.append(child.property("text"))
                    words.extend(visible_text(child))
                return words

            def text_button(root, label):
                for child in root.childItems():
                    if not child.isVisible():
                        continue
                    if child.property("text") == label and child.metaObject().indexOfSignal("clicked()") >= 0:
                        return child
                    found = text_button(child, label)
                    if found is not None:
                        return found

            def expect_events(*names):
                # Filtering is debounced and the inspection reply is delivered asynchronously.
                deadline = time.monotonic() + 2
                while True:
                    rows = [text for text in visible_text(section) if text in ("Alpha", "Beta")]
                    if rows == list(names):
                        return
                    if time.monotonic() >= deadline:
                        raise AssertionError((
                            names, rows, visual_item(w, "levelFilter").property("currentIndex"),
                            visual_item(w, "filter-events").property("text"),
                        ))
                    QTest.qWait(15)

            expect_events("Alpha", "Beta")
            click(w, "levelFilter")
            QTest.qWait(70)
            click(w, "levelFilter-option-1")
            expect_events("Alpha")
            visual_item(w, "levelFilter").forceActiveFocus()
            QTest.keyClick(w, Qt.Key.Key_Home)
            expect_events("Alpha", "Beta")
            click(w, "filter-events")
            QTest.keyClick(w, Qt.Key.Key_B)
            QTest.keyClick(w, Qt.Key.Key_E)
            assert visual_item(w, "filter-events").property("text").lower() == "be"
            expect_events("Beta")
            disks = [
                dict(
                    path="C:/",
                    label="Система",
                    type="NTFS",
                    system=True,
                    used=160 * 2**30,
                    free=96 * 2**30,
                    total=256 * 2**30,
                    percent=62.5,
                ),
                dict(
                    path="D:/",
                    label="Архив",
                    type="NTFS",
                    system=False,
                    used=128 * 2**30,
                    free=896 * 2**30,
                    total=1024 * 2**30,
                    percent=12.5,
                ),
            ]
            p.update_metrics({"disks": disks})
            click(w, "tab-1")
            QTest.qWait(100)
            detail = visual_item(w, "moduleDetail")
            assert detail.property("drive") == "C:/"
            assert detail.property("activeCategory") == "files"
            analysis = visual_item(w, "fileAnalysisAnalytics")
            assert analysis.property("selection") == scopes[0]["id"]
            assert analysis_reads[-1]["scope_id"] == scopes[0]["id"]
            click(w, "analysis-volumes")
            QTest.qWait(100)
            assert detail.property("activeCategory") == "storage"
            assert not analysis.isVisible()
            click(w, "choose-drive-1")
            QTest.qWait(120)
            assert detail.property("drive") == "D:/"
            assert "896 ГБ" in visible_text(visual_item(w, "choose-drive-1"))
            target = os.environ.get("MARVIN_TEST_CAPTURE_DRIVES")
            if target:
                dest = Path(target)
                dest.mkdir(exist_ok=True, parents=True)
                for name, width, height in [
                    ("wide", 1440, 960),
                    ("medium", 1100, 800),
                    ("compact", 768, 650),
                ]:
                    w.resize(width, height)
                    QTest.qWait(230)
                    assert w.grabWindow().save(str(dest / (name + ".png")))
            # The storage sub-tab returns to the same approved analytics scope;
            # use its label because both main and secondary tabs have tab-0.
            back_to_analysis = text_button(detail, "Анализ файлов")
            assert back_to_analysis is not None
            back_to_analysis.forceActiveFocus()
            QTest.keyClick(w, Qt.Key.Key_Space)
            QTest.qWait(100)
            assert detail.property("activeCategory") == "files"
            assert detail.property("drive") == "D:/"
            analysis = visual_item(w, "fileAnalysisAnalytics")
            assert analysis.property("selection") == scopes[1]["id"]
            assert analysis.property("folder") == "D:/"
            assert analysis_reads[-1]["scope_id"] == scopes[1]["id"]
            assert all(read["action"] == "read" for read in analysis_reads)
            w.resize(1920, 1080)
            w.go("modules", "edgpt", 0)
            QTest.qWait(60)
            assert visual_item(w, "section-location").isVisible()
            assert not any(item == "Beta" for item in visible_text(w.contentItem()))
            click(w, "tab-5")
            QTest.qWait(320)

            def facts():
                return set(visible_text(visual_item(w, "section-collection")))

            assert {
                "2 / 3",
                "66 %",
                "127",
                "UnknownSyntheticEvent",
                "Импорт истории",
                "Время игры",
                "Принято",
                "Journal.test.log",
                "Пик 4,0 событий/с",
            } <= facts(), facts()
            tabs = list(detail.property("tabs").toVariant())
            assert tabs == [
                "Сводка",
                "Корабль",
                "Материалы",
                "Миссии",
                "Сессии",
                "Источники",
                "Справочник",
                "Полёт",
            ]
            frame = QSignalSpy(w.frameSwapped)
            click(w, "tab-6")
            assert frame.count() or frame.wait(2000), "Справочник не отрисован"
            assert detail.property("tab") == 6 and "Личный справочник" in visible_text(w.contentItem())
            click(w, "tab-5")
            assert detail.property("tab") == 5
            w.resize(768, 650)
            QTest.qWait(300)
            section = visual_item(w, "section-collection")
            assert not section.property("wide") and 0 < section.width() < 768
            assert "UnknownSyntheticEvent" in facts()
            p.display(
                dict(
                    modules=[
                        dict(
                            name="edgpt",
                            state="running",
                            collecting=True,
                            collector={
                                "inventory_ready": False,
                                "directory_error": "нет доступа",
                                "error": "нет доступа",
                            },
                        )
                    ]
                )
            )
            QTest.qWait(300)
            assert {
                "Ошибка чтения",
                "Каталог недоступен",
                "нет доступа",
                "Подтверждённых событий пока нет",
            } <= facts(), facts()
            assert "100 %" not in facts() and "0" not in facts()
            p.display(
                dict(
                    modules=[
                        dict(
                            name="edgpt",
                            state="stopped",
                            collecting=False,
                            collector=collector,
                        )
                    ]
                )
            )
            QTest.qWait(300)
            assert {
                "Остановлен",
                "Последние замеры",
                "UnknownSyntheticEvent",
            } <= facts(), facts()
            access_button = text_button(detail, "Инструменты и доступ")
            assert access_button is not None
            access_button.forceActiveFocus()
            QTest.keyClick(w, Qt.Key.Key_Space)
            QTest.qWait(100)
            guidance = visual_item(w, "grant-edgpt_guidance")
            assert guidance.property("currentIndex") == 0
            assert any("автоматически заменит содержимое буфера обмена" in text
                       for text in visible_text(w.contentItem()) if isinstance(text, str))
            for choice in (1, 0, 2, 0):
                click(w, "grant-edgpt_guidance")
                QTest.qWait(90)
                click(w, f"grant-edgpt_guidance-option-{choice}")
                # Release the GIL while the policy worker persists the choice.
                until = time.monotonic() + 0.09
                while p.access_pending and time.monotonic() < until:
                    app.processEvents()
                    time.sleep(.001)
                app.processEvents()
                assert not p.access_pending
                assert guidance.property("currentIndex") == choice
                assert bool(p.access.live["edgpt_guidance"].value) == bool(choice)
                assert bool(p.access.permanent["edgpt_guidance"].value) == (choice == 2)
                p.access.require("edgpt_game")
            with patch.object(p, "request"):
                w.go("modules", "codex", 0)
                QTest.qWait(100)
                page = visual_item(w, "codexPage")
                assert "Модуль выключен" in visible_text(page)
                p.display({"modules": [{"name": "codex", "state": "running"}]})
                p.codexPageReady.emit(
                    {
                        "reason": "codex_login",
                        "auth": "signed_out",
                        "diagnostic": "Требуется вход в ChatGPT",
                        "tasks": [],
                    }
                )
                QTest.qWait(50)
                assert "Требуется вход в ChatGPT" in visible_text(page)
                active, previous_task = uuid4().hex, uuid4().hex
                codex_session = uuid4().hex
                tasks = [
                    {"id": active, "state": "running", "session_id": codex_session},
                    {"id": previous_task, "state": "succeeded", "session_id": codex_session},
                ]
                update = {
                    "ready": True,
                    "active": active,
                    "partial": "Начало ответа",
                    "models": [{"id": "test-provider", "default": True, "efforts": ["high"]}],
                    "limits": {"primary": {"usedPercent": 9, "windowDurationMins": 60}},
                    "limit_buckets": {"other": {"secondary": {"usedPercent": 100}}},
                    "tasks": tasks,
                }
                p.codexPageReady.emit(update)
                QTest.qWait(50)
                assert visual_item(w, "codexOutput").property("text") == "Начало ответа"
                w.resize(1920, 1080)
                QTest.qWait(70)
                assert visible_text(page).count("Сессия " + codex_session[:8]) == 1
                assert "Время сброса не предоставлено" in visible_text(page)
                for profile in ("marvin", "covas"):
                    p.preference("assistant", profile)
                    QTest.qWait(40)
                    assert "Доступно 91%" in visible_text(page), visible_text(page)
                with patch.object(p, "request") as requests:
                    click(w, "codexEffort-1")
                    assert any(call.args[:2] == ("codex_selection", {"model": "", "effort": "high"})
                               for call in requests.call_args_list)
                signal = visual_item(w, "codexActivity")
                p.preference("animations", False)
                assert not signal.property("moving")
                p.preference("animations", True)
                assert signal.property("moving")
                with patch.object(p, "request") as requests:
                    click(w, "codexCancel")
                    assert any(
                        call.args[:2] == ("job_cancel", {"id": active})
                        for call in requests.call_args_list
                    )
                task_button = visual_item(w, "codexTask-" + previous_task)
                task_button.forceActiveFocus()
                QTest.keyClick(w, Qt.Key.Key_Space)
                p.codexTaskReady.emit(
                    {
                        "task_id": previous_task,
                        "state": "succeeded",
                        "result": {"text": "Ранее полученный ответ"},
                    }
                )
                p.codexPageReady.emit(update)
                p.codexTaskReady.emit(
                    {"task_id": active, "state": "running", "partial": "Запоздалый фрагмент"}
                )
                QTest.qWait(50)
                assert visual_item(w, "codexOutput").property("text") == "Ранее полученный ответ"
                assert task_button.hasActiveFocus()
                for width, scale, columns in [
                    (1920, 100, 2),
                    (1920, 150, 2),
                    (780, 125, 1),
                    (600, 150, 1),
                ]:
                    p.preference("scale", scale)
                    w.resize(width, 900)
                    QTest.qWait(70)
                    assert page.property("columns") == columns
                    for name in (
                        "codexHero",
                        "codexOutput",
                        "codexRefresh",
                        "codexModel",
                        "grant-image",
                    ):
                        item = visual_item(w, name)
                        rect = item.mapRectToScene(item.boundingRect())
                        assert rect.left() >= 0 and rect.right() <= width + 1, (name, width, rect)
                p.preference("scale", 100)
                w.resize(1260, 940)
                p.access.module("codex", True)
                p.access.configure({"codex", "image"})
                epoch = p.access.require("codex")
                previous = None
                for allow in (False, True, True):
                    req = dict(id=uuid4().hex, version=1, deadline=time.monotonic()+10,
                               epoch=epoch, grant="image", payload={"recipient": "codex"})
                    test_channel.send_bytes(json.dumps(req).encode())
                    p.dispatch_capture()
                    QTest.qWait(150)
                    assert p.dialog["recipient"] == "codex"
                    assert any("OpenAI Codex" in t for t in visible_text(p.consent.contentItem()))
                    p.resolveCapture(allow)
                    reply = json.loads(test_channel.recv_bytes())
                    if not allow:
                        assert reply["error"] == "permission_denied" and not reply["png"]
                        continue
                    png = base64.b64decode(reply["png"])
                    assert QImage.fromData(png, "PNG").width() == 480
                    code = reply["metadata"]["probe_code"]
                    assert code == p.fixture.property("code")
                    assert previous != (png, code)
                    previous = (png, code)
                    if destination := os.environ.get("MARVIN_TEST_CODEX_PROBE_DIR"):
                        Path(destination, "expected.png").write_bytes(png)
                        Path(destination, "local-meta.json").write_text(json.dumps(reply["metadata"]))
        finally:
            p.close()
            test_channel.close()
            gui_channel.close()


if __name__ == "__main__":
    check()
