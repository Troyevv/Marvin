"""Qt owns focus and presentation. Only an explicit local submit starts a turn."""

import ctypes
import os
import time
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Property, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtQml import QQmlComponent

from .flight_hotkey import chord_keys, parse_hotkey
from .placement import anchor_point


class Shortcut(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.identifier = None
        self.active = ""
        self.pending = None

    def install(self, value):
        modifiers, key, chord = parse_hotkey(value, allow_function=True)
        if os.name != "nt" or self.host.panel.app.platformName() != "windows":
            return "Глобальная клавиша доступна в Windows."
        if self.active == chord:
            return ""
        api = ctypes.windll.user32
        new = 0x4101 if self.identifier != 0x4101 else 0x4102
        if not api.RegisterHotKey(None, new, modifiers | 0x4000, key):
            return f"{chord} занято или зарезервировано Windows. Прежняя клавиша сохранена."
        if self.identifier and not api.UnregisterHotKey(None, self.identifier):
            api.UnregisterHotKey(None, new)
            return "Не удалось заменить сочетание. Прежняя клавиша сохранена."
        self.pending = None
        self.identifier, self.active = new, chord
        return ""

    def nativeEventFilter(self, kind, message):
        if self.identifier and bytes(kind).startswith(b"windows"):
            from ctypes.wintypes import MSG
            event = MSG.from_address(int(message))
            if event.message == 0x312 and event.wParam == self.identifier:
                modifiers, key, _ = parse_hotkey(self.active, allow_function=True)
                if (event.lParam & 15, (event.lParam >> 16) & 65535) != (modifiers, key):
                    return True, 0
                panel = self.host.panel
                if panel.flightHotkeyCapturing:
                    panel.captureRegisteredFlightHotkey(self.active)
                elif panel.media_host.capturing:
                    panel.media_host.assign(panel.media_host.capturing, self.active)
                elif self.pending is None:
                    # Windows can send modifier DOWN to the game before WM_HOTKEY.
                    # Let it receive the matching UP before moving focus to Qt.
                    import win32gui
                    self.pending = (win32gui.GetForegroundWindow(), chord_keys(modifiers, key), time.monotonic() + 2)
                    QTimer.singleShot(0, self.host, self.released)
                return True, 0
        return False, 0

    def released(self):
        if self.pending is None:
            return
        import win32gui
        from .flight_windows import FlightNative
        hwnd, keys, deadline = self.pending
        if hwnd != win32gui.GetForegroundWindow() or time.monotonic() >= deadline:
            self.pending = None
        elif FlightNative.down(keys):
            QTimer.singleShot(16, self.host, self.released)
        else:
            self.pending = None
            self.host.toggle()

    def close(self):
        self.pending = None
        if self.identifier:
            ctypes.windll.user32.UnregisterHotKey(None, self.identifier)
            self.identifier = None


class AssistantHost(QObject):
    changed = Signal()
    settingsChanged = Signal()

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.shortcut = Shortcut(self)
        self.error = self.shortcut.install(panel.prefs.gameAssistantKey)
        panel.app.installNativeEventFilter(self.shortcut)
        self.composer = self.card = None
        self.state = dict(windows=[], index=-1, reasons={}, draft="", route=panel.prefs.gameAssistantRoute,
                          stage="", conversation=False)
        self.reasons = {}
        self.opening = self.running = self.hidden = self.cancelling = False
        self.submitted = False
        self.origin = None
        self.last = None
        self.closing = False
        panel.preferencesChanged.connect(self.reposition)

    view = Property("QVariantMap", lambda s: s.state, notify=changed)
    answer = Property("QVariantMap", lambda s: s.last or {}, notify=changed)
    availability = Property("QVariantMap", lambda s: s.reasons, notify=settingsChanged)
    shortcutError = Property(str, lambda s: s.error, notify=settingsChanged)

    def install_shortcut(self, value):
        self.error = self.shortcut.install(value)
        self.settingsChanged.emit()
        return not self.error

    def request(self, action, callback, **fields):
        self.panel.request("game_assistant", dict(action=action, **fields), callback,
                           key="assistant-" + action + fields.get("generation", ""), trusted=True)

    @Slot()
    def refresh(self):
        def received(value):
            self.reasons = value
            self.settingsChanged.emit()
        self.request("availability", received)

    def create(self):
        if self.composer:
            return
        self.component = component = QQmlComponent(self.panel.engine, QUrl.fromLocalFile(
            str(Path(__file__).with_name("qml") / "GameAssistant.qml")))
        if component.isError():
            raise RuntimeError(component.errorString())
        self.composer, self.card = [component.createWithInitialProperties({"editing": editing})
                                   for editing in (True, False)]

        self.card.heightChanged.connect(self.move_card)

    def area(self):
        if self.origin and self.origin.screen in self.panel.app.screens():
            return self.origin.area
        return self.panel.app.primaryScreen().availableGeometry()

    def card_area(self):
        area = self.area()
        edge = min(42, max(8, round(area.width() * .03)), area.height() // 10)
        return area.adjusted(edge, edge, -edge, -edge)

    def move_card(self):
        self.card.setPosition(anchor_point(self.card_area(), self.card.size(), self.panel.prefs.gameAssistantAnchor))

    def position(self, surface):
        area = self.area()
        if self.origin and self.origin.screen in self.panel.app.screens():
            surface.setScreen(self.origin.screen)
        if surface is self.card:
            area = self.card_area()
            scale = self.panel.prefs.gameAssistantScale / 100
            surface.setWidth(min(round(407 * scale), area.width()))
            surface.setProperty("availableHeight", min(area.height(), max(210, round(area.height()*.48))))
            self.move_card()
        else:
            surface.setWidth(min(664, area.width() - 24))
            surface.setProperty("availableHeight", area.height()-12)
            surface.setPosition(area.x() + (area.width()-surface.width())//2,
                                area.y() + max(6, area.height()-surface.height()-round(area.height()*.13)))

    def reposition(self):
        if self.card and self.card.isVisible():
            self.position(self.card)

    @Slot()
    def toggle(self):
        if self.running:
            self.cancel()
        elif self.opening or self.closing:
            return
        elif self.composer and self.composer.isVisible():
            self.hide()
        elif self.card and self.card.isVisible():
            self.open(True)
        elif self.last and not self.state["draft"] and (
                not self.origin or self.native.foreground() == self.origin.hwnd and self.native.same_process(self.origin)):
            self.show_card()
        else:
            self.open(bool(self.state["draft"] and self.target()))

    @Slot(bool)
    def open(self, follow):
        if self.opening or self.running or self.closing:
            return
        self.opening = True
        if self.shortcut.identifier:
            from .flight_windows import NativeDesktop
            self.native = NativeDesktop(self.panel.app)
            self.origin = self.native.game(any_process=True)
        self.create()
        self.card.hide()
        previous = self.target()
        def received(data):
            self.opening = False
            if self.origin and (self.native.foreground() != self.origin.hwnd
                                or not self.native.same_process(self.origin)):
                return  # Do not activate over an application selected during the IPC round trip.
            choices = [w for w in data.get("windows", []) if not self.panel.desktop_filter
                       or w["id"] == self.panel.desktop_filter]
            index = next((i for i, w in enumerate(choices) if follow and w["id"] == previous),
                         -1 if follow or not choices or not choices[0]["active"] else 0)
            same = index >= 0 and choices[index]["id"] == previous
            if not follow:
                self.last = None
                self.state.update(draft="" if not same else self.state["draft"],
                                  route=self.panel.prefs.gameAssistantRoute)
            elif not same:
                self.last = None
            self.state.update(data, windows=choices, index=index, stage="edit", done=False,
                              conversation=same and data.get("conversation", False),
                              warning=data.get("error", ""))
            self.changed.emit()
            self.composer.setFlag(Qt.WindowType.WindowTransparentForInput, False)
            self.position(self.composer)
            self.composer.show()
            self.composer.requestActivate()
            self.composer.editQuestion()
        self.request("open", received)

    def target(self):
        i = self.state["index"]
        return self.state["windows"][i]["id"] if i >= 0 else None

    @Slot()
    def reset(self):
        self.last = None
        self.state["conversation"] = False
        self.changed.emit()
        if self.state.get("generation"):
            self.request("reset", None, generation=self.state["generation"])

    @Slot(int, str)
    def select(self, index, route):
        if self.running:
            return
        if index != self.state["index"] or route != self.state["route"]:
            self.state.update(index=index, route=route)
            self.reset()

    @Slot(str)
    def draft(self, text):
        self.state["draft"] = text

    def dismiss_input(self):
        # Release keyboard and pointer before the first exit frame. No nested event loop.
        self.closing = True
        if self.origin:
            self.native.restore(self.origin, self.composer, any_process=True)
        self.composer.setFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.composer.dismiss()

    @Slot()
    def hide(self):
        self.hidden = True
        if self.composer.isVisible() and not self.closing:
            self.dismiss_input()
        if self.card.isVisible():
            self.card.dismiss()

    @Slot()
    def dismissed(self):
        self.closing = False
        if self.running and not self.submitted:
            QTimer.singleShot(0, self.after_hide)

    @Slot(str)
    def submit(self, text):
        text = text.strip()
        route = self.state["route"]
        if (self.running or self.closing or not self.composer.isVisible() or not text or not self.target()
                or self.state["reasons"].get(route) or route == "dot" and len(text) > 500):
            return
        if self.panel.desktop_filter and self.panel.desktop_filter != self.target():
            self.state["warning"] = "Desktop разрешает захват другого окна. Откройте строку заново."
            self.changed.emit()
            return
        self.running = True
        self.state.update(draft=text, question=text, stage="capture", done=False, sent=False,
                          text="", details="", contextNote="", rich=None, richOnly=False, stamp="", revision=0)
        self.last = None
        self.hidden = self.cancelling = self.submitted = False
        self.changed.emit()
        self.dismiss_input()

    def after_hide(self):
        if self.composer.isVisible() or self.card.isVisible() or self.cancelling:
            self.update_turn(dict(stage="cancelled", done=True, text="Кадр не отправлен."))
            return
        self.request("submit", self.started, route=self.state["route"], window_id=self.target(),
                     question=self.state["question"], generation=self.state["generation"])

    def started(self, data):
        self.submitted = True
        self.update_turn(data)
        if self.running and self.cancelling:
            self.stop_turn()

    def show_card(self):
        self.position(self.card)
        self.card.show()

    def update_turn(self, data):
        if not self.running or data.get("generation", self.state["generation"]) != self.state["generation"]:
            return
        if "error" in data:
            data = dict(stage="error", done=True, text=data["error"])
        if data.get("revision", 0) < self.state["revision"] and not data.get("done"):
            return
        self.state.update(data)
        self.running = not data.get("done")
        if data.get("stage") == "done":
            self.state.update(draft="", conversation=True)
        # Sol may have actual answer text before completion. Transport stages are silent.
        if not self.running or (data.get("stage") == "stream" and data.get("text", "").strip()):
            self.last = {key: self.state.get(key) for key in (
                "generation", "stage", "text", "rich", "richOnly", "route", "question",
                "details", "contextNote", "sent", "stamp", "done")}
            self.last["window"] = self.state["windows"][self.state["index"]]["name"]
            self.changed.emit()
            if not self.hidden and not self.card.isVisible():
                self.show_card()
        if self.running:
            QTimer.singleShot(16 if data.get("stage") == "stream" else 0, self.watch)

    def watch(self):
        if self.running:
            self.request("watch", self.update_turn, generation=self.state["generation"],
                         revision=self.state["revision"])

    @Slot()
    def cancel(self):
        if not self.running or self.cancelling:
            return
        self.cancelling = True
        if self.submitted:
            self.stop_turn()

    def stop_turn(self):
        # The outstanding watch receives the terminal revision, even on cancellation.
        self.request("cancel", None, generation=self.state["generation"])

    def close(self):
        self.panel.app.removeNativeEventFilter(self.shortcut)
        self.shortcut.close()
        if self.composer:
            self.running = False
            if self.origin and self.composer.isVisible():
                self.native.restore(self.origin, self.composer, any_process=True)
            self.composer.hide()
            self.card.hide()
            self.composer.deleteLater()
            self.card.deleteLater()
