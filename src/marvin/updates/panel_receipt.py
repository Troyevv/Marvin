"""Synchronize the panel and its independent, read-only return observers."""
import json
import time
from contextlib import contextmanager

from PySide6.QtCore import QLockFile


@contextmanager
def _access(path, timeout):
    # Independent of update admission. Only the panel export thread may wait.
    lock = QLockFile(str(path.with_suffix(".lock")))
    lock.setStaleLockTime(0)
    if not lock.tryLock(timeout):
        raise BlockingIOError("Квитанция панели занята")
    try:
        yield
    finally:
        lock.unlock()


def read(path):
    with _access(path, 0):
        return json.loads(path.read_bytes())


def publish(path, data):
    from .transaction import write

    with _access(path, 1000):
        # A previous Stable's viewer may still open the file without this lock.
        for attempt in range(5):
            try:
                write(path, data)
                return
            except PermissionError as error:
                if attempt == 4 or getattr(error, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(0.05)
