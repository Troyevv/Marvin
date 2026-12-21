"""Core-owned passive HUD and focusable Command over one presentation model."""

import os
import time

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Slot
from PySide6.QtGui import QCursor, QPolygon, QRegion
from PySide6.QtQuick import QQuickWindow

from .flight_hotkey import DEFAULT_HOTKEY, normalize_hotkey
from .placement import notification_point


class FlightHost(QObject):
    def __init__(self, panel, desktop=None):
        super().__init__(panel)
        self.panel, self.state = panel, panel.flight
        self.hud = panel.window.findChild(QQuickWindow, "flightHudWindow")
        self.field = panel.window.findChild(QQuickWindow, "terminalHudWindow")
        self.command = panel.window.findChild(QQuickWindow, "flightCommandWindow")
        self.desktop, self.native = desktop, None
        self.target = None
        self.opened_from_game = False
        self._syncing = False
        self._layout_pending = False
        self.last_view = self.last_ui = None
        self.close_intent = None
        self.hotkey_error = self.active_hotkey = ""
        self.hotkey_value = DEFAULT_HOTKEY
        self._settings_hotkey = None
        if desktop is None and os.name == "nt" and panel.app.platformName() == "windows":
            from .flight_windows import NativeDesktop, FlightNative
            self.desktop = NativeDesktop(panel.app)
            self.native = FlightNative(self)
        for window in (self.hud, self.command, self.field):
            window.widthChanged.connect(self.schedule_layout)
            window.heightChanged.connect(self.schedule_layout)
            window.screenChanged.connect(self.schedule_layout)
        self.prepared_key = ""
        self.field.afterAnimating.connect(panel.terminal.prepare_frame)
        self.field.frameSwapped.connect(panel.terminal.frame)
        self.hud.afterAnimating.connect(self.prepare_hud_frame)
        self.hud.frameSwapped.connect(self.hud_frame)
        panel.preferencesChanged.connect(self.sync)
        panel.overlay.visibleChanged.connect(self.sync)
        panel.notification.visibleChanged.connect(self.sync)

    @Slot()
    def prepare_hud_frame(self):
        # A queued swap of the previous scene cannot confirm its replacement.
        self.prepared_key = self.hud.property("recordKey") if self.hud.property("exposure") > 0 else ""

    @Slot()
    def hud_frame(self):
        if (self.state.transients and self.hud.isVisible() and self.hud.isExposed()
                and not self.hud.property("retiring") and self.hud.property("exposure") > 0):
            self.state.presented(self.prepared_key)

    def schedule_layout(self, *_):
        # Size signals can fire inside a QML width/height binding evaluation.
        # Let that evaluation finish before reading and positioning its window.
        if not self._layout_pending and not self.panel.closed:
            self._layout_pending = True
            QTimer.singleShot(0, self.apply_layout)

    def apply_layout(self):
        self._layout_pending = False
        self.sync()

    def try_hotkey(self, value):
        previous_error, previous_active = self.hotkey_error, self.active_hotkey
        try:
            canonical = normalize_hotkey(value)
        except ValueError as exc:
            self.hotkey_error = str(exc)
        else:
            self.hotkey_error = self.native.configure_hotkey(canonical) if self.native else "Горячая клавиша Command доступна в Windows."
            if self.native:
                self.active_hotkey = self.native.active_hotkey
            if not self.hotkey_error:
                self.hotkey_value = canonical
        for changed, name in ((previous_error != self.hotkey_error, "flightHotkeyErrorChanged"),
                              (previous_active != self.active_hotkey, "flightHotkeyActiveChanged")):
            signal = getattr(self.panel, name, None)
            if changed and signal is not None:
                signal.emit()
        return not self.hotkey_error

    def publish(self):
        view, ui = self.state.view(), dict(self.state.ui)
        if view != self.last_view:
            self.last_view = view
            self.panel.flightChanged.emit()
        if ui != self.last_ui:
            self.last_ui = ui
            self.panel.flightUiChanged.emit()

    def update(self):
        self.state.stale(time.monotonic())
        if self.opened_from_game and self.state.ui["mode"] != "command":
            self._hide()
        self.publish()
        self.sync()

    def enabled(self):
        module = next((m for m in self.panel.snapshot.get("modules", ()) if m.get("name") == "edgpt"), None)
        return self.panel.prefs.gameplayEnabled and (module is None or module.get("collecting"))

    def _hide(self, *, command=True):
        self.close_intent = None
        self.state.confirm_on_close = False
        self.state.science_pending = False
        if self.native:
            self.native.cancel_context()
        self.hud.hide()
        self.field.hide()
        if command:
            if (self.native and self.command.isVisible()
                    and self.desktop.foreground() == int(self.command.winId()) and self.native.owns_input()):
                # Revocation cancels navigation/handoff intent, but never turns
                # an already window-owned press into a release in the game.
                self.close_intent = (None, None, None, False)
                self.native.request_close()
                return
            self.command.hide()
            self.state.ui["mode"] = "hud"
            self.opened_from_game = False
            self.publish()

    def can_open(self):
        p = self.panel.prefs
        if not self.enabled() or p.gameplayQuiet or p.dnd or not self.state.view().get("active") or not self.desktop:
            return False
        game = self.desktop.game()
        if not game or (self.target is not None and game.identity != self.target.identity):
            return False
        self.target = game
        return True

    def toggle_context(self):
        if self.panel.closed or not self.desktop:
            return None
        foreground = self.desktop.foreground()
        if self.command.isVisible() and foreground == int(self.command.winId()):
            return "command", foreground, self.state.scope
        p = self.panel.prefs
        if not self.enabled() or p.gameplayQuiet or p.dnd or not self.state.view().get("active"):
            return None
        game = self.desktop.game(foreground)
        return ("game", game.identity, self.state.scope) if game else None

    def toggle(self, *, expected=None):
        context = self.toggle_context()
        if context is None or (expected is not None and context != expected):
            return False
        if context[0] == "command":
            self.close_command(keyboard=True)
            return True
        game = self.desktop.game(context[1][0])
        if game is None or game.identity != context[1]:
            return False
        if self.opened_from_game and self.command.isVisible() and self.target.identity == game.identity:
            # After passive restoration the game still owns the foreground and
            # the completed chord. There is no Command input to hand back.
            self._hide()
            self.sync()
            return True
        self.target = game
        return self.open(from_game=True)

    def open(self, *, section=None, from_game=False):
        if from_game and not self.can_open():
            return False
        self.close_intent = None
        if self.native:
            self.native.cancel_context()
        if section:
            self.state.select_section(section)
        # General Command access preserves the user's section and reading state.
        self.opened_from_game = from_game
        self.state.suppress("command")
        self.state.ui["mode"] = "command"
        self.publish()
        self.layout(command=True)
        self.command.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self.field.hide()
        self.command.show()
        self.command.raise_()
        self.command.requestActivate()
        self.hud.hide()
        return True

    def close_command(self, *, keyboard=False, on_closed=None):
        if not self.command.isVisible():
            return
        self.close_intent = (self.state.target(), self.target.identity if self.opened_from_game and self.target else None, on_closed, True)
        if self.native:
            self.native.request_close(keyboard=keyboard)
        else:
            self.complete_close()

    def complete_close(self):
        intent, self.close_intent = self.close_intent, None
        if intent is None or not self.command.isVisible():
            return
        target = self.desktop.game(self.target.hwnd) if intent[1] and self.desktop and self.target else None
        if intent[1] and (target is None or target.identity != intent[1]):
            self._hide()
            return
        continuation = (intent[0] == self.state.target() and self.enabled()
                        and (self.desktop is None or self.desktop.foreground() == int(self.command.winId())))
        if intent[3] and self.opened_from_game and self.desktop:
            self.desktop.restore(self.target, self.command)
        if intent[3] and self.opened_from_game:
            self.state.return_to_game(self.panel.prefs.gameplaySeconds)
        self.command.hide()
        self.opened_from_game = False
        self.state.ui["mode"] = "hud"
        self.publish()
        self.sync()
        if continuation and intent[2] is not None and not self.panel.closed:
            intent[2]()

    def sync(self, *_):
        if self._syncing or self.panel.closed:
            return
        self._syncing = True
        try:
            value = getattr(self.panel.prefs, "gameplayHotkey", DEFAULT_HOTKEY)
            if value != self._settings_hotkey:
                self._settings_hotkey = value
                self.try_hotkey(value)
            p = self.panel.prefs
            categories = p.gameplayCategories if self.enabled() and not p.gameplayQuiet and not p.dnd else ()
            self.state.restrict(categories)
            if self.command.isVisible() or self.opened_from_game:
                self.state.suppress("command")
            if not self.enabled():
                self._hide()
                return
            if self.command.isVisible() and not self.opened_from_game:
                self.layout(command=True)
                return
            if not self.desktop:
                self.state.suppress("desktop")
                self.state.navigation_until = self.state.guide_until = 0
                self._hide(command=self.opened_from_game)
                return
            foreground = self.desktop.foreground()
            if self.opened_from_game and foreground != int(self.command.winId()):
                if not self.state.view().get("active"):
                    self._hide()
                    return
                if foreground != self.target.hwnd:
                    if not self.desktop.same_process(self.target):
                        self._hide()
                        return
                    # Suspend the same reading session. Cancel pending input
                    # without ever restoring focus over another application.
                    if self.command.isVisible():
                        if self.close_intent:
                            self._hide()
                            return
                        if self.native:
                            self.native.cancel_context()
                        self.command.hide()
                    return
                game = self.desktop.game(foreground)
                if not game or game.identity != self.target.identity:
                    self._hide()
                    return
                self.target = game
                self.layout(command=True)
                if not self.command.isVisible():
                    self.command.setProperty("_q_showWithoutActivating", True)
                    self.command.show()
                    self.command.setProperty("_q_showWithoutActivating", False)
                return
            if self.command.isVisible() and foreground == int(self.command.winId()):
                target = self.desktop.game(self.target.hwnd) if self.target else None
                if target and target.identity == self.target.identity and self.state.view().get("active"):
                    self.target = target
                    self.layout(command=True)
                    return
                self._hide()
                return
            game = self.desktop.game()
            view = self.state.view()
            waiting = self.panel.terminal.packet and self.state.connected and view.get("reason") == "source_unavailable"
            if not game or not (view.get("active") or waiting) or p.gameplayQuiet or p.dnd:
                if not game:
                    self.state.suppress("foreground")
                    self.state.navigation_until = self.state.guide_until = 0
                self._hide()
                return
            if self.command.isVisible():
                self._hide()
            if self.target and game.identity != self.target.identity:
                self.state.suppress("window")
                self.state.navigation_until = self.state.guide_until = 0
            self.target = game
            self.publish()
            if self.panel.terminal.packet and p.exoEnabled and "exploration" in categories:
                self.layout_field(game)
                # Keep the instrument persistent. Warnings and navigation still
                # compete for the existing contextual HUD, never a second dial.
                primary = self.last_view.get("primary")
                if not primary or primary.get("sample") or primary.get("science") or primary.get("category") == "assistant":
                    self.hud.hide()
                    return
            else:
                self.field.hide()
            if not self.last_view.get("primary"):
                if self.hud.isVisible():
                    self.hud.setProperty("retiring", True)
                return
            self.hud.setProperty("retiring", False)
            if self.layout():
                self.hud.show()
            else:
                self.state.suppress("layout")
        finally:
            self._syncing = False

    def layout_field(self, game):
        window = self.field
        screen = game.screen
        area = game.area.intersected(screen.availableGeometry())
        if area.width() < 228 or area.height() < 165:
            window.hide()
            return
        if window.screen() != screen:
            window.setScreen(screen)
        scale = self.panel.prefs.exoScale / 100
        width = 392 if area.width() >= 392*scale+36 else 320
        window.setProperty("availableWidth", width)
        window.setProperty("limitScale", min((area.width()-36)/width, (area.height()-40)/220))
        corner = self.panel.prefs.exoCorner
        x = area.width()-18-window.width() if corner & 1 else 18
        y = area.height()-18-window.height() if corner & 2 else 22
        point = area.topLeft()+QPoint(x,y)
        if window.position() != point:
            window.setPosition(point)
        if not window.isVisible():
            window.setProperty("_q_showWithoutActivating", True)
            window.show()

    def layout(self, *, command=False):
        p = self.panel.prefs
        screen = self.target.screen if self.target and (self.opened_from_game or not command) else self.panel.popup_screen(self.panel.active_display)
        if screen is None:
            return False
        base = self.target.area if self.target and (self.opened_from_game or not command) else screen.availableGeometry()
        inset = min(p.offset, max(0, base.width() // 12), max(0, base.height() // 12))
        area = base.adjusted(inset, inset, -inset, -inset)
        anchor = p.anchor if p.gameplayInherit else p.gameplayAnchor
        scale = p.scale / 100.0
        for window in (self.hud, self.command):
            if window.screen() != screen:
                window.setScreen(screen)
            window.setProperty("contentScale", scale)
        if command:
            # NativeDesktop has already converted the game client to Qt DIPs.
            # HUD anchor, notification offsets and DPR do not enter this layout.
            width = min(base.width(), max(914, round(base.width() * .86)))
            height = min(base.height(), max(600, round(base.height() * .82)))
            self.command.setProperty("availableWidth", width)
            self.command.setProperty("availableHeight", height)
            point = base.topLeft() + QPoint((base.width() - width) // 2, (base.height() - height) // 2)
            if self.command.position() != point:
                self.command.setPosition(point)
            self.mask(self.command, 22 * scale)
            return True
        width = min(area.width(), max(round(320 * scale), min(round(576 * scale), round(base.width() * .29))))
        self.hud.setProperty("availableWidth", width)
        self.hud.setProperty("availableHeight", area.height())
        if width < round(320 * scale) or self.hud.property("requiredHeight") > area.height():
            self.hud.hide()
            return False
        occupied = self.panel.overlay.geometry() if self.panel.overlay.isVisible() and self.panel.overlay.screen() == screen else None
        point = notification_point(area, self.hud.size(), anchor, occupied)
        if self.field.isVisible() and QRect(point, self.hud.size()).intersects(self.field.geometry()):
            point = notification_point(area, self.hud.size(), anchor, self.field.geometry())
            if QRect(point, self.hud.size()).intersects(self.field.geometry()):
                self.hud.hide()
                return False
        if occupied is not None and QRect(point, self.hud.size()).intersects(occupied):
            self.hud.hide()
            return False
        self.hud.setPosition(point)
        self.mask(self.hud, 15 * scale)
        return True

    @staticmethod
    def mask(window, cut):
        w, h, c = window.width(), window.height(), round(cut)
        polygon = QPolygon([QPoint(c, 0), QPoint(w - c, 0), QPoint(w, c), QPoint(w, h - c),
                            QPoint(w - c, h), QPoint(c, h), QPoint(0, h - c), QPoint(0, c)])
        region = QRegion(polygon)
        if window.mask() != region:
            window.setMask(region)

    def close(self):
        self._hide()
        if self.native:
            self.native.close()
