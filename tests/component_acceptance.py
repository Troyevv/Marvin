"""Destructive component lifecycle checks exclusively for fresh hosted Windows CI."""

import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from marvin.core import component, ipc


def boot(profile, port):
    bat = Path(__file__).resolve().parents[1] / "start_dev.bat"
    process = subprocess.Popen(
        [str(bat), "--profile", str(profile), "--port", str(port)]
    )
    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline and process.poll() is None:
            try:
                status = ipc.request(profile, "status")["helper"]
            except (ValueError, OSError):
                time.sleep(0.2)
                continue
            if status["state"] == "ready":
                assert component.installed()
                return
            if status["state"] not in {"checking", "installing"}:
                raise RuntimeError(status)
            time.sleep(0.2)
        raise RuntimeError(f"BAT failed to prepare component (exit={process.poll()})")
    finally:
        if process.poll() is None:
            ipc.request(profile, "shutdown")
            process.wait(20)


if __name__ == "__main__":
    if not (
        os.name == "nt"
        and os.getenv("GITHUB_ACTIONS") == "true"
        and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    ):
        raise RuntimeError("Requires a disposable hosted Windows Actions runner")
    app = QCoreApplication([])
    exe = component.target()
    if exe.parent.exists():
        raise RuntimeError("Requires an unused helper destination")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp)
        boot(profile, port)
        before = exe.stat()
        boot(profile, port)
        assert (exe.stat().st_ino, exe.stat().st_mtime_ns) == (
            before.st_ino,
            before.st_mtime_ns,
        )
        exe.write_bytes(b"damaged CI fixture")
        assert not component.installed()
        boot(profile, port)
