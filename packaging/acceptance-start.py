"""Smoke-test all three packaged CLI invocations in the same Windows account."""

from pathlib import Path
import subprocess
import sys
import tempfile
import time

with tempfile.TemporaryDirectory() as work:
    profile = Path(work) / "acceptance-smoke"
    command = [sys.executable, "-I", "-m", "marvin", "--profile", str(profile)]
    with subprocess.Popen([*command, "--port", "18765", "--headless"]) as proc:
        try:
            for _ in range(75):
                if (profile / "instance.json").is_file():
                    break
                if proc.poll() is not None:
                    raise RuntimeError(f"Runtime exited: {proc.returncode}")
                time.sleep(.4)
            for action in ("--status", "--stop"):
                subprocess.run([*command, action], check=True)
            if proc.wait(15):
                raise RuntimeError("Shutdown failed")
        finally:
            if proc.poll() is None:
                proc.kill()
