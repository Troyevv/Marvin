"""One disposable peer per trial. Product protocol, handlers for QA only."""
import asyncio
from contextlib import ExitStack, closing
import os
import shutil
import threading
import time

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Qt, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from marvin.core import ipc
from marvin.core.jobs import Jobs
from marvin.core.storage import SCHEMAS, Store
from marvin.updates import transaction as tx


class Wake(QObject):
    stop = Signal()


class EventRead:
    """Optional second treatment. Preserve the protocol's remaining deadline."""
    def __init__(self, socket):
        self.socket = socket

    def __getattr__(self, name):
        return getattr(self.socket, name)

    def waitForReadyRead(self, ms):
        sock = self.socket
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setTimerType(Qt.TimerType.PreciseTimer)
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        sock.readyRead.connect(loop.quit)
        sock.disconnected.connect(loop.quit)
        try:
            if not sock.bytesAvailable() and sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
                deadline.start(ms)
                loop.exec()
            return bool(sock.bytesAvailable())
        finally:
            deadline.stop()
            sock.readyRead.disconnect(loop.quit)
            sock.disconnected.disconnect(loop.quit)


def event_listener(server, *, event_read):
    """Only invoked in a fresh benchmark child, before starting its single Server."""
    wake = Wake()

    class Stop(threading.Event):
        def set(self):
            super().set()
            wake.stop.emit()

    class Listener(QLocalServer):
        def __init__(self):
            super().__init__()
            self.events = QEventLoop(self)
            self.newConnection.connect(self.events.quit)
            wake.stop.connect(self.events.quit, Qt.ConnectionType.QueuedConnection)

        def nextPendingConnection(self):
            sock = super().nextPendingConnection()
            return EventRead(sock) if event_read and sock is not None else sock

        def waitForNewConnection(self, _timeout):
            # The outer loop drains already queued connections. A stop racing
            # entry is either visible here or delivered to exec by queued signal.
            if not self.hasPendingConnections() and not server.stop_event.is_set():
                self.events.exec()
            return self.hasPendingConnections()

    server.stop_event = Stop()
    ipc.QLocalServer = Listener


class ObservedJobs(Jobs):
    """Notify the experiment at the last real checkpoint without querying in a loop."""
    def checkpoint(self, db, job, kind, step, databases):
        state = super().checkpoint(db, job, kind, step, databases)
        if state == "succeeded" and job == self.last:
            self.loop.call_soon_threadsafe(self.done.set)
        return state


async def run_jobs(profile, recovery):
    with ExitStack() as stack:
        stores = {name: stack.enter_context(closing(Store(profile, name))) for name in SCHEMAS}
        jobs = ObservedJobs(stores, profile)
        jobs.loop, jobs.done = asyncio.get_running_loop(), asyncio.Event()
        if recovery:
            ids = [recovery]
        else:
            ids = [jobs.submit("verify_storage" if i % 2 == 0 else "backup", f"qa-{i}") for i in range(6)]
        jobs.last = ids[-1]
        await jobs.start()
        try:
            await asyncio.wait_for(jobs.done.wait(), timeout=60)
        finally:
            await jobs.stop()
        for identifier in ids:
            row = jobs.get(identifier)
            if row["state"] != "succeeded" or row["checkpoint"] != (1 if recovery else len(stores)):
                raise RuntimeError("Missing Core checkpoint")
            if row["kind"] == "backup":
                copies = (profile / "backups" / identifier).glob("*.sqlite")
                if {p.stem for p in copies} != set(stores):
                    raise RuntimeError("Missing backup")
        return len(ids)


def thread_load():
    # Fixed work, including a GIL handoff for each simulated I/O completion.
    gaps = []
    for _ in range(80):
        start = time.perf_counter()
        sum(x * x for x in range(10000))
        time.sleep(.005)
        gaps.append(round(1000 * (time.perf_counter() - start), 3))
    return gaps


async def serve(pipe, mode, profile, source):
    async def status(command):
        if command.op != "status":
            raise ValueError("unsupported")
        return {"pid": os.getpid()}

    server = ipc.Server(profile, status)
    if mode in {"event", "event-read"}:
        event_listener(server, event_read=mode == "event-read")
    await asyncio.to_thread(server.start)
    pipe.send("ready")
    try:
        while True:
            command, value = await asyncio.to_thread(pipe.recv)
            start = time.perf_counter()
            result = None
            if command == "close":
                break
            if command == "mark":
                # Monotonic time is shared by processes on supported hosts.
                result = round(1000 * (start - value), 3)
            elif command == "size":
                result = await asyncio.to_thread(tx.size, source)
            elif command == "copy":
                await asyncio.to_thread(shutil.copytree, source, profile / "copy",
                                        ignore=shutil.ignore_patterns("__pycache__"))
            elif command == "cleanup":
                await asyncio.to_thread(shutil.rmtree, profile / "copy")
            elif command == "threads":
                result = await asyncio.gather(*(asyncio.to_thread(thread_load) for _ in range(2)))
            elif command == "jobs":
                result = await run_jobs(profile, value)
            elif command == "claim":
                with closing(Store(profile, "core")) as core:
                    jobs = Jobs({"core": core}, profile)
                    result = jobs.submit("verify_storage", "crash-recovery")
                    if core.run(jobs.claim)[0] != result:
                        raise RuntimeError("No running job before crash")
            else:
                raise ValueError(command)
            pipe.send((round(time.perf_counter() - start, 4), result))
    finally:
        await server.close()
        if server.thread.is_alive() or (profile / "instance.json").exists():
            raise RuntimeError("Listener or endpoint survived close")
    pipe.send("closed")


def worker(pipe, mode, profile, source):
    app = QCoreApplication([])
    with pipe:
        asyncio.run(serve(pipe, mode, profile, source))
