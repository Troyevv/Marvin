"""Native mixed-load audit. New synthetic profile only; no external credentials.

python tests/backend_soak.py --output NEW_DIRECTORY --seconds 7200
Raw JSONL records distinguish real Windows/SQLite/IPC/MCP from unavailable APIs.
"""
import argparse
import asyncio
from contextlib import suppress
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
    original = RuntimePanel.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        stream = (output / f"ui-{os.getpid()}.jsonl").open("w", encoding="utf8", buffering=1)
        self._audit_stream = stream
        start = last = time.monotonic()
        samples = []
        previous = [None]

        def beat():
            nonlocal last
            stamp = time.monotonic()
            samples.append((stamp-last)*1000)
            last = stamp
            if len(samples) >= 50:
                stream.write(json.dumps(dict(kind="heartbeat", at=stamp, max_ms=max(samples),
                                             mean_ms=sum(samples)/len(samples), pid=os.getpid())) + "\n")
                samples.clear()
            phase = int((stamp-start)//120) % 3
            if phase != previous[0] and not self.window.property("booting"):
                previous[0] = phase
                if phase == 0:
                    self.window.showNormal()
                    self.window.go("overview", "", 0)
                elif phase == 1:
                    self.window.showMinimized()
                else:
                    self.window.hide()
                stream.write(json.dumps(dict(kind="window", at=stamp, phase=phase,
                    visible=self.window.isVisible(), state=self.window.windowState().name)) + "\n")
        timer = QTimer(self)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(100)
        timer.timeout.connect(beat)
        timer.start()
        self._audit_timer = timer
    RuntimePanel.__init__ = init


if os.environ.get("MARVIN_BACKEND_SOAK_CHILD"):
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
               ELITE_JOURNAL_DIR=str(source), PYTHONUTF8="1")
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
        pending = {}
        while time.monotonic()-started < seconds:
            stamp = time.monotonic()
            active = int((stamp-started)//60) % 2 == 0
            start = time.monotonic()
            status = await request("status")
            records.write(json.dumps(dict(kind="ipc", ms=(time.monotonic()-start)*1000, active=active)) + "\n")
            if active:
                with (source / "Journal.backend-audit.log").open("a", encoding="utf8") as journal:
                    for index in range(100):
                        journal.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),
                            event="BackendAudit", AuditTick=tick, AuditIndex=index)) + "\n")
                await wire(port, records)
                if tick % 6 == 0:
                    for kind in ("backup", "verify_storage"):
                        receipt = await request("job_start", kind=kind, key=uuid4().hex)
                        pending[receipt["task_id"]] = kind
                if tick % 12 == 0:
                    receipt = await request("job_start", kind="verify_storage", key=uuid4().hex)
                    result = await request("job_cancel", id=receipt["task_id"])
                    records.write(json.dumps(dict(kind="cancel", state=result["state"])) + "\n")
            for identifier, kind in tuple(pending.items()):
                job = await request("job_get", id=identifier)
                if job["state"] not in ("queued", "running"):
                    records.write(json.dumps({**job, "kind": "job", "task_kind": kind}) + "\n")
                    if job["state"] != "succeeded":
                        raise AssertionError(job)
                    del pending[identifier]
            for proc in [psutil.Process(status["pid"]), *psutil.Process(status["pid"]).children(recursive=True)]:
                with suppress(psutil.Error):
                    cpu = proc.cpu_times()
                    records.write(json.dumps(dict(kind="resource", at=stamp, pid=proc.pid,
                        rss=proc.memory_info().rss, cpu=cpu.user+cpu.system, threads=proc.num_threads(),
                        handles=proc.num_handles() if os.name == "nt" else proc.num_fds())) + "\n")
            tick += 1
            await asyncio.sleep(max(0, 5-(time.monotonic()-stamp)))
        await request("shutdown")
        await asyncio.to_thread(process.wait, 30)
        if process.returncode != 0:
            raise AssertionError(f"exit {process.returncode}")
        # Real restart of the same profile and durable result checks.
        process = launch()
        restarted = await ready()
        await wire(port, records)
        await request("shutdown")
        await asyncio.to_thread(process.wait, 30)
        summary = dict(seconds=time.monotonic()-started, requested_seconds=seconds, ticks=tick,
                       pending=len(pending), restart_pid=restarted["pid"], exit=process.returncode,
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


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.argv.remove("--child")
        from marvin.runtime import main
        main()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--output", required=True, type=Path)
        parser.add_argument("--seconds", type=int, default=7200)
        args = parser.parse_args()
        asyncio.run(run(args.output.resolve(), args.seconds))
