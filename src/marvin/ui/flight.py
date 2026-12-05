"""Core-owned native windows hosting one EDGPT presentation model."""

import os
import time

from PySide6.QtCore import QObject, QPoint, QRect, QSize
from PySide6.QtGui import QPolygon, QRegion
from PySide6.QtQuick import QQuickWindow

from .placement import anchor_point, notification_point


class FlightHost(QObject):
    def __init__(self, panel, desktop=None):
        super().__init__(panel)
        self.panel = panel
        self.state = panel.flight
        self.hud = panel.window.findChild(QQuickWindow, "flightHudWindow")
        self.entry = panel.window.findChild(QQuickWindow, "flightEntryWindow")
        self.command = panel.window.findChild(QQuickWindow, "flightCommandWindow")
        self.desktop = desktop
        self.native = None
        self.target = None
        self.opened_from_game = False
        self._syncing = False
        self.last_view = None
        self.last_ui = None
        self.layout_key = None
        self.hud_allowed = False
        self.close_intent = None
        if desktop is None and os.name == "nt" and panel.app.platformName() == "windows":
            from .flight_windows import NativeDesktop, FlightNative
            self.desktop = NativeDesktop(panel.app)
            self.native = FlightNative(self)
        for window in (self.hud, self.entry, self.command):
            window.widthChanged.connect(self.sync)
            window.heightChanged.connect(self.sync)
            window.screenChanged.connect(self.sync)
        panel.preferencesChanged.connect(self.sync)
        panel.overlay.visibleChanged.connect(self.sync)
        panel.notification.visibleChanged.connect(self.sync)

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
        self.state.navigation_enabled = "navigation" in self.panel.prefs.gameplayCategories
        if self.command.isVisible() and self.state.ui["mode"] != "command":
            self._hide()
        self.publish()
        self.sync()

    def hide_entry(self):
        if self.native:
            self.native.hide_entry()
        else:
            self.entry.hide()

    def _hide(self, *, command=True, preserve_close=False):
        self.close_intent = None
        if self.native:
            self.native.cancel_close()
        self.cancel(context=True, preserve_close=preserve_close)
        self.hud.hide()
        self.hide_entry()
        if command:
            self.command.hide()
            self.state.ui["mode"] = "hud"
            self.opened_from_game = False
            self.publish()

    def can_open(self):
        if not self.entry.isVisible() or not self.state.view().get("active"):
            return False
        if not self.desktop:
            return False
        game = self.desktop.game()
        return bool(game and self.target and game.identity == self.target.identity
                    and game.screen == self.target.screen and game.area == self.target.area
                    and game.physical == self.target.physical)

    def begin(self):
        if not self.can_open() or not self.state.begin_press():
            return False
        self.entry.setProperty("nativePressed", True)
        return True

    def cancel(self, *, context=False, preserve_close=False):
        self.state.cancel_press()
        self.entry.setProperty("nativePressed", False)
        if self.native:
            self.native.cancel(context=context, preserve_close=preserve_close)

    def end(self, inside):
        target = self.state.end_press(inside and self.can_open())
        self.entry.setProperty("nativePressed", False)
        if target:
            return self.open(section=target[3], from_game=True)
        return False

    def open(self, *, section=None, from_game=False):
        if from_game and not self.can_open():
            return False
        self.close_intent = None
        if self.native:
            self.native.cancel_close()
        if section:
            self.state.select_section(section)
        # Explicit main-window access also works offline; it never claims a live game.
        self.opened_from_game = from_game
        self.state.ui["mode"] = "command"
        self.cancel()
        self.publish()
        self.layout(command=True)
        self.command.show()
        self.command.raise_()
        self.command.requestActivate()
        self.hud.hide()
        self.hide_entry()
        return True

    def close_command(self, *, keyboard=False, on_closed=None):
        if not self.command.isVisible():
            return
        self.close_intent = (self.state.target(), self.target.identity if self.opened_from_game and self.target else None, on_closed)
        if self.native and self.native.closing_fence(keyboard=keyboard):
            return
        self.complete_close()

    def complete_close(self):
        intent, self.close_intent = self.close_intent, None
        if intent is None or not self.command.isVisible():
            return
        target = self.desktop.game(self.target.hwnd) if intent[1] and self.desktop and self.target else None
        if intent[1] and (target is None or target.identity != intent[1]):
            self._hide()
            return
        continuation = (intent[0] == self.state.target()
                        and (self.desktop is None or self.desktop.foreground() == int(self.command.winId())))
        if self.opened_from_game and self.desktop:
            self.desktop.restore(self.target, self.command)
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
            p = self.panel.prefs
            if not p.gameplayEnabled:
                self._hide()
                return
            module = next((m for m in self.panel.snapshot.get("modules", ()) if m.get("name") == "edgpt"), None)
            if module is not None and not module.get("collecting"):
                self._hide()
                return
            if self.command.isVisible() and not self.opened_from_game:
                self.layout(command=True)
                return
            if not self.desktop:
                self._hide(command=self.opened_from_game)
                return
            foreground = self.desktop.foreground()
            if self.command.isVisible() and foreground == int(self.command.winId()):
                target = self.desktop.game(self.target.hwnd) if self.target else None
                if target and target.identity == self.target.identity and self.state.view().get("active"):
                    self.target = target
                    self.layout(command=True)
                    return
                self._hide()
                return
            game = self.desktop.game()
            if not game:
                # A completed detail handoff keeps only its finite close-click
                # fence in the destination Main window. Other app input passes.
                self._hide(preserve_close=foreground == int(self.panel.window.winId()))
                return
            if not self.state.view().get("active") or p.gameplayQuiet or p.dnd:
                self._hide()
                return
            if self.command.isVisible():
                # The user returned directly to Elite or another app, not via Close.
                self._hide()
            self.target = game
            # A button appearing under an unrelated held mouse gesture must not
            # take that gesture's release away from the game.
            owned = self.native and self.native.guard.phase == "held"
            foreign_hold = not owned and getattr(self.desktop, "button_down", lambda: False)()
            was_visible, previous_layout = self.entry.isVisible(), self.layout_key
            if self.layout():
                # Admission protects a newly appearing/moved hit zone. Do not
                # destroy an existing stable button while a gesture resolves.
                new_zone = not was_visible or previous_layout != self.layout_key
                allowed = not (foreign_hold and new_zone)
                if self.native:
                    self.native.present_entry(allowed)
                else:
                    self.entry.setVisible(allowed)
                self.hud.setVisible(self.hud_allowed)
        finally:
            self._syncing = False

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
        for win in (self.hud, self.entry, self.command):
            if win.screen() != screen:
                # Revoke the old hit area before moving it to another DPI space.
                self.cancel()
                if win == self.entry:
                    self.hide_entry()
                win.setScreen(screen)
            win.setProperty("contentScale", scale)
        if command:
            self.command.setProperty("availableWidth", area.width())
            self.command.setProperty("availableHeight", area.height())
            point = anchor_point(area, self.command.size(), anchor)
            if self.command.position() != point:
                self.command.setPosition(point)
            self.mask(self.command, 18 * scale)
            return True
        width = min(area.width(), max(round(320 * scale), min(round(450 * scale), round(base.width() * .30))))
        self.hud.setProperty("availableWidth", width)
        self.entry.setProperty("availableWidth", width)
        self.entry.setProperty("availableHeight", area.height())
        has_primary = bool(self.state.view().get("primary"))
        gap = round(6 * scale) if has_primary else 0
        budget = max(0, area.height() - self.entry.height() - gap)
        self.hud.setProperty("availableHeight", budget)
        # A passive instrument cannot scroll. Keep only the readable entry if
        # the full instrument cannot fit inside the current game client area.
        has_primary = has_primary and self.hud.property("requiredHeight") <= budget
        self.hud_allowed = has_primary
        self.entry.setProperty("compact", not has_primary)
        gap = gap if has_primary else 0
        total = QSize(max(self.hud.width() if has_primary else 0, self.entry.width()),
                      (self.hud.height() if has_primary else 0) + gap + self.entry.height())
        occupied = self.panel.overlay.geometry() if self.panel.overlay.isVisible() and self.panel.overlay.screen() == screen else None
        point = notification_point(area, total, anchor, occupied)
        if occupied is not None and QRect(point, total).intersects(occupied):
            # A user-requested answer keeps its reading space; no overlapping hit box.
            self.hud.hide()
            self.hide_entry()
            return False
        entry_point = point + QPoint(max(0, total.width() - self.entry.width()), total.height() - self.entry.height())
        key = (screen.name(), screen.devicePixelRatio(), point.x(), point.y(), entry_point.x(), entry_point.y(), total.width(), total.height())
        if self.layout_key != key:
            self.cancel()
            self.hide_entry()
            self.layout_key = key
        self.hud.setPosition(point)
        self.entry.setPosition(entry_point)
        self.mask(self.hud, 15 * scale)
        self.mask(self.entry, 7 * scale)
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
