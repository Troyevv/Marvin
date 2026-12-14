"""Observe the pinned native App Server's HTTPS and WSS traffic on loopback.

The test-only Responses endpoint requires no identity and receives no user data.
A fixed-destination relay records the outgoing socket port. The TLS origin can
therefore distinguish a tunneled request from a direct fallback to the same URL.
"""

import asyncio
import base64
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

from marvin.codex.app_server import options
from marvin.codex.proxy import SocksTunnel, proxy_environment
from marvin.core.config import Route


class WireOutput:
    """One child, one outstanding RPC and one turn. Notifications can precede replies."""

    def __init__(self, stdout):
        self.stdout = stdout
        self.waiting = None
        self.seen = set()
        self.last = None
        self.error_code = None

    async def reply(self, seq, method, params):
        self.waiting = f"{method}#{seq}"
        reply = completed = None
        while raw := await self.stdout.readline():
            msg = json.loads(raw)
            event = msg.get("method")
            self.last = event or f"reply#{msg.get('id')}"
            if event == "error" or "error" in msg:
                error = msg.get("error") or msg.get("params", {}).get("error") or {}
                self.error_code = error.get("code") if isinstance(error, dict) else "unstructured"
            if event in ("turn/started", "error", "turn/completed"):
                self.seen.add(event)
            if msg.get("id") == seq:
                if method != "turn/start" or "error" in msg:
                    return msg
                reply = msg
                self.waiting = "turn/completed"
            elif method == "turn/start" and event == "turn/completed":
                data = msg["params"]
                completed = data["threadId"], data["turn"]["id"]
            if reply is not None and completed is not None:
                if completed != (params["threadId"], reply["result"]["turn"]["id"]):
                    raise AssertionError("completion for unexpected thread or turn")
                return reply
        raise AssertionError(f"native stdout closed while waiting for {self.waiting}")


class WireOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_requires_both_messages_in_either_order(self):
        reply = {"id": 3, "result": {"turn": {"id": "t"}}}
        completed = {
            "method": "turn/completed",
            "params": {"threadId": "s", "turn": {"id": "t"}},
        }
        wrong_turn = {"id": 3, "result": {"turn": {"id": "other"}}}
        for messages, error in (
            ((completed, reply), None),
            ((reply, completed), None),
            ((reply,), "native stdout closed"),
            ((completed,), "native stdout closed"),
            ((completed, wrong_turn), "unexpected thread or turn"),
        ):
            with self.subTest(messages=messages):
                stdout = asyncio.StreamReader()
                for msg in messages:
                    stdout.feed_data(json.dumps(msg).encode() + b"\n")
                stdout.feed_eof()
                output = WireOutput(stdout)
                pending = output.reply(3, "turn/start", {"threadId": "s"})
                if error is None:
                    self.assertEqual(await pending, reply)
                else:
                    with self.assertRaisesRegex(AssertionError, error):
                        await pending


@unittest.skipUnless(
    os.getenv("MARVIN_TEST_CODEX_RELEASE") and shutil.which("openssl"),
    "official Codex and OpenSSL",
)
class RouteWire(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.connections = []
        self.tunnels = []
        self.denied = False
        self.attempted = 0

        def openssl(*args):
            subprocess.run(
                ["openssl", *args], cwd=self.root, check=True, capture_output=True
            )

        openssl(
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "ca.key",
            "-out",
            "ca.pem",
            "-subj",
            "/CN=Marvin test CA",
            "-days",
            "1",
        )
        openssl(
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "server.key",
            "-out",
            "server.csr",
            "-subj",
            "/CN=localhost",
        )
        (self.root / "ext").write_text(
            "subjectAltName=IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth\n"
        )
        openssl(
            "x509",
            "-req",
            "-in",
            "server.csr",
            "-CA",
            "ca.pem",
            "-CAkey",
            "ca.key",
            "-CAcreateserial",
            "-out",
            "server.pem",
            "-days",
            "1",
            "-extfile",
            "ext",
        )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(self.root / "server.pem", self.root / "server.key")
        self.origin = await self.listen(self.request, ssl=tls)
        self.http = await self.listen(self.http_proxy)
        self.socks = await self.listen(self.socks_proxy)

    async def listen(self, handler, **kwargs):
        server = await asyncio.start_server(handler, "127.0.0.1", 0, **kwargs)
        self.addCleanup(server.close)
        return server.sockets[0].getsockname()[1]

    async def request(self, reader, writer):
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            line, *fields = header.decode("latin1").split("\r\n")
            headers = dict(row.lower().split(": ", 1) for row in fields if ": " in row)
            websocket = headers.get("upgrade") == "websocket"
            if "/responses" in line:
                self.connections.append(
                    (
                        "wss" if websocket else "https",
                        writer.get_extra_info("peername")[1],
                    )
                )
            if websocket:
                key = next(
                    row.split(": ", 1)[1]
                    for row in fields
                    if row.lower().startswith("sec-websocket-key:")
                )
                accept = base64.b64encode(
                    hashlib.sha1(
                        (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                    ).digest()
                )
                writer.write(
                    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: "
                    + accept
                    + b"\r\n\r\n"
                )
            else:
                writer.write(
                    b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            await writer.drain()
        finally:
            writer.close()

    async def relay(self, reader, writer, ok):
        upstream, target = await asyncio.open_connection("127.0.0.1", self.origin)
        self.tunnels.append(target.get_extra_info("sockname")[1])
        writer.write(ok)

        async def copy(src, dst):
            try:
                while data := await src.read(16384):
                    dst.write(data)
                    await dst.drain()
            except ConnectionError:
                pass
            finally:
                dst.close()

        await asyncio.gather(copy(reader, target), copy(upstream, writer))

    async def http_proxy(self, reader, writer):
        try:
            line = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0]
            requested = line == f"CONNECT 127.0.0.1:{self.origin} HTTP/1.1".encode()
            self.attempted += int(requested)
            if not self.denied and requested:
                await self.relay(
                    reader, writer, b"HTTP/1.1 200 Connection established\r\n\r\n"
                )
            else:
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def socks_proxy(self, reader, writer):
        try:
            version, count = await reader.readexactly(2)
            if version != 5 or 0 not in await reader.readexactly(count):
                return
            writer.write(b"\x05\x00")
            version, cmd, _, kind = await reader.readexactly(4)
            if kind == 1:
                host = ".".join(str(b) for b in await reader.readexactly(4))
            elif kind == 3:
                host = (
                    await reader.readexactly((await reader.readexactly(1))[0])
                ).decode()
            else:
                return
            port = int.from_bytes(await reader.readexactly(2), "big")
            requested = (version, cmd, host, port) == (5, 1, "127.0.0.1", self.origin)
            self.attempted += int(requested)
            if not self.denied and requested:
                await self.relay(reader, writer, b"\x05\x00\x00\x01" + bytes(6))
            else:
                writer.write(b"\x05\x05\x00\x01" + bytes(6))
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def exercise(self, mode, websocket):
        route = Route(mode=mode, port=self.socks if mode == "socks5" else self.http)
        config = [
            'model_provider="wire"',
            'model="gpt-5.5"',
            'model_providers.wire.name="Wire"',
            f'model_providers.wire.base_url="https://127.0.0.1:{self.origin}/v1"',
            'model_providers.wire.wire_api="responses"',
            "model_providers.wire.request_max_retries=0",
            "model_providers.wire.stream_max_retries=0",
            "model_providers.wire.supports_websockets=" + str(websocket).lower(),
        ]
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "HOME",
                "USERPROFILE",
                "TEMP",
                "TMP",
                "SYSTEMROOT",
                "WINDIR",
                "APPDATA",
                "LOCALAPPDATA",
            }
        }
        bridge = None
        url = None if mode == "direct" else route.url()
        if mode == "socks5":
            bridge = SocksTunnel(route)
            self.enterContext(
                patch(
                    "marvin.codex.proxy.official_origin",
                    lambda h, p: (h, p) == ("127.0.0.1", self.origin),
                )
            )
            url = await bridge.start()
        env.update(
            CODEX_HOME=str(self.root),
            SSL_CERT_FILE=str(self.root / "ca.pem"),
            **proxy_environment(url),
        )
        proc = await asyncio.create_subprocess_exec(
            os.environ["MARVIN_TEST_CODEX_RELEASE"],
            "app-server",
            "--stdio",
            *options(),
            *(a for v in config for a in ("-c", v)),
            env=env,
            cwd=self.root,
            stdin=-1,
            stdout=-1,
            stderr=asyncio.subprocess.DEVNULL,
        )

        output = WireOutput(proc.stdout)

        async def rpc(seq, method, params, *, expected_error=None):
            proc.stdin.write(
                json.dumps({"id": seq, "method": method, "params": params}).encode()
                + b"\n"
            )
            msg = await output.reply(seq, method, params)
            if expected_error is not None:
                self.assertEqual(msg["error"]["code"], expected_error)
                return
            self.assertNotIn("error", msg)
            return msg["result"]

        self.attempted = 0
        self.connections.clear()
        self.tunnels.clear()
        try:
            async with asyncio.timeout(25):
                await rpc(
                    1,
                    "initialize",
                    {
                        "clientInfo": {"name": "wire", "version": "1"},
                        "capabilities": {"experimentalApi": True},
                    },
                )
                proc.stdin.write(b'{"method":"initialized"}\n')
                await rpc(10, "thread/start", {"ephemeral": 2}, expected_error=-32600)
                thread = await rpc(
                    2,
                    "thread/start",
                    {"ephemeral": True, "environments": [], "dynamicTools": []},
                )
                await rpc(
                    3,
                    "turn/start",
                    {
                        "threadId": thread["thread"]["id"],
                        "input": [{"type": "text", "text": "local transport test"}],
                    },
                )
            protocol = "wss" if websocket else "https"
            if self.denied:
                self.assertGreater(self.attempted, 0)
                self.assertFalse(self.connections, (mode, protocol, self.connections))
            else:
                self.assertIn(
                    protocol,
                    [p for p, _ in self.connections],
                    (mode, protocol, self.connections, self.tunnels),
                )
                self.assertTrue(
                    all(
                        (port in self.tunnels) == (mode != "direct")
                        for _, port in self.connections
                    )
                )
        except Exception as exc:
            exc.add_note(
                f"mode={mode} wss={websocket} denied={self.denied} last={output.last} code={output.error_code} "
                f"waiting={output.waiting} seen={sorted(output.seen)} "
                f"returncode={proc.returncode} attempts={self.attempted} "
                f"tunnels={len(self.tunnels)} responses={len(self.connections)}"
            )
            raise
        finally:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.communicate()
            if bridge:
                await bridge.close()

    async def test_native_https_and_wss(self):
        for mode in ("http", "socks5", "direct"):
            for ws in (False, True):
                with self.subTest(mode=mode, ws=ws):
                    await self.exercise(mode, ws)
        self.denied = True
        for mode in ("http", "socks5"):
            for ws in (False, True):
                with self.subTest(denied=mode, ws=ws):
                    await self.exercise(mode, ws)
