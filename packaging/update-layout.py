"""Render the installed offer in production QML at review sizes beyond the CI monitor."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtGui import QFont, QFontDatabase, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def capture():
    application = QApplication([])
    if os.name == "nt":
        # Qt's offscreen backend does not enumerate the native Windows font
        # collection. Use the same installed font as the real desktop panel.
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        for filename in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            assert QFontDatabase.addApplicationFont(str(fonts / filename)) >= 0
        assert QRawFont.fromFont(QFont("Segoe UI")).supportsCharacter(ord("Ж"))
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    updates = json.loads((evidence / "offer.json").read_bytes())
    with tempfile.TemporaryDirectory() as directory, patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
        panel.timer.stop()
        window = panel.window
        try:
            window.setMaximumWidth(8192)
            window.setMaximumHeight(8192)
            window.finishStartup()
            panel.snapshot["updates"] = updates
            panel.changed.emit()
            window.go("settings", "", 4)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                window.resize(1920, 1080)
                QTest.qWait(400)
                image = window.grabWindow()
                assert (image.width(), image.height()) == (1920, 1080)
                assert image.save(str(evidence / (theme + "-1920x1080.png")))
        finally:
            panel.close()


if __name__ == "__main__":
    capture()
