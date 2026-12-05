"""Ordinary scan measurements for the current process and explicit local load policy."""

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
import threading
import time


@dataclass(frozen=True)
class Budget:
    workers: int
    pages: int
    batch_seconds: float
    delay: float


BUDGETS = {
    "background": Budget(2, 8, .045, .008),
    "game": Budget(1, 1, .015, .15),
    "requested": Budget(4, 24, .075, 0.0),
}
STAGES = ("admission", "schedule", "dispatch", "grant", "sql_state", "prune_check", "ticket_check",
          "publication_lock", "pin", "enumerate", "wait", "sql_apply", "sql_commit", "prune", "publish",
          "journal", "idle")
READER_PHASES = ("pin", "page", "size", "acl", "cache", "backpressure")


def fullscreen_direct3d():
    """A Windows exclusive-fullscreen signal, independent of process-list access."""
    if os.name != "nt":
        return False
    import ctypes
    state = ctypes.c_int()
    try:
        return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value == 3
    except (AttributeError, OSError):
        return False


@dataclass
class Scan:
    started: int
    explicit: bool = False
    reused: bool = False
    requested: bool = False
    backend: str | None = None
    enumerated: int = 0
    committed: int = 0
    worker_ns: int = 0
    wall: dict = field(default_factory=dict)
    marks: dict = field(default_factory=dict)
    accounted_until: int = field(init=False)
    phase: str = "unattributed"
    report_ns: int | None = None
    last_terminal_ns: int | None = None
    reader_ns: dict | None = None
    reader_counts: dict = field(default_factory=dict)
    def __post_init__(self):
        self.accounted_until = self.started

    @property
    def measuring(self):
        return not self.reused and "durable" not in self.marks

    def account_to(self, end, stage=None):
        """Consume one interval once, advancing the owner's monotonic accounting cursor."""
        if end > self.accounted_until:
            key = self.phase if stage is None else stage
            self.wall[key] = self.wall.get(key, 0) + end - self.accounted_until
            self.accounted_until = end

    def switch(self, now, phase):
        self.account_to(now)
        self.phase = phase


class IndexActivity:
    def __init__(self, module, *, clock=time.perf_counter_ns, fullscreen=fullscreen_direct3d):
        self.module = module
        self.clock = clock
        self.fullscreen = fullscreen
        self.fullscreen_until = 0
        self.exclusive = False
        self.scans = {}
        self.owner_turns = {}
        self.lock = threading.RLock()

    def _mode(self, token):
        settings = getattr(getattr(self.module, "monitor", None), "settings", {})
        policy = "game" if isinstance(settings, dict) and settings.get("file_index_quiet") else "background"
        scan = self.scans.get(token)
        if scan and scan.requested:
            return policy, "requested", "user"
        if policy == "game":
            return policy, "game", "setting"
        now = self.clock()
        if now >= self.fullscreen_until:
            self.exclusive = self.fullscreen()
            self.fullscreen_until = now + 2_000_000_000
        if self.exclusive:
            return policy, "game", "fullscreen_direct3d"
        return policy, "background", "setting"

    def budget(self, token):
        with self.lock:
            return BUDGETS[self._mode(token)[1]]

    def requested(self, token):
        with self.lock:
            scan = self.scans.get(token)
            return bool(scan and scan.requested)

    def start(self, token):
        """Measure an explicit analysis from the accepted local command. Retries are idempotent."""
        with self.lock:
            if not self.requested(token):
                now = self.clock()
                scan = self.scans[token] = Scan(now, explicit=True, requested=True)
                scan.phase = "dispatch" if token in self.owner_turns else "wait"

    def cached(self, token):
        """The existing committed index satisfied the request without another filesystem pass."""
        with self.lock:
            self.scans[token] = Scan(self.clock(), reused=True)

    def discard(self, token):
        with self.lock:
            self.scans.pop(token, None)

    def step(self, token, *, backend=None, enumerated=0, committed=0, elapsed_ns=0,
             stage=None, active=None, worker_ns=0, started_at_ns=None, worker_timing_ns=None,
             cache_hits=0, cache_misses=0, page_facts=0, live_size_reads=0):
        """Record one completed owner phase. Native worker time is independent of this wall budget."""
        if stage is not None and stage not in STAGES:
            raise ValueError(f"unknown ordinary scan stage {stage!r}")
        with self.lock:
            now = self.clock()
            scan = self.scans.get(token)
            if not scan or scan.reused or "durable" in scan.marks:
                # Idle polls and later background updates leave an explicit measurement intact.
                if not active or (scan and scan.explicit):
                    return
                start = min(now, started_at_ns) if started_at_ns is not None else now
                scan = self.scans[token] = Scan(start)
                turn = self.owner_turns.get(token)
                if started_at_ns is not None:
                    scan.account_to(now if turn is None else max(turn, start), "admission")
                if turn is not None:
                    scan.phase = "dispatch"
            if backend is not None:
                scan.backend = backend
            scan.enumerated += enumerated
            scan.committed += committed
            scan.worker_ns += worker_ns
            if worker_timing_ns is not None:
                if scan.reader_ns is None:
                    scan.reader_ns = dict.fromkeys(READER_PHASES, 0)
                for key in READER_PHASES:
                    scan.reader_ns[key] += worker_timing_ns.get(key, 0)
                for key, n in (("cache_hits", cache_hits), ("cache_misses", cache_misses),
                               ("page_facts", page_facts), ("live_size_reads", live_size_reads)):
                    scan.reader_counts[key] = scan.reader_counts.get(key, 0) + n
            if stage and elapsed_ns > 0:
                # A service turn or a new request may have started after the measured
                # operation began. Its stage gets only the still-unaccounted suffix.
                scan.account_to(now - elapsed_ns)
                scan.account_to(now, stage)

    def service_enter(self, token):
        with self.lock:
            now = self.clock()
            self.owner_turns[token] = now
            scan = self.scans.get(token)
            if scan and scan.measuring:
                scan.switch(now, "dispatch")

    def owner_span(self, token, stage, started):
        """Attribute a measured owner interval, excluding any time waiting on telemetry."""
        ended = self.clock()
        with self.lock:
            scan = self.scans.get(token)
            if scan and scan.measuring:
                scan.account_to(started)
                scan.account_to(ended, stage)

    @contextmanager
    def measure(self, token, stage):
        started = self.clock()
        try:
            yield
        finally:
            self.owner_span(token, stage, started)

    def service_exit(self, token):
        with self.lock:
            self.owner_turns.pop(token, None)
            scan = self.scans.get(token)
            if scan and scan.measuring and scan.phase == "dispatch":
                scan.switch(self.clock(), "unattributed")

    def park(self, token, stage):
        """The actual wait begins now and ends at the next service entry, including early wakes."""
        if stage not in ("wait", "idle"):
            raise ValueError("invalid parked stage")
        with self.lock:
            self.owner_turns.pop(token, None)
            scan = self.scans.get(token)
            if scan and scan.measuring:
                scan.switch(self.clock(), stage)

    def unpark(self, token):
        with self.lock:
            scan = self.scans.get(token)
            if scan and scan.measuring and scan.phase in ("wait", "idle"):
                scan.switch(self.clock(), "unattributed")

    def report_cost(self, token, elapsed_ns):
        """An independent, possibly concurrent report request; never part of owner wall sums."""
        with self.lock:
            scan = self.scans.get(token)
            if scan and (scan.measuring or scan.report_ns is None):
                scan.report_ns = elapsed_ns

    def accept_terminal(self, token, stamp):
        """Keep producer time only for a terminal ticket subsequently accepted by its owner."""
        with self.lock:
            scan = self.scans.get(token)
            if scan and scan.measuring and stamp is not None and stamp >= scan.started:
                if scan.last_terminal_ns is None or stamp > scan.last_terminal_ns:
                    scan.last_terminal_ns = stamp

    def milestone(self, token, name):
        if name not in ("ranking", "traversal", "durable"):
            raise ValueError(f"unknown ordinary scan milestone {name!r}")
        with self.lock:
            scan = self.scans.get(token)
            if scan is None or scan.reused:
                return
            now = self.clock()
            if name == "traversal":
                # The writer confirms a drained queue and change fence. Never substitute
                # the time of SQLite consumption, including when no new page was read.
                if scan.last_terminal_ns is not None:
                    scan.marks.setdefault(name, scan.last_terminal_ns)
                return
            if name == "durable" and name not in scan.marks:
                scan.account_to(now)
                scan.requested = False
            scan.marks.setdefault(name, now)

    def observe_report(self, token, result):
        if result.get("state") not in ("waiting", "indexing", "partial", "ready"):
            return
        # The ordinary live rows represent distinct first-level branches. Exact rankings
        # can include nested paths: take only positive top-level directories in that case.
        rows = result.get("live_folders") or ()
        if not rows and result["state"] == "ready" and not result.get("withheld_paths"):
            rows = result.get("folders") or ()
        roots = {row["path"] for row in rows if row["path"] not in ("", ".")
                 and "/" not in row["path"] and "\\" not in row["path"]
                 and row.get("logical_bytes", row.get("bytes", 0)) > 0
                 and ("coverage" not in row or row["coverage"] == "complete" or row.get("file_count", 0) >= 2)}
        if len(roots) >= 2:
            self.milestone(token, "ranking")

    def snapshot(self, token):
        with self.lock:
            policy, mode, reason = self._mode(token)
            result = dict(background_mode=policy, mode=mode, mode_reason=reason, workers=BUDGETS[mode].workers)
            scan = self.scans.get(token)
            if scan is None:
                return result
            if scan.reused:
                result.update(origin="cached", enumerated=0, committed=0)
                if scan.report_ns is not None:
                    result["last_report_seconds"] = scan.report_ns / 1e9
                return result
            end = scan.marks.get("durable", self.clock())
            elapsed = end - scan.started
            spans = scan.wall.copy()
            # Observe the live suffix without consuming it: the writer may still
            # publish its measured stage when the current operation returns.
            spans[scan.phase] = spans.get(scan.phase, 0) + end - scan.accounted_until
            wall = {key: spans.get(key, 0) / 1e9 for key in (*STAGES, "unattributed")}
            result.update(backend=scan.backend, origin="requested" if scan.explicit else "background",
                          elapsed_seconds=elapsed / 1e9, wall_seconds=wall,
                          enumerated=scan.enumerated, committed=scan.committed, worker_seconds=scan.worker_ns / 1e9)
            if scan.reader_ns is not None:
                result["reader_seconds"] = {k: v / 1e9 for k, v in scan.reader_ns.items()}
                result["reader_counts"] = scan.reader_counts.copy()
            if scan.report_ns is not None:
                result["last_report_seconds"] = scan.report_ns / 1e9
            for name, stamp in scan.marks.items():
                field_name = "first_ranking_seconds" if name == "ranking" else name + "_seconds"
                result[field_name] = (stamp - scan.started) / 1e9
            return result
