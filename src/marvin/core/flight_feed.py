"""One inherited, one-way slot for the panel spawned by this Runtime.

Management requests may wait behind a mutation or a slow page read.
Never queue positions behind them. The shared block contains only a
display reading (no coordinates, raw data, paths, or credentials).
"""

import json
import time


class FlightFeed:
    def __init__(self, context):
        self.data = context.RawArray("c", 8192)
        self.lock = context.Lock()
        self.changed = context.Event()
        self.sequence = 0

    def send(self, packet, received_ns, *, wait=True):
        self.sequence += 1
        value = dict(packet=packet, serial=str(self.sequence), received_ns=str(received_ns),
                     enqueue_ns=str(time.monotonic_ns()))
        raw = json.dumps(value, separators=(",", ":")).encode()
        if len(raw) >= len(self.data):
            raise ValueError("flight_packet_size")
        if not self.lock.acquire(timeout=.02 if wait else 0):
            return False
        try:
            self.data.value = raw
            self.changed.set()
            return True
        finally:
            self.lock.release()

    def receive(self, initial=False):
        if not initial and not self.changed.wait(.25):
            return None
        if not self.lock.acquire(timeout=.02):
            return None
        try:
            raw = self.data.value
            self.changed.clear()
        finally:
            self.lock.release()
        if raw:
            return dict(json.loads(raw), dequeue_ns=str(time.monotonic_ns()))
