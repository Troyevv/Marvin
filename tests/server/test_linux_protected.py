"""Fixed read frames across the real one-shot worker, with synthetic local sources."""

import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

import test_transport
from marvin.server import root_worker
from marvin.server.linux import Linux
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

    def test_only_pinned_publication_profile_returns_a_digest(self):
        frame = dict(kind="publication_mode")
        line = STATE.strip() + " " + protected.IMAGE + " sync sqlite stock local"
        with patch.object(sources, "run", return_value=line) as run:
            self.assertEqual(self.exchange(frame | {"port": 5678}), b"source_unavailable\n")
            run.assert_not_called()
            self.assertEqual(json.loads(self.exchange(frame)), {"digest": protected.sha(IDENTITY)})
            self.assertEqual(run.call_args.args[-1], protected.CONTAINER)
            for wrong in ("sync", "sqlite", "healthy", "running", "stock", "local", "marvin-p2d", protected.IMAGE):
                run.return_value = line.replace(wrong, "other")
                self.assertEqual(self.exchange(frame), b"source_unavailable\n")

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


class ProtectedWire(unittest.IsolatedAsyncioTestCase):
    peer = test_transport.TransportTests.peer

    async def asyncSetUp(self):
        await test_transport.TransportTests.asyncSetUp(self)
        await self.enterAsyncContext(self.core.registry.provider(Linux(self.core)))

    async def test_one_shot_socket_and_separate_grants(self):
        path = str(self.profile.parent / "root.sock")
        self.enterContext(patch.object(root_worker, "ROOT_SOCKET", path))
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen()
        listener.settimeout(8)

        def serve():
            for _ in range(3):
                with listener.accept()[0] as connection:
                    root_worker.serve(connection, "/test")

        stamp = int(time.time() * 1e6)
        events = [json.dumps(dict(__CURSOR="private"+str(i), MESSAGE="Started secret",
                                  PRIORITY="3", __REALTIME_TIMESTAMP=stamp-i)) for i in range(2)]
        async with self.peer() as client:
            self.core.set_policy("server_logs_read", "session")
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            with patch.object(sources, "run", side_effect=["usage", "\n".join(events), "usage", events[1], STATE]):
                args = dict(source="marvin_tunnel", limit=1)
                name = "marvin_server_read_logs"
                page = (await client.call_tool(name, args)).structuredContent
                self.assertNotIn("private", str(page))
                self.assertNotIn("secret", str(page))
                args["cursor"] = page["data"]["cursor"]
                page = (await client.call_tool(name, args)).structuredContent
                self.assertIsNone(page["data"]["cursor"])
                container = "marvin_server_list_containers"
                self.assertTrue((await client.call_tool(container, {})).isError)
                self.core.set_policy("server_logs_read", "denied")
                self.core.set_policy("server_container_read", "session")
                self.assertTrue((await client.call_tool(name, args)).isError)
                result = (await client.call_tool(container, {})).structuredContent
                self.assertEqual(result["data"]["items"][0]["state"], "running")
            thread.join(3)
            self.assertFalse(thread.is_alive())
