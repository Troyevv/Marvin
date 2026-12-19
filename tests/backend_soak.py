"""Native mixed-load audit. New synthetic profile only; no external credentials.

python tests/backend_soak.py --output NEW_DIRECTORY --seconds 7200
Raw JSONL records distinguish real Windows/SQLite/IPC/MCP from unavailable APIs.
"""
import argparse
import asyncio
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import psutil


def instrument_panel(output):
    from PySide6.QtCore import QTimer, Qt
    from marvin.ui.panel import RuntimePanel
    from marvin.ui import panel as panel_module
    from marvin.ui.flight import FlightHost
    # Foreground choice is controlled here. Actual native hooks and SendInput
    # are exercised separately in cockpit_windows.py with a Win32 recipient.
    panel_module.FlightHost = lambda panel: FlightHost(panel, desktop=desktop(panel))
    def desktop(panel):
        from types import SimpleNamespace
        screen = panel.app.primaryScreen()
        target = SimpleNamespace(hwnd=101, pid=202, identity=(101,202,303), screen=screen,
                                 area=screen.availableGeometry(), physical=())
        return SimpleNamespace(foreground=lambda:101, game=lambda hwnd=None:target,
            same_process=lambda t:True, button_down=lambda:False, restore=lambda *_:False)
    original = RuntimePanel.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        stream = (output / f"ui-{os.getpid()}.jsonl").open("w", encoding="utf8", buffering=1)
        # Synthetic foreground and process liveness only. All application
        # processes, projections, IPC, QQuickWindows and frame swaps are real.
        from types import SimpleNamespace
        from PySide6.QtCore import QMetaObject
        host = self.flight_host
        self._audit_stream = stream
        step = [-1]
        swaps = [0]
        frames=[]
        def frame():
            swaps[0] += 1
            if self.terminal.latencies and (not frames or frames[-1][0] is not self.terminal.latencies[-1]):
                frames.append((self.terminal.latencies[-1],self.terminal.packet.get('quality')))
        host.field.frameSwapped.connect(frame)
        from marvin.core import responsiveness as trace
        original_mark=trace.mark
        navigation={}
        opening=[]
        def mark(stage,*args,**kwargs):
            original_mark(stage,*args,**kwargs)
            if stage in ("loader","frame") and navigation:
                navigation[stage]=round((time.perf_counter()-navigation["started"])*1000,3)
                if stage=="frame" and "loader" in navigation:
                    stream.write(json.dumps(dict(kind="loaded",**navigation))+"\n")
                    navigation.clear()
        trace.mark=mark
        def opened():
            if opening and host.command.isVisible():
                stream.write(json.dumps(dict(kind="opening",theme=self.prefs.assistant,
                    ms=round((time.perf_counter()-opening.pop())*1000,3)))+"\n")
        host.command.frameSwapped.connect(opened)
        def exercise(now):
            if now == step[0] or self.window.property("booting"):
                return
            step[0] = now
            t = self.terminal
            if now % 5 == 0:
                stream.write(json.dumps(dict(kind="terminal", second=now, theme=self.prefs.assistant,
                    observed=bool(t.delivery), active_session=bool(self.flightView.get("active")),
                    context=bool(t.context), bodies=len(t.rows), reason=self.flightView.get("reason"),
                    state=t.packet.get("quality","none"), command=host.command.isVisible(),
                    field=host.field.isVisible(), frames=swaps[0], mode=t.model.get("mode"),
                    stage=t.stage, pending=len(self.pending), active=len(self.running),
                    hidden=t.hidden, skipped=t.skipped, same=t.unchanged,
                    timings=list(t.latencies),quality=[e[1] for e in frames])) + "\n")
                t.latencies.clear()
                frames.clear()
                swaps[0] = 0
            action = now % 60
            if action == 10:
                opening[:]=[time.perf_counter()]
                host.open(section="research")
            elif action == 13:
                t.resume()
            elif action == 16:
                t.go("results")
            elif action == 19:
                t.go("history")
            elif action == 22:
                t.go("plan")
            elif action == 25:
                button = host.command.findChild(QObject,"terminalAtlas")
                if button and button.isVisible() and button.isEnabled():
                    QMetaObject.invokeMethod(button, "click", Qt.DirectConnection)
                    stream.write(json.dumps(dict(kind="atlas", second=now))+"\n")
            elif action == 28:
                self.selectFlightSection("research")
            elif action == 31:
                t.resume()
            elif action == 34:
                host.close_command()
        from PySide6.QtCore import QObject
        start = last = time.perf_counter()
        last_page = -1
        samples = []
        previous = [None]

        def flush():
            if samples:
                stream.write(json.dumps(dict(kind="heartbeat", at=time.monotonic(), max_ms=max(samples),
                                             intervals_us=[round(v*1000) for v in samples],
                                             mean_ms=sum(samples)/len(samples), pid=os.getpid())) + "\n")
                samples.clear()

        self.app.aboutToQuit.connect(flush)

        def beat():
            nonlocal last, last_page
            stamp = time.perf_counter()
            if stamp-last>.25:
                recent=trace._events.copy()
                stream.write(json.dumps(dict(kind="delay",second=round(stamp-start,3),ms=round((stamp-last)*1000,3),
                         queue=len(self.pending),active=len(self.running),page=self.section,
                         marks=[(trace.STAGES[r[4]],r[5],r[6]) for r in recent if r[0]>=last*1000][-32:]))+"\n")
            samples.append((stamp-last)*1000)
            last = stamp
            if len(samples) >= 500:
                flush()
            exercise(int(stamp-start))
            slot = int((stamp-start)//15)
            phase = (slot // 8) % 3
            if phase == 0 and slot != last_page and not self.window.property("booting"):
                last_page = slot
                theme = ("marvin", "covas")[(slot // 24) % 2]
                if self.prefs.assistant != theme:
                    self.preference("assistant", theme)
                page, module = (("overview", ""), ("modules", "system"), ("modules", "edgpt"),
                                ("modules", "steam"), ("modules", "dot"), ("tasks", ""),
                                ("history", ""), ("settings", ""))[slot % 8]
                navigation.clear()
                navigation.update(started=time.perf_counter(),page=page,module=module,theme=theme)
                self.window.go(page, module, 0)
                stream.write(json.dumps(dict(kind="navigation", theme=theme, page=page, module=module,
                                             pending=len(self.pending), active=len(self.running))) + "\n")
            if phase != previous[0] and not self.window.property("booting"):
                previous[0] = phase
                if phase == 0:
                    self.reveal()
                    self.window.go("overview", "", 0)
                elif phase == 1:
                    self.window.showMinimized()
                else:
                    self.hideCenter()
                def settled():
                    stream.write(json.dumps(dict(kind="window", at=time.perf_counter(), phase=phase,
                        visible=self.window.isVisible(), state=self.window.windowState().name)) + "\n")
                QTimer.singleShot(2000, self, settled)
        timer = QTimer(self)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(10)
        timer.timeout.connect(beat)
        timer.start()
        self._audit_timer = timer
    RuntimePanel.__init__ = init


if os.environ.get("MARVIN_BACKEND_SOAK_CHILD"):
    from marvin.edgpt.module import EDGPT
    def stand_in(self, force=False):
        import psutil
        self.game_process = psutil.Process()
        self.game_running = True
        self.game.game_started = None
    EDGPT.observe_game = stand_in
    instrument_panel(Path(os.environ["MARVIN_BACKEND_SOAK_OUTPUT"]))


async def wire(port, stream):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    begin = time.monotonic()
    async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            async def call(name):
                start = time.monotonic()
                reply = await session.call_tool(name, {})
                if reply.isError:
                    raise AssertionError(f"{name}: {reply}")
                stream.write(json.dumps(dict(kind="mcp", tool=name, ms=(time.monotonic()-start)*1000)) + "\n")
            await asyncio.gather(*(call(name) for name in
                ("marvin_get_status", "probe_get_state", "marvin_list_tasks", "marvin_get_status") * 2))
    stream.write(json.dumps(dict(kind="wire_batch", tools=len(tools.tools), ms=(time.monotonic()-begin)*1000)) + "\n")


def verify_collector(profile, source, expected):
    # Reuse the owner's byte/position verifier rather than inventing another
    # interpretation of archive completeness in this harness.
    from marvin.edgpt.acceptance import verify
    files, records, partial = verify(source, profile / "edgpt.sqlite")
    if records != expected or partial:
        raise AssertionError(f"collector records={records}, expected={expected}, partial={partial}")
    return dict(files=files, records=records, partial=partial)


def verify_ui(output, pid, started):
    if not pid or not psutil.pid_exists(pid):
        raise AssertionError("panel process disappeared")
    path = output / f"ui-{pid}.jsonl"
    beats = []
    if path.exists():
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 8192))
            for line in stream.read().splitlines():
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if item.get("kind") == "heartbeat":
                    beats.append(item["at"])
    stamp = time.monotonic()
    if stamp - max(beats, default=started) > 20:
        raise AssertionError("panel heartbeat stale for more than 20 seconds")


def verify_backups(profile, completed):
    import pysqlite3 as sql
    checked = 0
    for job in completed.values():
        if job["kind"] != "backup" or job["state"] != "succeeded":
            continue
        result = job["result"]
        if result["backup_id"] != job["id"]:
            raise AssertionError("backup result identity changed")
        for name in result["databases"]:
            path = profile / "backups" / job["id"] / (name + ".sqlite")
            with closing(sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise AssertionError(f"invalid backup: {name}")
            checked += 1
    return checked


async def run(output, seconds):
    from PySide6.QtCore import QCoreApplication
    from marvin.core import ipc
    from marvin.core.config import prepare_profile
    from marvin.mcp.access import LocalAccess
    output.mkdir(parents=True, exist_ok=False)
    profile = output / "profile"
    prepare_profile(profile)
    source = output / "journal"
    source.mkdir()
    (source / "Status.json").write_text('{"timestamp":"2026-12-17T00:00:00Z","event":"Status","Flags":0}')
    # Trusted local setup of a new test profile; never a remote grant/approval.
    access = LocalAccess(profile)
    for grant in ("read", "jobs", "edgpt_game"):
        access.set_policy(grant, "always")
    (profile / "appearance.json").write_text(json.dumps(dict(assistant="marvin", sound=False, startHidden=False)))
    app = QCoreApplication.instance() or QCoreApplication([])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, MARVIN_BACKEND_SOAK_CHILD="1", MARVIN_BACKEND_SOAK_OUTPUT=str(output),
               ELITE_JOURNAL_DIR=str(source), PYTHONUTF8="1", PYTHONFAULTHANDLER="1")
    env.pop("CONTROL_PLANE_API_KEY", None)
    env.pop("QT_QPA_PLATFORM", None)
    env.pop("QT_QUICK_BACKEND", None)
    records = (output / "samples.jsonl").open("w", encoding="utf8", buffering=1)
    logfile = (output / "runtime.log").open("w", encoding="utf8")
    process = None
    statuses = []
    created = time.monotonic()
    def launch():
        return subprocess.Popen([sys.executable, __file__, "--child", "--dev", "--profile", str(profile),
                                 "--port", str(port)], env=env, stdout=logfile, stderr=subprocess.STDOUT)
    async def request(op, **fields):
        return await asyncio.to_thread(ipc.request, profile, op, **fields)
    async def ready():
        async with asyncio.timeout(40):
            while True:
                if process.poll() is not None:
                    raise AssertionError(f"runtime exit {process.returncode}")
                try:
                    status = await request("status")
                    if status.get("ui_pid"):
                        return status
                except (OSError, ValueError):
                    pass
                await asyncio.sleep(.1)
    try:
        process = launch()
        status = await ready()
        statuses.append(status)
        await wire(port, records)
        started = time.monotonic()
        records.write(json.dumps(dict(kind="started", at=started, bootstrap_ms=(started-created)*1000,
                                     runtime_pid=status["pid"], ui_pid=status["ui_pid"])) + "\n")
        tick = 0
        from test_edgpt_surface import event
        import math
        site = dict(BodyName="Sol 2", BodyID=2, SystemAddress=1)
        def position(angle):
            snap = dict(site, timestamp=datetime.now(timezone.utc).isoformat(),
                        event="Status", Flags=1<<21, Flags2=17, Latitude=0,
                        Longitude=angle, PlanetRadius=1000000)
            (source/"Status.json").write_text(json.dumps(snap),encoding="utf8")
        kind, data = event("Log")
        from test_game_projections import LOGIN
        initial = [*(dict(event=k,**fields) for k,fields in LOGIN),
                   dict(event="Location", StarSystem="Sol", SystemAddress=1, StarPos=[0,0,0]),
                   dict(event="Scan", **site, Landable=True, Radius=1000000, PlanetClass="Icy body"),
                   dict(event=kind, **data)]
        with (source/"Journal.backend-audit.log").open("a", encoding="utf8") as journal:
            for row in initial[:-1]:
                journal.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),**row))+"\n")
        # Status is sampled before the journal on each collector pass.
        # Establish the save and body before the first on-foot fix.
        await asyncio.sleep(4)
        position(0)
        with (source/"Journal.backend-audit.log").open("a", encoding="utf8") as journal:
            journal.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),**initial[-1]))+"\n")
        expected_events = len(initial)
        async def positions():
            while True:
                dt = time.monotonic()-started
                if dt>7 and dt % 60 < 48:
                    position(math.degrees((330+290*math.sin(dt/3))/1e6))
                await asyncio.sleep(.5)
        movement = asyncio.create_task(positions())
        pending, completed = {}, {}
        ui_pid = status["ui_pid"]

        async def collect_jobs():
            for identifier, (kind, expected_state) in tuple(pending.items()):
                job = await request("job_get", id=identifier)
                if job["state"] not in ("queued", "running"):
                    records.write(json.dumps({**job, "kind": "job", "task_kind": kind}) + "\n")
                    if job["state"] != expected_state:
                        raise AssertionError(job)
                    completed[identifier] = job
                    del pending[identifier]

        while time.monotonic()-started < seconds:
            stamp = time.monotonic()
            if tick % 60 == 0:
                print("Mixed Windows run, elapsed seconds", round(stamp-started), flush=True)
            active = int((stamp-started)//60) % 2 == 0
            start = time.perf_counter()
            status = await request("status")
            ipc_ms = (time.perf_counter()-start)*1000
            modules = {item["name"]: item for item in status["modules"]}
            if modules["edgpt"]["state"] != "running" or modules["edgpt"].get("error"):
                raise AssertionError(modules["edgpt"])
            if status.get("ui_pid") != ui_pid:
                raise AssertionError(f"panel identity changed during measured loop: {ui_pid} -> {status.get('ui_pid')}")
            verify_ui(output, ui_pid, started)
            if tick == 16:
                data = [json.loads(r) for r in (output/f"ui-{ui_pid}.jsonl").read_text().splitlines() if '"terminal"' in r]
                assert any(d["field"] and d["state"]=="fresh" and d["timings"] for d in data), "live field missing"
                assert any(d["command"] for d in data) and any(d["state"]=="held" for d in data)
            if tick and tick % 12 == 0:
                proof = await asyncio.to_thread(verify_collector, profile, source, expected_events)
                records.write(json.dumps(dict(kind="collector", at=stamp, **proof)) + "\n")
            records.write(json.dumps(dict(kind="ipc", ms=ipc_ms, active=active)) + "\n")
            if active:
                with (source / "Journal.backend-audit.log").open("a", encoding="utf8") as journal:
                    for index in range(100):
                        journal.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),
                            event="BackendAudit", AuditTick=tick, AuditIndex=index)) + "\n")
                expected_events += 100
                await wire(port, records)
                if tick % 6 == 0:
                    for kind in ("backup", "verify_storage"):
                        receipt = await request("job_start", kind=kind, key=uuid4().hex)
                        pending[receipt["task_id"]] = kind, "succeeded"
                if tick % 12 == 0:
                    receipt = await request("job_start", kind="verify_storage", key=uuid4().hex)
                    result = await request("job_cancel", id=receipt["task_id"])
                    expected_state = "succeeded" if result["state"] == "succeeded" else "cancelled"
                    pending[receipt["task_id"]] = "verify_storage", expected_state
                    records.write(json.dumps(dict(kind="cancel", id=receipt["task_id"], state=result["state"])) + "\n")
            await collect_jobs()
            for proc in [psutil.Process(status["pid"]), *psutil.Process(status["pid"]).children(recursive=True)]:
                with suppress(psutil.Error):
                    cpu = proc.cpu_times()
                    records.write(json.dumps(dict(kind="resource", at=stamp, pid=proc.pid,
                        private=getattr(proc.memory_info(), "private", None), rss=proc.memory_info().rss, cpu=cpu.user+cpu.system, threads=proc.num_threads(),
                        handles=proc.num_handles() if os.name == "nt" else proc.num_fds())) + "\n")
            tick += 1
            await asyncio.sleep(max(0, 5-(time.monotonic()-stamp)))
        movement.cancel()
        measured_seconds = time.monotonic()-started
        async with asyncio.timeout(30):
            while pending:
                await collect_jobs()
                if pending:
                    await asyncio.sleep(.1)
        # Allow only the collector's normal ingest delay after the final append.
        async with asyncio.timeout(15):
            while True:
                try:
                    collector_before = await asyncio.to_thread(verify_collector, profile, source, expected_events)
                    break
                except ValueError:
                    await asyncio.sleep(.1)
        verify_ui(output, ui_pid, started)
        await request("shutdown")
        await asyncio.to_thread(process.wait, 30)
        if process.returncode != 0:
            raise AssertionError(f"exit {process.returncode}")
        backups_checked = await asyncio.to_thread(verify_backups, profile, completed)
        # Re-read every durable receipt and the exact raw archive after restart.
        process = launch()
        restarted = await ready()
        modules = {item["name"]: item for item in restarted["modules"]}
        if modules["edgpt"]["state"] != "running":
            raise AssertionError(modules["edgpt"])
        await wire(port, records)
        for identifier, previous in completed.items():
            current = await request("job_get", id=identifier)
            for field in ("id", "kind", "state", "checkpoint", "result", "error"):
                if current[field] != previous[field]:
                    raise AssertionError(f"durable receipt changed: {identifier} {field}")
        collector_after = await asyncio.to_thread(verify_collector, profile, source, expected_events)
        if collector_after != collector_before:
            raise AssertionError("collector proof changed after restart")
        await request("shutdown")
        await asyncio.to_thread(process.wait, 30)
        if process.returncode != 0:
            raise AssertionError(f"restart shutdown exit {process.returncode}")
        if (profile / "instance.json").exists():
            raise AssertionError("runtime endpoint remains after shutdown")
        from marvin.core import responsiveness
        episodes = [item["episode"][0] for item in responsiveness.export(profile)["reports"]]
        summary = dict(seconds=measured_seconds, episodes=episodes, total_seconds=time.monotonic()-started,
                       requested_seconds=seconds, ticks=tick, expected_events=expected_events,
                       pending=len(pending), durable_receipts_checked=len(completed),
                       backup_databases_checked=backups_checked, collector=collector_after,
                       restart_pid=restarted["pid"], exit=process.returncode,
                       external_apis="not configured", sleep_resume="not performed")
        (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
        print(json.dumps(summary), flush=True)
    finally:
        if process is not None and process.poll() is None:
            try:
                await request("shutdown")
                await asyncio.to_thread(process.wait, 30)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                owner = psutil.Process(process.pid)
                for child in owner.children(recursive=True):
                    with suppress(psutil.Error):
                        child.terminate()
                process.terminate()
                await asyncio.to_thread(process.wait, 10)
        records.close()
        logfile.close()
        if not (output / "summary.json").exists():
            import re
            for line in (output / "runtime.log").read_text(encoding="utf8", errors="replace").splitlines()[-180:]:
                # Only frame names and error types, never exception contents.
                frame = re.search(r'([\w.]+\.py)", line (\d+), in ([\w<>]+)', line)
                if frame:
                    print(*frame.groups())
                elif re.fullmatch(r"PanelExit -?[0-9]+", line):
                    print(line)
                elif re.match(r"^(Fatal Python error|Windows fatal exception|[a-zA-Z.]+Error|Traceback|Thread )", line):
                    print(line.split(":")[0][:60])


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.argv.remove("--child")
        from marvin.runtime import main, PanelHost
        original_alive = PanelHost.is_alive

        def alive(host):
            ok = original_alive(host)
            if not ok and host.current:
                print("PanelExit", host.current.process.exitcode, file=sys.stderr, flush=True)
            return ok
        PanelHost.is_alive = alive
        main()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--output", required=True, type=Path)
        parser.add_argument("--seconds", type=int, default=7200)
        args = parser.parse_args()
        asyncio.run(run(args.output.resolve(), args.seconds))
