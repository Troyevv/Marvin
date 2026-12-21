"""Read-only Core Audio notifications for the default Windows output."""

import ctypes as c
import logging
import os
from contextlib import ExitStack
from threading import Event, Thread

from PySide6.QtCore import QObject, Signal, Slot

from marvin.media.audio import Float, Ptr, UInt, guid, invoke, out, release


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
                self.publish(*state)
        return 0


def listen(stop, publish):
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
            callback.previous = (out(volume, 9, kind=Float).value, bool(out(volume, 15, kind=UInt).value))
            invoke(volume, 3, callback.pointer)
            stack.callback(invoke, volume, 4, callback.pointer)
            stop.wait()
    except OSError:
        # Windows can lose an endpoint mid-subscription, e.g. Bluetooth.
        logging.getLogger(__name__).debug("Audio output disconnected", exc_info=True)
    finally:
        ole.CoUninitialize()


class OutputMonitor(QObject):
    changed = Signal(int, bool)
    received = Signal(object, float, bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.devices = self.stop = self.worker = self.output_id = None
        self.received.connect(self.deliver)

    @Slot(object, float, bool)
    def deliver(self, token, level, muted):
        if token is self.stop and token is not None and 0 <= level <= 1:
            self.changed.emit(round(level * 100), muted)

    def enable(self, enabled):
        if os.name != "nt" or enabled == (self.devices is not None):
            return
        if enabled:
            from PySide6.QtMultimedia import QMediaDevices
            self.devices = QMediaDevices(self)
            self.devices.audioOutputsChanged.connect(self.rebind)
            self.rebind()
        else:
            self.devices.audioOutputsChanged.disconnect(self.rebind)
            self.devices.deleteLater()
            self.devices = None
            self.rebind()

    @Slot()
    def rebind(self):
        current = bytes(self.devices.defaultAudioOutput().id()) if self.devices is not None else None
        if current == self.output_id and self.worker and self.worker.is_alive():
            return
        self.output_id = current
        if self.stop is not None:
            self.stop.set()
            self.stop = None
        if self.devices is not None:
            token = self.stop = Event()

            def publish(level, muted):
                if not token.is_set():
                    self.received.emit(token, level, muted)

            self.worker = Thread(target=listen, args=(token, publish), name="media-output", daemon=True)
            self.worker.start()

    def close(self):
        self.enable(False)
        if self.worker:
            self.worker.join(timeout=1)
