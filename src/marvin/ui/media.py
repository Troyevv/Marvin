"""Presentation and input only. All listening state belongs to the runtime."""

import base64
import os
from functools import lru_cache
from ctypes.wintypes import MSG
from uuid import uuid4

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Property, QRect, QRectF, QSize, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider, QQuickWindow

from marvin.core import ipc
from .flight_hotkey import parse_hotkey
from .placement import foreground_screen, notification_point


@lru_cache(maxsize=4)
def grain(width, height):
    """Same seed, speck count, positions and alpha as the original Canvas."""
    if not (0 < width <= 1536 and 0 < height <= 3400):
        return QImage()
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    seed = 113
    rects = ([], [])
    for i in range(min(19000, (width*height+13)//14)):
        seed = (seed*16807) % 2147483647
        x = seed/2147483647
        seed = (seed*16807) % 2147483647
        rects[i%2].append(QRectF(x*width, seed/2147483647*height, 1.4, 1.4))
    with QPainter(image) as painter:
        painter.setPen(Qt.NoPen)
        for group, color in zip(rects, ("#0b000000", "#06ffffff")):
            painter.setBrush(QColor(color))
            painter.drawRects(group)
    return image


class Covers(QQuickImageProvider):
    def __init__(self, panel):
        super().__init__(QQuickImageProvider.Image, QQuickImageProvider.ForceAsynchronousImageLoading)
        self.profile, self.token = panel.profile, panel.token

    def requestImage(self, digest, size, requested):
        try:
            if digest.startswith("grain/"):
                _, w, h = digest.split("/")
                image = grain(int(w), int(h))
            else:
                result = ipc.request(self.profile, "media", action="cover", digest=digest, panel_token=self.token)
                image = QImage.fromData(base64.b64decode(result["jpeg"]))
            size.setWidth(image.width())
            size.setHeight(image.height())
            return image
        except Exception:
            return QImage()


class Shortcut(QAbstractNativeEventFilter):
    identifier = 0

    def __init__(self, host):
        super().__init__()
        self.host = host

    def set(self, value):
        import ctypes
        modifiers, key, chord = parse_hotkey(value)
        if os.name == "nt" and self.host.panel.app.platformName() == "windows":
            api = ctypes.windll.user32
            ident = 0x4101 if self.identifier != 0x4101 else 0x4102
            if not api.RegisterHotKey(None, ident, modifiers | 0x4000, key):
                raise ValueError(f"{chord} занято или недоступно в Windows. Выберите другое сочетание.")
            if self.identifier and not api.UnregisterHotKey(None, self.identifier):
                api.UnregisterHotKey(None, ident)
                raise ValueError("Не удалось заменить сочетание.")
            self.identifier = ident
        return chord

    def nativeEventFilter(self, kind, message):
        if self.identifier and bytes(kind).startswith(b"windows"):
            event = MSG.from_address(int(message))
            if event.message == 0x312 and event.wParam == self.identifier:
                QTimer.singleShot(0, self.host, self.host.toggle)
                return True, 0
        return False

    def close(self):
        if self.identifier:
            import ctypes
            ctypes.windll.user32.UnregisterHotKey(None, self.identifier)
            self.identifier = 0


def foreground():
    if os.name == "nt":
        import win32gui, win32process
        import psutil
        try:
            hwnd = win32gui.GetForegroundWindow()
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            return hwnd, pid, psutil.Process(pid).create_time()
        except Exception:
            pass
    return None


class MediaHost(QObject):
    changed = Signal()
    results = Signal("QVariantMap")
    profiles = Signal("QVariantMap")
    feedback = Signal(str)
    state = Property("QVariantMap", lambda s: s.data, notify=changed)
    revision = -2
    previous = None
    target = None
    ticket = ""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.data = {}
        self.prepared = False
        self.key = Shortcut(self)
        self.alert = QTimer(self)
        self.alert.setSingleShot(True)
        self.alert.timeout.connect(self.announce)

    def bind(self):
        p = self.panel
        self.toast = p.window.findChild(QQuickWindow,"mediaToast")
        self.player = p.window.findChild(QQuickWindow,"mediaPlayer")
        self.player.retired.connect(self.restore)
        p.app.installNativeEventFilter(self.key)
        try:
            self.key.set(p.prefs.mediaHotkey)
        except ValueError as exc:
            p.error(str(exc))
        p.preferencesChanged.connect(self.layout)
        self.neighbors = (p.window.findChild(QQuickWindow,"flightHudWindow"), p.notification, p.overlay)
        for window in self.neighbors:
            window.visibleChanged.connect(self.layout)
            window.xChanged.connect(self.layout)
            window.yChanged.connect(self.layout)
            window.widthChanged.connect(self.layout)
            window.heightChanged.connect(self.layout)
        self.toast.screenChanged.connect(self.layout)
        self.player.screenChanged.connect(self.layout)

    @Slot("QUrl", result=str)
    def localPath(self, url):
        return url.toLocalFile()

    @Slot(int, int)
    def capture(self, key, modifiers):
        from PySide6.QtGui import QKeySequence
        self.hotkey(QKeySequence(key | modifiers).toString(QKeySequence.PortableText))

    @Slot(str)
    def hotkey(self, value):
        try:
            if value != self.panel.prefs.mediaHotkey or not self.key.identifier:
                self.panel.preference("mediaHotkey", self.key.set(value))
            self.feedback.emit("")
        except ValueError as exc:
            self.feedback.emit(str(exc))

    def sync(self, revision):
        if revision != self.revision:
            self.panel.request("media", {"action":"view"}, self.accept, key="media-view", trusted=True)

    def accept(self, data):
        self.revision = data.get("revision", -1)
        if self.data == data:
            return
        self.data = data
        if data.get("source") and not self.prepared:
            self.prepared = True
            # The two fixed masks have no track data. Build once before the
            # first shortcut, never re-run on progress or while switching songs.
            QThreadPool.globalInstance().start(lambda: (grain(368, 90), grain(820, 346)))
        self.changed.emit()
        track = tuple(data.get(k) for k in ("source","title","artist","album"))
        if not data.get("source"):
            self.previous = None
            self.alert.stop()
            self.toast.hide()
        if data.get("title") and data.get("playing") and track != self.previous:
            self.previous = track
            self.alert.start(45)

    def announce(self):
        prefs = self.panel.prefs
        if (prefs.mediaSeconds and not prefs.dnd and self.data.get("playing")
                and (prefs.mediaGames or not self.data.get("game")) and not self.player.isVisible()):
            self.show(False, False)

    @Slot(str, "QVariantMap")
    def send(self, action, fields):
        ticket = uuid4().hex
        if action == "report":
            self.ticket = ticket
        elif action == "delete":
            self.ticket = ""
        elif action not in {"games","collect","add_game","remove_game","select"}:
            fields.update(source=self.data.get("source",""),track=self.data.get("token",""))

        def done(reply):
            if action == "report" and ticket != self.ticket:
                return
            self.feedback.emit(reply.get("error",""))
            if action == "report":
                self.results.emit(reply)
            elif "games" in reply:
                self.profiles.emit(reply["games"])
            else:
                if action == "delete" and "error" not in reply:
                    self.results.emit({})
                    self.feedback.emit("История удалена")
                self.revision = -2
                self.panel.last_events = 0

        self.panel.request("media", dict(fields, action=action), done, key="media-"+ticket, trusted=True)

    @Slot()
    def toggle(self):
        if self.player.isVisible():
            self.player.dismiss()
        else:
            self.show(True,False)

    @Slot(bool, bool)
    def show(self, expanded, demo):
        window = self.player if expanded else self.toast
        if expanded:
            if not window.isVisible():
                self.target = foreground()
            self.toast.hide()
        self.place(window, expanded)
        window.present(demo)
        if expanded:
            window.requestActivate()
            if not demo and self.data.get("source"):
                self.send("refresh", {})

    @Slot()
    def restore(self):
        target, self.target = self.target, None
        if target and self.player.isActive():
            import win32gui, win32process
            import psutil
            try:
                hwnd, pid, started = target
                if (win32gui.IsWindow(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                        and psutil.Process(pid).create_time() == started
                        and win32gui.GetForegroundWindow() == int(self.player.winId())):
                    win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        self.player.hide()

    def layout(self, *_):
        for window in (self.toast, self.player):
            if window.isVisible():
                self.place(window, window is self.player)

    def place(self, window, expanded):
        panel, prefs = self.panel, self.panel.prefs
        screen = next((s for s,k in panel.display_keys.items() if k == prefs.mediaScreen and k), None)
        screen = screen or foreground_screen(panel.app) or panel.app.primaryScreen()
        if not screen:
            return
        area = panel.work_rect(screen)
        scale = (prefs.mediaPlayerSize if expanded else prefs.mediaToastSize) * prefs.scale / 10000
        width, height = (820,346) if expanded else (368,90)
        scale = min(scale, area.width()/width, area.height()/height)
        size = QSize(round(width*scale),round(height*scale))
        anchor = prefs.mediaPlayerAnchor if expanded else prefs.mediaToastAnchor
        blocked = [w.geometry() for w in self.neighbors if w.isVisible() and w.screen() == screen]
        preferred = notification_point(area, size, anchor, blocked[0] if blocked else None)
        point = preferred
        if any(rect.intersects(QRect(preferred,size)) for rect in blocked):
            # A second HUD can occupy the first free slot beside the priority window.
            for slot in (anchor, *range(9)):
                for occupied in blocked:
                    candidate = notification_point(area,size,slot,occupied)
                    if all(not rect.intersects(QRect(candidate,size)) for rect in blocked):
                        point = candidate
                        break
                else:
                    continue
                break
        if window.screen() != screen:
            window.setScreen(screen)
        window.setGeometry(QRect(point,size))

    def close(self):
        self.alert.stop()
        self.panel.app.removeNativeEventFilter(self.key)
        self.key.close()
