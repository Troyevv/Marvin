"""Install the sealed Setup on an empty, ordinary CI account. No QA hook or signing key."""
import json
import os
import queue
from pathlib import Path
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.updates import transaction as tx
from marvin.updates.feed import digest


def installed_runtime(port):
    # Observe the real local panel capability only inside the disposable account.
    # No change to the packaged binaries, handoff checks or launch environment.
    from marvin import runtime
    original = runtime.PanelHost.open

    def observe(host):
        original(host)
        tx.write(tx.DATA / "qa-panel.json", {"token": host.panel_token})

    runtime.PanelHost.open = observe
    sys.argv[1:] = ["--port", port]
    runtime.main()


def qualify(bundle, source, port, crash):
    from marvin.pr_testing import session
    from marvin.core.config import prepare_profile

    assert tx.installed() and not session.local_only(bundle)
    assert (bundle / "REVISION.txt").read_text().strip() == source["revision"]
    prepare_profile(session.ROOT)
    sentinel = tx.PROFILE / "qa-original.bin"
    sentinel.write_bytes(os.urandom(64))
    original = digest(sentinel)
    cap = tx.DATA / "qa-panel.json"
    cap.unlink(missing_ok=True)
    proc = subprocess.Popen([sys.executable, "-I", __file__, "runtime", port])
    deadline = time.monotonic() + 90
    while not (cap.exists() and session.product_ready()):
        if proc.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError(f"Installed panel unavailable: {proc.poll()}")
        time.sleep(.2)
    token = tx.read(cap)["token"]
    cap.unlink()
    build = SimpleNamespace(pr=source["pr"], version=source["version"], artifact=source["artifact"],
                            head=source["head"], revision=source["revision"])
    assert not session.check_profile(build, bundle)
    incoming = queue.Queue()
    observed = []

    def notify(stage):
        if not stage.startswith("Тестовый режим"):
            return
        profile, = session.ROOT.glob("session-*/profile")
        assert (profile / session.MARKER).is_file()
        copy = profile / sentinel.name
        assert digest(copy) == original and not copy.samefile(sentinel)
        copy.write_bytes(b"candidate")
        assert digest(sentinel) == original
        status = ipc.request(profile, "status")
        assert not status["updates"]["enabled"] and status["pid"] != proc.pid
        observed.append(tx.read(session.ACTIVE)["id"])
        if crash:
            psutil.Process(status["pid"]).kill()
        else:
            incoming.put(None)

    with session.window_admission():
        try:
            session.run_session((build, bundle), incoming, token, notify)
        except ValueError as exc:
            if not crash or not observed or "завершил" not in str(exc):
                raise
        else:
            assert not crash
        # run_session has completed its atomic publication. No concurrent reads.
        report = tx.read(session.REPORT)
        assert observed == [report["session"]] and report["product_ready"] is True
        entry, = report["builds"]
        assert entry["revision"] == build.revision and entry["artifact"] == build.artifact
    assert proc.wait(45) == 0 and not session.ACTIVE.exists()
    assert session.product_ready() and digest(sentinel) == original
    restored = ipc.request(tx.PROFILE, "status")
    owner = psutil.Process(restored["pid"])
    assert Path(owner.exe()).resolve().parent == tx.CURRENT / "python"
    assert owner.pid != proc.pid and restored["updates"]["current"] == source["version"]
    ipc.request(tx.PROFILE, "shutdown")
    owner.wait(45)
    # Isolated Python (-I) ignores PYTHONUTF8 with redirected Windows stdout.
    print("PR Testing return", "failure" if crash else "normal", json.dumps(report), flush=True)


def install(root):
    if tx.ROOT.exists() or tx.DATA.exists():
        raise RuntimeError("Expected a disposable account without Marvin data")
    manifest = json.loads((root / "candidate.json").read_bytes())
    source = manifest["source"]
    setup, = root.glob("*-Setup.exe")
    package, = root.glob("*-full.nupkg")
    assert digest(setup) == manifest["sha256"][setup.name]
    subprocess.run([str(setup), "--silent"], check=True, timeout=180)
    assert tx.current_version() == source["version"]
    assert (tx.CURRENT / "REVISION.txt").read_text().strip() == source["revision"]
    cached, = (tx.ROOT / "packages").glob("*.nupkg")
    assert digest(cached) == manifest["sha256"][package.name], "Setup installed a different Velopack package"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)])
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Installed candidate exited: {process.returncode}")
            try:
                status = ipc.request(tx.PROFILE, "status")
                if status["ui_pid"] and status["mcp"] == "listening":
                    break
            except (ConnectionError, FileNotFoundError):
                pass
            time.sleep(.25)
        else:
            raise TimeoutError("Installed candidate did not start")
        assert status["onboarding"]["installed"] and status["onboarding"]["mode"] == "new"
        assert status["updates"]["enabled"] and status["updates"]["current"] == source["version"]
        print("Installed and started", source["revision"], source["version"], manifest["sha256"])
        ipc.request(tx.PROFILE, "shutdown")
        assert process.wait(45) == 0
    finally:
        if process.poll() is None:
            subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(process.pid)], check=True)
    if source["event"] == "pull_request":
        bundle = Path(sys.executable).resolve().parents[1]
        installed = tx.CURRENT / "python/python.exe"
        for scenario in ("normal", "failure"):
            subprocess.run([str(installed), "-I", __file__, scenario, str(bundle), str(port),
                            str(root / "candidate.json")], check=True, timeout=300)


if __name__ == "__main__":
    if sys.argv[1] == "runtime":
        installed_runtime(sys.argv[2])
    else:
        app = QCoreApplication([])
        if sys.argv[1] in ("normal", "failure"):
            source = json.loads(Path(sys.argv[4]).read_bytes())["source"]
            source["artifact"] = int(os.environ["QA_PORTABLE"])
            qualify(Path(sys.argv[2]), source, sys.argv[3], sys.argv[1] == "failure")
        else:
            install(Path(sys.argv[1]))
