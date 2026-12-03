"""Exercise the native Setup, normal UI consent, two real Update.exe applies and offline rollback."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.core.component import MSI_SHA256
from marvin.updates import transaction as tx
from marvin.updates.feed import digest


def wait(description, ready, timeout=240):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            result = ready()
            if result:
                return result
        except (ConnectionError, FileNotFoundError, ValueError, RuntimeError, KeyError):
            pass
        time.sleep(.25)
    raise RuntimeError("Timeout: " + description)


def main():
    app = QCoreApplication([])
    lab = Path(os.environ["MARVIN_QA_RELEASES"])
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    versions = [f"v0.1.0-preview.{n}" for n in (1, 2, 3)]
    if tx.ROOT.exists() or tx.DATA.exists():
        raise RuntimeError("QA requires a clean Windows user account")
    # Historical ZIP profile, existing backups, and unrelated dev data.
    legacy = tx.DATA / "user"
    legacy.mkdir(parents=True)
    (legacy / "helper-install-declined").write_text(MSI_SHA256)
    (legacy / "backups/manual").mkdir(parents=True)
    (legacy / "backups/manual/keep").write_text("manual")
    (legacy / "qa-history.bin").write_bytes(os.urandom(4096))
    dev = tx.DATA / "dev-qa"
    dev.mkdir()
    (dev / "keep").write_text("dev")
    setup, = (lab / versions[0]).glob("*-Setup.exe")
    subprocess.run([str(setup), "--silent"], check=True, timeout=180)
    (lab / "offer").write_text(versions[1])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)])
    def status():
        return ipc.request(tx.PROFILE, "status")
    try:
        wait("installed runtime", lambda: status()["updates"]["current"] == versions[0])
        for candidate, expected in [(versions[1], versions[1]), (versions[2], versions[1])]:
            (lab / "offer").write_text(candidate)
            control = lab / "panel-action"
            control.write_text("preview" if candidate == versions[1] else "check")
            wait("signed offer " + candidate, lambda: status()["updates"]["target"] == candidate)
            control.write_text("confirm")
            wait("local consent", lambda: not control.exists())
            def completed():
                if tx.JOURNAL.exists() or not (tx.WORK / "result.json").exists():
                    return False
                failed = tx.read(tx.WORK / "result.json")["failed"]
                return (bool(failed) == (candidate == versions[2]) and status()["updates"]["current"] == expected)
            wait("native update / recovery " + candidate, completed)
            assert digest(tx.PROFILE / "qa-history.bin") == digest(legacy / "qa-history.bin")
            assert (dev / "keep").read_text() == "dev"
            assert (legacy / "backups/manual/keep").read_text() == "manual"
            assert (tx.PROFILE / "core.sqlite").is_file()
            print(candidate, tx.read(tx.WORK / "result.json"), flush=True)
        (evidence / "cycle.json").write_text(json.dumps(dict(installed=versions[0], updated=versions[1],
                                                              rejected=versions[2], restored=tx.current_version())))
    finally:
        for p in (tx.WORK / "error.json", tx.JOURNAL, tx.WORK / "result.json", tx.PROFILE / "runtime.log", tx.DATA / "launcher.log"):
            if p.exists():
                shutil.copy(p, evidence)
        try:
            ipc.request(tx.PROFILE, "shutdown")
        except Exception:
            pass


if __name__ == "__main__":
    main()
