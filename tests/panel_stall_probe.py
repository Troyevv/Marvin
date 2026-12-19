"""Issue 280. Run in a fresh process. Only disposable peers and synthetic data."""
import argparse
import asyncio
import json
import math
import multiprocessing as mp
import platform
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import __version__
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, Qt
from marvin.core import ipc
from marvin.mcp.access import LocalAccess

clock = time.perf_counter


def summary(values):
    ordered = sorted(values)
    return dict(n=len(values), **{key: round(ordered[math.ceil(p*len(values))-1], 3)
                for key, p in (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))},
                over250=sum(x > 250 for x in values), over1000=sum(x > 1000 for x in values))


def slow_client(profile, pipe):
    app = QCoreApplication([])
    for _ in range(3):
        pipe.recv()
        pipe.send(ipc.request(profile, "audit", cursor=1500))


def hold(access, pipe):
    with access.lock:
        pipe.send(True)
        time.sleep(1.5)


def peer(profile, control):
    import pysqlite3 as sql
    from marvin.core.storage import Store
    from marvin.runtime import Management
    app = QCoreApplication([])
    store = Store(profile, "core")
    writer = sql.connect(str(store.path))

    async def dispatch(cmd):
        if cmd.op == "dot_panel":
            assert cmd.panel_token == "a"*64 and cmd.action == "read"
            return {"data": "x"*dot_body()}
        if cmd.op == "audit":
            control.send(clock())
            if cmd.cursor == 1:
                writer.execute("BEGIN IMMEDIATE")
                try:
                    await asyncio.to_thread(store.run, lambda db: db.execute("BEGIN IMMEDIATE"))
                except sql.OperationalError as exc:
                    if "locked" not in str(exc):
                        raise
                    return {"busy": True}
                finally:
                    writer.rollback()
                raise AssertionError("missing busy")
            await asyncio.sleep(cmd.cursor/1000)
        return {"op": cmd.op}

    async def run():
        manager = SimpleNamespace(active=asyncio.Lock(), closing=False, maintenance=False,
                                  probe_nonce=None, dispatch=dispatch, active_requests=0,
                                  readers=set(), status_lock=asyncio.Lock())
        server = ipc.Server(profile, lambda cmd: Management.handle(manager, cmd))
        server.start()
        control.send(True)
        try:
            await asyncio.to_thread(control.recv)
        finally:
            await server.close()
            writer.close()
            store.verify()
            store.close()
    asyncio.run(run())


def dot_body():
    empty = ipc.Reply(version=1, id="a"*32, result={"data": ""})
    return ipc.DOT_REPLY_LIMIT + 4 - len(ipc.encode(empty))


def transport(profile):
    """Alternate only the reader in identical Qt workers, on one disposable peer."""
    from concurrent.futures import Future
    from PySide6.QtCore import QThreadPool
    from marvin.core import responsiveness as ui

    ctx = mp.get_context("spawn")
    app = QCoreApplication([])
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    control, remote = ctx.Pipe()
    child = ctx.Process(target=peer, args=(profile, remote), daemon=True)
    child.start()
    assert control.poll(30) and control.recv()
    ui._enabled = True
    samples = []
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: samples.append(clock()))
    timer.start(10)
    try:
        for mode in ["blocking", "event"] * 3 + ["dot"]:
            ui._events.clear()
            result = Future()
            token = ipc.Cancellation()
            loop = QEventLoop()
            start = clock()
            samples[:] = [start]

            def read():
                context = ipc.panel_call.set(None if mode == "blocking" else token)
                try:
                    if mode == "dot":
                        reply = ipc.request(profile, "dot_panel", action="read", panel_token="a"*64)
                        assert len(reply["data"]) == dot_body()
                    else:
                        assert ipc.request(profile, "audit", cursor=2300) == {"op": "audit"}
                    result.set_result(clock())
                except Exception as exc:
                    result.set_exception(exc)
                finally:
                    ipc.panel_call.reset(context)

            def done():
                if result.done() and samples[-1] > start:
                    loop.quit()

            poll = QTimer()
            poll.timeout.connect(done)
            poll.start(10)
            pool.start(read)
            QTimer.singleShot(15000, loop, loop.quit)
            loop.exec()
            poll.stop()
            end = result.result(timeout=0)
            if mode != "dot":
                assert control.poll(1)
                control.recv()
            samples.append(clock())
            heartbeat = summary([(b-a)*1000 for a,b in zip(samples, samples[1:])])
            phases = {ui.STAGES[row[4]]:row[5] for row in ui._events}
            print(json.dumps(dict(mode=mode, start=start, utc=time.time(), ms=(end-start)*1000,
                                  heartbeat=heartbeat, phases=phases)), flush=True)
            assert heartbeat["over1000"] if mode == "blocking" else not heartbeat["over250"]
    finally:
        timer.stop()
        control.send(True)
        child.join(10)
        assert child.exitcode == 0


def run(profile, theme, baseline):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from marvin.ui.panel import RuntimePanel
    ctx = mp.get_context("spawn")
    app = QApplication([])
    access = LocalAccess(profile)
    (profile / "appearance.json").write_text(json.dumps(dict(assistant=theme, startHidden=False, sound=False)))
    control, remote = ctx.Pipe()
    child = ctx.Process(target=peer, args=(profile, remote), daemon=True)
    child.start()
    assert control.poll(30) and control.recv()
    local, channel = ctx.Pipe()
    with patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(channel, access, profile, ctx.Event(), ctx.Event(), "a"*64)
    panel.timer.stop()
    window = panel.window
    window.setProperty("firstExposure", False)
    window.setProperty("booting", False)
    window.show()
    frames, samples, inputs = [], [], []
    window.frameSwapped.connect(lambda: frames.append(clock()), Qt.ConnectionType.QueuedConnection)
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: samples.append(clock()))
    timer.start(10)
    keyboard = QTimer()
    def key():
        QTest.keyClick(window, Qt.Key.Key_Shift)
        inputs.append(clock())
        window.requestUpdate()
    keyboard.timeout.connect(key)
    keyboard.start(50)

    def spin(ready, timeout=12):
        loop = QEventLoop()
        poll = QTimer()
        poll.timeout.connect(lambda: loop.quit() if ready() else None)
        poll.start(5)
        QTimer.singleShot(int(timeout*1000), loop, loop.quit)
        loop.exec()
        assert ready(), (panel.problem, list(panel.pending))

    def measure(start):
        spin(lambda: samples[-1] > start and inputs[-1] > start and frames[-1] > start)
        def intervals(rows):
            return summary([(b-a)*1000 for a,b in zip(rows, rows[1:])])
        return dict(heartbeat=intervals(samples), input=intervals(inputs),
                    frame_ms=1000*(next(v for v in frames if v > start)-start))

    try:
        spin(lambda: len(samples) >= 150 and len(frames) >= 2)
        print(json.dumps(dict(platform=platform.platform(), python=sys.version.split()[0], qt=__version__,
            theme=theme, backend=app.platformName(), dpi=window.devicePixelRatio(),
            width=window.width(), height=window.height(), utc=time.time())), flush=True)
        for delay in (300, 2300, 5000, 1):
            samples[:], inputs[:], frames[:] = [clock()], [clock()], []
            result = []
            begin = clock()
            panel.request("audit", {"cursor": delay}, lambda data: result.append((clock(), data)))
            spin(lambda: bool(result))
            entered = control.recv()
            end, data = result[0]
            assert data == ({"busy": True} if delay == 1 else {"op": "audit"}) and len(result) == 1
            row = measure(end)
            print(json.dumps(dict(delay=delay, admission_ms=(entered-begin)*1000,
                callback_ms=(end-begin)*1000, **row)), flush=True)
            if baseline and delay == 2300:
                assert row["heartbeat"]["over1000"]
            if not baseline:
                assert not row["heartbeat"]["over250"] and not row["input"]["over250"]

        commands, source = ctx.Pipe()
        slow = ctx.Process(target=slow_client, args=(profile, source), daemon=True)
        slow.start()
        latencies = []
        for _ in range(3):
            values = []
            commands.send(True)
            spin(control.poll)
            control.recv()
            begin = clock()
            panel.request("status", callback=values.append)
            spin(lambda: {"op": "status"} in values)
            latencies.append((clock()-begin)*1000)
            spin(commands.poll)
            assert commands.recv() == {"op": "audit"} and len(values) == 1
        slow.join(5)
        assert slow.exitcode == 0
        print(json.dumps(dict(status=summary(latencies))), flush=True)
        assert summary(latencies)["p95"] > 1000 if baseline else summary(latencies)["p95"] <= 300

        clicks = []
        for _ in range(3):
            first, second = ctx.Pipe()
            owner = ctx.Process(target=hold, args=(access, second), daemon=True)
            owner.start()
            spin(first.poll)
            first.recv()
            epoch = access.epoch.value
            samples[:], inputs[:] = [clock()], [clock()]
            begin = clock()
            panel.hideCenter()
            clicks.append((clock()-begin)*1000)
            hidden = lambda: not window.isVisible() or window.visibility() == window.Visibility.Minimized
            if not baseline:
                panel.hideCenter()
                assert not hidden()
            spin(hidden)
            elapsed = (clock()-begin)*1000
            assert access.epoch.value > epoch
            panel.reveal()
            row = measure(clock())
            print(json.dumps(dict(click_ms=clicks[-1], hidden_ms=elapsed, **row)), flush=True)
            assert row["heartbeat"]["over1000"] if baseline else not row["heartbeat"]["over250"]
            owner.join(5)
            assert owner.exitcode == 0
        assert summary(clicks)["p95"] > 1000 if baseline else summary(clicks)["p95"] <= 50

        if not baseline:
            from marvin.mcp.window import PanelRequest, PanelReply
            import threading
            # A pending local consent must not survive the first click. A reveal
            # invalidates the delayed hide, but still requires the revocation.
            access.set_policy("system_file_read", "session")
            access.set_policy("desktop_capture", "session")
            old = access.require("desktop_capture")
            req = PanelRequest(version=1, id="c"*32, deadline=time.monotonic()+30,
                               grant="system_file_read", epoch=access.require("system_file_read"),
                               payload={"file": "synthetic.txt", "byte_range": "0 + 16"})
            local.send_bytes(req.model_dump_json().encode())
            panel.dispatch_capture()
            assert panel.capture_request is not None
            first, second = ctx.Pipe()
            owner = ctx.Process(target=hold, args=(access, second), daemon=True)
            owner.start()
            spin(first.poll)
            panel.hideCenter()
            panel.reveal()
            assert not panel.capture_request and local.poll()
            assert PanelReply.model_validate_json(local.recv_bytes()).error == "permission_denied"
            assert access.blocked("desktop_capture")
            spin(lambda: not panel.access_pending)
            owner.join(5)
            assert owner.exitcode == 0 and not hidden()
            assert access.require("desktop_capture") > old
            try:
                access.require("desktop_capture", old)
                raise AssertionError("stale epoch accepted")
            except ValueError:
                pass
            with patch.object(access, "invalidate_capture", side_effect=OSError):
                panel.hideCenter()
                spin(lambda: not panel.access_pending)
                assert not hidden() and access.blocked("desktop_capture") and panel.problem
            panel.hideCenter()
            spin(hidden)
            panel.reveal()
            assert not access.blocked("desktop_capture")
            with patch.object(access, "write_policy", side_effect=OSError):
                panel.grantPolicy("desktop_capture", "denied")
                spin(lambda: not panel.access_pending)
                try:
                    access.require("desktop_capture")
                    raise AssertionError("disk failure restored permission")
                except ValueError:
                    pass

            # Do not let an old read remove a newer request with the same key.
            replied, gate, started = [], threading.Event(), threading.Event()
            def obsolete():
                started.set()
                assert gate.wait(5)
                return "old"
            panel.schedule("tasks-0-all", obsolete, replied.append, operation="task_list")
            spin(started.is_set)
            panel.pageChanged("overview")
            panel.schedule("tasks-0-all", lambda: "fresh", replied.append, operation="task_list")
            spin(lambda: bool(replied))
            gate.set()
            spin(lambda: not panel.running)
            assert replied == ["fresh"]

            writes, continued = [], []
            started.clear()
            gate.clear()
            def disk(path, contents):
                started.set()
                assert gate.wait(5)
                writes.append(contents)
            with patch("marvin.ui.panel.atomic_write", disk):
                panel.persist_preferences()
                spin(started.is_set)
                for _ in range(80):
                    panel.persist_preferences()
                resume = lambda: continued.append(True)
                assert not panel.flush_preferences(resume)
                assert not panel.flush_preferences(resume)
                gate.set()
                spin(lambda: bool(continued))
                assert continued == [True] and len(writes) == 2

            # Shutdown with an admitted call and a full backlog. No queued
            # mutation can be replayed and the late result cannot touch QML.
            panel.request("audit", {"cursor": 800}, replied.append)
            spin(control.poll)
            control.recv()
            for n in range(100):
                panel.schedule("mutation-"+str(n), lambda: replied.append("unwanted"))
            assert len(panel.pending) == 64
            keyboard.stop()
            stamp = clock()
            panel.close()
            close_ms = (clock()-stamp)*1000
            spin(lambda: not panel.ipc_pool.activeThreadCount())
            assert replied == ["fresh"] and not panel.pending and not panel.queue
            assert access.blocked("system_file_read")
            print(json.dumps(dict(close_ms=close_ms, lifetime="passed")), flush=True)
    finally:
        timer.stop()
        keyboard.stop()
        panel.close()
        local.close()
        control.send(True)
        child.join(10)
        assert child.exitcode == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--theme", default="marvin")
    parser.add_argument("--transport", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.transport:
            transport(Path(tmp))
        else:
            run(Path(tmp), args.theme, args.baseline)
