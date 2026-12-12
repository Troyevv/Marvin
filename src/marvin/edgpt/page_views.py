"""Short-lived query continuations. No open read transaction between MCP calls."""

import json
from collections import OrderedDict
from contextlib import ExitStack
from dataclasses import dataclass, field
from tempfile import SpooledTemporaryFile
from threading import Lock
from time import monotonic
from uuid import uuid4
from weakref import finalize

from .paging import position


class FrozenRows:
    """Only mutable query results are spooled. Large pages spill to a private temporary file."""

    def __init__(self, rows):
        self.lock = Lock()
        self.offsets = []
        with ExitStack() as resources:
            self.file = resources.enter_context(
                SpooledTemporaryFile(max_size=256 * 1024)
            )
            for record in rows:
                self.offsets.append(self.file.tell())
                self.file.write(
                    json.dumps(record, separators=(",", ":")).encode() + b"\n"
                )
            finalize(self, resources.pop_all().close)

    def read(self, offset, limit):
        if offset >= len(self.offsets):
            return []
        with self.lock:
            self.file.seek(self.offsets[offset])
            return [
                json.loads(self.file.readline())
                for _ in range(min(limit, len(self.offsets) - offset))
            ]


@dataclass
class PageView:
    binding: str
    scope: str | None
    control: dict
    envelope: dict
    context: dict
    key: str = field(default_factory=lambda: uuid4().hex)
    rows: FrozenRows | None = None


class PageViews:
    IDLE_SECONDS = 15 * 60
    CAPACITY = 64

    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def clear(self):
        with self.lock:
            self.entries.clear()

    def prune(self, now):
        while self.entries and next(iter(self.entries.values()))[0] <= now:
            self.entries.popitem(last=False)

    def remember(self, view):
        with self.lock:
            now = monotonic()
            self.prune(now)
            self.entries[view.key] = (now + self.IDLE_SECONDS, view)
            if len(self.entries) > self.CAPACITY:
                self.entries.popitem(last=False)

    def lookup(self, key):
        """Read a known selection without extending its lifetime."""
        with self.lock:
            self.prune(monotonic())
            entry = self.entries.get(key)
            return entry[1] if entry else None

    def resume(self, cursor, binding):
        key = cursor.partition(".")[0]
        offset, part = position(cursor, key)
        with self.lock:
            now = monotonic()
            self.prune(now)
            entry = self.entries.get(key)
            if entry is None or entry[1].binding != binding:
                raise ValueError("stale_cursor")
            view = entry[1]
            self.entries.move_to_end(key)
            self.entries[key] = (now + self.IDLE_SECONDS, view)
        return view, offset, part
