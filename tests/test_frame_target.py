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
