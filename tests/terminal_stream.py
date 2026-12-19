"""Synthetic source files → real Collector / projection → shared slot → HUD swap."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, UTC, timedelta
import json
from math import ceil
import time

import psutil
from PySide6.QtCore import QEventLoop, QTimer, Qt


def wait(ms):
    loop = QEventLoop()
    timer = QTimer(singleShot=True, timerType=Qt.TimerType.PreciseTimer)
    timer.timeout.connect(loop.quit)
    timer.start(ms)
    loop.exec()

from marvin.edgpt.terminal import position_observed, publish
from test_edgpt_surface import cockpit, example, fix


def distribution(values):
    ordered = sorted(values)
    return {f"p{p}" if p < 100 else "max":round(ordered[ceil(len(ordered)*p/100)-1], 3)
            for p in (50,95,99,100)}


def stream(panel, feed, directory):
    terminal, field = panel.terminal, panel.flight_host.field
    sample = cockpit.Flight()
    sample.setUp()
    process = psutil.Process()
    module = sample.module
    module.flight_feed = terminal.feed
    module.collector = sample.collector
    module.last_field = None
    module.collector.on_status = lambda db, seq: position_observed(module, db, seq)
    stamps, beats = [], []
    original = sample.store.run
    history = []
    calls = []
    def record(fn,*args):
        row = dict(op=fn.__name__,begin=time.perf_counter_ns())
        def run(db,*args):
            row["start"]=time.perf_counter_ns()
            v=fn(db,*args)
            if (directory.name[0] in "34" and fn.__name__=="sidecar" and db.in_transaction
                    and not calls and len(history)%10==5):
                row["held_ms"]=250
                time.sleep(.25)
            row["done"]=time.perf_counter_ns()
            row["change"]=db.in_transaction
            return v
        v=original(run,*args)
        row["commit"]=time.perf_counter_ns()
        calls.append(row)
        return v
    sample.store.run=record

    def advance(i, **fields):
        stamp = datetime.now(UTC)
        calls.clear()
        start=time.perf_counter_ns()
        fix(sample, i, timestamp=stamp.isoformat(), **fields)
        before=time.perf_counter_ns()
        publish(module)
        finish=time.perf_counter_ns()
        history.append(dict(write=start,projection=before,publish=finish,calls=list(calls)))
        stamps.append(sample.collector.received_ns)

    def series():
        for i in range(80):
            advance(412.5 + 2*i, Flags=(1<<21) | (1 << (26 if i < 50 else 24)),
                    Flags2=17 if i < 26 else 0)
            time.sleep(.035)

    def wait_for(check):
        for _ in range(300):
            wait(5)
            if check():
                return
        raise AssertionError("HUD did not converge")

    try:
        sample.clock = datetime.now(UTC) - timedelta(seconds=5)
        sample.append(*example())
        fix(sample, 0, "Log")
        feed(sample.page()["flight"])
        publish(module)
        wait_for(lambda: field.isVisible() and terminal.latencies)
        terminal.latencies.clear()
        before = process.memory_info().rss
        cpu = time.process_time()
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            run = pool.submit(series)
            while not run.done():
                beats.append(time.monotonic())
                wait(10)
            run.result()
            wait_for(lambda: terminal.packet.get("nearest") == 570 and not terminal.awaiting_frame)
            used = (time.process_time()-cpu)/(time.monotonic()-start)*100
            assert not panel.flight_host.command.isVisible()
            assert terminal.packet["transport"] == "Корабль" and terminal.packet["ready"]
            stats = dict(source="synthetic Status.json, real projection and QQuickWindow, simulated foreground",
                         inputs=len(stamps), swaps=len(terminal.latencies), superseded=terminal.skipped,
                         unchanged=terminal.unchanged, hidden=terminal.hidden, cpu_single_core_pct=round(used,2),
                         rss_bytes=[before, process.memory_info().rss],
                         collector_cadence_ms=distribution([(b-a)/1e6 for a,b in zip(stamps,stamps[1:])]),
                         heartbeat_ms=distribution([(b-a)*1000 for a,b in zip(beats, beats[1:])]))
            for name, values in zip(("projection","slot","ui","frame","total"), zip(*terminal.latencies)):
                stats[name+"_ms"] = distribution(values)
            (directory/"stages.json").write_text(json.dumps(dict(stats=stats,history=history)))
            print(json.dumps(stats), flush=True)
            assert stats["swaps"] and stats["total_ms"]["p95"] <= 200
            wait(5120)
            assert field.isVisible() and terminal.packet["quality"] == "stale"
            assert terminal.packet["ready"] is None and terminal.packet["last"]["value"] == 570
            pool.submit(advance, 0).result()
            wait_for(lambda: terminal.packet.get("nearest") == 0)
            pool.submit(advance, 501, Flags=0).result()
            wait_for(lambda: terminal.packet.get("quality") == "invalid")
            assert field.isVisible()
            sample.append(("Shutdown", {}))
            publish(module)
            wait_for(lambda: not field.isVisible())
    finally:
        sample.doCleanups()
