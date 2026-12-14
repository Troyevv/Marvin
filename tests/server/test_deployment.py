"""Installer invariants and real offline backups. No service manager or host changes."""

from configparser import ConfigParser
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import pysqlite3 as sql

from marvin.server.credentials import fingerprint
from marvin.server.recovery import recover, rotate
from marvin.server.runtime import open_core


DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
spec = spec_from_file_location("installer", DEPLOY / "install.py")
installer = module_from_spec(spec)
spec.loader.exec_module(installer)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = self.root / "work"
        self.work.mkdir()
        self.route = self.root / "marvin-route"
        self.profile = self.root / "state"

    def test_pre_update_snapshot_includes_wal_and_works_for_both_recovery_modes(self):
        device = rotate(self.profile, self.route)
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
        db = sql.connect(self.profile / "core.sqlite")
        try:
            db.execute("INSERT INTO local_preferences VALUES ('wal-test','committed')")
            db.commit()
            self.assertGreater((self.profile / "core.sqlite-wal").stat().st_size, 0)
            output = subprocess.check_output([sys.executable, "-IB", DEPLOY / "backup.py", self.profile])
        finally:
            db.close()
        self.assertNotIn(self.route.read_bytes(), output)
        fields = dict(line.split("=", 1) for line in output.decode().splitlines())
        self.assertEqual(fields["device_id"], device)
        snapshot = Path(fields["backup"])
        self.assertEqual(list(snapshot.parent.iterdir()), [snapshot])
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)
        self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(), fields["sha256"])
        for mode in ("sqlite", "full"):
            recover(self.profile, snapshot, mode=mode, device_id=device, sha256=fields["sha256"])
            with open_core(self.profile) as core:
                self.assertEqual(core.device_id, device)
                value = core.registry.core.run(lambda db: db.execute(
                    "SELECT value FROM local_preferences WHERE name='wal-test'").fetchone())
                self.assertEqual(value[0], "committed")
                self.assertEqual(core.registry.access.permanent["server_read"].value, mode == "sqlite")
                self.assertEqual(bool(core.registry.core.run(fingerprint)), mode == "sqlite")

    def test_checksum_before_extract_and_path_traversal(self):
        archive = self.root / "release.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            entry = tarfile.TarInfo("../escape")
            entry.size = 1
            tar.addfile(entry, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            installer.unpack(archive, "0" * 64, self.work)
        self.assertFalse((self.work / "release").exists())
        with self.assertRaises(tarfile.FilterError):
            installer.unpack(archive, installer.digest(archive), self.work)
        self.assertFalse((self.work / "escape").exists())

    def test_no_first_install_over_lost_release(self):
        self.profile.mkdir()
        with patch.object(installer, "CURRENT", self.root / "absent"), patch.object(installer, "DATA", self.profile):
            with self.assertRaisesRegex(ValueError, "прежнюю установку"):
                installer.install(None, None, self.work)

    def test_bounded_cold_start_and_restart_budget(self):
        for name in (installer.SERVER, installer.TUNNEL, "admin/marvin-admin-tunnel.service"):
            with self.subTest(name=name):
                unit = ConfigParser(interpolation=None, strict=False)
                unit.read(DEPLOY / name)
                service, limits = unit["Service"], unit["Unit"]
                lines = (DEPLOY / name).read_text().splitlines()
                for line in lines:
                    if line.startswith("LoadCredential="):
                        self.assertIn("AssertFileNotEmpty=" + line.split(":", 1)[1], lines)
                    if line.startswith("EnvironmentFile=/"):
                        self.assertIn("AssertFileNotEmpty=" + line.split("=", 1)[1], lines)
                self.assertEqual(service["RestartPreventExitStatus"], "243")
                timeout = int(service["TimeoutStartSec"].removesuffix("s"))
                if name == installer.SERVER:
                    self.assertGreater(timeout, 75)
                delay = int(service["RestartSec"].removesuffix("s"))
                burst = limits.getint("StartLimitBurst")
                self.assertGreaterEqual(burst, 2)
                self.assertGreater(int(limits["StartLimitIntervalSec"].removesuffix("s")),
                                   burst * (timeout + delay))

    def test_unit_boundaries(self):
        for name, user in [(installer.SERVER, "marvin"), (installer.TUNNEL, "marvin-tunnel")]:
            unit = (DEPLOY / name).read_text()
            for line in ("User=" + user, "Group=" + user, "Restart=on-failure", "WantedBy=multi-user.target",
                         "LoadCredential=marvin-route:/etc/marvin-server/marvin-route", "NoNewPrivileges=yes"):
                self.assertIn(line, unit.splitlines())
            self.assertNotRegex(unit, "docker|n8n")
            if name == installer.SERVER:
                self.assertNotIn("marvin-tunnel", unit)
                self.assertIn("--systemd --profile /var/lib/marvin-server/state", unit)
                self.assertIn("ExecStartPost=", unit)
            else:
                self.assertIn("Requires=marvin-server.service", unit)
                self.assertIn("ExecStartPre=", unit)
                self.assertIn("--mcp.server-url=http://127.0.0.1:8766/mcp", unit)
                self.assertIn("InaccessiblePaths=/var/lib/marvin-server", unit)

    def configure(self):
        self.enterContext(patch.multiple(installer, CONFIG=self.root, ROUTE=self.route, UNITS=self.work))
        for name, content in [("marvin-route", "a" * 64), ("control-plane", "test-only"),
                              ("tunnel.env", "CONTROL_PLANE_TUNNEL_ID=tunnel_example\n")]:
            (self.root / name).write_text(content)
            (self.root / name).chmod(0o600)
        link = self.work / "multi-user.target.wants" / installer.TUNNEL
        link.parent.mkdir()
        link.symlink_to(self.work / installer.TUNNEL)
        return self.enterContext(patch.object(installer, "ctl"))

    def test_resume_only_enabled_active_and_after_readiness(self):
        ctl = self.configure()
        for enabled, active in [("disabled", "active"), ("enabled", "inactive"), ("enabled", "active")]:
            with patch.object(installer, "query", side_effect=[enabled, active]):
                resume = installer.pause_tunnel()
            self.assertEqual(bool(resume), (enabled, active) == ("enabled", "active"))
            installer.activate(resume)
            expected = [call("disable", "--now", installer.TUNNEL), call("enable", "--now", installer.SERVER)]
            if resume:
                expected += [call("start", installer.TUNNEL), call("enable", installer.TUNNEL)]
            self.assertEqual(ctl.call_args_list, expected)
            ctl.reset_mock()
        ctl.side_effect = OSError("readiness")
        with self.assertRaises(OSError):
            installer.activate(resume)
        ctl.assert_called_once_with("enable", "--now", installer.SERVER)
        for failure in ([None, OSError(), None], [None, None, OSError(), None]):
            ctl.side_effect = failure
            with self.assertRaises(OSError):
                installer.activate(resume)
            ctl.assert_called_with("disable", "--now", installer.TUNNEL)

    def test_changed_access_never_resumes(self):
        ctl = self.configure()
        for name in ("tunnel.env", "control-plane", "marvin-route"):
            file = self.root / name
            original = file.read_bytes()
            before = installer.access_files(2**63)
            file.write_bytes(b"CONTROL_PLANE_TUNNEL_ID=tunnel_other" if name == "tunnel.env" else b"b" * 64)
            with self.assertRaises(ValueError):
                installer.activate((2**63, before))
            ctl.assert_called_once_with("enable", "--now", installer.SERVER)
            ctl.reset_mock()
            file.write_bytes(original)
        with self.assertRaises(ValueError):
            installer.access_files(0)
        self.route.chmod(0o640)
        with self.assertRaises(ValueError):
            installer.access_files(2**63)
        self.route.unlink()
        self.route.symlink_to(self.root / "control-plane")
        with self.assertRaises(OSError):
            installer.access_files(2**63)


class PublicationTests(unittest.TestCase):
    """Real archive and filesystem operations, no privileged host operations."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        uid = os.geteuid()
        self.enterContext(patch.object(installer, "account", side_effect=lambda name, first:
                                       SimpleNamespace(pw_uid=uid if name == "marvin" else uid + 1)))
        self.query = self.enterContext(patch.object(installer, "query", return_value=""))
        self.ctl = self.enterContext(patch.object(installer, "ctl"))
        self.run = self.enterContext(patch.object(installer, "as_server", side_effect=self.local_command))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.addCleanup(os.umask, os.umask(0o022))
        self.a = self.bundle("a")
        self.b = self.bundle("b")
        self.layout(self.root)

    def layout(self, root):
        self.base, self.units = root / "opt", root / "units"
        self.base.mkdir()
        self.units.mkdir()
        self.current, self.pending = self.base / "current", self.base / ".next"
        self.data, self.config = root / "data", root / "config"
        self.profile, self.route = self.data / "state", self.config / "marvin-route"
        self.enterContext(patch.multiple(installer, BASE=self.base, CURRENT=self.current, UNITS=self.units,
                                         PROFILE=self.profile, CONFIG=self.config, DATA=self.data, ROUTE=self.route,
                                         CLIENT_SHA=hashlib.sha256(b"client").hexdigest()))
        self.enterContext(patch.object(installer, "unit_paths", return_value=[self.units]))

    def local_command(self, *args, **kwargs):
        if args[0] in ("-m", "-c"):
            subprocess.run([sys.executable, "-IB", *args], stdout=subprocess.DEVNULL, check=True)

    def bundle(self, version, **changes):
        path = self.root / (version + ".tar.gz")
        package = "python/lib/python3.12/site-packages/marvin/server/"
        files = {installer.SERVER: version + "-server", installer.TUNNEL: version + "-tunnel",
                 "REVISION": version * 40 + "\n", "tunnel-client": "client", "uv.lock": "lock",
                 "backup.py": "backup", "ready.py": "ready", "python/bin/python3.12": "python",
                 "marvin-serverctl": "cli", package + "operator.py": "operator",
                 package + "__main__.py": "server", package + "recovery.py": "recovery"}
        files.update(changes)
        with tarfile.open(path, "w:gz") as tar:
            for name, value in files.items():
                if value is None:
                    continue
                item = tarfile.TarInfo(name)
                item.size = len(value)
                item.mode = 0o755 if name in ("tunnel-client", "python/bin/python3.12", "marvin-serverctl") else 0o644
                tar.addfile(item, io.BytesIO(value.encode()))
        return path, installer.digest(path)

    def install(self, bundle):
        with tempfile.TemporaryDirectory(dir=self.base) as work:
            installer.install(*bundle, Path(work))

    def state(self):
        return self.route.read_bytes(), {p: p.read_bytes() for p in self.profile.iterdir()}

    def test_switch_repeat_and_return_to_verified_code_keep_profile_and_key(self):
        self.install(self.a)
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
            device = core.device_id
        original = self.state()
        for bundle in (self.a, self.b, self.a):
            self.install(bundle)
            self.assertEqual(self.current.readlink(), Path(bundle[1]))
            self.assertEqual(self.state(), original)
        self.assertTrue((self.base / self.b[1]).is_dir())
        with open_core(self.profile) as core:
            self.assertEqual(core.device_id, device)
            self.assertTrue(core.registry.access.permanent["server_read"].value)

    def test_setup_only_on_fresh_install_after_readiness_and_never_restores_revocations(self):
        def consent():
            self.ctl.assert_called_with("enable", "--now", installer.SERVER)
            with open_core(self.profile) as core:
                core.set_policy("server_read", "always")

        with patch.object(installer, "initial_setup", side_effect=consent) as setup:
            self.install(self.a)
            with open_core(self.profile) as core:
                core.registry.check("server_read")
                core.set_policy("server_read", "denied")
            for bundle in (self.a, self.b, self.a):
                self.install(bundle)
            setup.assert_called_once_with()
        with open_core(self.profile) as core:
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                core.registry.check("server_read")

    def test_invalid_delivery_does_not_pause_either_service(self):
        self.install(self.a)
        self.ctl.reset_mock()
        self.run.reset_mock()
        original = self.state()
        for bad in [(self.b[0], "0" * 64), self.bundle("c", **{"../escape": "x"}),
                    self.bundle("d", **{installer.TUNNEL: None}),
                    self.bundle("e", **{"ready.py": ""}), self.bundle("f", **{"tunnel-client": "wrong"}),
                    self.bundle("g", **{"marvin-serverctl": None})]:
            with self.subTest(bad=bad), self.assertRaises((ValueError, OSError, tarfile.TarError)):
                self.install(bad)
        (self.current / "ready.py").write_text("local change")
        with self.assertRaisesRegex(ValueError, "отличается"):
            self.install(self.a)
        self.ctl.assert_not_called()
        self.run.assert_not_called()
        self.assertEqual(self.state(), original)
        self.assertEqual(self.current.readlink(), Path(self.a[1]))
        self.assertFalse(self.pending.exists())

    def interrupt(self, step):
        pid = os.fork()
        if pid == 0:
            def stop_after(func):
                def write(src, dst, *args, **kwargs):
                    result = func(src, dst, *args, **kwargs)
                    if Path(dst) == step:
                        os._exit(81)
                    return result
                return write
            try:
                with patch.object(os, "symlink", stop_after(os.symlink)), \
                     patch.object(os, "replace", stop_after(os.replace)), \
                     patch.object(os, "rename", stop_after(os.rename)):
                    self.install(self.b)
            except BaseException:
                os._exit(82)
            os._exit(83)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 81)

    def test_crash_before_first_publication_resumes_only_same_archive(self):
        pid = os.fork()
        if pid == 0:
            try:
                original = installer.provision

                def cut(*args):
                    original(*args)
                    os._exit(81)
                with patch.object(installer, "provision", cut):
                    self.install(self.a)
            except BaseException:
                os._exit(82)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 81)
        self.assertFalse(self.current.exists())
        state = self.state()
        with self.assertRaises(ValueError):
            self.install(self.b)
        with patch.object(installer, "initial_setup") as setup:
            self.install(self.a)
        setup.assert_not_called()
        self.assertEqual(self.state(), state)
        self.assertFalse(os.path.lexists(self.base / ".bootstrap"))
        self.assertEqual(os.readlink(self.current), self.a[1])

    def test_resume_from_complete_data_before_key_and_reject_foreign_key(self):
        self.interrupt(self.data)
        self.assertTrue((self.data / "initial-route").exists())
        state = {p: p.read_bytes() for p in self.profile.iterdir()}
        self.route.write_bytes(b"f" * 64)
        self.route.chmod(0o600)
        with self.assertRaises((subprocess.CalledProcessError, ValueError)):
            self.install(self.b)
        self.ctl.assert_not_called()
        self.route.unlink()
        self.install(self.b)
        self.assertEqual(self.state()[1], state)
        self.assertFalse((self.data / "initial-route").exists())

    def test_resume_at_account_config_and_route_boundaries(self):
        for point in (".bootstrap", "marvin-route"):
            with self.subTest(point=point), tempfile.TemporaryDirectory() as root:
                self.layout(Path(root))
                self.check_interruption(True, self.base / point if point == ".bootstrap" else self.route)
        with tempfile.TemporaryDirectory() as root:
            self.layout(Path(root))
            with patch.object(installer, "provision", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                self.install(self.a)
            self.assertTrue(self.config.is_dir())
            self.assertFalse(self.data.exists())
            self.install(self.a)
            self.assertEqual(os.readlink(self.current), self.a[1])

    def test_foreign_bootstrap_does_not_adopt_existing_config(self):
        self.config.mkdir(mode=0o700)
        (self.base / ".bootstrap").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "bootstrap"):
            self.install(self.a)
        self.assertFalse(self.data.exists())
        self.ctl.assert_not_called()

    def test_crash_and_retry_every_publication_boundary(self):
        for fresh in (True, False):
            for step in ("release", ".next", installer.SERVER, installer.TUNNEL, "current"):
                with self.subTest(first=fresh, step=step), tempfile.TemporaryDirectory() as root:
                    self.layout(Path(root))
                    target = {"release": self.base / self.b[1], ".next": self.pending, "current": self.current}
                    self.check_interruption(fresh, target.get(step, self.units / step))

    def check_interruption(self, fresh, step):
        if not fresh:
            self.install(self.a)
        self.ctl.reset_mock()
        self.interrupt(step)
        original = self.state() if self.profile.exists() else None
        with patch.object(installer, "pause_tunnel", return_value=(0, {}) if self.pending.exists() else None):
            self.install(self.b)
        self.assertFalse(os.path.lexists(self.pending))
        self.assertEqual(self.current.readlink(), Path(self.b[1]))
        for name in (installer.SERVER, installer.TUNNEL):
            self.assertEqual((self.units / name).read_bytes(), (self.current / name).read_bytes())
        if original:
            self.assertEqual(self.state(), original)
        if not fresh:
            self.assertEqual((self.base / self.a[1] / installer.SERVER).read_text(), "a-server")
        self.ctl.assert_called_with("enable", "--now", installer.SERVER)
        self.assertNotIn(call("start", installer.TUNNEL), self.ctl.call_args_list)
        self.assertNotIn(call("enable", installer.TUNNEL), self.ctl.call_args_list)

    def test_no_repair_without_marker_even_if_unit_matches_candidate(self):
        self.install(self.a)
        self.ctl.reset_mock()
        server = self.units / installer.SERVER
        server.write_text("b-server")
        with self.assertRaisesRegex(ValueError, "Неоднозначное"):
            self.install(self.b)
        self.assertEqual(server.read_text(), "b-server")
        self.ctl.assert_not_called()

    def test_reject_unknown_units_wrong_order_dropins_and_other_bundle(self):
        self.install(self.a)
        self.interrupt(self.units / installer.SERVER)
        server, tunnel = self.units / installer.SERVER, self.units / installer.TUNNEL
        self.ctl.reset_mock()
        original = self.state()
        with self.assertRaisesRegex(ValueError, "та же проверенная"):
            self.install(self.a)
        for left, right in (("custom", "a-tunnel"), ("b-server", "custom"), ("a-server", "b-tunnel")):
            server.write_text(left)
            tunnel.write_text(right)
            with self.assertRaisesRegex(ValueError, "Неоднозначное"):
                self.install(self.b)
            self.assertEqual((server.read_text(), tunnel.read_text()), (left, right))
        server.write_text("b-server")
        tunnel.write_text("a-tunnel")
        drop = self.units / (installer.TUNNEL + ".d") / "local.conf"
        drop.parent.mkdir()
        drop.write_text("[Service]\n")
        with self.assertRaisesRegex(ValueError, "drop-in"):
            self.install(self.b)
        drop.unlink()
        self.query.return_value = "/run/systemd/system/marvin-tunnel.service.d/local.conf"
        with self.assertRaisesRegex(ValueError, "drop-in"):
            self.install(self.b)
        self.query.return_value = ""
        server.unlink()
        server.symlink_to(self.pending / installer.SERVER)
        with self.assertRaisesRegex(ValueError, "тип"):
            self.install(self.b)
        self.assertTrue(server.is_symlink())
        self.ctl.assert_not_called()
        self.assertEqual(self.current.readlink(), Path(self.a[1]))
        self.assertEqual(self.state(), original)
