"""Bounded local stall evidence. No payload, SQL, exception or user text."""
from collections import deque
from contextvars import ContextVar
import ctypes
import json
import os
import secrets
import sys
import threading
import time

from .config import atomic_write

CAPACITY = 256
FILE_LIMIT = 256 * 1024
RETENTION = 7 * 86400
PAGES = ("unknown", "overview", "modules", "tasks", "history", "settings", "media",
         "briefing", "onboarding", "releaseHistory")
OPERATIONS = ("other", "status", "connection_status", "panel_events", "history", "task_list",
              "dot_panel", "game_projection", "steam", "media", "system_monitor", "audit",
              "edgpt_notebook", "system_inspection", "module", "shutdown", "update_action",
              "pr_handoff", "job_get", "operation_get", "message_get")
STAGES = ("queue", "worker", "connect", "hello", "write", "reply", "decode", "finish",
          "accept", "admit", "dispatch", "store_lock", "store", "busy", "loader", "frame",
          "data", "revoke", "hidden", "error", "cancel", "observer_gap", "suspend")
STATES = ("building", "visible", "minimized", "hidden", "closing")
NATIVE = ("unknown", "responsive", "timeout", "lost", "observer_gap", "suspend")
trace = ContextVar("ui_trace", default=(0, 0))
_events = deque(maxlen=CAPACITY)
_enabled = False
_block = None


def ms():
    return time.perf_counter_ns() // 1_000_000


def code(table, value):
    return table.index(value) if value in table else 0


def mark(stage, start=None, *, depth=0, size=0, context=None, end=None):
    if not _enabled or stage not in STAGES:
        return
    now = ms() if end is None else end
    ident, op = context or trace.get()
    _events.append((now, threading.get_native_id(), ident, op, STAGES.index(stage),
                    0 if start is None else max(0, now-start), min(depth, 255),
                    min(23, size.bit_length())))


class Block:
    """One GUI publisher, one observer. Aligned 64-bit sequence on supported x64.

    An odd or changed sequence means an interrupted copy. Never spin on a
    suspended writer or acquire a process-shared lock to collect diagnostics.
    """
    def __init__(self, ctx):
        self.generation = secrets.randbits(52)
        self.values = ctx.RawArray("q", 12)
        self.events = ctx.RawArray("q", CAPACITY * 8)

    def publish(self, state, page, hwnd, now=None):
        now = ms() if now is None else now
        a = self.values
        a[0] += 1
        if a[2] and a[5] != STATES.index("building") and state != "closing" and now - a[2] > 350:
            a[7] += 1
            a[8] = a[2]
            a[9] = now
        a[1:7] = (self.generation, now, threading.get_native_id(), hwnd,
                  code(STATES, state), code(PAGES, page))
        # Worker threads append only numeric tuples to the local deque.
        for _ in range(len(_events)):
            i = a[10] % CAPACITY * 8
            self.events[i:i+8] = _events.popleft()
            a[10] += 1
        a[0] += 1

    def snapshot(self, details=False):
        a = self.values[:]
        if a[0] % 2 or a[1] != self.generation:
            return None
        rows = []
        if details:
            for n in range(max(0, a[10]-CAPACITY), a[10]):
                i = n % CAPACITY * 8
                rows.append(self.events[i:i+8])
        return (a, rows) if self.values[0] == a[0] else None


def panel_entry(channel, access, block, target, args):
    global _block, _enabled
    _block = block
    _enabled = block is not None
    target(channel, access, *args)


def block():
    return _block


def awake_ms():
    # QPC continues through sleep on Windows. Do not infer suspend merely
    # because a VM or both Python processes missed several deadlines.
    if os.name == "nt":
        ticks = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(ticks)):
            return ticks.value // 10000
    return None


def native_probe(pid, tid, hwnd):
    if os.name != "nt" or not hwnd:
        return 0
    api = ctypes.WinDLL("user32", use_last_error=True)
    owner = ctypes.c_ulong()
    handle = ctypes.c_void_p(hwnd)
    if api.GetWindowThreadProcessId(handle, ctypes.byref(owner)) != tid or owner.value != pid:
        return NATIVE.index("lost")
    if api.SendMessageTimeoutW(handle, 0, 0, 0, 0x22, 40, None):
        return NATIVE.index("responsive")
    return NATIVE.index("timeout" if ctypes.get_last_error() == 1460 else "lost")


def files(profile):
    return [profile / f"ui-stall-{slot}.json" for slot in range(2)]


def export(profile):
    # Treat disk as untrusted. Never echo arbitrary keys, strings or nested data
    # from a file substituted after collection into the explicit local export.
    reports = []
    for path in files(profile):
        try:
            if time.time() - path.stat().st_mtime > RETENTION:
                continue
            with path.open("rb") as stream:
                raw = stream.read(FILE_LIMIT + 1)
            if len(raw) > FILE_LIMIT:
                continue
            item = json.loads(raw)
            clean = {}
            for name, width, count in (("episode", 16, 1), ("panel", 8, CAPACITY),
                                       ("runtime", 8, CAPACITY), ("resources", 7, 24)):
                rows = item[name]
                if (type(rows) is not list or len(rows) > count or
                        not all(type(row) is list and len(row) == width and
                                all(type(v) is int and -1 <= v < 2**63 for v in row) for row in rows)):
                    raise ValueError
                clean[name] = rows
            episode, = clean["episode"]
            if (not 0 <= episode[5] < len(STATES) or not 0 <= episode[6] < len(PAGES)
                    or not 0 <= episode[11] < len(NATIVE)):
                continue
            if any(not (0 <= row[3] < len(OPERATIONS) and 0 <= row[4] < len(STAGES)
                        and 0 <= row[6] <= 255 and 0 <= row[7] <= 23)
                   for row in clean["panel"] + clean["runtime"]):
                continue
            reports.append(dict(clean, cause="unknown"))
        except (ValueError, KeyError, TypeError, RecursionError, OSError):
            continue
    return dict(version=1, pages=PAGES, states=STATES, operations=OPERATIONS,
                stages=STAGES, native=NATIVE, reports=reports)


class Observer:
    def __init__(self, profile, block, process):
        self.profile, self.block, self.process = profile, block, process
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="ui-observer", daemon=True)
        self.samples = deque(maxlen=24)
        self.last = self.seen = self.start = self.last_write = self.suppressed = 0
        self.native = 0
        self.awake = self.previous = None

    def run(self):
        global _enabled
        from . import storage
        _enabled = True
        storage.store_observer = sys.modules[__name__]
        next_sample = cleanup = 0
        try:
            while not self.stop.wait(.1) and self.process.is_alive():
                now = ms()
                if now >= cleanup:
                    for path in files(self.profile):
                        try:
                            if time.time() - path.stat().st_mtime > RETENTION:
                                path.unlink()
                        except OSError:
                            pass
                    cleanup = now + 3600000
                if now >= next_sample:
                    self.resources(now)
                    next_sample = now + 5000
                self.poll(now)
            if self.start and not self.stop.is_set():
                self.record(self.previous, self.start, ms(), recovered=False)
        finally:
            storage.store_observer = None
            _enabled = False

    def resources(self, now):
        import psutil
        for pid in (os.getpid(), self.process.pid):
            try:
                proc = psutil.Process(pid)
                with proc.oneshot():
                    info, cpu = proc.memory_info(), proc.cpu_times()
                    self.samples.append((now, pid, int((cpu.user+cpu.system)*1000), info.rss,
                                         getattr(info, "private", -1), proc.num_threads(),
                                         proc.num_handles() if os.name == "nt" else -1))
            except (OSError, psutil.Error):
                pass

    def poll(self, now):
        snapshot = self.block.snapshot()
        if not snapshot:
            return
        a, _ = snapshot
        _, generation, beat, tid, hwnd, state, page, count, previous, recovered = a[:10]
        awake = awake_ms()
        if self.last and now-self.last > 350:
            suspended = (awake is not None and self.awake is not None and
                         now-self.last-(awake-self.awake) > 250)
            self.native = NATIVE.index("suspend" if suspended else "observer_gap")
            mark(NATIVE[self.native], self.last)
        self.last, self.awake, self.previous = now, awake, a
        if state in (STATES.index("building"), STATES.index("closing")):
            self.seen = count
            self.start = self.native = 0
            return
        if count != self.seen:
            self.suppressed += max(0, count-self.seen-1)
            self.seen = count
            self.record(a, previous, recovered)
            self.start = self.native = 0
        if now-beat > 350 and not self.start:
            self.start = beat
            if not self.native:
                self.native = native_probe(self.process.pid, tid, hwnd)
        elif now-beat <= 350:
            self.native = 0

    def record(self, a, start, end, *, recovered=True):
        if self.last_write and end-self.last_write < 60000:
            self.suppressed += 1
            return
        snap = self.block.snapshot(details=True)
        # A dead writer can leave an odd sequence. Retain the last complete
        # header, never any partially published event rows.
        rows = snap[1] if snap else []
        # The last observed beat and the first recovered one bound the episode.
        # Neither an overlapped operation nor a missed sample establishes cause.
        episode = [int(time.time()), os.getpid(), self.process.pid, a[1], a[3], a[5], a[6],
                   start, end, end-start, end-start-100, self.native, a[7], self.suppressed, self.last, int(recovered)]
        raw = json.dumps(dict(episode=[episode], panel=rows, runtime=list(_events),
                              resources=list(self.samples)), separators=(",", ":")).encode()
        self.last_write = end
        try:
            paths = files(self.profile)
            target = min(paths, key=lambda p: p.stat().st_mtime if p.exists() else 0)
            if len(raw) <= FILE_LIMIT:
                atomic_write(target, raw)
                self.suppressed = 0
        except OSError:
            self.suppressed += 1
