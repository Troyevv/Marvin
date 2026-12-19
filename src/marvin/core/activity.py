"""Bounded, advisory transitions for the local panel. No payloads or durable cursors."""
from collections import deque
from threading import Lock
from time import perf_counter_ns
from uuid import uuid4


class Activity:
    def __init__(self):
        self.epoch = uuid4().hex
        self.sequence = 0
        self.records = deque(maxlen=64)
        self.lock = Lock()

    def record(self, source, identifier, outcome):
        if not isinstance(identifier, str):
            return
        if not 0 < len(identifier) <= 120 or not all(c.isascii() and (c.isalnum() or c in "-_.:") for c in identifier):
            return
        if outcome not in ("received", "running", "succeeded", "failed", "permission_denied",
                           "cancelled", "queued", "interrupted", "source_unavailable", "timeout", "invalid_argument"):
            outcome = "unknown"
        with self.lock:
            self.sequence += 1
            self.records.append((self.sequence, perf_counter_ns() // 1_000_000, source, identifier, outcome))

    def since(self, epoch, cursor):
        with self.lock:
            end = self.sequence
            gap = epoch != self.epoch or not 0 <= end - cursor <= 8
            rows = [] if gap else [row for row in self.records if row[0] > cursor]
        return dict(epoch=self.epoch, sequence=end, gap=gap, records=rows)
