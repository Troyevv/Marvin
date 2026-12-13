"""A09 against Linux as the actual test UID, plus controlled failure paths."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
import json
import os
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from marvin.server.linux import sources, system


class Sources(unittest.TestCase):
    def test_native_summary_and_independent_missing_sources(self):
        with patch.object(system.psutil, "sensors_temperatures", return_value={}), \
             patch.object(system.psutil, "disk_usage", side_effect=PermissionError):
            data = system.summary()
        self.assertIsNone(data.cpu_temperature_c)
        self.assertIsNone(data.root_disk)
        self.assertCountEqual(data.limitations, ["cpu_temperature_unavailable", "root_disk_unavailable"])
        total = int(Path("/proc/meminfo").read_text().split()[1]) * 1024
        self.assertEqual(data.ram.total_bytes, total)
        self.assertLessEqual(abs(float(Path("/proc/uptime").read_text().split()[0]) - data.uptime_seconds), 2)
        self.assertTrue(0 <= data.cpu_percent <= 100)
        self.assertGreaterEqual(data.load.minutes_1, 0)
        sensors = {"coretemp": [SimpleNamespace(current=52.0)], "nvme": [SimpleNamespace(current=80.0)]}
        with patch.object(system.psutil, "sensors_temperatures", return_value=sensors):
            self.assertEqual(system.temperature(), 52.0)
        fs = os.statvfs("/")
        self.assertEqual(system.summary().root_disk.total_bytes, fs.f_frsize * fs.f_blocks)

    def test_process_identity_projection_and_bound_cursor(self):
        with patch.object(system.psutil, "pids", return_value=[1, os.getpid()]), \
             patch.object(system.psutil.Process, "cmdline", side_effect=AssertionError):
            first = system.processes(system.ProcessQuery(limit=1))
            self.assertEqual(first.items[0].pid, 1)
            second = system.processes(system.ProcessQuery(cursor=first.cursor))
            self.assertEqual(second.items[0].pid, os.getpid())
            self.assertEqual(second.items[0].name, Path("/proc/self/comm").read_text().strip())
            self.assertEqual(set(second.items[0].model_dump()),
                             {"pid", "name", "started_at", "cpu_seconds", "rss_bytes", "status"})
            with self.assertRaisesRegex(ValueError, "stale_target"):
                system.processes(system.ProcessQuery(sort="ram", cursor=first.cursor))

    def test_native_ports_and_unknown_owner(self):
        with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
            for sock in (tcp, udp):
                sock.bind(("127.0.0.1", 0))
            tcp.listen()
            targets = {("tcp", tcp.getsockname()[1]), ("udp", udp.getsockname()[1])}
            rows = system.ports(system.Page(limit=100))
            self.assertTrue(targets <= {(i.protocol, i.port) for i in rows.items if i.pid == os.getpid()})
        self.assertIn("lo", [link.name for link in system.network().interfaces])
        socket_info = SimpleNamespace(type=socket.SOCK_DGRAM, laddr=SimpleNamespace(ip="::", port=123),
                                      raddr=(), pid=None)
        with patch.object(system.psutil, "net_connections", return_value=[socket_info]):
            page = system.ports(system.Page())
            self.assertIsNone(page.items[0].pid)
            self.assertIn("socket_owner_unavailable", page.limitations)

    def test_allowlisted_services_inactive_is_an_observation(self):
        with patch.object(sources, "run", side_effect=[
                "LoadState=loaded\nActiveState=inactive\nSubState=dead\n", PermissionError()]) as run:
            page = sources.services(system.Page())
        self.assertEqual(page.items[0].active, "inactive")
        self.assertEqual(page.limitations, ["marvin_tunnel_unavailable"])
        self.assertEqual([call.args[-1] for call in run.call_args_list], list(sources.UNITS.values()))
        with patch.object(sources, "run", side_effect=PermissionError), self.assertRaisesRegex(
                ValueError, "source_unavailable"):
            sources.services(system.Page())

    def test_bounded_commands(self):
        result = sources.diagnostic(sources.DiagnosticQuery(command_id="uptime_summary"))
        self.assertTrue(result.text)
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            sources.run("/usr/bin/uptime", "--pretty", maximum=1)
        with patch.object(sources, "run", side_effect=ValueError("source_unavailable")), \
             self.assertRaisesRegex(ValueError, "source_unavailable"):
            sources.logs(sources.LogQuery(source="marvin_server"))

    def test_config_projection_no_links_no_include_no_raw_secrets(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "config"
        raw = b"Host private\nInclude secret\nHashKnownHosts yes # private\nProxyCommand private\n"
        path.write_bytes(raw)
        with patch.object(sources, "SSH_CONFIG", path):
            cfg = sources.config()
            self.assertEqual(cfg.size_bytes, len(raw))
            self.assertEqual(cfg.sha256, sha256(raw).hexdigest())
            self.assertEqual(cfg.directives[0].name, "hashknownhosts")
            self.assertNotIn("private", cfg.model_dump_json())
            path.write_bytes(b"x" * 32769)
            with self.assertRaisesRegex(ValueError, "source_unavailable"):
                sources.config()
            path.unlink()
            path.symlink_to(directory / "missing")
            with self.assertRaises(OSError):
                sources.config()

    def test_status_only_and_no_redirects(self):
        for status, ready in ((200, True), (503, False), (302, None), (401, None)):
            with patch.object(sources, "HTTPConnection") as factory:
                conn = factory.return_value
                conn.getresponse.return_value.__enter__.return_value.status = status
                data = sources.readiness(5678)
                self.assertIs(data.ready, ready)
                self.assertTrue(data.reachable)
                conn.request.assert_called_once_with("GET", "/healthz/readiness")
                conn.close.assert_called_once()
        with patch.object(sources, "HTTPConnection") as factory:
            factory.return_value.request.side_effect = ConnectionRefusedError()
            data = sources.readiness(5678)
            self.assertFalse(data.reachable)
            self.assertIsNone(data.ready)
            self.assertIn("readiness_unavailable", data.limitations)

    def test_page_stops_before_byte_limit_without_losing_rows(self):
        rows = [system.Process(pid=i, name="\x01" * 64, started_at="2026-01-01T00:00:00Z",
                               cpu_seconds=1.0, rss_bytes=100, status="running") for i in range(100)]
        first = system.page(rows, system.Page(limit=100), "test", lambda item: item.pid)
        self.assertIsNotNone(first["cursor"])
        self.assertLess(len(system.Rows[system.Process](**first).model_dump_json().encode()), 32768)
        second = system.page(rows, system.Page(limit=100, cursor=first["cursor"]), "test", lambda item: item.pid)
        self.assertEqual(first["items"] + second["items"], rows)

    def test_log_cursor_redaction_and_window(self):
        end = time.time()

        def event(i, message):
            return json.dumps({"__CURSOR": "native-secret-" + str(i), "MESSAGE": message,
                               "PRIORITY": "5", "__REALTIME_TIMESTAMP": int((end - i) * 1e6)})

        one = event(1, "Started private?token=secret")
        two = event(2, "Authorization: Bearer secret\npassword=secret")
        with patch.object(sources, "run", side_effect=["usage", one + "\n" + two, "usage", two]) as run:
            first = sources.logs(sources.LogQuery(source="marvin_server", limit=1))
            self.assertEqual(first.items[0].message, "Started")
            self.assertNotIn("secret", first.model_dump_json())
            second = sources.logs(sources.LogQuery(source="marvin_server", cursor=first.cursor))
            self.assertIn("--cursor=native-secret-2", run.call_args.args)
            self.assertEqual(second.items[0].message, "[redacted]")
            self.assertNotIn("secret", second.model_dump_json())
            self.assertIsNone(second.cursor)
            for source, token in (("marvin_tunnel", first.cursor), ("marvin_server", "forged")):
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    sources.logs(sources.LogQuery(source=source, cursor=token))
        for since in ("today", "2020-01-01", (datetime.now(UTC) - timedelta(hours=25)).isoformat(),
                      (datetime.now(UTC) + timedelta(hours=1)).isoformat()):
            with self.assertRaisesRegex(ValueError, "invalid_argument"):
                sources.logs(sources.LogQuery(source="marvin_server", since=since))
        with self.assertRaises(ValidationError):
            sources.LogQuery(source="marvin_server", limit=True)
