"""Observe complete panel snapshots without locking out the publisher."""
import json
import os
import time


def read(path):
    if os.name != "nt":
        return json.loads(path.read_bytes())

    import ctypes
    import pywintypes
    import win32con
    import win32file

    # An open handle keeps the previous snapshot readable through an atomic
    # replacement. Neither observer owns the path or creates directory events.
    try:
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_DELETE,
            None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
        try:
            _, raw = win32file.ReadFile(handle, 4096)
        finally:
            handle.Close()
    except pywintypes.error as exc:
        raise ctypes.WinError(exc.winerror) from exc
    return json.loads(raw)


def publish(path, data):
    from .transaction import write

    # The panel has one ordered export worker. An old viewer may still open
    # the file without delete sharing, but its lock cannot veto publication.
    for attempt in range(5):
        try:
            write(path, data)
            return
        except PermissionError as error:
            if attempt == 4 or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(0.05)
