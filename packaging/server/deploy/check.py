"""Exercise the unpacked release and official client against loopback only."""

from marvin.core import language
from marvin.core.language import tr

import json
import os
import queue
import secrets
import select
import shlex
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from marvin.server.recovery import rotate


TREE = Path(sys.executable).parents[2]
PYTHON = [sys.executable, "-IB"]


@contextmanager
def running(command, env, keys):
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            yield child
        finally:
            child.terminate()
            try:
                out, err = child.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise
            if any(key in out + err for key in keys):
                raise RuntimeError(tr("server.check", "Secret found in diagnostics"))
            if child.returncode:
                raise RuntimeError(tr("server.check", "{command} exited with code {returncode}").format(command=command[0], returncode=child.returncode))


def check(root):
    profile, creds = root / "state", root / "creds"
    creds.mkdir(mode=0o700)
    route, control = creds / "marvin-route", creds / "control-plane"
    device = rotate(profile, route)
    control.write_bytes(secrets.token_hex(32).encode())
    keys = [route.read_bytes(), control.read_bytes()]
    for file in (route, control):
        file.chmod(0o400)
    commands, replies = queue.Queue(), queue.Queue()

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except ConnectionError:
                pass  # Outstanding poll cancelled on shutdown.

        def do_GET(self):
            if self.path.split("?")[0].endswith("/poll"):
                if self.headers.get("Authorization") != "Bearer " + keys[1].decode():
                    return self.send_error(403)
                try:
                    return self.reply({"commands": [commands.get(timeout=0.1)]})
                except queue.Empty:
                    return self.reply({"commands": []})
            self.reply({})

        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.reply({})
            if self.path.split("?")[0].endswith("/response"):
                replies.put(json.loads(data))

    unit = (TREE / "marvin-tunnel.service").read_text().replace("\\\n", " ")
    line = unit.split("ExecStart=")[1].splitlines()[0]
    args = [arg.replace("%d", str(creds)).replace("/run/marvin-tunnel", str(root))
            for arg in shlex.split(line)]
    env = {"PATH": os.defpath, "CREDENTIALS_DIRECTORY": str(creds)}
    with ThreadingHTTPServer(("127.0.0.1", 0), Peer) as peer:
        threading.Thread(target=peer.serve_forever, daemon=True).start()
        client = [TREE / "tunnel-client", *args[1:], f"--control-plane.base-url=http://127.0.0.1:{peer.server_port}"]
        server = [*PYTHON, "-m", "marvin.server", "--systemd", "--profile", profile]
        creds.chmod(0o500)
        try:
            with running(server, env, keys) as child:
                if not select.select([child.stdout], [], [], 15)[0] or json.loads(child.stdout.readline())["device_id"] != device:
                    raise RuntimeError(tr("server.check", "Expected Server not found"))
                subprocess.run([*PYTHON, TREE / "ready.py"], check=True, timeout=10)
                ctl = [TREE / "marvin-serverctl", "--socket", root / "operator.sock", "policy"]
                subprocess.run([*ctl, "grant", "server_read", "--scope", "always"], check=True, timeout=10)
                with running(client, dict(env, CONTROL_PLANE_TUNNEL_ID="tunnel_" + "1" * 32), keys):
                    for method, params, marker in [
                        ("tools/list", {}, "marvin_server_get_info"),
                        ("tools/call", {"name": "marvin_server_get_info", "arguments": {}}, device),
                    ]:
                        commands.put({
                            "request_id": method, "shard_token": "test", "command_type": "jsonrpc",
                            "created_at": datetime.now(UTC).isoformat(),
                            "headers": {"X-Forwarded-Client-Cert": ["untrusted"],
                                        "Accept": ["application/json, text/event-stream"],
                                        "Content-Type": ["application/json"], "Mcp-Protocol-Version": ["2025-11-25"]},
                            "jsonrpc": {"jsonrpc": "2.0", "id": 42, "method": method, "params": params},
                        })
                        reply = replies.get(timeout=15)
                        if marker not in json.dumps(reply):
                            raise RuntimeError(tr("server.check", "Expected result missing for ") + method)
                        print(method, "OK")
                subprocess.run([*ctl, "revoke", "server_read"], check=True, timeout=10)
        finally:
            creds.chmod(0o700)
            peer.shutdown()


if __name__ == "__main__":
    language.activate(language.resolve(language.server_profile()))
    with tempfile.TemporaryDirectory() as work:
        check(Path(work))
