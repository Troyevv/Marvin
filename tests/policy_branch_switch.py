"""Start immutable legacy runtimes and the working tree against one disposable offline profile."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import psutil
from PySide6.QtCore import QCoreApplication

from marvin.core import ipc
from marvin.mcp.policy import PORTABLE

ROOT = Path(__file__).resolve().parents[1]
REVISIONS = {
    "R1.4": "86702849e2fa6cf6606990ac0b7c522c2a7f66bb",
    "R1.5": "67b3060d829f8c75b313ef47152591fdf4ab33dc",
    "R1.6": "1b7fff2330d737573a1c67dda3e1812179cdc74b",
    "R1.6-before": "697bbaeba01d3e416023440d0fca3353195b7061",
    "R1.7": "1aa887e33deaa2fd4543412ed98a2a2f8b369886",
}


def snapshot(stage, directory):
    archive = directory / (stage + ".zip")
    with archive.open("wb") as stream:
        subprocess.run(
            [
                "git",
                "archive",
                "--format=zip",
                REVISIONS[stage],
                "src",
                "docs/design/r1.4/identity/approved",
            ],
            cwd=ROOT,
            stdout=stream,
            check=True,
        )
    target = directory / stage
    with zipfile.ZipFile(archive) as source:
        source.extractall(target)
    return target / "src"


def start(env, profile, show):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = [
        sys.executable,
        "-m",
        "marvin",
        "--profile",
        str(profile),
        "--port",
        str(port),
    ]
    if not show:
        command.append("--headless")
    with (profile / "matrix.log").open("w+b") as log:
        proc = subprocess.Popen(command, env=env, cwd=profile, stdout=log, stderr=log)
        try:
            end = time.monotonic() + 40
            while proc.poll() is None and time.monotonic() < end:
                try:
                    state = ipc.request(profile, "status")
                except (FileNotFoundError, ConnectionError, OSError):
                    time.sleep(0.08)
                    continue
                tree = {
                    proc.pid,
                    *(
                        child.pid
                        for child in psutil.Process(proc.pid).children(recursive=True)
                    ),
                }
                assert state["pid"] in tree and (not show or state["ui_pid"]), state
                ipc.request(profile, "shutdown")
                assert proc.wait(25) == 0
                return
            log.seek(0)
            raise AssertionError(log.read().decode(errors="replace")[-3500:])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)


def exercise():
    app = QCoreApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        sources = {stage: snapshot(stage, directory) for stage in REVISIONS}
        sources["R1.8"] = ROOT / "src"
        profile = directory / "profile"
        profile.mkdir()
        # A real, nondefault local setting belongs to the user throughout the switches.
        settings = b'{"version":1,"route":{"mode":"socks5","host":"127.0.0.1","port":19120},"connect_at_start":false}'
        (profile / "settings.json").write_bytes(settings)
        journals = directory / "journals"
        journals.mkdir()
        # Reproduce the reported pre-fix process exit using an actual R1.5 policy writer.
        broken = directory / "reproduction"
        broken.mkdir()
        env = os.environ | {"PYTHONPATH": str(sources["R1.5"])}
        subprocess.run(
            [
                sys.executable,
                "-c",
                """from marvin.mcp.access import LocalAccess, GRANTS
from pathlib import Path
access = LocalAccess(Path("."))
access.module("codex", True)
for grant in GRANTS:
    access.set_policy(grant, "always")
""",
            ],
            env=env,
            cwd=broken,
            check=True,
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            repro_port = sock.getsockname()[1]
        failed = subprocess.run(
            [
                sys.executable,
                "-m",
                "marvin",
                "--headless",
                "--profile",
                str(broken),
                "--port",
                str(repro_port),
            ],
            cwd=broken,
            env=env | {"PYTHONPATH": str(sources["R1.6-before"])},
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert failed.returncode == 1 and b"allowed.7" in failed.stderr, failed.stderr
        print("Unpatched R1.6 reproduced exit 1 / allowed.7", flush=True)
        sequence = (
            "R1.4",
            "R1.5",
            "R1.6",
            "R1.7",
            "R1.6",
            "R1.4",
            "R1.5",
            "R1.7",
            "R1.6",
        )
        visited = set()
        for stage in sequence:
            env = os.environ | {
                "PYTHONPATH": str(sources[stage]),
                "ELITE_JOURNAL_DIR": str(journals),
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
            }
            env.pop("CONTROL_PLANE_API_KEY", None)
            start(env, profile, show=stage == "R1.6")
            # Exercise each branch's actual local grant writer between runtime processes.
            script = """
import sys
from pathlib import Path
from marvin.mcp.access import LocalAccess
access = LocalAccess(Path(sys.argv[1]))
stage, first = sys.argv[2:]
if stage == 'R1.4' and first == 'yes':
    access.set_policy('read', 'always')
access.restore_policy()
access.require('read')
if stage == 'R1.5' and first == 'yes':
    access.module('codex', True)
    access.set_policy('codex', 'always')
elif stage == 'R1.7' and first == 'yes':
    access.set_policy('desktop_metadata', 'always')
    access.set_policy('desktop_capture', 'always')
elif stage in ('R1.5','R1.7') and first == 'no':
    names = ['codex'] if stage == 'R1.5' else ['desktop_capture','desktop_metadata']
    if stage == 'R1.5':
        access.module('codex', True)
        access.restore_policy()
    for name in names:
        try:
            access.require(name)
        except ValueError as exc:
            assert str(exc) == 'permission_denied'
        else:
            raise AssertionError('Unpatched consumer restored an inactive grant')
elif stage == 'R1.6':
    if first == 'yes':
        access.set_policy('dot_read', 'always')
    else:
        try:
            access.require('dot_read')
        except ValueError as exc:
            assert str(exc) == 'permission_denied'
        else:
            raise AssertionError('A legacy write revived a module grant')
"""
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    str(profile),
                    stage,
                    "no" if stage in visited else "yes",
                ],
                cwd=profile,
                env=env,
                check=True,
            )
            visited.add(stage)
            if stage == "R1.6":
                legacy = json.loads((profile / "access-policy.json").read_bytes())
                assert set(legacy["allowed"]) <= set(PORTABLE)
            assert (profile / "settings.json").read_bytes() == settings
            print(stage, "ready, status and shutdown verified", flush=True)
        side = json.loads((profile / "access-policy.modules.json").read_bytes())
        assert set(side["inactive"]) == {
            "codex",
            "desktop_capture",
            "desktop_metadata",
            "dot_read",
        }, side
        assert not side["allowed"]
        integrated_env = env | {"PYTHONPATH": str(sources["R1.8"])}
        start(integrated_env, profile, show=True)
        subprocess.run([sys.executable, "-c", """
from pathlib import Path
from marvin.mcp.access import LocalAccess
access = LocalAccess(Path("."))
access.module("dot", True)
access.module("codex", True)
access.restore_policy()
access.require("read")
for name in ("codex", "dot_read", "desktop_capture", "desktop_metadata"):
    try:
        access.require(name)
    except ValueError:
        continue
    raise AssertionError(name)
"""], cwd=profile, env=integrated_env, check=True)
    app.quit()


if __name__ == "__main__":
    exercise()
