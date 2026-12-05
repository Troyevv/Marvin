"""Real loopback coverage for the launcher's CONNECT observer, without a runtime."""

import json
import socket
import time
import unittest
from unittest.mock import Mock

from proxy_observer import confirm_proxy_connect


CONNECT = b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n"


class ProxyObserverTests(unittest.TestCase):
    def setUp(self):
        self.observer = self.enterContext(socket.socket())
        self.observer.bind(("127.0.0.1", 0))
        self.observer.listen()
        self.observer.settimeout(6)

    def send(self, data):
        with socket.create_connection(self.observer.getsockname(), timeout=2) as peer:
            if data:
                peer.sendall(data)

    def test_empty_probe_backlog_then_valid_connect_within_existing_deadline(self):
        for _ in range(13):
            self.send(b"")
        self.send(CONNECT)
        started = time.monotonic()
        confirm_proxy_connect(self.observer)
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(self.observer.gettimeout(), 6)

    def test_connect_line_can_span_multiple_tcp_reads(self):
        self.send(CONNECT)

        class Fragmented:
            def __init__(self, peer):
                self.peer = peer

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.peer.close()

            def settimeout(self, timeout):
                self.peer.settimeout(timeout)

            def recv(self, size):
                return self.peer.recv(min(3, size))

        def accept():
            peer, address = self.observer.accept()
            return Fragmented(peer), address

        observer = Mock(wraps=self.observer)
        observer.accept.side_effect = accept
        confirm_proxy_connect(observer)

    def test_nonempty_wrong_target_is_not_skipped_and_failure_is_sanitized(self):
        self.send(b"CONNECT synthetic-private.example:443 HTTP/1.1\r\n"
                  b"Proxy-Authorization: synthetic-secret\r\n\r\n")
        self.send(CONNECT)
        with self.assertRaisesRegex(AssertionError, "unexpected CONNECT line") as failure:
            confirm_proxy_connect(self.observer)
        message = str(failure.exception)
        self.assertNotIn("synthetic-private", message)
        self.assertNotIn("synthetic-secret", message)
        evidence = json.loads(message.split("observations=", 1)[1])
        self.assertEqual(evidence["accepted"], 1)
        self.assertEqual(evidence["empty_probes"], 0)
        self.assertGreater(evidence["samples"][0]["bytes"], 0)
        self.assertEqual(evidence["samples"][0]["first_line"], "CONNECT <redacted> HTTP/1.1")
        self.assertTrue(evidence["samples"][0]["complete"])
        self.assertEqual(self.observer.gettimeout(), 6)

    def test_expected_prefix_without_complete_line_is_not_success_or_probe(self):
        self.send(CONNECT.split(b"\r\n")[0])
        self.send(CONNECT)
        with self.assertRaisesRegex(AssertionError, "incomplete CONNECT line") as failure:
            confirm_proxy_connect(self.observer)
        evidence = json.loads(str(failure.exception).split("observations=", 1)[1])
        self.assertEqual(evidence["accepted"], 1)
        self.assertFalse(evidence["samples"][0]["complete"])


if __name__ == "__main__":
    unittest.main()
