"""Presentation and input only. All listening state belongs to the runtime."""

import base64
import os
import time
from collections import OrderedDict
from ctypes.wintypes import MSG
from uuid import uuid4

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Property, QRect, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider, QQuickWindow

from marvin.core import ipc
from marvin.media.audio import MIXER_ACTIONS
from .flight_hotkey import parse_hotkey
from .placement import foreground_screen, notification_point
from .volume import OutputMonitor


class Covers(QQuickImageProvider):
    """Only hand off decoded pixels. Never run IPC under a Qt pixmap lock."""

    def __init__(self):
        super().__init__(QQuickImageProvider.Image)
        self.images = OrderedDict()

    def requestImage(self, digest, size, requested):
        image = self.images.get(digest, QImage())
        size.setWidth(image.width())
        size.setHeight(image.height())
        return image


ACTIONS = {
    "mediaHotkey": "player", "mediaNext": "next", "mediaPrevious": "previous",
    "mediaToggle": "toggle", "mediaLouder": "volume_up", "mediaQuieter": "volume_down",
    "mediaMute": "toggle_mute",
}


class Shortcut(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.active = {}

    def set(self, value, field="mediaHotkey"):
        import ctypes
        modifiers, key, chord = parse_hotkey(value) if value else (0, 0, "")
        old, current = self.active.get(field, (0, ""))
        if current == chord:
            return chord
        panel = self.host.panel
        if chord and (chord in (panel.prefs.hotkey, panel.prefs.gameplayHotkey)
                      or any(name != field and bound == chord for name, (_, bound) in self.active.items())):
            raise ValueError(f"{chord} уже используется в Marvin.")
        # Two IDs per action below the emergency and flight ranges. Keep the
        # working chord until Windows has accepted its replacement.
        base = 0x4000 + 2 * list(ACTIONS).index(field)
        ident = base + int(old == base)
        if os.name == "nt" and panel.app.platformName() == "windows":
            api = ctypes.windll.user32
            if chord and not api.RegisterHotKey(None, ident, modifiers | 0x4000, key):
                raise ValueError(f"{chord} занято или недоступно в Windows. Выберите другое сочетание.")
            if old and not api.UnregisterHotKey(None, old):
                if chord:
                    api.UnregisterHotKey(None, ident)
                raise ValueError("Не удалось заменить сочетание.")
        if chord:
            self.active[field] = ident, chord
        else:
            self.active.pop(field, None)
        return chord

    def nativeEventFilter(self, kind, message):
        if not bytes(kind).startswith(b"windows"):
            return False
        event = MSG.from_address(int(message))
        if event.message == 0x001A:  # WM_SETTINGCHANGE
            self.host.system_motion()
        if event.message != 0x312:
            return False
        if self.host.output.hotkey(event.wParam, event.lParam):
            return True, 0
        # RegisterHotKey consumes the chord before a QML key handler sees it.
        if self.host.capturing:
            flight = self.host.panel.flightHotkeyActive
            if flight and parse_hotkey(flight)[:2] == (event.lParam & 15, event.lParam >> 16 & 65535):
                self.host.assign(self.host.capturing, flight)
                return True, 0
        for field, (identifier, chord) in self.active.items():
            if event.wParam != identifier:
                continue
            modifiers, key, _ = parse_hotkey(chord)
            if (event.lParam & 15, event.lParam >> 16 & 65535) == (modifiers, key):
                if self.host.panel.flightHotkeyCapturing:
                    self.host.panel.captureRegisteredFlightHotkey(chord)
                elif self.host.capturing:
                    self.host.assign(self.host.capturing, chord)
                else:
                    QTimer.singleShot(0, self.host, lambda: self.host.invoke(field, chord))
            return True, 0
        return False

    def close(self):
        if os.name == "nt" and self.host.panel.app.platformName() == "windows":
            import ctypes
            for identifier, _ in self.active.values():
                ctypes.windll.user32.UnregisterHotKey(None, identifier)
        self.active.clear()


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


# Spotify can send consecutive playing positions 4.5 s apart. Leave room
# for panel delivery without extending the listening-history freshness limit.
PLAYING_POSITION_MS = 6000


class TrackChange:
    """Join independently published GSMTC timeline and title changes once."""

    def __init__(self):
        self.identity = None
        self.timeline = None
        self.pending = ''
        self.until = 0

    def observe(self, data, now, valid, direction=0):
        # Keep the last usable values through transient empty metadata/timelines.
        title = data.get('title')
        identity = (title, data.get('artist')) if title else None
        changed = bool(identity and self.identity and identity != self.identity)
        new_title = changed and title != self.identity[0]
        if identity:
            self.identity = identity
        if now > self.until:
            self.pending = ''
        boundary = False
        if valid:
            stamp, duration, position = data['stamp'], data['duration'], data['position']
            if self.timeline:
                last, length, point = self.timeline
                boundary = stamp >= last and (duration != length or
                                              (position <= 3000 and point > position + 750))
                # During a burst Windows may reuse the same near-zero timeline
                # for several different titles. Only a confirmed start can
                # carry that evidence forward, never an arbitrary title edit.
                if new_title and data.get('playing') and position <= 3000 and point <= 3000:
                    boundary |= (stamp > last and position <= point or
                                 stamp >= last and self.pending in ('start', 'consumed'))
                # An unrelated seek invalidates evidence from an earlier reset.
                advance = (stamp - last) * (data.get('rate') or 1) if data.get('playing') else 0
                if stamp >= last and not boundary and abs(position - point - advance) > 1500:
                    self.pending = ''
            if not self.timeline or stamp >= self.timeline[0]:
                self.timeline = stamp, duration, position
        # A local skip may already have consumed the new title. Discard its
        # trailing timeline so a later metadata correction cannot reuse it.
        if self.pending == 'consumed' and boundary and not changed:
            self.pending = 'start'
            return False
        if (changed and (direction or boundary or self.pending == 'timeline')
                or boundary and self.pending == 'title'):
            self.pending = 'consumed' if direction and not boundary and self.pending != 'timeline' else 'start'
            self.until = now + 4000
            return True
        # A late artist credit must not consume a confirmed start or prime
        # a second notification for the trailing timeline of the same skip.
        if changed and not new_title and self.pending in ('start', 'consumed'):
            return False
        if changed or boundary:
            self.pending = 'title' if changed else 'timeline'
            self.until = now + 4000
        return False


class MediaHost(QObject):
    changed = Signal()
    shortcutsChanged = Signal()
    outputStatusChanged = Signal()
    outputStatus = Property(str, lambda s: s.output_status, notify=outputStatusChanged)
    output_status = ""
    capturing = ""
    shortcutErrors = Property("QVariantMap", lambda s: s.errors, notify=shortcutsChanged)
    recording = Property(str, lambda s: s.capturing, notify=shortcutsChanged)
    results = Signal("QVariantMap")
    coverReady = Signal(str)
    profiles = Signal("QVariantMap")
    feedback = Signal(str)
    state = Property("QVariantMap", lambda s: s.data | s.transition, notify=changed)
    revision = -1
    compactChanged = Signal()
    compact = Property("QVariantMap", lambda s: s.card, notify=compactChanged)
    motionChanged = Signal()
    reducedMotion = Property(bool, lambda s: s.reduced, notify=motionChanged)
    target = None
    ticket = ""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.data = {}
        self.covers = Covers()
        self.key = Shortcut(self)
        self.errors = {}
        self.card = {}
        self.transition = {}
        self.confirmed = None
        self.refresh_view = True
        self.track_change = TrackChange()
        self.skip = None
        self.volume_request = 0
        self.volume_handled = 0
        self.reduced = False
        self.system_motion()

    def system_motion(self):
        # Qt 6.11 exposes contrast but no reduced-motion style hint.
        if os.name == "nt":
            import ctypes
            enabled = ctypes.c_int()
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                if self.reduced != (not enabled.value):
                    self.reduced = not enabled.value
                    self.motionChanged.emit()

    @Slot(result=float)
    def clock(self):
        return time.monotonic() * 1000

    def bind(self):
        p = self.panel
        self.toast = p.window.findChild(QQuickWindow,"mediaToast")
        self.player = p.window.findChild(QQuickWindow,"mediaPlayer")
        self.player.retired.connect(self.restore)
        self.osd = p.window.findChild(QQuickWindow,"mediaVolumeOSD")
        self.output = OutputMonitor(self)
        self.output.changed.connect(self.external_volume)
        self.output.confirmed.connect(self.volume_changed)
        self.output.status.connect(self.output_status_changed)
        p.preferencesChanged.connect(self.volume_settings)
        self.osd.screenChanged.connect(self.layout)
        self.volume_settings()
        p.app.installNativeEventFilter(self.key)
        for field in ACTIONS:
            try:
                self.key.set(getattr(p.prefs, field), field)
            except ValueError as exc:
                self.errors[field] = str(exc)
        if self.errors:
            self.shortcutsChanged.emit()
            p.error(next(iter(self.errors.values())))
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

    @Slot(str)
    def record(self, field):
        self.capturing = field if field in ACTIONS else ""
        self.shortcutsChanged.emit()

    @Slot(int, int)
    def capture(self, key, modifiers):
        from PySide6.QtGui import QKeySequence
        value = QKeySequence(key | modifiers).toString(QKeySequence.PortableText)
        if self.capturing and value:
            self.assign(self.capturing, value)

    @Slot(str)
    def hotkey(self, value):
        self.assign("mediaHotkey", value)

    @Slot(str, str)
    def assign(self, field, value):
        if field not in ACTIONS:
            return
        self.capturing = ""
        try:
            chord = self.key.set(value, field)
            self.panel.preference(field, chord)
            self.errors.pop(field, None)
        except ValueError as exc:
            self.errors[field] = str(exc)
        self.shortcutsChanged.emit()
        self.feedback.emit(self.errors.get(field, ""))

    def invoke(self, field, chord):
        if self.key.active.get(field, (0, ""))[1] != chord:
            return
        action = ACTIONS[field]
        if action == "player":
            self.toggle()
            return
        if not self.data.get("source") or not self.data.get("token"):
            self.feedback.emit("Нет выбранного источника музыки.")
            return
        caps = self.data.get("caps", ())
        if action == "toggle" and action not in caps:
            action = "pause" if self.data.get("playing") else "play"
        if action in ("volume_up", "volume_down", "toggle_mute"):
            if self.data.get("volume") is None:
                self.feedback.emit(self.data.get("volumeReason") or "Громкость недоступна.")
                return
        elif action not in caps:
            self.feedback.emit("Источник не поддерживает эту команду.")
            return
        self.send(action, {})

    @Slot(str, result=bool)
    def prepareCover(self, digest):
        images = self.covers.images
        if digest in images:
            images.move_to_end(digest)
            return True

        def decode():
            reply = ipc.request(self.panel.profile, "media", action="cover", digest=digest,
                                panel_token=self.panel.token)
            return QImage.fromData(base64.b64decode(reply["jpeg"]))

        def ready(image):
            if images is self.covers.images and isinstance(image, QImage) and not image.isNull():
                # Bound decoded memory to twelve 512 x 512 covers (12 MiB).
                images[digest] = image
                if len(images) > 12:
                    images.popitem(last=False)
                self.coverReady.emit(digest)

        # The panel coalesces equal keys. Transport commands outrank artwork.
        self.panel.schedule("media-cover-"+digest, decode, ready, priority=-1,
                            operation="media", action="cover")
        return False

    def sync(self, revision):
        if self.refresh_view or revision != self.revision:
            self.panel.request("media", {"action":"view"}, self.accept, key="media-view", trusted=True)

    def allowed(self):
        prefs = self.panel.prefs
        return (prefs.mediaSeconds and not prefs.dnd and not self.player.isVisible()
                and (prefs.mediaGames or not self.data.get("game")))

    def suppress(self):
        if self.toast.isVisible() and not self.toast.property("example"):
            self.toast.dismiss()

    def accept(self, data):
        revision = data.get("revision", -1)
        if self.panel.closed or (revision >= 0 and revision < self.revision):
            return
        # A command or IPC error requests a refresh without losing the
        # revision of the last accepted snapshot.
        self.refresh_view = revision < 0
        if not self.refresh_view:
            self.revision = revision
        if self.data == data and self.confirmed is not None:
            return
        if (data.get("error") or data.get("volume") is None
                or data.get("source") != self.data.get("source")
                or data.get("token") != self.data.get("token")):
            self.cancel_player_volume()
        self.data = data
        self.transition = {}
        self._presentation(data)
        self.changed.emit()

    def _presentation(self, data):
        if not self.allowed():
            self.suppress()
        source = data.get("source")
        status = data.get("status", "PLAYING" if data.get("playing") else "PAUSED")
        if data.get("error") or status == "CHANGING" or (not source and data.get("sources")):
            return
        old = self.confirmed
        self.confirmed = data
        same = old and source and old.get("source") == source
        if not same or status not in ("PLAYING", "PAUSED"):
            self.track_change = TrackChange()
            self.skip = None
        if not source or status not in ("PLAYING", "PAUSED"):
            self.suppress()
            self.skip = None
            return

        now = self.clock()
        stamp = data.get("stamp") or 0
        age = time.time()*1000 - stamp
        position, duration = data.get("position"), data.get("duration")
        playing = status == "PLAYING"
        rate = data.get("rate") or 1
        freshness = PLAYING_POSITION_MS if playing else 4000
        valid = (duration and duration > 0 and position is not None and 0 <= position <= duration
                 and -1000 <= age < freshness)
        point = min(duration, position + (max(0, age)*rate if playing else 0)) if valid else None
        reason, direction = "", 0
        # A token can also rotate when only the mixer changes.
        if same and self.skip:
            ticket, origin, rev, expiry, sign = self.skip
            if now > expiry or old.get("token") != origin:
                self.skip = None
            elif self.revision > rev and data.get("token") != origin:
                direction = sign
                self.skip = None
        track_changed = self.track_change.observe(data, now, valid, direction)
        if not track_changed:
            direction = 0
        if same:
            if old.get("status") in ("STOPPED", "CLOSED", "OPENED"):
                reason = "start" if playing else ""
            elif track_changed:
                reason = "track"
            elif playing != bool(old.get("playing")):
                reason = "resume" if playing else "pause"
        elif old is not None and not old.get("source") and old.get("sources") == [] and playing:
            reason = "start"
        elif old and old.get("source") and not any(
                s["id"] == old["source"] for s in data.get("sources", ())):
            self.suppress()
            return

        self.transition = dict(reason=reason, direction=direction)
        # Do not publish a new animation target for mixer or revision noise.
        card = {k: data.get(k) for k in ("source", "title", "artist", "cover", "tones",
                                         "duration", "position", "stamp", "rate", "playing")}
        if reason or not same or any(self.card.get(k) != v for k, v in card.items()):
            self.card = dict(card, reason=reason, direction=direction, at=now, point=point,
                             validUntil=now+freshness-age if playing and valid else None)
            # Reverse a closing window before its last animation sample can
            # retire the Loader. A new Loader reads the snapshot on creation.
            if reason and self.allowed():
                live = self.toast.isVisible() and not self.toast.property("example")
                self.show(False, False)
                if not live:
                    return
            self.compactChanged.emit()

    @Slot(str, "QVariantMap")
    def send(self, action, fields):
        ticket = uuid4().hex
        if action == "report":
            self.ticket = ticket
        elif action == "delete":
            self.ticket = ""
        elif action not in {"games","collect","add_game","remove_game","select"}:
            fields.update(source=self.data.get("source",""),track=self.data.get("token",""))

        if action in ("next", "previous"):
            self.skip = (ticket, fields["track"], self.data.get("revision", -1),
                         self.clock()+3000, 1 if action == "next" else -1)
        elif action not in {"games", "report", "collect", "add_game", "remove_game", "refresh"}:
            self.skip = None

        volume_request = 0
        if action in MIXER_ACTIONS and self.panel.prefs.mediaPlayerVolumeOSD and not self.panel.prefs.dnd:
            self.volume_request += 1
            volume_request = self.volume_request

        def done(reply):
            if volume_request > self.volume_handled:
                self.volume_handled = volume_request
                if ("error" not in reply and self.data.get("volume") is not None
                        and fields["source"] and fields["source"] == self.data.get("source")
                        and fields["track"] and fields["track"] == self.data.get("token")):
                    self.show_volume(reply.get("volume"), reply.get("muted"), False)
            if self.skip and self.skip[0] == ticket and "error" in reply:
                self.skip = None
            if action == "report" and ticket != self.ticket:
                return
            self.feedback.emit(reply.get("error",""))
            if action == "report":
                self.results.emit(reply)
            elif "games" in reply:
                self.profiles.emit(reply["games"])
            else:
                if action == "delete" and "error" not in reply:
                    self.covers.images = OrderedDict()
                    self.results.emit({})
                    self.feedback.emit("История удалена")
                self.refresh_view = True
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

    def cancel_player_volume(self):
        self.volume_handled = self.volume_request
        if self.osd.isVisible() and not self.osd.property("system"):
            self.osd.hide()

    def volume_settings(self):
        prefs = self.panel.prefs
        enabled = not self.panel.closed and not prefs.dnd
        # While player feedback is enabled, a real endpoint change must
        # also retire a lingering player toast in favour of Windows.
        self.output.enable(enabled and (prefs.mediaSystemVolumeOSD or prefs.mediaPlayerVolumeOSD)
                           and self.panel.app.platformName() == "windows", prefs.mediaSystemVolumeOSD)
        if not enabled or not prefs.mediaPlayerVolumeOSD:
            self.cancel_player_volume()
        if not enabled or (not prefs.mediaSystemVolumeOSD and self.osd.property("system")):
            self.osd.hide()

    @Slot(str)
    def output_status_changed(self, message):
        if message != self.output_status:
            self.output_status = message
            self.outputStatusChanged.emit()
        if self.osd.property("system"):
            self.osd.hide()

    @Slot(int, bool)
    def external_volume(self, level, muted):
        # A different handler (e.g. Windows itself) may already be showing
        # feedback. Only a readback for our own key can open the system OSD.
        self.volume_handled = self.volume_request
        self.osd.hide()

    @Slot(int, bool)
    def volume_changed(self, level, muted):
        if not self.panel.prefs.mediaSystemVolumeOSD:
            self.cancel_player_volume()
            return
        self.volume_handled = self.volume_request
        self.show_volume(level, muted, True)

    def show_volume(self, level, muted, system):
        prefs = self.panel.prefs
        if (self.panel.closed or prefs.dnd
                or not (prefs.mediaSystemVolumeOSD if system else prefs.mediaPlayerVolumeOSD)
                or type(level) is not int or not 0 <= level <= 100 or type(muted) is not bool):
            return
        self.place_volume()
        self.osd.present(level, muted, system)

    def media_screen(self):
        panel = self.panel
        preferred = next((s for s,k in panel.display_keys.items() if k == panel.prefs.mediaScreen and k), None)
        return preferred or foreground_screen(panel.app) or panel.app.primaryScreen()

    def place_volume(self):
        # Resolve each event independently of the pinned player, even mid-burst.
        screen = foreground_screen(self.panel.app) or self.panel.app.primaryScreen()
        if not screen:
            return
        area = self.panel.work_rect(screen)
        scale = min(self.panel.prefs.scale / 100, area.width()/272, area.height()/65)
        size = QSize(round(272*scale), round(65*scale))
        x = area.x() + (area.width()-size.width())//2
        y = max(area.top(), area.bottom()+1-size.height()-round(32*scale))
        for window in (self.toast, self.player, *self.neighbors):
            if window.isVisible() and window.screen() == screen and window.geometry().intersects(
                    QRect(x,y,size.width(),size.height())):
                y = max(area.top(), window.y()-size.height()-8)
        if self.osd.screen() != screen:
            self.osd.setScreen(screen)
        self.osd.setGeometry(x,y,size.width(),size.height())

    def layout(self, *_):
        if self.panel.closed:
            return
        if not self.allowed():
            self.suppress()
        for window in (self.toast, self.player):
            if window.isVisible():
                self.place(window, window is self.player)
        if self.osd.isVisible():
            self.place_volume()

    def place(self, window, expanded):
        panel, prefs = self.panel, self.panel.prefs
        screen = self.media_screen()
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
        self.toast.hide()
        self.osd.hide()
        self.output.close()
        self.panel.app.removeNativeEventFilter(self.key)
        self.key.close()
