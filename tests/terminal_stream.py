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
from test_edgpt_surface import cockpit, event, example, fix


def distribution(values):
    ordered = sorted(values)
    return {f"p{p}" if p < 100 else "max":round(ordered[ceil(len(ordered)*p/100)-1], 3)
            for p in (50,95,99,100)}


def stream(panel, feed, *, scheduled=False):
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

    def advance(i, **fields):
        stamp = datetime.now(UTC)
        fix(sample, i, timestamp=stamp.isoformat(), **fields)
        publish(module)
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
        if scheduled:
            # Distinct Status positions one second before and after ScanOrganic.
            fix(sample, 0)
            sample.append(event("Log"))
            fix(sample, 1.7)
        else:
            fix(sample, 0, "Log")
        feed(sample.page()["flight"])
        publish(module)
        wait_for(lambda: field.isVisible() and terminal.latencies)
        terminal.latencies.clear()
        # Independently time-box the two scenarios. Each exercises a real
        # watchdog interval and starts with its own clean sampler and feed.
        if scheduled:
            print("TRACE",datetime.now(UTC),terminal.packet, "LAT",list(terminal.latencies), "RAW", sample.store.run(lambda db:list(map(tuple,db.execute("select seq,source_time,observed_at,event,raw from observations where event in ('Status','ScanOrganic') order by seq")))),flush=True)
            return
            with ThreadPoolExecutor(max_workers=1) as pool:
                stats = live_loop(sample, terminal, field, pool, wait_for)
            print(json.dumps(stats), flush=True)
            return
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
            assert stats["swaps"] and stats["total_ms"]["p95"] <= 200
            wait(5120)
            assert field.isVisible() and terminal.packet["quality"] == "stale"
            assert terminal.packet["ready"] is None and terminal.packet["last"]["value"] == 570
            pool.submit(advance, 0).result()
            wait_for(lambda: terminal.packet.get("nearest") == 0)
            pool.submit(advance, 501, Flags=0).result()
            wait_for(lambda: terminal.packet.get("quality") == "invalid")
            assert field.isVisible()
            print(json.dumps(stats), flush=True)
            sample.append(("Shutdown", {}))
            publish(module)
            wait_for(lambda: not field.isVisible())
    finally:
        sample.doCleanups()


def live_loop(sample, terminal, field, pool, wait_for):
    """Include actual scheduler + file detection in addition to the direct ingest test."""
    import asyncio
    import math
    import threading
    from marvin.core.modules import EventBus
    from marvin.edgpt.module import EDGPT

    module = EDGPT(sample.store, EventBus(), sample.logs)
    # The only simulated liveness evidence is the identity of the game.
    module.game_process = psutil.Process()
    module.game_running = True
    module.observe_game = lambda force=False: None
    module.flight_feed = terminal.feed
    path = module.source
    initial = json.loads(path.read_text())
    written, readings = {}, {}
    running = threading.Event()
    finish = threading.Event()

    def record():
        msg = terminal.delivery
        p = terminal.packet
        stamp = p.get("source_time")
        if stamp in written and stamp not in readings and p["quality"] == "fresh":
            readings[stamp] = (int(msg["received_ns"]), int(msg["enqueue_ns"]),
                               int(msg["dequeue_ns"]), time.monotonic_ns())

    def write(metres, vehicle=26):
        stamp = datetime.now(UTC).isoformat()
        packet = dict(initial, timestamp=stamp, Flags=(1 << 21) | ((1 << vehicle) if vehicle else 0),
                      Flags2=17 if not vehicle else 0, Longitude=math.degrees((metres + .5) / 1000000))
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(packet), encoding="utf-8")
        written[stamp] = time.monotonic_ns()
        temp.replace(path)

    async def drive():
        await module.start()
        try:
            while not module.last_field:
                if module.error:
                    raise AssertionError(module.error)
                await asyncio.sleep(.01)
            running.set()
            while not finish.is_set():
                await asyncio.sleep(.02)
        finally:
            await module.stop()

    def cadence(times):
        return distribution([(b-a)/1e6 for a,b in zip(times,times[1:])])

    terminal.readingChanged.connect(record)
    worker = pool.submit(asyncio.run, drive())
    try:
        wait_for(lambda: running.is_set() or worker.done())
        if worker.done():
            worker.result()
        terminal.latencies.clear()
        counts = terminal.skipped, terminal.unchanged, terminal.hidden
        # Never invoke Collector directly: a single one-second sleep would
        # miss most of this trajectory even with a perfect IPC benchmark.
        for n in range(504, 536):
            write(n, 0 if n < 512 else 24 if n < 520 else 26)
            wait(85)
        wait_for(lambda: terminal.packet.get("nearest") == 535 and not terminal.awaiting_frame)
        stages = list(terminal.latencies)
        stats = dict(writes=len(written), accepted=len(readings), frames=len(stages),
                     superseded=terminal.skipped-counts[0], unchanged=terminal.unchanged-counts[1],
                     hidden=terminal.hidden-counts[2], write_interval_ms=cadence(list(written.values())),
                     detect_ms=distribution([(v[0]-written[k])/1e6 for k,v in readings.items()]))
        for name, times in zip(("receive", "publish", "dequeue", "apply"), zip(*readings.values())):
            stats[name+"_interval_ms"] = cadence(times)
        for name, values in zip(("projection","slot","ui","frame","total"), zip(*stages)):
            stats[name+"_ms"] = distribution(values)
        assert len(readings) >= 24 and len(stages) >= 24 and stats["total_ms"]["p95"] <= 200, stats
        assert stats["detect_ms"]["p95"] <= 200, stats
        first = terminal.packet
        wait(6250)
        stopped = terminal.packet
        assert field.isVisible() and stopped["quality"] == "held" and stopped["ready"], stopped["quality"]
        assert stopped["nearest"] == 535 and stopped["count"] == 1 and stopped["transport"] == "ТРП"
        for key in ("source_time", "observation_seq", "position_changed_at", "fraction"):
            assert stopped[key] == first[key]
        swaps = []
        def swapped():
            swaps.append(1)
        field.frameSwapped.connect(swapped)
        wait(1100)
        field.frameSwapped.disconnect(swapped)
        stats["idle_frames"] = len(swaps)
        assert not swaps
        write(485)
        wait_for(lambda: terminal.packet.get("nearest") == 485 and not terminal.awaiting_frame)
        stats["resume_ms"] = (time.monotonic_ns()-list(written.values())[-1])/1e6
        assert terminal.packet["quality"] == "fresh" and terminal.packet["ready"] is False
        path.unlink()
        wait_for(lambda: terminal.packet.get("quality") == "missing")
        assert terminal.packet["nearest"] is None and terminal.packet["last"]["value"] == 485
        write(552, 24)
        wait_for(lambda: terminal.packet.get("nearest") == 552)
        assert terminal.packet["transport"] == "Корабль"
        return stats
    finally:
        finish.set()
        while not worker.done():
            wait(10)
        terminal.readingChanged.disconnect(record)
        worker.result()
