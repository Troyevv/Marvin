"""Bounded ordinary-user directory reads. The SQLite owner alone issues and retires tickets."""

from collections import deque
from dataclasses import dataclass
from itertools import islice
import os
import queue
import threading
import time


@dataclass
class Ticket:
    job: int
    folder: str
    serial: int
    deep: bool
    fid: str
    generation: int
    had_children: bool
    sequence: int = 0
    comparison: object = None
    terminal_ns: int | None = None


@dataclass
class Page:
    job: int
    rows: list
    done: bool
    error: Exception | int | None
    enumerate_ns: int
    skipped: int = 0


class DirectoryLeases:
    """FIFO admission to a process-wide reader budget, owned by the SQLite scheduler."""

    def __init__(self):
        self.waiters = deque()
        self.active = {}

    def claim(self, token, requested):
        if token not in self.waiters:
            self.waiters.append(token)
        free = 4 - sum(lease[0] for lease in self.active.values())
        if self.waiters[0] != token or len(self.active) >= 2 or not free:
            return 0
        self.waiters.popleft()
        workers = min(free, requested)
        self.active[token] = [workers, 0, time.monotonic()]
        return workers

    def synchronous(self, token):
        self.active[token][0] = 1

    def issued(self, token):
        self.active[token][1] += 1

    def must_yield(self, token):
        _, count, started = self.active[token]
        return bool(self.waiters) and (count >= 8 or time.monotonic() - started >= 0.25)

    def release(self, token):
        self.active.pop(token, None)
        if token in self.waiters:
            self.waiters.remove(token)


def set_writer_background(enabled):
    """Change only the owning Windows thread's I/O and scheduler priorities."""
    if os.name == "nt":
        import ctypes
        # THREAD_MODE_BACKGROUND_BEGIN and THREAD_MODE_BACKGROUND_END apply to
        # the current thread only and restore the prior scheduling priorities.
        ctypes.windll.kernel32.SetThreadPriority(-2, 0x10000 if enabled else 0x20000)


def open_native(scope, token, workers):
    if os.name == "nt":
        from .native_directory_scan import NativeDirectoryScan, NativeUnavailable
        try:
            return NativeDirectoryScan(scope, token, workers=workers)
        except NativeUnavailable:
            pass
    return None


class DirectoryPipeline:
    """A native pool and its consumer, or one streaming iterator on unsupported hosts."""

    def __init__(self, scope, token, authorize, records, observe, wake, workers, use_native=True, clock=time.perf_counter_ns):
        self.scope, self.token = scope, token
        self.authorize, self.records, self.observe, self.wake = authorize, records, observe, wake
        self.jobs = {}
        self.rejected = deque()
        self.clock = clock
        self.workers = workers
        self.requested_workers = workers
        self.closed = threading.Event()
        self.pages = queue.Queue(maxsize=max(2, workers * 2))
        self.native = open_native(scope, token, workers) if use_native else None
        self.thread = None
        self.iterator = None
        self.failure = None
        self.guard = threading.Lock()
        self.backend = "native_directory" if self.native is not None else "directory_metadata"
        if self.native is not None:
            self.thread = threading.Thread(target=self._pump, name="index-directory-pages", daemon=True)
            try:
                self.thread.start()
            except BaseException:
                self.native.close()
                raise

    @property
    def capacity(self):
        return 2 * self.workers if self.native is not None else 1

    def submit(self, ticket):
        with self.guard:
            if self.closed.is_set() or len(self.jobs) >= self.capacity:
                return False
            if self.native is not None:
                try:
                    if not self.native.submit(ticket.job, ticket.folder, int(ticket.fid)):
                        return False
                except (OSError, ValueError) as exc:
                    # A retained child can disappear or fall outside today's
                    # policy before it reaches the native queue. The authorized
                    # siblings still own valid tickets on the same drive.
                    self.authorize()
                    self.rejected.append(Page(ticket.job, [], True, exc, 0))
            self.jobs[ticket.job] = ticket
            return True

    def _observe(self, page):
        self.authorize()
        with self.guard:
            ticket = self.jobs.get(page.job)
            if ticket is None or self.closed.is_set():
                return False
            if (page.done or page.error or page.skipped) and ticket.terminal_ns is None:
                # The reader accepted this ticket's terminal page. SQLite may lag behind.
                ticket.terminal_ns = self.clock()
            if not page.error:
                self.observe(ticket, page, ticket.sequence)
                ticket.sequence += 1
            return True

    def _pump(self):
        try:
            while not self.closed.is_set():
                page = self.native.poll(timeout_ms=50)
                if page is None or not self._observe(page):
                    continue
                while not self.closed.is_set():
                    try:
                        self.pages.put(page, timeout=0.05)
                        self.wake()
                        break
                    except queue.Full:
                        continue
        except Exception as exc:
            self.failure = exc
            self.wake()

    def poll(self):
        if self.failure is not None:
            raise self.failure
        if self.rejected:
            return self.rejected.popleft()
        if self.native is not None:
            try:
                return self.pages.get_nowait()
            except queue.Empty:
                return None
        if not self.jobs:
            return None
        ticket = next(iter(self.jobs.values()))
        started = time.perf_counter_ns()
        try:
            if self.iterator is None:
                self.iterator = iter(self.records(self.scope, self.token, ticket.folder, self.authorize, ticket.fid))
            rows = list(islice(self.iterator, 256))
            page = Page(ticket.job, rows, len(rows) < 256, None, time.perf_counter_ns() - started)
        except (OSError, ValueError) as exc:
            page = Page(ticket.job, [], True, exc, time.perf_counter_ns() - started)
        self._observe(page)
        return page

    def finish(self, job):
        with self.guard:
            self.jobs.pop(job, None)
        if self.iterator is not None:
            self.iterator.close()
            self.iterator = None

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        if self.native is not None:
            self.native.cancel()
            self.thread.join()
            self.native.close()
        elif self.iterator is not None:
            self.iterator.close()
        self.jobs.clear()
