"""Fixed read frames across the real one-shot worker, with synthetic local sources."""

import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

from marvin.server import root_worker
from marvin.server.linux import protected, sources

IDENTITY = "a" * 64
STATE = ("/marvin-p2d-n8n-1 marvin-p2d n8n " + IDENTITY +
         " running 2026-01-01T10:00:00Z healthy journald\n")


class ProtectedTests(unittest.TestCase):
    def exchange(self, request):
        left, right = socket.socketpair()
        with left, right, left.makefile("rb") as stream:
            thread = threading.Thread(target=root_worker.serve, args=(right, "/test"))
            thread.start()
            left.settimeout(3)
            self.assertTrue(stream.readline().startswith(b"/test "))
            left.sendall(protected.PREFIX + json.dumps(request).encode() + b"\n")
            result = stream.readline()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            return result

    def test_denied_before_command(self):
        journal = dict(kind="journal", source="marvin_server", limit=1, start=time.time())
        with patch.object(sources, "run") as run, patch.object(root_worker, "run_script") as script:
            for body in (dict(kind="containers", alias="other"), dict(kind="logs"),
                         *(journal | extra for extra in (
                             dict(source="sshd"), dict(limit=True), dict(limit=101), dict(argv=["--all"]),
                             dict(cursor="--file=/secret"), dict(source="marvin_server\n"), dict(start=-1)))):
                self.assertEqual(self.exchange(body), b"source_unavailable\n")
            run.assert_not_called()
            script.assert_not_called()

    def test_container_identity_and_minimal_state(self):
        with patch.object(sources, "run", return_value=STATE) as run:
            data = self.exchange(dict(kind="containers"))
            self.assertNotIn(IDENTITY.encode(), data)
            self.assertEqual(json.loads(data)["items"][0]["health"], "healthy")
            self.assertEqual(run.call_args.args[-1], protected.CONTAINER)
            for wrong in (" /secret", STATE.replace(" marvin-p2d ", " foreign "),
                          STATE.replace("healthy", "private")):
                run.return_value = wrong
                self.assertEqual(self.exchange(dict(kind="containers")), b"source_unavailable\n")

    def test_journal_projection_before_reply(self):
        event = json.dumps(dict(__CURSOR="record", PRIORITY="3", MESSAGE="Started secret",
                                __REALTIME_TIMESTAMP=int(time.time()*1e6)))
        for source in ("marvin_server", "marvin_tunnel", "n8n"):
            with patch.object(sources, "run", side_effect=([STATE] if source == "n8n" else []) +
                              ["usage", event]) as run:
                data = self.exchange(dict(kind="journal", source=source, limit=1, start=1.0))
                self.assertNotIn(b"secret", data)
                self.assertEqual(json.loads(data)["items"][0]["message"], "Started")
                self.assertIn("--lines=2", run.call_args.args)
                target = ("CONTAINER_ID_FULL=" + IDENTITY if source == "n8n" else
                          "--unit=" + sources.UNITS[source])
                self.assertIn(target, run.call_args.args)
