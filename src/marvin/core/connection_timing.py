"""Per-attempt monotonic measurements. Never record arguments, URLs or credentials."""
from contextlib import contextmanager
from contextvars import ContextVar
import time


def clock_ms():
    # perf_counter uses the same clock across Windows processes (Python >= 3.10).
    return time.perf_counter_ns() // 1_000_000


_current = ContextVar("connection_timing", default=None)


@contextmanager
def recording(trace):
    token = _current.set(trace)
    try:
        yield
    finally:
        _current.reset(token)


def mark(name):
    trace = _current.get()
    if trace is not None:
        trace.setdefault(name, clock_ms())


@contextmanager
def measure(name):
    trace = _current.get()
    if trace is None:
        yield
        return
    start = time.perf_counter_ns()
    try:
        yield
    finally:
        elapsed = (time.perf_counter_ns() - start) / 1_000_000
        trace[name + "_ms"] = round(trace.get(name + "_ms", 0) + elapsed, 3)
        trace[name + "_count"] = trace.get(name + "_count", 0) + 1
