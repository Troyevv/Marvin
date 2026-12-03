"""Process-scoped transport for the official Codex 0.173 HTTPS/WSS clients."""

import asyncio
import base64
import hmac
import re
import secrets
from contextlib import suppress

from marvin.core.config import Route


def proxy_environment(url=None):
    if not url:
        return {"NO_PROXY": "*"}
    return {"HTTP_PROXY": url, "HTTPS_PROXY": url, "ALL_PROXY": url, "NO_PROXY": ""}


def official_origin(host, port):
    return port == 443 and any(
        host == root or host.endswith("." + root)
        for root in ("chatgpt.com", "openai.com")
    )


class SocksTunnel:
    """One loopback listener per native process. No TLS interception or destination DNS."""

    def __init__(self, route: Route):
        self.route = route
        self.listener = None
        self.handlers = set()
        self.secret = secrets.token_hex(24)
        self.failure = None

    async def start(self):
        self.listener = await asyncio.start_server(
            self.accept, "127.0.0.1", 0, limit=8192
        )
        port = self.listener.sockets[0].getsockname()[1]
        return f"http://marvin:{self.secret}@127.0.0.1:{port}"

    async def close(self):
        if self.listener:
            self.listener.close()
            await self.listener.wait_closed()
        handlers = list(self.handlers)
        for task in handlers:
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)

    def accept(self, reader, writer):
        if len(self.handlers) >= 32:
            writer.close()
            return
        task = asyncio.create_task(self.serve(reader, writer))
        self.handlers.add(task)
        task.add_done_callback(self.handlers.discard)

    async def serve(self, client, downstream):
        upstream = None
        try:
            async with asyncio.timeout(8):
                request = await client.readuntil(b"\r\n\r\n")
                line, *headers = request.split(b"\r\n")
                match = re.fullmatch(
                    rb"CONNECT ([A-Za-z0-9.-]{1,253}):([0-9]{1,5}) HTTP/1\.[01]", line
                )
                expected = b"Basic " + base64.b64encode(
                    ("marvin:" + self.secret).encode()
                )
                if not any(
                    hmac.compare_digest(v.strip(), expected)
                    for h in headers
                    for k, _, v in [h.partition(b":")]
                    if k.lower() == b"proxy-authorization"
                ):
                    downstream.write(
                        b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="Codex"\r\nContent-Length: 0\r\n\r\n'
                    )
                    await downstream.drain()
                    return
                if not match or not official_origin(
                    match[1].decode().lower(), int(match[2])
                ):
                    downstream.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                    await downstream.drain()
                    return
                peer, upstream = await asyncio.open_connection(
                    self.route.host, self.route.port
                )
                upstream.write(b"\x05\x01\x00")
                if await peer.readexactly(2) != b"\x05\x00":
                    raise ConnectionError("socks5")
                host = match[1]
                upstream.write(
                    b"\x05\x01\x00\x03"
                    + bytes([len(host)])
                    + host
                    + int(match[2]).to_bytes(2, "big")
                )
                version, status, reserved, address_type = await peer.readexactly(4)
                if (version, status, reserved) != (5, 0, 0):
                    raise ConnectionError("socks5")
                if address_type == 3:
                    length = (await peer.readexactly(1))[0]
                elif address_type in (1, 4):
                    length = 4 if address_type == 1 else 16
                else:
                    raise ConnectionError("socks5")
                await peer.readexactly(length + 2)
                downstream.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await downstream.drain()
            async with asyncio.TaskGroup() as group:
                group.create_task(self.copy(client, upstream))
                group.create_task(self.copy(peer, downstream))
        except (
            OSError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            self.failure = "codex_proxy_upstream"
            with suppress(OSError):
                downstream.write(
                    b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
                )
                await downstream.drain()
        finally:
            downstream.close()
            if upstream:
                upstream.close()

    @staticmethod
    async def copy(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
