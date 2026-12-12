"""Measure native CPython GIL acquisition alongside one Qt wait at a time."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import sys
import time
import uuid

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def native_delays(library, duration):
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Probe requires the pinned CPython 3.12 ABI")
    sample = ctypes.CDLL(str(library)).sample_gil
    sample.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_double),
                       ctypes.c_int, ctypes.c_double]
    sample.restype = ctypes.c_int
    values = (ctypes.c_double * 2048)()
    count = sample(ctypes.pythonapi.PyGILState_Ensure, ctypes.pythonapi.PyGILState_Release,
                   values, len(values), duration)
    if not 0 < count < len(values):
        raise RuntimeError("Invalid native probe interval")
    return [round(x, 3) for x in values[:count]]


def calibrate(library, record):
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen("qa-" + uuid.uuid4().hex):
        raise RuntimeError(server.errorString())
    client = QLocalSocket()
    try:
        # A silent client for the independent, already-connected read control.
        client.connectToServer(server.serverName())
        if not client.waitForConnected(1500):
            raise RuntimeError("QA client failed to connect")
        if not server.hasPendingConnections():
            server.waitForNewConnection(1500)
        peer = server.nextPendingConnection()
        if peer is None:
            raise RuntimeError("Missing QA peer")
        with ThreadPoolExecutor(max_workers=1) as pool:
            for mode, ms in (("sleep", 150), ("accept", 50), ("accept", 150),
                             ("accept", 300), ("read", 150), ("event", 150)):
                samples = pool.submit(native_delays, library, 8 * (ms + 10) / 1000 + .25)
                time.sleep(.05)
                waits = []
                for _ in range(8):
                    start = time.perf_counter()
                    if mode == "accept":
                        server.waitForNewConnection(ms)
                    elif mode == "read":
                        peer.waitForReadyRead(ms)
                    elif mode == "event":
                        # Only the calibration needs a bounded wait. The actual
                        # event listener has no timer.
                        loop = QEventLoop()
                        QTimer.singleShot(ms, loop.quit)
                        loop.exec()
                    else:
                        time.sleep(ms / 1000)
                    waits.append(round(1000 * (time.perf_counter() - start), 3))
                    time.sleep(.01)
                delays = samples.result()
                record(kind="gil", mode=mode, timeout_ms=ms, elapsed_ms=waits,
                       acquisitions_ms=delays, worst_ms=max(delays),
                       long_waits=sum(x > .7 * ms for x in delays))
    finally:
        client.abort()
        server.close()
