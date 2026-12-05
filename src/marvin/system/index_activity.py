"""Ordinary scan measurements for the current process and explicit local load policy."""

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
STAGES = ("admission", "schedule", "dispatch", "pin", "enumerate", "wait", "sql_apply", "sql_commit", "prune", "publish", "journal", "idle")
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
    last_span_end: int = 0
    parked: tuple[str, int] | None = None
    report_ns: int | None = None
    reader_ns: dict | None = None
    reader_counts: dict = field(default_factory=dict)
    turn_started: int | None = None
    turn_previous_ns: int = 0


class IndexActivity:
    def __init__(self, module, *, clock=time.monotonic_ns, fullscreen=fullscreen_direct3d):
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
                if token in self.owner_turns:
                    scan.turn_started = now
                else:
                    scan.parked = "wait", now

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
                if turn is not None:
                    scan.turn_started = max(turn, start)
                if started_at_ns is not None:
                    scan.wall["admission"] = (scan.turn_started if turn is not None else now) - start
                    scan.turn_previous_ns = scan.wall["admission"]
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
                # Only the single scheduler/writer reports owner wall spans. Clamp a page
                # begun before an explicit request, and exclude already reported intervals.
                start = max(scan.started, scan.last_span_end, now - elapsed_ns)
                scan.wall[stage] = scan.wall.get(stage, 0) + max(0, now - start)
                scan.last_span_end = now

    def service_enter(self, token):
        """The part of this owner turn outside named stages is scheduler dispatch."""
        with self.lock:
            self.unpark(token)
            now = self.clock()
            self.owner_turns[token] = now
            scan = self.scans.get(token)
            if scan and not scan.reused and "durable" not in scan.marks:
                scan.turn_started = now
                scan.turn_previous_ns = sum(scan.wall.values())

    def service_exit(self, token):
        with self.lock:
            self.owner_turns.pop(token, None)
            scan = self.scans.get(token)
            if scan and scan.turn_started is not None:
                self._end_turn(scan, self.clock())

    @staticmethod
    def _end_turn(scan, now):
        if scan.turn_started is None:
            return
        elapsed = now - scan.turn_started
        measured = sum(scan.wall.values()) - scan.turn_previous_ns
        scan.wall["dispatch"] = scan.wall.get("dispatch", 0) + max(0, elapsed - measured)
        scan.turn_started = None
        scan.last_span_end = max(scan.last_span_end, now)

    def park(self, token, stage):
        """Attribute the actual time outside this scope's writer service, including early wakes."""
        if stage not in ("wait", "idle"):
            raise ValueError("invalid parked stage")
        with self.lock:
            scan = self.scans.get(token)
            if scan and not scan.reused and not scan.parked and "durable" not in scan.marks:
                now = self.clock()
                self._end_turn(scan, now)
                scan.parked = stage, now

    def unpark(self, token):
        with self.lock:
            scan = self.scans.get(token)
            if scan and scan.parked:
                stage, since = scan.parked
                scan.parked = None
                self.step(token, stage=stage, elapsed_ns=self.clock() - since)

    def report_cost(self, token, elapsed_ns):
        """An independent, possibly concurrent report request; never part of owner wall sums."""
        with self.lock:
            scan = self.scans.get(token)
            if scan and "durable" not in scan.marks and (not scan.reused or scan.report_ns is None):
                scan.report_ns = elapsed_ns

    def milestone(self, token, name):
        if name not in ("ranking", "traversal", "durable"):
            raise ValueError(f"unknown ordinary scan milestone {name!r}")
        with self.lock:
            scan = self.scans.get(token)
            if scan is None or scan.reused:
                return
            if name == "durable":
                self.unpark(token)
            now = self.clock()
            if name == "durable":
                self._end_turn(scan, now)
            scan.marks.setdefault(name, now)
            if name == "durable":
                scan.requested = False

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
            if scan.turn_started is not None:
                delta = end - scan.turn_started - (sum(spans.values()) - scan.turn_previous_ns)
                spans["dispatch"] = spans.get("dispatch", 0) + max(0, delta)
            if scan.parked:
                stage, since = scan.parked
                spans[stage] = spans.get(stage, 0) + max(0, end - max(since, scan.last_span_end))
            wall = {key: spans.get(key, 0) / 1e9 for key in STAGES}
            wall["unattributed"] = (elapsed - sum(spans.values())) / 1e9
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
