"""Qt owns focus and presentation. Only an explicit local submit starts a turn."""

import ctypes
import os
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Property, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtQml import QQmlComponent

from .flight_hotkey import parse_hotkey


class Shortcut(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.identifier = None
        self.active = ""

    def install(self, value):
        modifiers, key, chord = parse_hotkey(value)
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
        self.identifier, self.active = new, chord
        return ""

    def nativeEventFilter(self, kind, message):
        if self.identifier and bytes(kind).startswith(b"windows"):
            from ctypes.wintypes import MSG
            event = MSG.from_address(int(message))
            if event.message == 0x312 and event.wParam == self.identifier:
                QTimer.singleShot(0, self.host.toggle)
                return True, 0
        return False, 0

    def close(self):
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

    view = Property("QVariantMap", lambda s: s.state, notify=changed)
    availability = Property("QVariantMap", lambda s: s.reasons, notify=settingsChanged)
    shortcutError = Property(str, lambda s: s.error, notify=settingsChanged)

    @Slot(int, int)
    def record(self, key, modifiers):
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return
        try:
            chord = QKeySequence(key | modifiers).toString(QKeySequence.SequenceFormat.PortableText)
            self.error = self.shortcut.install(chord)
            if not self.error:
                self.panel.preference("gameAssistantKey", self.shortcut.active)
        except ValueError as exc:
            self.error = str(exc)
        self.settingsChanged.emit()

    def request(self, action, callback, **fields):
        self.panel.request("game_assistant", dict(action=action, **fields), callback,
                           key="assistant-" + action, trusted=True)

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

    def position(self, surface):
        area = self.panel.app.primaryScreen().availableGeometry()
        if self.origin:
            area = self.origin.area
            surface.setScreen(self.origin.screen)
        margin = 8 if area.width() <= 520 else 17
        surface.setWidth(min(600, area.width() - 2*margin))
        surface.setProperty("availableHeight", max(180, area.height() - 2*margin))
        surface.setPosition(area.x() + margin, area.y() + margin)

    @Slot()
    def toggle(self):
        if self.running:
            if self.state["stage"] == "capture":
                self.cancel()
            else:
                self.hidden = False
                self.show_card()
        elif self.composer and self.composer.isVisible():
            self.hide()
        else:
            self.open(False)

    @Slot(bool)
    def open(self, follow):
        if self.opening or self.running:
            return
        self.opening = True
        self.create()
        self.card.hide()
        if self.shortcut.identifier:
            from .flight_windows import NativeDesktop
            self.native = NativeDesktop(self.panel.app)
            self.origin = self.native.game(any_process=True)
        previous = self.target()
        def received(data):
            self.opening = False
            choices = [w for w in data.get("windows", []) if not self.panel.desktop_filter
                       or w["id"] == self.panel.desktop_filter]
            index = next((i for i, w in enumerate(choices) if follow and w["id"] == previous),
                         -1 if follow or not choices or not choices[0]["active"] else 0)
            same = index >= 0 and choices[index]["id"] == previous
            if not same and not follow:
                self.state.update(draft="", route=self.panel.prefs.gameAssistantRoute)
            self.state.update(data, windows=choices, index=index, stage="edit",
                              conversation=same and data.get("conversation", False),
                              warning=data.get("error", ""))
            self.changed.emit()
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

    @Slot()
    def hide(self):
        self.hidden = True
        if self.origin and self.composer.isVisible():
            self.native.restore(self.origin, self.composer, any_process=True)
        self.composer.hide()
        self.card.hide()

    @Slot(str)
    def submit(self, text):
        text = text.strip()
        route = self.state["route"]
        if (self.running or not self.composer.isVisible() or not text or not self.target()
                or self.state["reasons"].get(route) or route == "dot" and len(text) > 500):
            return
        if self.panel.desktop_filter and self.panel.desktop_filter != self.target():
            self.state["warning"] = "Desktop разрешает захват другого окна. Откройте строку заново."
            self.changed.emit()
            return
        self.running = True
        self.state.update(draft=text, question=text, stage="capture", done=False, sent=False,
                          text="", details="", stamp="", revision=0)
        self.hide()
        self.hidden = self.cancelling = self.submitted = False
        self.changed.emit()
        QTimer.singleShot(0, self.after_hide)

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
            self.cancel()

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
        self.changed.emit()
        if not self.hidden and self.state["stage"] != "capture" and not self.card.isVisible():
            self.show_card()
        if self.running:
            QTimer.singleShot(16 if data.get("stage") == "stream" else 0, self.watch)

    def watch(self):
        if self.running:
            self.request("watch", self.update_turn, generation=self.state["generation"],
                         revision=self.state["revision"])

    @Slot()
    def cancel(self):
        self.cancelling = True
        if self.running and self.submitted:
            self.request("cancel", self.update_turn, generation=self.state["generation"])

    def close(self):
        self.panel.app.removeNativeEventFilter(self.shortcut)
        self.shortcut.close()
        if self.composer:
            self.hide()
            self.composer.deleteLater()
            self.card.deleteLater()
