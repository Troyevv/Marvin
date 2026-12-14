"""Session-local Windows emergency shortcut, independent of the tunnel."""

from marvin.ui.language import qt_tr

import ctypes
import os
from PySide6.QtCore import QAbstractNativeEventFilter


class EmergencyKey(QAbstractNativeEventFilter):
    identifier = 0x4104

    def __init__(self, stop):
        super().__init__()
        self.stop = stop
        self.active = False

    def install(self, name):
        if os.name != "nt":
            return qt_tr("ui.hotkey", "Global shortcut requires Windows.")
        self.close()
        key = 0x13 if name.endswith("Pause") else 0x7B
        self.active = bool(
            ctypes.windll.user32.RegisterHotKey(None, self.identifier, 0x4003, key)
        )
        return "" if self.active else qt_tr("ui.hotkey", "Shortcut in use. Choose another.")

    def close(self):
        if self.active:
            ctypes.windll.user32.UnregisterHotKey(None, self.identifier)
            self.active = False

    def nativeEventFilter(self, event_type, message):
        if os.name == "nt" and bytes(event_type).startswith(b"windows"):
            from ctypes.wintypes import MSG

            event = MSG.from_address(int(message))
            if event.message == 0x0312 and event.wParam == self.identifier:
                self.stop()
                return True, 0
        return False, 0
