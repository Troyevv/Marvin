"""Installer invariants and real offline backups. No service manager or host changes."""

import hashlib
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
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

    def test_switch_repeat_and_return_to_verified_code_keep_profile_and_key(self):
        base = self.root / "opt"
        current = base / "current"
        units = self.root / "units"
        base.mkdir()
        units.mkdir()
        self.enterContext(patch.multiple(installer, BASE=base, CURRENT=current, UNITS=units))
        device = rotate(self.profile, self.route)
        key = self.route.read_bytes()
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
        original = {p: p.read_bytes() for p in self.profile.iterdir()}
        for index, version in enumerate(("a", "a", "b", "a")):
            tree = self.work / str(index)
            tree.mkdir()
            tree.chmod(0o755)
            for unit in (installer.SERVER, installer.TUNNEL):
                (tree / unit).write_text(version)
            installer.publish(tree, version * 64)
            self.assertEqual(current.readlink(), Path(version * 64))
            self.assertEqual((units / installer.SERVER).read_text(), version)
            self.assertEqual(self.route.read_bytes(), key)
            self.assertEqual({p: p.read_bytes() for p in self.profile.iterdir()}, original)
        self.assertTrue((base / ("b" * 64)).is_dir())
        with open_core(self.profile) as core:
            self.assertEqual(core.device_id, device)
            self.assertTrue(core.registry.access.permanent["server_read"].value)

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
