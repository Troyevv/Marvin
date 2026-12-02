"""Selection, capability diagnostics and the trust boundary for automatic installs."""

import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from marvin.core import tunnel_client as tc
from marvin.core.config import Route, Settings
from marvin.core.tunnel import Tunnel, client_environment


class ClientTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name).resolve()
        self.cancel = threading.Event()
        self.check_socks = Mock()
        self.env = client_environment()
        self.assertNotIn("CONTROL_PLANE_API_KEY", self.env)
        self.name = "tunnel-client.exe" if os.name == "nt" else "tunnel-client"
        self.system = "windows" if os.name == "nt" else "linux"

    def resolve(self, settings):
        return tc.resolve(
            settings, self.profile, self.env, Mock(), self.cancel, self.check_socks
        )

    def test_select_edgpt_by_features_and_report_rejected_version(self):
        old = self.profile / "manual" / self.name
        old.parent.mkdir()
        old.touch()
        edgpt = self.profile / "Programs" / "EDGPT" / "bin" / self.name
        edgpt.parent.mkdir(parents=True)
        edgpt.touch()

        def inspect(path, args, env):
            if args == ["--version"]:
                return 0, "tunnel-client " + ("0.0.20" if path == old else "1.2.0-beta")
            flags = set(tc.BASE_FLAGS)
            if path == old:
                flags.remove("--mcp.oauth-discovery")
                flags.add("--mcp.oauth-discovery-mode")
            return 0, "\n".join("  " + flag + " string" for flag in flags)

        with (
            patch.object(tc, "cli", side_effect=inspect),
            patch.object(tc, "edgpt_dirs", return_value=[edgpt.parent]),
            patch.object(tc, "install", side_effect=AssertionError),
        ):
            selected, reasons = self.resolve(Settings(client_path=str(old)))
        self.assertEqual(selected, tc.Client(edgpt, "1.2.0-beta", "EDGPT"))
        self.assertEqual(len(reasons), 1)
        self.assertIn("0.0.20", reasons[0])
        self.assertIn("отсутствуют параметры --mcp.oauth-discovery", reasons[0])

    def test_required_options_follow_the_route(self):
        help_text = "\n".join(tc.BASE_FLAGS | {"--control-plane.base-url"})

        def cli(path, args, env):
            return (0, "0.0.21") if args == ["--version"] else (0, help_text)

        with patch.object(tc, "cli", side_effect=cli):
            tc.inspect_client(
                Path(self.name), "direct", self.env, "PATH", self.check_socks
            )
            with self.assertRaisesRegex(
                ValueError, r"0\.0\.21.*--control-plane.http-proxy"
            ):
                tc.inspect_client(
                    Path(self.name), "http", self.env, "PATH", self.check_socks
                )
            self.check_socks.side_effect = ValueError("SOCKS5 недоступен")
            with self.assertRaisesRegex(ValueError, r"0\.0\.21.*SOCKS5"):
                tc.inspect_client(
                    Path(self.name), "socks5", self.env, "PATH", self.check_socks
                )
        self.check_socks.assert_called_once()
        with (
            patch.object(tc, "cli", side_effect=[(0, "2.1"), (2, "unknown command")]),
            self.assertRaisesRegex(ValueError, r"2\.1.*run --help.*2"),
        ):
            tc.inspect_client(
                Path(self.name), "direct", self.env, "EDGPT", self.check_socks
            )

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
                side_effect=lambda path, mode, env, source, check: tc.Client(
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
            self.assertIn("HTTP 403", runtime.status(settings)["error"])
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
