import unittest
from unittest.mock import Mock

from frame_target import PanelTarget, owner


class PanelGeneration(unittest.TestCase):
    def test_destroyed_during_client_to_screen_and_reused_handle(self):
        gui, api = Mock(), Mock()
        gui.GetWindowText.return_value = "COVAS"
        api.GetWindowThreadProcessId.return_value = (1, 42)
        ui = Mock(pid=42, create_time=lambda: 123, is_running=lambda: True)
        launcher = Mock(poll=lambda: None)
        info = {}
        target = PanelTarget(ui, 123, launcher, gui, api, info)
        invalid = OSError("ClientToScreen")
        invalid.winerror = 1400
        caption = Mock(side_effect=[invalid, True])
        self.assertIsNone(target.ready([7], "COVAS", caption))
        self.assertEqual(target.ready([8], "COVAS", caption), 8)
        self.assertEqual(info["windows"], [7, dict(lost=7, winerror=1400), 8])
        self.assertEqual(target.require(), 8)
        api.GetWindowThreadProcessId.return_value = (1, -1)
        self.assertIsNone(owner(8, gui, api))
        api.GetWindowThreadProcessId.return_value = (1, 43)
        with self.assertRaises(RuntimeError):
            target.require()
        with self.assertRaises(RuntimeError):
            PanelTarget(ui, 122, launcher, gui, api, {})
        ui.is_running = lambda: False
        with self.assertRaises(RuntimeError):
            target.ready([], "COVAS", caption)

    def test_editor_may_belong_to_venv_child_but_never_another_launcher(self):
        from frame_target import editor_window
        gui, api = Mock(), Mock()
        gui.GetWindowText.return_value = "editor"
        api.GetWindowThreadProcessId.side_effect = lambda h: (1, {7: 55, 8: 42}[h])
        child = Mock(pid=42, is_running=lambda: True)
        launcher = Mock(pid=41, is_running=lambda: True)
        child.children.return_value = []
        launcher.children.return_value = [child]
        self.assertEqual(editor_window([7, 8], "editor", launcher, gui, api), (8, child))
        self.assertEqual(editor_window([8], "editor", child, gui, api), (8, child))
        child.is_running = lambda: False
        self.assertIsNone(editor_window([7, 8], "editor", launcher, gui, api))

    def test_caption_before_first_open_is_not_ready(self):
        import subprocess
        import sys
        import os
        subprocess.run([sys.executable, __file__], check=True,
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"))


if __name__ == "__main__":
    import os
    import tempfile
    from pathlib import Path
    from PySide6.QtWidgets import QApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from marvin.ui import startup_trace
    from frame_target import first_open_complete

    app = QApplication([])
    from marvin.ui.language import install
    engine = QQmlApplicationEngine()
    install("ru", engine)
    engine.loadData(b'''import QtQuick
    Window {
        property bool firstExposure: true
        property bool booting: false
    }''')
    window = engine.rootObjects()[0]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        os.environ["MARVIN_QA_PANEL_TRACE"] = temp
        startup_trace.begin_update()
        startup_trace.observe_window(window)
        pid = os.getpid()
        # WindowsFrame already advertises HTCAPTION when booting is initially false.
        assert not first_open_complete(root, pid, 0)
        window.setProperty("booting", True)
        window.setProperty("firstExposure", False)
        assert not first_open_complete(root, pid, 0)
        window.setProperty("booting", False)
        assert first_open_complete(root, pid, 0)
        assert not first_open_complete(root, pid, 10**20)
        assert not first_open_complete(root, pid + 1, 0)
        startup_trace._events.close()
