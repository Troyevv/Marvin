"""Local polling endpoint for tests of the official tunnel executable."""

import http.client
import json
import os
import queue
from urllib.parse import parse_qs, urlsplit
import shutil
import threading
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from marvin.core import tunnel
from marvin.core.config import Route, Settings, prepare_profile


def command_for(method, params):
    # Only the OpenAI poll endpoint is emulated. The executable and Marvin's
    # Streamable HTTP endpoint perform the real JSON-RPC exchange.
    return {
        "request_id": method,
        "shard_token": "test",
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
            "method": method,
            "params": params,
        },
    }


@contextmanager
def endpoint(proxy, *, poll_waits=None):
    requests = queue.Queue()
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
                if poll_waits is not None:
                    poll_waits.append(parse_qs(urlsplit(self.path).query).get("timeout_ms"))
                try:
                    commands = [requests.get(timeout=0.1)]
                except queue.Empty:
                    commands = []
                self.reply({"commands": commands})
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path.split("?")[0].endswith("/response"):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply({})
                replies.put(data)
            else:
                self.send_error(404)

    with ExitStack() as servers:
        backend = servers.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Backend))
        worker = threading.Thread(target=backend.serve_forever, daemon=True)
        worker.start()
        proxy_port = None
        if proxy:
            # Fixed local upstream only. An absolute-form request proves actual proxy use.
            class TestProxy(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def relay(self):
                    from urllib.parse import urlsplit

                    target = urlsplit(self.path)
                    if target.hostname != "marvin-control.invalid":
                        self.send_error(404)
                        return
                    data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", backend.server_port, timeout=4
                    )
                    try:
                        conn.request(
                            self.command, target.path + "?" + target.query, data
                        )
                        response = conn.getresponse()
                        body = response.read()
                        self.send_response(response.status)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                    except ConnectionError:
                        pass
                    finally:
                        conn.close()

                do_GET = do_POST = relay

            http_proxy = servers.enter_context(
                ThreadingHTTPServer(("127.0.0.1", 0), TestProxy)
            )
            threading.Thread(target=http_proxy.serve_forever, daemon=True).start()
            servers.callback(http_proxy.shutdown)
            proxy_port = http_proxy.server_port
        try:
            url = (
                "http://marvin-control.invalid"
                if proxy
                else f"http://127.0.0.1:{backend.server_port}"
            )
            yield url, proxy_port, requests, replies
        finally:
            backend.shutdown()
            worker.join()


@contextmanager
def forward(profile, port, method, params, *, proxy=False, on_client=None, on_queue=None):
    with endpoint(proxy) as (url, port_proxy, requests, replies):
        if on_queue is not None:
            on_queue(requests)
        requests.put(command_for(method, params))
        # Match runtime.main, including user-only access for the health URL.
        prepare_profile(profile)
        client = tunnel.Tunnel(profile, port, "local-test-only")
        name = "tunnel-client.exe" if os.name == "nt" else "tunnel-client"
        edgpt_dir = profile / "Programs" / "EDGPT" / "bin"
        edgpt_dir.mkdir(parents=True, exist_ok=True)
        binary = edgpt_dir / name
        shutil.copy2(os.environ["MARVIN_TEST_TUNNEL_CLIENT"], binary)
        settings = Settings(tunnel_id="tunnel_" + "1" * 32, connect_at_start=True)
        if proxy:
            settings.route = Route(mode="http", port=port_proxy)
        spec = tunnel.launch_spec

        def local_backend(*args):
            cmd, env = spec(*args)
            env["CONTROL_PLANE_BASE_URL"] = url
            return cmd, env

        try:
            with (
                patch.dict(os.environ, {"LOCALAPPDATA": str(profile)}),
                patch.object(tunnel, "launch_spec", side_effect=local_backend),
                patch(
                    "marvin.core.tunnel_client.install",
                    side_effect=AssertionError("Unexpected replacement"),
                ),
            ):
                if on_client:
                    on_client(client)
                client.start(settings)
            yield client, binary, replies
        finally:
            client.stop()
