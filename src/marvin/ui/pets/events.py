"""Translate committed owner transitions, never infer an outcome from aggregate status."""
from collections import deque


class PetEvents:
    def __init__(self):
        self.epoch = None
        self.sequence = 0
        self.active = set()
        self.closed = deque(maxlen=64)
        self.notices = deque(maxlen=64)

    def receive(self, batch, now):
        epoch, end = batch["epoch"], batch["sequence"]
        rows = batch["records"]
        if epoch == self.epoch and end < self.sequence:
            return []
        first = self.sequence + 1
        gap = (self.epoch != epoch or batch["gap"] or len(rows) > 8
               or end - self.sequence != len(rows)
               or any(row[0] != first+i or not 0 <= now-row[1] <= 9500 for i, row in enumerate(rows)))
        self.epoch, self.sequence = epoch, end
        if gap:
            self.active.clear()
            self.closed.clear()
            return []
        signals = []
        for _, _, source, identifier, outcome in rows:
            key = source, identifier
            if key in self.closed:
                continue
            if (source, outcome) in (("task", "running"), ("request", "received")):
                if key not in self.active and len(self.active) < 32:
                    self.active.add(key)
                    signals.append("background" if source == "task" else "request")
            elif key in self.active:
                self.active.remove(key)
                if outcome != "queued":
                    self.closed.append(key)
                if outcome == "succeeded":
                    signals.append("success")
                elif outcome in ("failed", "permission_denied", "invalid_argument", "timeout", "source_unavailable"):
                    signals.append("error")
                # Cancellation, partial, missing and unknown outcomes have no terminal gesture.
        return signals
