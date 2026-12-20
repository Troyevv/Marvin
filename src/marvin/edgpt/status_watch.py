"""Wake the serialized collector for an active sampler, without scanning the archive."""

import math
import os
import threading
import time

from .journal import signature


def stamp(path):
    try:
        return signature(path.stat())
    except (OSError, ValueError):
        return None


def confirmed_status(collector, db, session, *, immediate=False):
    """The watchdog covers successful source reads, not time since movement."""
    if (not collector or not collector.continuous_seq or collector.directory_error
            or time.monotonic_ns() - collector.checked_ns > 5_000_000_000):
        return None
    if not immediate:
        journal = db.execute("SELECT filename FROM observations WHERE seq=?",
                             (session["last_seq"],)).fetchone()
        if not journal or not journal[0] or not stamp(collector.directory / journal[0]):
            return None
    return collector.continuous_seq


class StatusWatch:
    """One outstanding directory read. Reconcile normally even if notifications fail."""

    def __init__(self, path):
        self.path = path
        self.interrupted = threading.Event()
        self.handle = None
        if os.name == "nt":
            import pywintypes
            import win32event
            import win32file

            self.buffer = win32file.AllocateReadBuffer(8192)
            self.stop_event = win32event.CreateEvent(None, True, False, None)
            self.io = pywintypes.OVERLAPPED()
            self.io.hEvent = win32event.CreateEvent(None, True, False, None)
            try:
                # FILE_LIST_DIRECTORY, share read/write/delete, backup semantics + overlapped
                self.handle = win32file.CreateFile(str(path.parent), 1, 7, None, 3, 0x42000000, None)
                self.arm()
            except (OSError, pywintypes.error):
                self.close()

    def arm(self):
        import win32event
        import win32file

        win32event.ResetEvent(self.io.hEvent)
        # Non-recursive. Name/size/last write include replacement by rename.
        win32file.ReadDirectoryChangesW(self.handle, self.buffer, False, 0x19, self.io)

    def wait(self, deadline, previous):
        """Return status, journal, or None at the next normal reconciliation."""
        if self.handle is not None:
            import pywintypes
            import win32event
            import win32file

            try:
                while (left := deadline - time.monotonic()) > 0:
                    events = (self.io.hEvent, self.stop_event)
                    if win32event.WaitForMultipleObjects(events, False, math.ceil(left * 1000)) != 0:
                        return None
                    length = win32file.GetOverlappedResult(self.handle, self.io, False)
                    names = {name.casefold() for _, name in win32file.FILE_NOTIFY_INFORMATION(
                        self.buffer, length)} if length else set()
                    self.arm()
                    if not length or any(n.startswith("journal.") and n.endswith(".log") for n in names):
                        return "journal"
                    if "status.json" in names:
                        return "status"
            except (OSError, pywintypes.error, ValueError):
                self.close()
        # Unsupported filesystem or non-Windows test host. Check metadata
        # only. Never run directory discovery/SQLite on this fallback timer.
        while (left := deadline - time.monotonic()) > 0:
            if stamp(self.path) != previous:
                return "status"
            if self.interrupted.wait(min(left, .04)):
                return None
        return None

    def interrupt(self):
        self.interrupted.set()
        if self.handle is not None:
            import win32event
            win32event.SetEvent(self.stop_event)

    def close(self):
        if self.handle is not None:
            import ctypes
            from ctypes import wintypes
            import pywintypes
            import win32file

            ctypes.windll.kernel32.CancelIoEx(wintypes.HANDLE(int(self.handle)), None)
            try:
                win32file.GetOverlappedResult(self.handle, self.io, True)
            except (OSError, pywintypes.error):
                pass
            self.handle.Close()
            self.handle = None
        if getattr(self, "io", None) is not None:
            self.io.hEvent.Close()
            self.stop_event.Close()
            self.io = None
