"""Cross-check low Windows idle CPU readings with kernel times and cycle counters."""
import ctypes
import json
import sqlite3
import sys
import time
from contextlib import ExitStack, closing
from ctypes import wintypes
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edgpt"))
from measure import actor


def counters(pid):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryProcessCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulonglong)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        values = [wintypes.FILETIME() for _ in range(4)]
        cycles = ctypes.c_ulonglong()
        if not (k.GetProcessTimes(handle, *(ctypes.byref(v) for v in values))
                and k.QueryProcessCycleTime(handle, ctypes.byref(cycles))):
            raise ctypes.WinError(ctypes.get_last_error())
        return {"cpu_100ns": sum((v.dwHighDateTime << 32) + v.dwLowDateTime for v in values[2:]),
                "cycles": cycles.value}
    finally:
        k.CloseHandle(handle)


def main(root):
    source = root / "source"
    source.mkdir()
    journal = source / "Journal.2026-01-01T120000.01.log"
    rows = [{"timestamp": f"2026-01-01T12:00:{i:02}Z", "event": "Fileheader" if i == 0 else "FSDJump",
             "StarSystem": f"Test {i}", "StarPos": [i, 0, 0], "JumpDist": 1.0} for i in range(33)]
    journal.write_text("".join(json.dumps(r) + "\n" for r in rows[:32]))
    with ExitStack() as stack:
        pids = {}
        for mode in ("inproc", "split"):
            proc, ready = stack.enter_context(actor(root, mode))
            pids[mode] = proc.pid
            if mode == "split":
                pids["worker"] = ready["pid"]
        time.sleep(2)
        start = time.perf_counter()
        before = {name: counters(pid) for name, pid in pids.items()}
        time.sleep(60)
        after = {name: counters(pid) for name, pid in pids.items()}
        seconds = time.perf_counter() - start
        result = {"seconds": seconds, "before": before, "after": after, "processes": {}}
        for name in pids:
            cycles = after[name]["cycles"] - before[name]["cycles"]
            t = after[name]["cpu_100ns"] - before[name]["cpu_100ns"]
            result["processes"][name] = {"one_core_pct": 100 * t * 1e-7 / seconds,
                                         "cycles_per_s": cycles / seconds}
        # Verify the collectors are live immediately after the idle window.
        with journal.open("a") as out:
            out.write(json.dumps(rows[32]) + "\n")
        for mode in ("inproc", "split"):
            db_path = (root / mode / "edgpt.sqlite").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(db_path, uri=True)) as db:
                deadline = time.monotonic() + 15
                while db.execute("SELECT COUNT(*) FROM observations WHERE kind='event'").fetchone()[0] != 33:
                    if time.monotonic() > deadline:
                        raise TimeoutError(mode)
                    time.sleep(.1)
            assert result["processes"]["worker" if mode == "split" else mode]["cycles_per_s"] > 0
        result["records_after_append"] = 33
        (root / "idle-cpu.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
