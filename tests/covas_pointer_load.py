"""Declared Windows-fixture input load, outside the measured product processes.

Only relative pointer motion is generated. No buttons, keyboard input or product
test bypasses are used. The achieved injection call rate is recorded, never
assumed to be the requested rate or presented as hardware latency.
"""

import ctypes
from ctypes import wintypes
import threading
import time

import win32con


class PointerLoad:
    def __init__(self, rate=1000):
        self.rate = rate
        self.count = 0
        self.error = None
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.mouse_event.argtypes = [wintypes.DWORD] * 4 + [ctypes.c_size_t]
        self.api.mouse_event.restype = None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="fixture-pointer-load", daemon=True)

    def _run(self):
        self.started = time.perf_counter()
        deadline = self.started
        direction = 1
        try:
            while not self.stop_event.is_set():
                self.api.mouse_event(win32con.MOUSEEVENTF_MOVE, direction & 0xFFFFFFFF, 0, 0, 0)
                direction = -direction
                self.count += 1
                deadline += 1 / self.rate
                # Do not catch up with bursts after a delayed scheduler slice.
                now = time.perf_counter()
                if deadline < now:
                    deadline = now
                self.stop_event.wait(max(0, deadline - now))
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            self.finished = time.perf_counter()

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=2)
        if self.thread.is_alive() or self.error:
            raise AssertionError(f"Pointer fixture failed: alive={self.thread.is_alive()}, error={self.error}")
        elapsed = self.finished - self.started
        if not self.count or elapsed <= 0:
            raise AssertionError("Pointer fixture produced no input")
        return {
            "source": "injected mouse_event MOVE, alternating one pixel, no button events",
            "requested_calls_per_second": self.rate,
            "injection_calls": self.count,
            "duration_seconds": round(elapsed, 6),
            "actual_calls_per_second": round(self.count / elapsed, 3),
            "delivered_message_count": None,
            "generator_process": "test controller; excluded from product CPU/RSS",
            "hardware_polling_rate_or_latency": False,
        }
