"""Sample the UI process and GUI event loop independently of frame presentation."""
import math
import time

import psutil
from PySide6.QtCore import QEventLoop, QTimer, Qt


def stats(samples):
    ordered = sorted(samples)
    return dict(n=len(samples), over250=sum(x > 250 for x in samples),
                over1000=sum(x > 1000 for x in samples), **{
                    key: round(ordered[math.ceil(q*len(ordered))-1], 4) if ordered else None
                    for key, q in (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))})


def sample(panel, seconds, gpu=None, mixed=False):
    process = psutil.Process()
    loop = QEventLoop()
    pulse = QTimer()
    pulse.setTimerType(Qt.PreciseTimer)
    heartbeat, cpu, engines, frames = [], [], [], []
    timer = getattr(getattr(panel, "pets", None), "timer", None)
    if timer is not None:
        controller = panel.pets
        timer.timeout.disconnect(controller.tick)

        def tick():
            begin = time.perf_counter()
            controller.tick()
            frames.append((time.perf_counter()-begin)*1000)

        timer.timeout.connect(tick)

    def usage():
        times = process.cpu_times()
        return times.user + times.system

    start = previous = time.perf_counter()
    last_cpu = usage()
    deadline = start + .010

    def beat():
        nonlocal deadline, last_cpu, previous
        stamp = time.perf_counter()
        heartbeat.append(max(0, stamp-deadline)*1000)
        deadline += .010 * max(1, math.floor((stamp-deadline)/.010)+1)
        if stamp - previous >= 1:
            current = usage()
            cpu.append(round(100*(current-last_cpu)/(stamp-previous), 3))
            if gpu:
                engines.append(gpu.read())
            previous, last_cpu = stamp, current
            if mixed:
                panel.window.go(("tasks", "overview", "history", "overview")[len(cpu)%4], "", 0)
        if stamp - start >= seconds + .1:
            loop.quit()

    pulse.timeout.connect(beat)
    pulse.start(10)
    loop.exec()
    pulse.stop()
    if timer is not None:
        timer.timeout.disconnect(tick)
        timer.timeout.connect(controller.tick)
    return dict(seconds=round(time.perf_counter()-start, 3), cpu_one_core=cpu, gpu_3d=engines,
                private_mib=round(process.memory_full_info().uss / 2**20, 3),
                heartbeat_delay_ms=stats(heartbeat), frame_handler_ms=stats(frames))


def compare(panel, spin, gpu):
    results = []
    try:
        for index in range(3):
            for mode in ("off", "pet", "waveform"):
                panel.preference("petPresentation", mode)
                spin(.45)
                results.append(dict(mode=mode, trial=index+1, **sample(panel, 6, gpu)))
    finally:
        gpu.close()
    return results
