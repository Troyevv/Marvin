"""Install the sealed Setup on an empty, ordinary CI account. No QA hook or signing key."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.updates import transaction as tx
from marvin.updates.feed import digest

app = QCoreApplication([])
root = Path(sys.argv[1])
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
