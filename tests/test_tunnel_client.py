"""Selection, capability diagnostics and the trust boundary for automatic installs."""

import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from marvin.core import tunnel_client as tc
from marvin.core.config import Route, Settings, load, save
from marvin.core.tunnel import Tunnel, client_environment
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


class ClientTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name).resolve()
        self.cancel = threading.Event()
        self.env = client_environment()
        self.assertNotIn("CONTROL_PLANE_API_KEY", self.env)
        self.name = "tunnel-client.exe" if os.name == "nt" else "tunnel-client"
        self.system = "windows" if os.name == "nt" else "linux"

    def resolve(self, settings):
        return tc.resolve(settings, self.profile, self.env, Mock(), self.cancel)

    def test_select_edgpt_by_features_and_report_rejected_version(self):
        old = self.profile / "manual" / self.name
        old.parent.mkdir()
        old.touch()
        edgpt = self.profile / "Programs" / "EDGPT" / "bin" / self.name
        edgpt.parent.mkdir(parents=True)
        edgpt.touch()

        def inspect(path, args, env):
            if args == ["--version"]:
                return 0, "0.0.13"
            if args == ["init", "--help"]:
                return (
                    0,
                    "--profile\n--tunnel-id\n--mcp-server-url\n--health-listen-addr",
                )
            return 0, "--profile\n--health.listen-addr" + (
                "" if path == old else "\n--control-plane.http-proxy"
            )

        with (
            patch.object(tc, "cli", side_effect=inspect),
            patch.object(tc, "edgpt_dirs", return_value=[old.parent, edgpt.parent]),
            patch.object(tc, "install", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(ValueError, "0.0.13.*--control-plane.http-proxy"):
                self.resolve(Settings(client_path=str(old), route=Route(mode="http")))
            with self.assertRaisesRegex(ValueError, "не найден"):
                self.resolve(Settings(client_path=str(self.profile / "missing.exe")))
            selected, reasons = self.resolve(Settings(route=Route(mode="http")))
        self.assertEqual(selected, tc.Client(edgpt, "0.0.13", "EDGPT", tc.digest(edgpt), http_proxy=True))
        self.assertEqual(len(reasons), 1)
        self.assertIn("0.0.13", reasons[0])
        self.assertIn("отсутствуют параметры --control-plane.http-proxy", reasons[0])

    def test_socks_verification_waits_for_complete_greeting_after_http_probe(self):
        from marvin.core import tunnel

        def spawn(args, env, folder):
            self.assertEqual(env["CONTROL_PLANE_API_KEY"], "local-probe-only")
            port = int(env["HTTPS_PROXY"].rsplit(":", 1)[1])
            for payload in (b"CONNECT example.invalid", b"\x05\x02\x00", b"\x05\x01\x00"):
                with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
                    conn.sendall(payload)
            return Mock(**{"poll.return_value": None})

        with patch.object(tunnel, "spawn", side_effect=spawn), patch.object(tunnel, "terminate") as stop:
            tunnel.verify_socks(self.profile / self.name, Settings(), self.profile, self.profile, self.cancel)
            stop.assert_called_once()

    def test_reuse_rechecks_binary_content_and_credentials(self):
        path = self.profile / self.name
        path.write_bytes(b"first")
        settings = Settings(client_path=str(path), tunnel_id="tunnel_test", connect_at_start=True)
        save(self.profile, settings)
        runtime = Tunnel(self.profile, 8765, "saved")
        runtime.key_tag = hmac.digest(runtime.key_salt, b"saved", "sha256")
        with patch.object(tc, "inspect_client", return_value=tc.Client(path, "test", "настройки")) as inspect:
            runtime.client, _ = self.resolve(settings)
            self.assertTrue(runtime.same_client(settings, b""))
            with patch("marvin.core.tunnel.read_key", side_effect=["saved", "changed"]):
                self.assertFalse(runtime.same_client(settings, b"new blob"))
            runtime.fallback_key = "rotated"
            self.assertFalse(runtime.same_client(settings, b""))
            runtime.fallback_key = "saved"
            def again():
                return tc.resolve(settings, self.profile, self.env, Mock(), self.cancel, runtime.client)[0]
            self.assertEqual(again(), runtime.client)
            inspect.assert_called_once()
            stamp = path.stat().st_mtime_ns
            path.write_bytes(b"other")
            os.utime(path, ns=(stamp, stamp))
            self.assertFalse(runtime.same_client(settings, b""))
            self.assertNotEqual(again().sha256, runtime.client.sha256)
            self.assertEqual(inspect.call_count, 2)

    def test_429_suggests_server_route_without_changing_connection(self):
        runtime = Tunnel(self.profile, 8765, "")
        runtime.child = Mock(pid=123)
        runtime.child.poll.return_value = None
        runtime.health = self.profile / "health.url"
        runtime.health.write_text("http://127.0.0.1:12345")
        settings = Settings(connect_at_start=True, route=Route(mode="direct"))
        with patch("marvin.core.tunnel.component", return_value=("error/http", 429)):
            state = runtime.status(settings, startup=True)
        for item in ("HTTP 429", "Marvin Server", "marvin_list_devices"):
            self.assertIn(item, state["error"])
        runtime.child.stop.assert_not_called()

    def test_startup_defers_secondary_probes_and_requires_remote_confirmation(self):
        runtime = Tunnel(self.profile, 8765, "")
        runtime.child = Mock(pid=123)
        runtime.child.poll.return_value = None
        runtime.health = self.profile / "health.url"
        runtime.health.write_text("http://127.0.0.1:12345")
        settings = Settings(connect_at_start=True, route=Route(mode="http"))
        with (
            patch("marvin.core.tunnel.component", side_effect=[
                ("unknown/starting", None), ("unknown/pending", None), ("unknown/pending", None), ("ok/polling", None)
            ]) as health,
            patch("marvin.core.tunnel.readiness") as ready,
            patch("marvin.core.tunnel.successful_poll", return_value=None) as metrics,
            patch("marvin.core.tunnel.socket.create_connection") as tcp,
        ):
            state = runtime.status(settings, startup=True)
            self.assertNotEqual(state["channel"], "connected")
            self.assertIn("OAuth", state["stage"])
            result = runtime.status(settings, startup=True, proxy=state["proxy"])
            self.assertEqual(result["channel"], "connected")
            self.assertEqual([call.args[1] for call in health.call_args_list], ["control-plane", "oauth", "harpoon", "control-plane"])
            ready.assert_not_called()
            tcp.assert_called_once()
            metrics.assert_not_called()

    def test_required_options_follow_the_route(self):
        def cli(path, args, env):
            if args == ["--version"]:
                return 0, "0.0.13"
            if args == ["init", "--help"]:
                return (
                    0,
                    "--profile\n--tunnel-id\n--mcp-server-url\n--health-listen-addr",
                )
            return 0, "--profile\n--health.listen-addr"

        with patch.object(tc, "cli", side_effect=cli):
            for mode in ("direct", "socks5"):
                with self.subTest(mode=mode):
                    self.assertEqual(
                        tc.inspect_client(
                            Path(self.name), mode, self.env, "EDGPT"
                        ).version,
                        "0.0.13",
                    )
            with self.assertRaisesRegex(
                ValueError, r"0\.0\.13.*--control-plane.http-proxy"
            ):
                tc.inspect_client(Path(self.name), "http", self.env, "EDGPT")

    def test_cached_launch_denial_reports_stage_without_secrets_or_download(self):
        from marvin.core import tunnel
        client = self.profile / "clients" / tc.RELEASE / self.name
        client.parent.mkdir(parents=True)
        client.touch()
        settings = Settings(client_path="@marvin", tunnel_id="tunnel_" + "1"*32,
                            connect_at_start=True, route=Route(mode="socks5", port=9090))
        service = Tunnel(self.profile, 8765, "")
        failure = PermissionError("permission_denied")
        cause = OSError("private path")
        cause.winerror = 1314
        failure.__cause__ = cause
        with (patch.object(tunnel, "read_key", return_value="secret") as read,
              patch.object(tc, "digest", return_value=tc.DIGESTS[self.system][1]),
              patch.object(tc, "cli", side_effect=failure) as probe,
              patch.object(tc, "install") as install,
              patch.object(tunnel, "init_client_profile") as init):
            service.start(settings)
        read.assert_called_once()
        install.assert_not_called()
        init.assert_not_called()
        self.assertEqual(probe.call_args.args[1], ["--version"])
        self.assertNotIn("private path", service.error)
        self.assertNotIn("secret", service.error)
        self.assertIn("1314", service.error)
        self.assertIn("--version", service.error)

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_TEST_TUNNEL_CLIENT"), "Windows wire fixture")
    def test_windows_cached_client_token_acl_and_socks(self):
        from contextlib import closing
        import win32file
        from marvin.core import config, ordinary, tunnel

        config.prepare_profile(self.profile)
        settings = Settings(client_path="@marvin", tunnel_id="tunnel_" + "1" * 32,
                            route=Route(mode="socks5", port=9090), connect_at_start=True)
        client = self.profile / "clients" / tc.RELEASE / self.name
        client.parent.mkdir(parents=True)
        shutil.copyfile(os.environ["MARVIN_TEST_TUNNEL_CLIENT"], client)
        self.assertEqual(tc.digest(client), tc.DIGESTS["windows"][1])
        config.remember_key(self.profile, settings.tunnel_id, "qa-synthetic")
        self.assertEqual(config.read_key(self.profile, settings.tunnel_id, ""), "qa-synthetic")
        with ordinary.ordinary_access():
            # FILE_TRAVERSE on the copied profile, FILE_EXECUTE on the image.
            for path in (self.profile, client.parent.parent, client.parent, client):
                with closing(win32file.CreateFile(str(path), 0x20, 7, None, 3, 0x02000000, None)):
                    pass
            self.assertEqual(tc.digest(client), tc.DIGESTS["windows"][1])
        with patch.object(ordinary, "elevated", return_value=True), self.assertRaises(PermissionError):
            tc.cli(client, ["--version"], self.env)
        with patch.object(tc, "download", side_effect=AssertionError):
            cached, _ = self.resolve(settings)
        self.assertEqual(cached.source, "кэш Marvin")
        directory = tunnel.init_client_profile(client, settings, 8765, self.profile)
        tunnel.verify_socks(client, settings, directory, self.profile, self.cancel)
        print("PR_TUNNEL DPAPI, traverse, execute, SHA256, cached CLI, SOCKS5 OK", flush=True)

    def test_slow_help_preserves_selected_client(self):
        path = self.profile / self.name
        path.touch()
        with (
            patch.object(
                tc,
                "cli",
                side_effect=[(0, "0.0.13"), subprocess.TimeoutExpired("init", 4)],
            ),
            patch.object(
                tc, "install", side_effect=AssertionError("unexpected download")
            ),
            self.assertRaisesRegex(RuntimeError, r"0\.0\.13.*init --help"),
        ):
            self.resolve(Settings(client_path=str(path)))

    def test_connection_validation_reports_field_without_secret(self):
        fields = Settings(
            tunnel_id="tunnel_test", route=Route(mode="http", port=9090)
        ).model_dump()
        options = [
            ({"tunnel_id": "secret-value"}, "Tunnel ID"),
            ({"route": {**fields["route"], "port": 9090.5}}, "Порт прокси"),
            ({"route": {**fields["route"], "port": "65536"}}, "Порт прокси"),
            ({"route": {**fields["route"], "port": ""}}, "Порт прокси"),
            (
                {"route": {**fields["route"], "host": "http://secret-value"}},
                "Адрес прокси",
            ),
            ({"route": "secret-value"}, "Параметры подключения"),
        ]
        for invalid, label in options:
            with self.subTest(label=label):
                panel = Mock()
                RuntimePanel.connectTunnel(panel, fields | invalid, "private-key")
                message = panel.error.call_args.args[0]
                self.assertIn(label, message)
                self.assertNotIn("secret-value", message)
                self.assertNotIn("private-key", message)
                panel.start_action.assert_not_called()
        access = LocalAccess(self.profile)
        for port in ("9090", 9090.0):
            panel = Mock(access=access)
            panel.start_action.return_value = False
            RuntimePanel.connectTunnel(
                panel, fields | {"route": fields["route"] | {"port": port}}, ""
            )
            panel.error.assert_not_called()
            panel.start_action.assert_called_once_with("connect")
        for flag in (access.stopping, access.panel_closing):
            flag.value = True
            panel = Mock(access=access)
            RuntimePanel.connectTunnel(panel, fields, "private-key")
            panel.start_action.assert_not_called()
            panel.error.assert_called_once_with("Дождитесь отключения доступа.")
            flag.value = False

    def test_migrate_auto_connect_only_for_existing_legacy_identity(self):
        path = self.profile / "settings.json"
        for fields, expected in [
            ({}, False),
            ({"tunnel_id": "tunnel_example"}, True),
            ({"tunnel_id": "tunnel_example", "connect_at_start": False}, False),
        ]:
            with self.subTest(fields=fields):
                path.write_text(json.dumps(fields))
                self.assertEqual(load(self.profile).connect_at_start, expected)

    def test_panel_keeps_selection_notice_separate_through_recovery(self):
        view = SimpleNamespace(
            snapshot={},
            metrics={},
            changed=Mock(),
            follow_id=None,
            tray=None,
            problem="",
            system_on=lambda: False,
        )
        tunnel = {
            "stage": None,
            "notice": "Первый кандидат пропущен",
            "error": "HTTP 403",
            "proxy": "direct",
            "client_source": "EDGPT",
            "client_version": "0.0.13",
            "process": "running",
            "client_readiness": "ready",
            "mcp_probe": "unknown",
            "control_plane": "unknown",
        }
        data = {
            "tunnel": tunnel,
            "settings": Settings().model_dump(),
            "jobs": [],
            "modules": [],
            "mcp": "listening",
        }
        RuntimePanel.display(view, data)
        self.assertEqual(view.snapshot["tunnel"]["error"], "HTTP 403")
        self.assertEqual(view.snapshot["tunnel"]["notice"], tunnel["notice"])
        data = {**data, "tunnel": {**tunnel, "error": None}}
        RuntimePanel.display(view, data)
        self.assertIsNone(view.snapshot["tunnel"]["error"])
        self.assertEqual(view.snapshot["tunnel"]["notice"], tunnel["notice"])
        self.assertEqual(view.changed.emit.call_count, 2)

    def test_verified_fallback_cache_and_failed_replacement(self):
        data = b"test binary"
        archive = self.profile / "package.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(self.name, data)
        pins = {self.system: (tc.digest(archive), hashlib.sha256(data).hexdigest())}
        settings = Settings(route=Route(mode="http", port=3128))

        def fetch(url, route, dest, cancel):
            self.assertTrue(
                url.startswith(
                    "https://github.com/openai/tunnel-client/releases/download/"
                )
            )
            self.assertEqual(route, settings.route)
            shutil.copyfile(archive, dest)

        with (
            patch.object(tc, "DIGESTS", pins),
            patch.object(tc, "candidates", return_value=[]),
            patch.object(tc, "download", side_effect=fetch) as get,
            patch.object(
                tc,
                "inspect_client",
                side_effect=lambda path, mode, env, source: tc.Client(
                    path, "test", source
                ),
            ) as inspect,
        ):
            selected, _ = self.resolve(settings)
            self.assertEqual(selected.source, "загрузка Marvin")
            self.assertEqual(selected.path.read_bytes(), data)
            self.assertEqual(self.resolve(settings)[0].source, "кэш Marvin")
            get.assert_called_once()
            selected.path.write_bytes(b"damaged")
            archive.write_bytes(b"damaged archive")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.resolve(settings)
            self.assertEqual(inspect.call_count, 2)
            self.assertEqual(list(selected.path.parent.iterdir()), [selected.path])
            self.cancel.set()
            with self.assertRaises(InterruptedError):
                self.resolve(settings)
            self.assertEqual(get.call_count, 2)

    def test_missing_component_health_is_unknown_until_remote_activity(self):
        runtime = Tunnel(self.profile, 8765, "")
        runtime.child = Mock(pid=123)
        runtime.child.poll.return_value = None
        runtime.health = self.profile / "not-yet-created"
        runtime.transport_tag = "child-tag"
        settings = Settings(connect_at_start=True)
        self.assertEqual(runtime.status(settings)["channel"], "unknown")
        for tag in (None, "", "wrong-process", "неверный"):
            runtime.request_received(tag, "local")
        self.assertIsNone(runtime.status(settings)["last_remote_call"])
        runtime.request_received("child-tag", "first")
        self.assertIsNone(runtime.status(settings)["last_remote_call"])
        runtime.request_finished("child-tag", "first", "succeeded")
        self.assertEqual(runtime.status(settings)["channel"], "recent_activity")
        runtime.last_remote_tick -= 121
        stale = runtime.status(settings)
        self.assertEqual(stale["channel"], "unknown")
        self.assertIsNotNone(stale["last_remote_call"])

    def test_transport_observation_expires_and_proxy_failure_wins(self):
        from datetime import UTC, datetime, timedelta

        tunnel = Tunnel(self.profile, 8765, "")
        observed = dict(
            process="running",
            control_plane="unknown",
            proxy="reachable",
            last_transport_poll=datetime.now(UTC).isoformat(),
        )
        self.assertEqual(
            tunnel.describe(observed)["channel_source"], "control_plane_poll"
        )
        self.assertIsNone(tunnel.describe(observed)["last_remote_request"])
        observed["last_transport_poll"] = (
            datetime.now(UTC) - timedelta(minutes=2)
        ).isoformat()
        self.assertEqual(tunnel.describe(observed)["channel"], "unknown")
        observed.update(control_plane="ok/connected", proxy="unreachable")
        self.assertEqual(tunnel.describe(observed)["channel"], "degraded")
        self.assertEqual(tunnel.describe(observed)["channel_source"], "proxy")

    def test_latest_delivery_and_older_completions_across_reconnect(self):
        tunnel = Tunnel(self.profile, 8765, "")
        settings = Settings()
        tunnel.transport_tag = "first-child"
        tunnel.request_received("first-child", "a")
        tunnel.request_received("first-child", "b")
        tunnel.request_finished("first-child", "b", "permission_denied")
        tunnel.request_finished("first-child", "a", "succeeded")
        observed = tunnel.status(settings)
        self.assertEqual(observed["last_remote_request_id"], "b")
        self.assertEqual(observed["last_remote_outcome"], "permission_denied")
        self.assertIsNotNone(observed["last_remote_call"])
        tunnel.stop()
        tunnel.user_disconnected = True
        self.assertEqual(tunnel.status(settings)["channel"], "disconnected")
        tunnel.user_disconnected = False
        tunnel.transport_tag = "second-child"
        tunnel.request_received("first-child", "stale")
        tunnel.request_finished("first-child", "b", "succeeded")
        state = tunnel.status(settings)
        self.assertEqual(state["channel"], "unknown")
        self.assertEqual(state["last_remote_request_id"], "b")
        self.assertEqual(state["last_remote_outcome"], "permission_denied")

    def test_connection_denial_and_recovery(self):
        runtime = Tunnel(self.profile, 8765, "")
        runtime.child = Mock(pid=123)
        runtime.child.poll.return_value = None
        runtime.health = self.profile / "health.url"
        runtime.health.write_text("http://127.0.0.1:12345")
        settings = Settings(connect_at_start=True)

        def component(name, status, state, code=None):
            return json.dumps(
                {
                    "component": name,
                    "state": state,
                    "status": status,
                    "details": {"http_status": code},
                }
            ).encode()

        mcp = component("mcp", "ok", "ready")
        with patch("marvin.core.tunnel.http.client.HTTPConnection") as conn:
            conn.return_value.getresponse.return_value.read.side_effect = [
                component("control-plane", "degraded", "backoff", 403),
                mcp,
                component("control-plane", "ok", "idle"),
                mcp,
            ]
            runtime.transport_tag = "child"
            runtime.request_received("child", "before-outage")
            failed = runtime.status(settings)
            self.assertEqual(failed["channel"], "degraded")
            self.assertIn("HTTP 403", failed["error"])
            self.assertIsNone(runtime.status(settings)["error"])

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_LIVE_DOWNLOAD"), "online official release download"
    )
    def test_download_real_client_and_reuse_offline(self):
        with patch.object(tc, "candidates", return_value=[]):
            selected, _ = self.resolve(Settings())
            self.assertEqual(selected.source, "загрузка Marvin")
            self.assertEqual(tc.digest(selected.path), tc.DIGESTS[self.system][1])
            with patch.object(tc, "download", side_effect=AssertionError):
                cached, _ = self.resolve(Settings())
                self.assertEqual(cached.source, "кэш Marvin")
                self.assertEqual(cached.version, selected.version)
