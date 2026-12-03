"""A real search, tab switch and filter must change the rows a user sees."""

import os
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
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import visual_item, click
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        p = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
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
            p.display(
                dict(
                    modules=[
                        dict(
                            name="system",
                            state="running",
                            sections={
                                "events": {
                                    "rows": [
                                        ["12:30", "Ошибка", "Alpha", "First"],
                                        ["14:04", "Информация", "Beta", "Second"],
                                    ]
                                }
                            },
                        ),
                        dict(
                            name="edgpt",
                            state="running",
                            collecting=True,
                            collector=collector,
                        ),
                    ]
                )
            )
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

            assert "Alpha" in visible_text(section) and "Beta" in visible_text(section)
            click(w, "levelFilter")
            QTest.qWait(70)
            click(w, "levelFilter-option-1")
            QTest.qWait(60)
            assert "Alpha" in visible_text(section) and "Beta" not in visible_text(
                section
            )
            click(w, "levelFilter")
            QTest.qWait(70)
            click(w, "levelFilter-option-0")
            click(w, "filter-events")
            QTest.keyClick(w, Qt.Key.Key_B)
            QTest.keyClick(w, Qt.Key.Key_E)
            QTest.qWait(60)
            assert "Beta" in visible_text(section) and "Alpha" not in visible_text(
                section
            )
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
            w.resize(1920, 1080)
            w.go("modules", "edgpt", 0)
            QTest.qWait(60)
            assert visual_item(w, "section-location").isVisible()
            assert not any(item == "Beta" for item in visible_text(w.contentItem()))
            click(w, "tab-5")
            QTest.qWait(70)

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
            ]
            click(w, "tab-6")
            click(w, "tab-5")
            w.resize(768, 650)
            QTest.qWait(100)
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
            QTest.qWait(60)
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
            QTest.qWait(60)
            assert {
                "Остановлен",
                "Последние замеры",
                "UnknownSyntheticEvent",
            } <= facts(), facts()
        finally:
            p.close()


if __name__ == "__main__":
    check()
