"""Loopback proxy witnesses the numeric CONNECT. No traffic leaves the test host."""

import ipaddress
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor

from marvin.core.config import Route
from marvin.dot.callback_route import connection


class CallbackRouteTests(unittest.TestCase):
    def exchange(self, mode, destination):
        with socket.socket() as proxy, ThreadPoolExecutor(max_workers=1) as pool:
            proxy.bind(("127.0.0.1", 0))
            proxy.listen()
            proxy.settimeout(4)
            route = Route(mode=mode, port=proxy.getsockname()[1])

            def proxy_handshake():
                sock, _ = proxy.accept()
                with sock, sock.makefile("rb") as stream:
                    sock.settimeout(4)
                    if mode == "http":
                        authority = (
                            f"[{destination}]"
                            if destination.version == 6
                            else str(destination)
                        )
                        self.assertEqual(
                            stream.readline(),
                            f"CONNECT {authority}:443 HTTP/1.1\r\n".encode(),
                        )
                        while stream.readline() not in (b"", b"\r\n"):
                            pass
                        sock.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                    else:
                        self.assertEqual(stream.read(3), b"\x05\x01\x00")
                        sock.sendall(b"\x05\x00")
                        addr_type = 4 if destination.version == 6 else 1
                        request = (
                            bytes([5, 1, 0, addr_type])
                            + destination.packed
                            + b"\x01\xbb"
                        )
                        self.assertEqual(stream.read(len(request)), request)
                        sock.sendall(bytes([5, 0, 0, 1, 0, 0, 0, 0, 0, 0]))
                    self.assertEqual(stream.read(1), b"x")
                    sock.sendall(b"y")

            worker = pool.submit(proxy_handshake)
            with connection(destination, route) as connected:
                connected.sendall(b"x")
                self.assertEqual(connected.recv(1), b"y")
            worker.result()

    def test_numeric_destination_before_tls(self):
        for mode in ("http", "socks5"):
            for address in ("93.184.216.34", "2606:4700:4700::1111"):
                with self.subTest(mode=mode, address=address):
                    self.exchange(mode, ipaddress.ip_address(address))
