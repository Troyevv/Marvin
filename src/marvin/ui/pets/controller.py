"""Panel-owned lifetime. Only the single-shot frame clock runs on the GUI thread."""
import json
import logging
import math
import time
from typing import get_args

from PySide6.QtCore import QEvent, QObject, Property, Qt, QTimer, Signal, Slot

from marvin.core.config import atomic_write
from ..preferences import Preferences
from .events import PetEvents
from .life import HOLDING, PetLife, load_pack

NAMES = get_args(Preferences.model_fields["petCharacter"].annotation)
LIMIT = 32768


def now():
    return time.perf_counter_ns() // 1_000_000


def utc():
    return time.time_ns() // 1_000_000


def read_state(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(LIMIT+1)
        if len(raw) > LIMIT:
            raise ValueError
        data = json.loads(raw)
        states = data["residents"]
        if data["version"] != 1 or not isinstance(states, dict) or len(states) > 8:
            raise ValueError
        return {k: v for k, v in states.items() if k in NAMES and isinstance(v, dict)}
    except FileNotFoundError:
        return {}
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        logging.warning("Не удалось прочитать состояние Marvin Pets")
        return {}


def write_state(path, states):
    raw = json.dumps(dict(version=1, savedAtUtcMs=utc(), residents=states),
                     separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > LIMIT:
        raise ValueError("pets-state")
    atomic_write(path, raw)


def prepare(name, path):
    return load_pack(name), read_state(path) if path else None


_EXPOSURE = frozenset((QEvent.Expose, QEvent.Hide, QEvent.Show, QEvent.WindowStateChange))
_PRESENCE = frozenset((QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel,
                       QEvent.TouchBegin, QEvent.WindowActivate))


class PetController(QObject):
    exposureChanged = Signal()
    frameChanged = Signal("QVariantMap")
    statusChanged = Signal()
    loaded = Signal(int, object)
    written = Signal(object)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.window = None
        self.path = panel.profile / "pets-state.json"
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        self.loaded.connect(self.install, Qt.QueuedConnection)
        self.written.connect(self.finish_write, Qt.QueuedConnection)
        self.available = self.locked = self.suspended = self.closed = False
        self.generation = 0
        self.selected = ""
        self.motion = False
        self.life = self.events = self.states = self.loading = self.writing = None
        self.pending_write = self.warned = False
        self.baseline = True
        self.connected = None
        self.stamps = {}
        self.paused = None
        self.last_save = -15000
        self.display = []
        self.props = []
        self.failed = False
        self.last_tick = 0

    exposed = Property(bool, lambda self: self.available, notify=exposureChanged)
    objects = Property("QStringList", lambda self: self.props, notify=statusChanged)
    unavailable = Property(bool, lambda self: self.failed, notify=statusChanged)

    def attach(self, window):
        self.window = window
        window.installEventFilter(self)
        window.visibilityChanged.connect(self.exposure)
        self.exposure()

    def exposure(self):
        visible = (not self.closed and not self.locked and not self.suspended
                   and self.window.isExposed() and self.window.isVisible()
                   and not self.window.windowState() & Qt.WindowMinimized)
        if visible != self.available:
            self.available = visible
            self.exposureChanged.emit()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in _EXPOSURE:
            self.exposure()
        elif kind in _PRESENCE and self.events:
            self.interact("presence", False)
        return False

    def warn(self):
        if not self.warned:
            logging.warning("Marvin Pets · ресурс или снимок недоступен")
            self.warned = True

    @Slot(str, bool)
    def select(self, name, motion):
        if self.closed or name == self.selected and motion == self.motion:
            return
        self.timer.stop()
        self.generation += 1
        if self.loading:
            self.loading.cancel()
        self.checkpoint(force=True)
        # A resize or page transition can briefly unexpose the dock. Release
        # textures immediately, but retain the last pose for short absences.
        if (not name and self.life and self.panel.prefs.petPresentation == "pet"
                and not self.life.phase.startswith("sleep") and not self.life.reaction):
            self.life.pending = None
            self.life.aside = ""
            self.paused = self.life
        self.events = self.life = None
        self.baseline = True
        self.connected = None
        self.selected, self.motion = name, motion
        self.display, self.props, self.failed = [], [], False
        self.statusChanged.emit()
        if name not in NAMES:
            return
        prior, self.paused = self.paused, None
        if prior and motion and prior.name == name and now() - self.stamps[name] < 40000:
            self.life = prior
            self.props = prior.pack["props"]
            self.events = PetEvents()
            self.last_tick = now()
            self.publish()
            return
        token = self.generation
        self.loading = self.panel.preference_worker.submit(prepare, name, self.path if self.states is None else None)
        self.loading.add_done_callback(lambda future: self.loaded.emit(token, future))

    @Slot(int, object)
    def install(self, token, future):
        if self.closed or token != self.generation:
            return
        self.loading = None
        if future.exception():
            self.resourceError()
            return
        pack, states = future.result()
        if states is not None:
            self.states = states
        self.props = pack["props"]
        if self.motion:
            saved = self.states.get(self.selected)
            try:
                if self.selected in self.stamps:
                    gap = now() - self.stamps[self.selected]
                else:
                    gap = utc() - saved["savedAtUtcMs"] if saved else 0
                self.life = PetLife(pack, saved, gap)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                self.warn()
                self.life = PetLife(pack)
            self.events = PetEvents()
            self.last_tick = now()
            self.publish()
        else:
            self.present(pack)

    @Slot()
    def resourceError(self):
        self.warn()
        self.timer.stop()
        self.checkpoint(force=True)
        self.life = self.events = None
        self.failed = True
        self.statusChanged.emit()

    def checkpoint(self, force=False):
        if not self.life:
            return
        stamp = now()
        if not force and stamp - self.last_save < 15000:
            return
        self.stamps[self.selected] = self.last_save = stamp
        self.states[self.selected] = dict(self.life.snapshot(), savedAtUtcMs=utc())
        self.life.dirty = False
        if self.writing is not None and not self.writing.done():
            self.pending_write = True
        else:
            self.save()

    def save(self):
        self.pending_write = False
        self.writing = self.panel.preference_worker.submit(write_state, self.path, self.states.copy())
        self.writing.add_done_callback(self.written.emit)

    @Slot(object)
    def finish_write(self, future):
        if future.exception():
            self.warn()
        if not self.closed and self.writing is future and self.pending_write:
            self.save()

    def close(self):
        self.select("", False)
        self.closed = True
        self.paused = None
        if self.pending_write:
            self.save()

    def present(self, portrait=None):
        life = self.life
        if life:
            # Send the selected atlas region, not decoded pixels. Prefetch
            # only the next different page, never the entire cast.
            frames = life.pack["frames"]
            cell = frames[life.pose]
            upcoming = next((frames[f][0] for f, _ in life.track[life.index + 1:]
                             if frames[f][0] != cell[0]), -1)
            a, b, c = life.station_state()
            job = life.activity if life.phase in HOLDING else ""
            # A planted boot must stay put for the entire exposure, even if
            # another event republishes it. Only the deck glides between poses.
            glide = life.phase == "travel" and not life.step
            duration = sum(ms for _, ms in life.track) * life.tempo
            remaining = life.hold + sum(ms for _, ms in life.track[life.index + 1:]) * life.tempo
            elapsed = max(0., duration - remaining)
            display = dict(cell=cell, upcoming=upcoming,
                           pose=life.pose, phase=life.phase,
                           clip=life.clip, job=job, reaction=life.reaction,
                           stations=a + 3*b + 9*c + 13, step=life.step,
                           origin=life.origin if glide else life.x,
                           target=91 * life.destination if glide else life.x,
                           elapsed=elapsed, duration=duration,
                           workStart=life.clock - life.work_at - elapsed if job else 0)
        else:
            display = dict(cell=portrait["frames"][0], upcoming=-1,
                           pose=0, phase="rest", clip="hold", job="", reaction="", stations=13,
                           step=0, origin=0, target=0, elapsed=0, duration=0, workStart=0)
        display["name"] = (life.pack if life else portrait)["name"]
        display["aside"] = life.aside if life and life.clock - life.aside_at < 3100 else ""
        display["asideAt"] = life.aside_at if display["aside"] else -1
        display["sheets"] = [p["file"] for p in (life.pack if life else portrait)["pages"]]
        if self.display != display:
            self.display = display
            self.frameChanged.emit(display)

    def publish(self):
        life = self.life
        self.present()
        if self.life is life:
            # Layout and delivery are part of the current frame's budget.
            self.timer.start(max(1, math.ceil(self.last_tick + life.hold - now())))
            if life.dirty:
                self.checkpoint()

    def advance(self):
        stamp = now()
        elapsed = stamp - self.last_tick
        if elapsed > self.life.hold + 2000:
            # One safe pose after suspend or a long stall, no catch-up paints.
            self.life = PetLife(self.life.pack, self.life.snapshot(), elapsed)
            self.events = PetEvents()
        else:
            # Compensate for normal timer jitter, but never rush the next
            # drawing to catch up with a blocked UI thread.
            self.life.advance(self.life.hold if elapsed > self.life.hold + 16 else elapsed)
        self.last_tick = stamp

    @Slot()
    def tick(self):
        if self.life:
            self.advance()
            self.publish()

    @Slot(str, bool, result=bool)
    def interact(self, kind, left):
        if not self.life:
            return False
        self.advance()
        self.life.presence()
        accepted = kind in ("tap", "notice") and self.life.offer(kind, "Left" if left else "Right")
        self.publish()
        return accepted

    def fields(self):
        if self.events is None:
            return {}
        return dict(activity_epoch=self.events.epoch, activity_cursor=self.events.sequence)

    def disconnect_events(self):
        if self.events:
            self.events = PetEvents()
            self.life.clear_remote_event()
            self.connected = None

    @Slot(str)
    def connection(self, channel):
        if not self.life:
            return
        if channel in ("connected", "recent_activity"):
            online = True
        elif channel == "disconnected":
            online = False
        else:
            return
        previous, self.connected = self.connected, online
        if previous is not None and previous != online:
            self.advance()
            self.life.offer("back" if online else "lost")
            self.publish()

    def accept(self, data):
        if self.events is None or not data.get("activity"):
            return
        batch = data["activity"]
        self.baseline = batch["gap"] or self.events.epoch != batch["epoch"]
        if self.baseline:
            self.life.clear_remote_event()
        for kind in self.events.receive(batch, now()):
            self.signal(kind)

    def notice(self, kind, identifier):
        if not self.events or not self.events.epoch or not identifier:
            return
        key = kind, identifier
        if key not in self.events.notices:
            self.events.notices.append(key)
            if not self.baseline:
                self.signal(kind)

    def signal(self, kind):
        self.advance()
        if self.events.epoch:
            self.life.offer(kind)
        self.publish()
