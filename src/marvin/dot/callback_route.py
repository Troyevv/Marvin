"""Open an HTTPS tunnel to an already validated numeric callback address."""

import http.client
import socket
from contextlib import contextmanager


def _socks_connect(sock, address):
    # Marvin's Route supports SOCKS5 without authentication. RFC 1928, CONNECT
    # with a numeric address, so the proxy cannot resolve the hostname again.
    with sock.makefile("rb") as stream:
        sock.sendall(b"\x05\x01\x00")
        if stream.read(2) != b"\x05\x00":
            raise OSError("proxy_failed")
        family = 1 if address.version == 4 else 4
        sock.sendall(bytes([5, 1, 0, family]) + address.packed + b"\x01\xbb")
        header = stream.read(4)
        if len(header) != 4 or header[:3] != b"\x05\x00\x00":
            raise OSError("proxy_failed")
        size = {1: 4, 4: 16}.get(header[3])
        if header[3] == 3:
            length = stream.read(1)
            size = length[0] if length else None
        if not size or len(stream.read(size + 2)) != size + 2:
            raise OSError("proxy_failed")


@contextmanager
def connection(address, route):
    if route.mode == "direct":
        with socket.create_connection((str(address), 443), timeout=4) as sock:
            yield sock
        return
    if route.mode == "http":
        tunnel = http.client.HTTPConnection(route.host, route.port, timeout=4)
        try:
            authority = f"[{address}]" if address.version == 6 else str(address)
            tunnel.set_tunnel(authority, 443)
            tunnel.connect()
            yield tunnel.sock
        finally:
            tunnel.close()
    else:
        with socket.create_connection((route.host, route.port), timeout=4) as sock:
            _socks_connect(sock, address)
            yield sock
