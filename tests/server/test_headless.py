"""Run against the installed Linux wheel in an isolated Python 3.12 environment."""

import fcntl
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from uuid import UUID

import httpx
import pysqlite3 as sql

from marvin.core.storage import Store
from marvin.server.runtime import CATALOG, open_core


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "Сервер 1"
        self.database = self.profile / "core.sqlite"
        self.policy = self.profile / "access-policy.json"
        self.command = [sys.executable, "-I", "-m", "marvin.server", "--profile", self.profile]

    @contextmanager
    def running(self):
        with subprocess.Popen(self.command, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": os.defpath}, text=True) as child:
            try:
                self.assertTrue(select.select([child.stdout], [], [], 10)[0], "Core startup timed out")
                line = child.stdout.readline()
                if not line:
                    self.fail(child.communicate(timeout=5)[1])
                yield child, json.loads(line)
            finally:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    raise

    def rejected(self):
        result = subprocess.run(self.command, cwd=self.root, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(b"private-test-value", result.stderr)

    def test_installed_wheel_and_catalog_are_headless(self):
        with open_core(self.profile) as core:
            for name in ("PySide6", "shiboken6", "win32api", "winrt", "marvin.runtime",
                         "marvin.core.catalog", "marvin.core.markers", "marvin.core.elevation",
                         "marvin.ui", "marvin.system", "marvin.desktop",
                         "marvin.edgpt", "marvin.dot", "marvin.codex"):
                self.assertIsNone(find_spec(name), name)
            self.assertFalse(list(Path(sys.prefix).rglob("*.dll")))
            self.assertIs(core.registry.catalog, CATALOG)
            self.assertIs(core.registry.core.schemas, CATALOG.schemas)
            self.assertEqual(set(CATALOG.modules), {"core", "linux", "n8n", "gaming"})
            self.assertEqual(CATALOG.bindings["server_read"], "core/1/read")
            self.assertEqual(core.registry.modules, {})
            for grant in ("server_read", "read", "desktop_capture", "unknown"):
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    core.registry.access.require(grant)
            self.assertEqual(core.registry.core.run(
                lambda db: db.execute("PRAGMA journal_mode").fetchone()[0]), "wal")
            self.assertEqual(self.profile.stat().st_mode & 0o777, 0o700)
            for file in self.profile.iterdir():
                self.assertEqual(file.stat().st_mode & 0o777, 0o600, file.name)

    def test_process_restart_lock_crash_and_shutdown(self):
        with self.running() as (child, first):
            self.rejected()
            child.kill()
            child.wait(timeout=5)
        with self.running() as (child, second):
            self.assertEqual(first["device_id"], second["device_id"])
            self.assertNotEqual(first["instance_id"], second["instance_id"])
            for identity in (first, second):
                self.assertEqual(set(identity), {"device_id", "instance_id", "port"})
                self.assertTrue(0 < identity["port"] <= 65535)
                for key in ("device_id", "instance_id"):
                    self.assertEqual(UUID(identity[key]).version, 4)
        self.assertEqual(child.returncode, 0)
        with closing(sql.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT event,object_id FROM audit "
                                        "WHERE event LIKE 'server.%' ORDER BY id").fetchall(), [
                ("server.started", first["instance_id"]),
                ("server.started", second["instance_id"]),
                ("server.stopped", second["instance_id"]),
            ])
        with open_core(self.root / "other") as other:
            self.assertNotEqual(other.device_id, first["device_id"])

    def test_foreground_mcp_restarts_on_same_port_without_logging_secret(self):
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
        key = self.profile / "mcp-route.key"
        port = None
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.running() as (child, identity):
                if port is None:
                    port = identity["port"]
                    self.command.extend(["--port", str(port)])
                    origin = key.read_text()
                    self.assertRegex(origin, r"^[0-9a-f]{64}$")
                self.assertEqual(identity["port"], port)
                self.assertEqual(key.read_text(), origin)
                self.assertEqual(identity["device_id"], core.device_id)
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as http:
                    self.assertEqual(http.get("/readyz").status_code, 200)
                    reply = http.post("/mcp", headers={"X-Marvin-Origin": origin,
                                      "Accept": "application/json, text/event-stream"},
                                      json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": "marvin_server_get_info", "arguments": {}}})
                    info = reply.json()["result"]["structuredContent"]["data"]
                    self.assertEqual(info["instance_id"], identity["instance_id"])
                    child.send_signal(sig)
                    out, err = child.communicate(timeout=8)
                    self.assertEqual(child.returncode, 0, err)
                    self.assertNotIn(origin, out + err)
                with socket.socket() as check:
                    self.assertNotEqual(check.connect_ex(("127.0.0.1", port)), 0)
        with open_core(self.profile) as reopened:
            self.assertEqual(reopened.device_id, core.device_id)

    def test_corrupt_secret_is_not_silently_replaced(self):
        with self.running():
            pass
        path = self.profile / "mcp-route.key"
        path.write_bytes(b"private-test-value")
        self.rejected()
        self.assertEqual(path.read_bytes(), b"private-test-value")

    def test_policy_is_scoped_and_session_and_revoked_rights_expire(self):
        with open_core(self.profile) as first:
            first.set_policy("server_read", "session")
            first.registry.access.require("server_read")
        with self.assertRaises(ValueError):
            first.registry.access.require("server_read")
        with open_core(self.profile) as second:
            with self.assertRaises(ValueError):
                second.registry.access.require("server_read")
            second.set_policy("server_read", "always")
        with open_core(self.profile) as third:
            third.registry.access.require("server_read")
            with open_core(self.root / "other") as other:
                with self.assertRaises(ValueError):
                    other.registry.access.require("server_read")
            third.set_policy("server_read", "denied")
        with open_core(self.profile) as fourth:
            with self.assertRaises(ValueError):
                fourth.registry.access.require("server_read")

    def test_mixed_policy_cannot_transfer_a_grant_or_rewrite_evidence(self):
        with open_core(self.profile):
            pass
        other = self.root / "other"
        with open_core(other) as core:
            core.set_policy("server_read", "always")
        modules = self.profile / "access-policy.modules.json"
        saved = (other / modules.name).read_bytes()
        modules.touch(mode=0o600)
        modules.write_bytes(saved)
        self.rejected()
        self.assertEqual(modules.read_bytes(), saved)

    def test_corrupt_missing_or_foreign_files_are_not_reinitialized(self):
        with open_core(self.profile):
            pass
        modules = self.profile / "access-policy.modules.json"
        for target, content in ((self.database, b""), (self.database, b"private-test-value"),
                                (self.database, None), (self.policy, None), (self.policy, b"{}"),
                                (self.policy, b'{"allowed":["read"]}'), (self.policy, b"private-test-value"),
                                (modules, b"private-test-value")):
            with self.subTest(target=target, content=content):
                original = target.read_bytes() if target.exists() else None
                if content is None:
                    target.unlink()
                else:
                    target.touch(mode=0o600)
                    target.write_bytes(content)
                expected = {p: p.read_bytes() for p in (target, self.database, self.policy) if p.exists()}
                try:
                    self.rejected()
                    self.assertEqual(target.exists(), content is not None)
                    for file, data in expected.items():
                        self.assertEqual(file.read_bytes(), data)
                finally:
                    if original is None:
                        target.unlink()
                    else:
                        target.touch(mode=0o600)
                        target.write_bytes(original)

    def test_valid_core_without_server_identity_and_incompatible_headers(self):
        with open_core(self.profile):
            pass
        original = self.database.read_bytes()
        for statement in ("DELETE FROM local_preferences", "UPDATE local_preferences SET value='bad'",
                          "PRAGMA user_version=9999", "PRAGMA application_id=42", "DROP TABLE jobs"):
            with self.subTest(statement=statement):
                self.database.write_bytes(original)
                with closing(sql.connect(self.database)) as db, db:
                    db.execute(statement)
                before = self.database.read_bytes()
                self.rejected()
                self.assertEqual(self.database.read_bytes(), before)

    def test_unsafe_profiles_are_rejected_without_changing_target(self):
        with patch("os.geteuid", return_value=0), self.assertRaises(PermissionError):
            with open_core(self.profile):
                self.fail("root")
        self.assertFalse(self.profile.exists())
        self.profile.symlink_to(self.root)
        self.rejected()
        self.profile.unlink()
        self.profile.mkdir(mode=0o755)
        self.profile.chmod(0o755)
        self.rejected()
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o755)
        self.profile.chmod(0o700)
        with open_core(self.profile):
            pass
        other = self.root / "outside"
        self.database.rename(other)
        before = other.read_bytes()
        self.database.symlink_to(other)
        self.rejected()
        self.database.unlink()
        os.link(other, self.database)
        self.rejected()
        self.assertEqual(other.read_bytes(), before)

    def test_parent_chain_checked_before_creation(self):
        outer = self.root / "outer"
        inner = outer / "inner"
        inner.mkdir(parents=True, mode=0o700)
        for mode in (0o770, 0o707):
            with self.subTest(mode=mode):
                outer.chmod(mode)
                with self.assertRaises(PermissionError):
                    with open_core(inner / "new"):
                        self.fail("writable ancestor accepted")
                self.assertFalse((inner / "new").exists())
        outer.chmod(0o700)
        alias = self.root / "alias"
        alias.symlink_to(inner)
        with self.assertRaises((ValueError, OSError)):
            with open_core(alias / "new"):
                self.fail("symlink ancestor accepted")
        self.assertFalse((inner / "new").exists())

    def test_sticky_parent_still_requires_trusted_owner_and_private_files(self):
        parent = self.root / "shared"
        parent.mkdir()
        parent.chmod(0o1777)
        profile = parent / "private"
        lstat = Path.lstat

        def foreign_owner(path):
            info = lstat(path)
            if path == parent:
                return SimpleNamespace(st_uid=os.geteuid() + 1, st_mode=info.st_mode)
            return info

        with patch.object(Path, "lstat", foreign_owner), self.assertRaises(PermissionError):
            with open_core(profile):
                self.fail("foreign parent accepted")
        self.assertFalse(profile.exists())
        with open_core(profile):
            pass
        policy = profile / "access-policy.json"
        policy.chmod(0o640)
        with self.assertRaises(PermissionError):
            with open_core(profile):
                self.fail("shared policy accepted")
        self.assertEqual(policy.stat().st_mode & 0o777, 0o640)

    def test_replacement_after_lock_cannot_redirect_profile_writes(self):
        original = self.root / "locked"
        other = self.root / "other"
        other.mkdir(mode=0o700)
        lock = fcntl.flock

        def replace_path(fd, flags):
            lock(fd, flags)
            self.profile.rename(original)
            self.profile.symlink_to(other)

        with patch("fcntl.flock", replace_path), self.assertRaises(PermissionError):
            with open_core(self.profile):
                self.fail("replaced profile accepted")
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(list(original.iterdir()), [])

    def test_replacement_before_sqlite_open_does_not_escape_lock(self):
        from marvin.mcp.policy import PolicyFiles

        original = self.root / "locked"
        other = self.root / "other"
        other.mkdir(mode=0o700)
        save = PolicyFiles.save

        def replace_after_policy(policy, *args, **kwargs):
            result = save(policy, *args, **kwargs)
            self.profile.rename(original)
            self.profile.symlink_to(other)
            return result

        with patch.object(PolicyFiles, "save", replace_after_policy), open_core(self.profile) as core:
            self.assertTrue((original / "core.sqlite").is_file())
            self.assertEqual(list(other.iterdir()), [])
            with self.assertRaises(BlockingIOError):
                with open_core(original):
                    self.fail("lock was lost")
        with open_core(original) as reopened:
            self.assertEqual(reopened.device_id, core.device_id)

    def test_explicit_schemas_also_govern_staged_restore(self):
        schemas = {"sample": (1234, (("CREATE TABLE test(value TEXT)",),))}
        with closing(Store(self.root, "sample", schemas=schemas)) as store:
            copy = self.root / "copy"
            store.run(lambda db: db.execute("INSERT INTO test VALUES ('one')"))
            store.backup(copy)
            store.run(lambda db: db.execute("DELETE FROM test"))
            store.restore(copy)
            self.assertEqual(store.run(lambda db: db.execute("SELECT value FROM test").fetchone()[0]), "one")
