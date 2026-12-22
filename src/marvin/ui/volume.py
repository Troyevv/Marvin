"""Default Windows output and opt-in handling of the three volume keys."""

import ctypes as c
import logging
import os
from contextlib import ExitStack
from queue import SimpleQueue
from threading import Event, Thread
from uuid import uuid4

from PySide6.QtCore import QObject, Signal, Slot

from marvin.media.audio import Float, Ptr, UInt, guid, invoke, out, release


MUTE, DOWN, UP = 0xAD, 0xAE, 0xAF
VOLUME_KEYS = (MUTE, DOWN, UP)
# Distinguish our writes from unrelated endpoint changes. The worker
# confirms one final state even if a key changes both level and mute.
CONTEXT = guid(str(uuid4()))


def read_output(volume):
    return out(volume, 9, kind=Float).value, bool(out(volume, 15, kind=UInt).value)


def adjust(volume, key):
    if key not in VOLUME_KEYS:
        raise ValueError("Unexpected volume key")
    context = c.pointer(CONTEXT)
    muted = bool(out(volume, 15, kind=UInt).value)
    if key == MUTE:
        invoke(volume, 14, UInt(not muted), context)  # SetMute
    else:
        invoke(volume, 17 if key == UP else 18, context)  # VolumeStepUp / VolumeStepDown
        if muted:
            invoke(volume, 14, UInt(0), context)
    return read_output(volume)


class VolumeNotification(c.Structure):
    # AUDIO_VOLUME_NOTIFICATION_DATA up to the variable channel array.
    _fields_ = [("context", c.c_ubyte * 16), ("muted", c.c_int32), ("level", Float)]


class EndpointCallback:
    """IAudioEndpointVolumeCallback. COM calls can arrive on any MTA thread."""

    # Keep a native callback alive until the endpoint releases its reference,
    # including a late release during output-device removal.
    retained = {}

    def __init__(self, publish):
        self.publish = publish
        self.references = 1
        self.previous = None
        call = getattr(c, "WINFUNCTYPE", c.CFUNCTYPE)
        self.methods = (
            call(c.c_int32, Ptr, Ptr, c.POINTER(Ptr))(self.query),
            call(UInt, Ptr)(self.add_ref),
            call(UInt, Ptr)(self.release),
            call(c.c_int32, Ptr, c.POINTER(VolumeNotification))(self.notify),
        )
        self.table = (Ptr * 4)(*(c.cast(fn, Ptr) for fn in self.methods))
        self.vtable = c.cast(self.table, Ptr)
        self.pointer = c.cast(c.pointer(self.vtable), Ptr)

    def query(self, this, iid, result):
        if c.string_at(iid, 16) not in (
            bytes(guid("00000000-0000-0000-C000-000000000046")),
            bytes(guid("657804FA-D6AD-4496-8A60-352752AF4F89")),
        ):
            result[0] = None
            return -2147467262  # E_NOINTERFACE
        result[0] = this
        self.add_ref(this)
        return 0

    def add_ref(self, _):
        self.retained[id(self)] = self
        self.references += 1
        return self.references

    def release(self, _):
        self.references -= 1
        if not self.references:
            self.retained.pop(id(self), None)
        return self.references

    def notify(self, _, data):
        if data:
            value = data.contents
            state = (value.level, bool(value.muted))
            if self.previous != state:
                self.previous = state
                if bytes(value.context) != bytes(CONTEXT):
                    self.publish(*state)
        return 0


def listen(stop, publish, ready, commands):
    """Own and release the entire subscription in one apartment, never in Qt."""
    ole = c.windll.ole32
    if ole.CoInitializeEx(None, 0) < 0:  # COINIT_MULTITHREADED
        return
    try:
        with ExitStack() as stack:
            enum = Ptr()
            if ole.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
                                               guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), c.byref(enum)):
                raise OSError("MMDeviceEnumerator unavailable")
            stack.callback(release, enum)
            device = out(enum, 4, UInt(0), UInt(0))  # eRender, eConsole
            stack.callback(release, device)
            volume = out(device, 3, c.pointer(guid("5CDF2C82-841E-4546-9722-0CF74078229A")), UInt(23), Ptr())
            stack.callback(release, volume)
            callback = EndpointCallback(publish)
            stack.callback(callback.release, callback.pointer)
            callback.previous = read_output(volume)
            invoke(volume, 3, callback.pointer)
            stack.callback(invoke, volume, 4, callback.pointer)
            ready()
            while not stop.is_set():
                key = commands.get()
                if stop.is_set():
                    break
                publish(*adjust(volume, key), True)
    except OSError:
        # Windows can lose an endpoint mid-subscription, e.g. Bluetooth.
        logging.getLogger(__name__).debug("Audio output disconnected", exc_info=True)
    finally:
        ole.CoUninitialize()


class OutputMonitor(QObject):
    changed = Signal(int, bool)
    confirmed = Signal(int, bool)
    received = Signal(object, float, bool, bool)
    available = Signal(object, bool)
    status = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.devices = self.stop = self.worker = self.output_id = None
        self.commands = None
        self.capture = False
        self.registered = {}
        self.base = 0x4020  # disjoint from the configurable Media shortcuts
        self.received.connect(self.deliver)
        self.available.connect(self.register)

    @Slot(object, float, bool, bool)
    def deliver(self, token, level, muted, controlled):
        if token is self.stop and token is not None and 0 <= level <= 1:
            if not controlled:
                self.changed.emit(round(level * 100), muted)
            elif self.registered:
                self.confirmed.emit(round(level * 100), muted)

    def release(self):
        for identifier in self.registered:
            c.windll.user32.UnregisterHotKey(None, identifier)
        self.registered.clear()

    @Slot(object, bool)
    def register(self, token, ready):
        if token is not self.stop or token is None or not self.capture:
            return
        if not ready:
            self.release()
            self.status.emit("Аудиовыход недоступен. Клавишами управляет Windows.")
            return
        if self.registered:
            return
        # A late WM_HOTKEY from the preceding binding must not reach a new device.
        self.base = self.base + 3 if self.base < 0x40F0 else 0x4020
        for identifier, key in enumerate(VOLUME_KEYS, self.base):
            flags = 0x4000 if key == MUTE else 0  # MOD_NOREPEAT only for mute
            if not c.windll.user32.RegisterHotKey(None, identifier, flags, key):
                self.release()
                self.status.emit("Клавиши громкости заняты. Управление осталось у Windows.")
                return
            self.registered[identifier] = key
        self.status.emit("")

    def hotkey(self, identifier, params):
        key = self.registered.get(identifier)
        if key is None or params & 0xF or (params >> 16) != key:
            return False
        self.commands.put(key)
        return True

    def enable(self, enabled, capture=False):
        if os.name != "nt":
            return
        capture = enabled and capture
        if enabled == (self.devices is not None) and capture == self.capture:
            return
        self.capture = capture
        if enabled and self.devices is None:
            from PySide6.QtMultimedia import QMediaDevices
            self.devices = QMediaDevices(self)
            self.devices.audioOutputsChanged.connect(self.rebind)
        elif not enabled and self.devices is not None:
            self.devices.audioOutputsChanged.disconnect(self.rebind)
            self.devices.deleteLater()
            self.devices = None
        self.rebind(force=True)

    @Slot()
    def rebind(self, force=False):
        current = bytes(self.devices.defaultAudioOutput().id()) if self.devices is not None else None
        if not force and current == self.output_id and self.worker and self.worker.is_alive():
            return
        self.release()
        self.status.emit("")
        self.output_id = current
        if self.stop is not None:
            self.stop.set()
            self.commands.put(None)
            self.stop = self.commands = None
        if self.devices is not None:
            token = self.stop = Event()
            commands = self.commands = SimpleQueue()

            def publish(level, muted, controlled=False):
                if not token.is_set():
                    self.received.emit(token, level, muted, controlled)

            def run():
                try:
                    listen(token, publish, lambda: self.available.emit(token, True), commands)
                finally:
                    if not token.is_set():
                        self.available.emit(token, False)

            self.worker = Thread(target=run, name="media-output", daemon=True)
            self.worker.start()

    def close(self):
        self.enable(False)
        if self.worker:
            self.worker.join(timeout=1)
