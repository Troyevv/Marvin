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
                        dict(name="edgpt", state="running"),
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
            w.go("modules", "edgpt", 0)
            QTest.qWait(60)
            assert visual_item(w, "section-location").isVisible()
            assert not any(item == "Beta" for item in visible_text(w.contentItem()))
        finally:
            p.close()


if __name__ == "__main__":
    check()
