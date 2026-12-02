"""Exercise the real launcher, management pipe, collector and official tunnel client."""

import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pysqlite3
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket

from marvin.core import ipc, tunnel
from marvin.core.config import Route, Settings

ROOT = Path(__file__).resolve().parents[1]


def eventually(check, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            result = check()
            if result:
                return result
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for " + str(check))


class BootstrapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Marvin тест ")
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.env = {
            **os.environ,
            "ELITE_JOURNAL_DIR": tmp.name,
            "QT_QPA_PLATFORM": "offscreen",
            "MARVIN_NO_PAUSE": "1",
        }
        self.env.pop("CONTROL_PLANE_API_KEY", None)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.args = [sys.executable, "-m", "marvin"]
        if os.name == "nt":
            self.args = [str(ROOT / "start_dev.bat")]
        self.args.extend(["--profile", tmp.name, "--port", str(self.port)])
        self.log = self.enterContext(open(self.profile / "launcher.log", "w+b"))
        self.process = subprocess.Popen(
            self.args,
            cwd=tmp.name,
            env=self.env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(self.stop)
        self.status = eventually(self.ready)

    def ready(self):
        if self.process.poll() is not None:
            self.log.seek(0)
            self.fail(self.log.read().decode(errors="replace"))
        return ipc.request(self.profile, "status")

    def stop(self):
        if self.process.poll() is None:
            try:
                ipc.request(self.profile, "shutdown")
            except (ValueError, OSError):
                pass
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
                self.fail("Runtime did not shut down")

    def test_single_instance_ui_loss_and_jobs(self):
        pid = self.status["pid"]
        ui = self.status["ui_pid"]
        self.assertTrue(ui)
        self.assertEqual(
            subprocess.run(
                self.args, check=False, cwd=self.profile, env=self.env, timeout=20
            ).returncode,
            0,
        )
        self.assertEqual(ipc.request(self.profile, "status")["ui_pid"], ui)
        os.kill(ui, signal.SIGTERM)
        eventually(lambda: ipc.request(self.profile, "status")["ui_pid"] is None)
        (self.profile / "Status.json").write_text("{}")

        def seen():
            return next(
                m
                for m in ipc.request(self.profile, "status")["modules"]
                if m["name"] == "edgpt"
            )["source_available"]

        eventually(seen)
        with closing(pysqlite3.connect(self.profile / "edgpt.sqlite")) as db:
            self.assertEqual(
                db.execute("SELECT size FROM source_health").fetchone()[0], 2
            )
        ipc.request(self.profile, "open_ui")
        new = ipc.request(self.profile, "status")
        self.assertEqual(new["pid"], pid)
        self.assertNotEqual(new["ui_pid"], ui)
        job = ipc.request(
            self.profile, "job_start", kind="verify_storage", key=uuid4().hex
        )

        def completed():
            result = ipc.request(self.profile, "job_get", id=job["task_id"])
            return result if result["state"] == "succeeded" else None

        self.assertEqual(eventually(completed)["checkpoint"], 3)
        settings = Settings(route=Route(mode="socks5", port=1))
        ipc.request(self.profile, "configure", settings=settings.model_dump())
        self.assertEqual(
            ipc.request(self.profile, "status")["tunnel"]["proxy"], "unreachable"
        )
        self.stop()
        self.process = subprocess.Popen(
            self.args + ["--headless"],
            cwd=self.profile,
            env=self.env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self.assertEqual(eventually(self.ready)["settings"], settings.model_dump())
        self.assertEqual(completed()["checkpoint"], 3)

    def test_invalid_ipc(self):
        endpoint = ipc.Endpoint.model_validate_json(
            (self.profile / "instance.json").read_bytes()
        )
        for kind in ("version", "payload", "size", "proof"):
            sock = QLocalSocket()
            sock.connectToServer(endpoint.name)
            self.assertTrue(sock.waitForConnected(2000))
            hello = ipc.receive(sock, ipc.Hello, 2)
            msg = {
                "version": 1,
                "nonce": hello.nonce,
                "proof": ipc.proof(endpoint, "client", hello.nonce),
                "id": uuid4().hex,
                "command": {"op": "shutdown"},
            }
            if kind == "version":
                msg["version"] = 2
            if kind == "payload":
                msg["command"]["extra"] = True
            if kind == "proof":
                msg["proof"] = "0" * 64
            body = json.dumps(msg).encode()
            sock.write(
                (ipc.LIMIT + 1 if kind == "size" else len(body)).to_bytes(4, "big")
                + body
            )
            sock.flush()
            with self.assertRaises(ConnectionError):
                ipc.receive(sock, ipc.Reply, 2)
            sock.abort()
        self.assertEqual(ipc.request(self.profile, "status")["pid"], self.status["pid"])
        if os.name == "nt":
            import ctypes

            import pywintypes
            import win32file
            import win32security

            self.assertTrue(
                ctypes.windll.advapi32.ImpersonateAnonymousToken(ctypes.c_void_p(-2))
            )
            try:
                with self.assertRaises(pywintypes.error) as denied:
                    win32file.CreateFile(
                        r"\\.\pipe" + "\\" + endpoint.name,
                        win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                        0,
                        None,
                        win32file.OPEN_EXISTING,
                        0,
                        None,
                    )
                self.assertEqual(denied.exception.winerror, 5)
            finally:
                win32security.RevertToSelf()

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
    )
    def test_saved_proxy_used_by_launcher(self):
        self.stop()
        self.env["CONTROL_PLANE_API_KEY"] = "synthetic-loopback-only"

        def launch():
            self.process = subprocess.Popen(
                self.args + ["--headless"],
                cwd=self.profile,
                env=self.env,
                stdout=self.log,
                stderr=subprocess.STDOUT,
            )
            return eventually(self.ready)

        with socket.socket() as observer:
            observer.bind(("127.0.0.1", 0))
            observer.listen()
            observer.settimeout(6)
            settings = Settings(
                client_path=os.environ["MARVIN_TEST_TUNNEL_CLIENT"],
                tunnel_id="tunnel_" + "0" * 32,
                connect_at_start=True,
                route=Route(mode="http", port=observer.getsockname()[1]),
            )

            def confirm_route():
                # A diagnostic TCP probe carries no bytes. Only the real client sends CONNECT.
                for _ in range(12):
                    with observer.accept()[0] as conn:
                        conn.settimeout(2)
                        if conn.recv(512).startswith(
                            b"CONNECT api.openai.com:443 HTTP/1."
                        ):
                            return
                self.fail("No CONNECT from the configured tunnel-client")

            def wait_for_client():
                def running():
                    state = self.ready()
                    self.assertIsNone(state["tunnel"]["error"], state["tunnel"])
                    return state if state["tunnel"]["process"] == "running" else None

                return eventually(running)

            launch()
            ipc.request(self.profile, "configure", settings=settings.model_dump())
            wait_for_client()
            confirm_route()
            self.stop()
            # Discard pending connections from the first process before restarting it.
            observer.settimeout(0.1)
            try:
                while True:
                    observer.accept()[0].close()
            except TimeoutError:
                pass
            observer.settimeout(6)
            state = launch()
            self.assertEqual(state["settings"], settings.model_dump())
            state = wait_for_client()
            confirm_route()
            if os.name == "nt":
                import win32api
                import win32con
                import win32event

                handle = win32api.OpenProcess(
                    win32con.SYNCHRONIZE, False, state["tunnel"]["pid"]
                )
                try:
                    os.kill(state["pid"], signal.SIGTERM)
                    self.assertEqual(
                        win32event.WaitForSingleObject(handle, 5000),
                        win32event.WAIT_OBJECT_0,
                    )
                finally:
                    handle.Close()
                self.process.wait(10)
            else:
                ipc.request(self.profile, "disconnect")
                self.assertEqual(
                    ipc.request(self.profile, "status")["tunnel"]["process"], "stopped"
                )
            for name in ("settings.json", "runtime.log"):
                self.assertNotIn(
                    self.env["CONTROL_PLANE_API_KEY"], (self.profile / name).read_text()
                )

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"),
        "requires official tunnel-client",
    )
    def test_forward_tools_list(self):
        # Only the OpenAI poll endpoint is emulated. The executable and Marvin's
        # Streamable HTTP endpoint perform the real JSON-RPC exchange.
        command = {
            "request_id": "catalog",
            "shard_token": "catalog",
            "command_type": "jsonrpc",
            "created_at": datetime.now(UTC).isoformat(),
            "headers": {
                "Accept": ["application/json, text/event-stream"],
                "Content-Type": ["application/json"],
                "Mcp-Protocol-Version": ["2025-11-25"],
            },
            "jsonrpc": {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/list",
                "params": {},
            },
        }
        requests = queue.Queue()
        requests.put(command)
        replies = queue.Queue()

        class Backend(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except ConnectionError:
                    pass  # Poll cancelled during client shutdown.

            def do_GET(self):
                if self.path.split("?")[0].endswith("/poll"):
                    try:
                        commands = [requests.get(timeout=0.1)]
                    except queue.Empty:
                        commands = []
                    self.reply({"commands": commands})
                else:
                    self.send_error(404)

            def do_POST(self):
                if self.path.split("?")[0].endswith("/response"):
                    data = json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    )
                    self.reply({})
                    replies.put(data)
                else:
                    self.send_error(404)

        with ThreadingHTTPServer(("127.0.0.1", 0), Backend) as backend:
            worker = threading.Thread(target=backend.serve_forever, daemon=True)
            worker.start()
            client = tunnel.Tunnel(self.profile, self.port, "local-test-only")
            name = "tunnel-client.exe" if os.name == "nt" else "tunnel-client"
            edgpt_dir = self.profile / "Programs" / "EDGPT" / "bin"
            edgpt_dir.mkdir(parents=True)
            binary = edgpt_dir / name
            shutil.copy2(os.environ["MARVIN_TEST_TUNNEL_CLIENT"], binary)
            settings = Settings(tunnel_id="tunnel_" + "1" * 32, connect_at_start=True)
            spec = tunnel.launch_spec

            def local_backend(*args):
                cmd, env = spec(*args)
                env["CONTROL_PLANE_BASE_URL"] = (
                    f"http://127.0.0.1:{backend.server_port}"
                )
                return cmd, env

            try:
                with (
                    patch.dict(os.environ, {"LOCALAPPDATA": str(self.profile)}),
                    patch.object(tunnel, "launch_spec", side_effect=local_backend),
                    patch(
                        "marvin.core.tunnel_client.install",
                        side_effect=AssertionError("Unexpected replacement"),
                    ),
                ):
                    client.start(settings)
                self.assertIsNone(client.error)
                self.assertEqual(client.client.path, binary.resolve())
                self.assertEqual(client.client.source, "EDGPT")
                self.assertFalse(client.notices)
                response = replies.get(timeout=12)
                self.assertEqual(response["request_id"], "catalog")
                self.assertEqual(response["resp_json"]["id"], 42)
                tools = response["resp_json"]["result"]["tools"]
                self.assertIn("probe_get_state", {tool["name"] for tool in tools})
            finally:
                client.stop()
                backend.shutdown()
                worker.join()

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
    )
    def test_wire_routes(self):
        client = tunnel.Tunnel(self.profile, self.port, "test-only")
        self.addCleanup(client.stop)
        for mode in ("direct", "http", "socks5"):
            with self.subTest(mode=mode), socket.socket() as observer:
                observer.bind(("127.0.0.1", 0))
                observer.listen()
                observer.settimeout(10)
                port = observer.getsockname()[1]
                settings = Settings(
                    client_path=os.environ["MARVIN_TEST_TUNNEL_CLIENT"],
                    tunnel_id="tunnel_" + "0" * 32,
                    connect_at_start=True,
                    route=Route(mode=mode, port=port),
                )
                spec = tunnel.launch_spec

                def local_control_plane(*args, mode=mode, port=port, spec=spec):
                    command, env = spec(*args)
                    authority = (
                        f"127.0.0.1:{port}"
                        if mode == "direct"
                        else "marvin-check.invalid"
                    )
                    env["CONTROL_PLANE_BASE_URL"] = "https://" + authority
                    return command, env

                with (
                    patch.object(
                        tunnel, "launch_spec", side_effect=local_control_plane
                    ),
                    patch.dict(
                        os.environ,
                        {"HTTPS_PROXY": "http://127.0.0.1:1", "NO_PROXY": "*"},
                    ),
                ):
                    client.start(settings)
                self.assertIsNone(client.error)
                self.assertEqual(
                    client.client.path, Path(settings.client_path).resolve()
                )
                prefix = {
                    "direct": b"\x16\x03",
                    "http": b"CONNECT marvin-check.invalid:443 HTTP/1.",
                    "socks5": b"\x05\x01\x00",
                }[mode]
                # The client's connectivity check can open and close a TCP socket
                # without sending protocol data. Inspect the first actual handshake.
                for _ in range(12):
                    with observer.accept()[0] as conn:
                        conn.settimeout(2)
                        with conn.makefile("rb") as stream:
                            wire = stream.read(len(prefix))
                    if wire:
                        break
                self.assertEqual(wire, prefix)
                state = client.status(settings)
                self.assertEqual(state["process"], "running")
                self.assertIn(state["proxy"], ["direct", "reachable"])
                self.assertNotEqual(
                    eventually(
                        lambda settings=settings: (
                            client.status(settings)["client_readiness"] != "unknown"
                        )
                    ),
                    False,
                )
                client.stop()
                self.assertEqual(client.status(settings)["process"], "stopped")


@unittest.skipUnless(os.name == "nt", "Windows BAT")
class BatErrorTest(unittest.TestCase):
    def test_missing_venv(self):
        with tempfile.TemporaryDirectory(prefix="без venv ") as tmp:
            bat = Path(tmp) / "start_dev.bat"
            shutil.copy(ROOT / bat.name, bat)
            run = subprocess.run(
                [str(bat)],
                check=False,
                cwd=ROOT,
                env={**os.environ, "MARVIN_NO_PAUSE": "1"},
                capture_output=True,
                timeout=15,
            )
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b"uv sync --locked --python 3.12", run.stdout)
