"""Offline recovery through the installed Linux wheel. All data is synthetic."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pysqlite3 as sql

from marvin.server import recovery
from marvin.server.operations import OwnerDecision
from marvin.server.runtime import CATALOG, RECOVERY_PREFIX, begin_change, open_core, server_policy

CHANGE = "server_service_change"
READ = "server_read"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(profile):
    return {p.name: digest(p) for p in profile.iterdir()}


def enabled(core):
    return {name for name, flag in core.registry.access.live.items() if flag.value}


def history(path):
    with closing(sql.connect(path.as_uri() + "?immutable=1", uri=True)) as db:
        return db.execute("SELECT * FROM audit ORDER BY id").fetchall()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.seed()

    def seed(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "Сервер 1"
        self.database = self.profile / "core.sqlite"
        self.backup = self.root / "snapshot.sqlite"
        self.extension = self.profile / "access-policy.modules.json"
        with open_core(self.profile) as core:
            self.device = core.device_id
            core.set_policy(CHANGE, "always")
            core.set_policy("server_operations", "always")
            op = core.operations.prepare("approved", "active")
            self.decision = OwnerDecision(**core.operations.get(op.operation_id).binding(), allow=True)
            core.operations.decide(self.decision)
            self.task = core.operations.receipt(op.operation_id).task_id
            self.waiting = core.operations.prepare("waiting", "paused").operation_id
            self.verify = core.jobs.submit("verify_storage", "verify")
            core.registry.core.backup(self.backup)
            self.old_policy = self.extension.read_bytes()
            core.revoke_policy("linux")
            core.set_policy("server_operations", "session")
            core.set_policy(READ, "always")
            self.identity = core.registry.access.grant_identity(READ)
        self.sha = digest(self.backup)
        self.key = self.profile / "mcp-route.key"
        self.key.write_bytes(os.urandom(32).hex().encode())
        self.key.chmod(0o600)

    def restore(self, mode="sqlite", **changes):
        args = dict(profile=self.profile, backup=self.backup, mode=mode, device_id=self.device, sha256=self.sha)
        return recovery.recover(**(args | changes))

    def check_restored(self, mode):
        for _ in range(2):
            with open_core(self.profile) as core:
                self.assertEqual(core.device_id, self.device)
                self.assertEqual(enabled(core), {READ} if mode == "sqlite" else set())
                if mode == "sqlite":
                    self.assertEqual(core.registry.access.grant_identity(READ), self.identity)
                else:
                    self.assertFalse(any(g.value for g in core.registry.access.permanent.values()))
                    self.assertFalse(self.key.exists())
                self.assertEqual(core.operations.get(self.waiting).state, "needs_review")
                self.assertEqual(core.operations.get(self.decision.operation_id).state, "needs_review")
                for job in (self.task, self.verify):
                    self.assertEqual(core.jobs.get(job)["state"], "interrupted")
                self.assertIsNone(core.registry.core.run(core.jobs.claim))
                self.assertIsNone(core.registry.core.run(lambda db: db.execute(
                    "SELECT decision_hash FROM operations WHERE task_id=?", (self.task,)).fetchone()[0]))
                for grant in (CHANGE, "server_operations"):
                    core.set_policy(grant, "session")
                with self.assertRaises(ValueError):
                    core.operations.decide(self.decision)
                with patch.object(core.operations.provider, "simulate") as effect:
                    core.operations.execute(self.task)
                    effect.assert_not_called()
        self.assertEqual(digest(self.backup), self.sha)

    def test_sqlite_preserves_only_current_policy_and_separates_newer_audit(self):
        before, later = files(self.profile), history(self.database)
        archived = self.restore()
        self.assertEqual(archived.stat().st_mode & 0o777, 0o700)
        self.assertEqual(files(archived), before)
        self.assertEqual(digest(self.key), before[self.key.name])
        self.assertEqual(history(archived / "core.sqlite"), later)
        restored = history(self.database)
        self.assertNotIn("policy.revoked", [r[2] for r in restored])
        self.assertIn(("recovery.sqlite", self.sha), [r[2:] for r in restored])
        self.assertEqual(restored[:len(history(self.backup))], history(self.backup))
        with self.assertRaises(PermissionError), open_core(archived):
            self.fail()
        self.restore()
        self.check_restored("sqlite")

    def test_full_closes_all_grants_and_invalidates_intent_and_running_jobs(self):
        with open_core(self.profile) as core:
            core.registry.access.module("gaming", True)
            for grant in CATALOG.owners:
                core.set_policy(grant, "always")
            op = core.operations.prepare("running", "paused")
            core.operations.decide(OwnerDecision(**core.operations.get(op.operation_id).binding(), allow=True))

            def snapshot(*_):
                core.registry.core.backup(self.backup)

            with patch.object(core.operations.provider, "simulate", side_effect=snapshot):
                core.operations.execute(core.operations.receipt(op.operation_id).task_id)
        self.sha = digest(self.backup)
        before = files(self.profile)
        archived = self.restore("full")
        self.assertEqual(files(archived), before)
        with open_core(self.profile) as core:
            self.assertEqual(enabled(core), set())
            self.assertEqual(core.operations.get(op.operation_id).steps, ["observed_unknown"])
            self.assertEqual(core.operations.get(op.operation_id).state, "needs_review")
            self.assertIsNone(core.registry.core.run(core.jobs.claim))
        self.check_restored("full")

    def test_missing_or_broken_current_database_requires_explicit_full(self):
        self.database.unlink()
        for content in (None, b"damaged"):
            if content:
                self.database.touch(mode=0o600)
                self.database.write_bytes(content)
            before = files(self.profile)
            with self.assertRaises((sql.Error, ValueError)):
                self.restore()
            self.assertEqual(files(self.profile), before)
        self.extension.write_bytes(b"damaged")
        before = files(self.profile)
        self.assertEqual(files(self.restore("full")), before)
        self.check_restored("full")

    def test_stale_revoked_extension_or_invalid_policy_cannot_authorize_sqlite(self):
        for value in (self.old_policy, b"broken"):
            self.extension.write_bytes(value)
            before = files(self.profile)
            with self.assertRaises(ValueError):
                self.restore()
            self.assertEqual(before, files(self.profile))
        self.restore("full")
        self.check_restored("full")

    def test_unfinished_revoke_in_live_wal_blocks_sqlite_only(self):
        child = subprocess.run([sys.executable, "-I", "-c", """
import os, sys
from pathlib import Path
from unittest.mock import patch
from marvin.server.runtime import open_core
with open_core(Path(sys.argv[1])) as core:
    with patch('marvin.mcp.policy.atomic_write', side_effect=lambda *_: os._exit(73)):
        core.set_policy('server_read', 'denied')
""", self.profile], timeout=10, capture_output=True)
        self.assertEqual(child.returncode, 73)
        self.assertIn(READ, server_policy(self.profile / "access-policy.json").allowed)
        wal = self.profile / "core.sqlite-wal"
        prior = digest(wal)
        with self.assertRaisesRegex(ValueError, "Незавершённое"):
            self.restore()
        self.assertEqual(digest(wal), prior)
        old = self.restore("full")
        self.assertEqual(digest(old / wal.name), prior)
        self.check_restored("full")

    def test_pending_in_snapshot_does_not_undo_a_newer_grant(self):
        with open_core(self.profile) as core:
            core.registry.core.run(begin_change, {READ}, "denied")
            core.registry.core.backup(self.backup)
            core.set_policy(READ, "denied")
            core.set_policy(READ, "always")
            identity = core.registry.access.grant_identity(READ)
        self.assertNotEqual(identity, self.identity)
        self.restore(sha256=digest(self.backup))
        with open_core(self.profile) as core:
            self.assertEqual(enabled(core), {READ})
            self.assertEqual(core.registry.access.grant_identity(READ), identity)

    def test_busy_profile_and_wrong_device_in_either_direction(self):
        with open_core(self.profile), self.assertRaises(BlockingIOError):
            self.restore("full")
        before = files(self.profile)
        other = self.root / "foreign.sqlite"
        with open_core(self.root / "other") as core:
            core.registry.core.backup(other)
        for mode in ("full", "sqlite"):
            for device in (self.device, core.device_id):
                with self.assertRaises(ValueError):
                    self.restore(mode, backup=other, device_id=device, sha256=digest(other))
                self.assertEqual(files(self.profile), before)

    def test_damaged_snapshot_and_unsafe_sources_preserve_original(self):
        before = files(self.profile)
        link = self.root / "link"
        link.symlink_to(self.backup)
        with self.assertRaises(OSError):
            self.restore(backup=link)
        with self.assertRaises(ValueError):
            self.restore(backup=self.database, sha256=digest(self.database))
        self.backup.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.restore()
        self.backup.chmod(0o600)
        with self.assertRaises(ValueError):
            self.restore(sha256="0" * 64)
        with closing(sql.connect(str(self.backup))) as db:
            db.execute("DROP TABLE operations")
        with self.assertRaises(ValueError):
            self.restore("full", sha256=digest(self.backup))
        self.assertEqual(files(self.profile), before)

    def test_failed_write_and_unsupported_exchange_leave_original(self):
        before = files(self.profile)
        for name in ("_invalidate", "_publish", "os.fsync"):
            with patch("marvin.server.recovery." + name, side_effect=OSError), self.assertRaises(OSError):
                self.restore()
            self.assertEqual(before, files(self.profile))
            self.assertEqual(self.sha, digest(self.backup))

    def test_error_syncing_the_exchange_keeps_both_profiles_and_allows_retry(self):
        before = files(self.profile)
        publish, sync = recovery._publish, os.fsync
        published = False

        def exchange(*args):
            nonlocal published
            publish(*args)
            published = True

        def fail_after_exchange(fd):
            if published:
                raise OSError("sync failed")
            sync(fd)

        with patch.object(recovery, "_publish", exchange), patch("os.fsync", fail_after_exchange):
            with self.assertRaisesRegex(OSError, "sync failed"):
                self.restore("full")
        archive, = self.root.glob(RECOVERY_PREFIX + "*")
        self.assertEqual(files(archive), before)
        self.check_restored("full")
        self.restore("full")
        self.check_restored("full")

    def test_cli_explains_refusal_without_printing_untrusted_details(self):
        args = ["recovery", "--profile", str(self.profile), "--backup", str(self.backup),
                "--mode", "sqlite", "--sha256", self.sha, "--device-id", self.device, "--wait-stop"]
        for error, expected in ((None, "Нет активного экземпляра"),
                                (ValueError("untrusted-input"), "ValueError")):
            with (self.subTest(error=error), patch.object(sys, "argv", args),
                  patch.object(recovery, "_unit", return_value={}, side_effect=error),
                  patch("sys.stderr", new_callable=io.StringIO) as stream, self.assertRaises(SystemExit) as exit):
                recovery.main()
            self.assertEqual(exit.exception.code, 1)
            self.assertIn(expected, stream.getvalue())
            self.assertNotIn("untrusted-input", stream.getvalue())

    def test_cli_core_only_restore_warns_about_catalogue(self):
        args = ["recovery", "--profile", str(self.profile), "--backup", str(self.backup),
                "--mode", "sqlite", "--sha256", self.sha, "--device-id", self.device]
        with patch.object(sys, "argv", args), patch("sys.stdout", new_callable=io.StringIO) as stream:
            recovery.main()
        self.assertIn("needs_review", stream.getvalue())
        self.assertIn("без сверки", stream.getvalue())

    def test_full_cli_recovers_to_missing_directory_only_with_expected_identity(self):
        self.profile.rename(self.root / "saved")
        with self.assertRaises(FileNotFoundError):
            self.restore()
        self.assertFalse(self.profile.exists())
        args = [sys.executable, "-I", "-m", "marvin.server.recovery", "--mode", "full",
                "--backup", self.backup, "--profile", self.profile, "--sha256", self.sha, "--device-id"]
        bad = subprocess.run([*args, "invalid"], capture_output=True, timeout=10)
        self.assertEqual(bad.returncode, 1)
        self.assertFalse(self.profile.exists())
        subprocess.run([*args, self.device], capture_output=True, timeout=10, check=True)
        self.check_restored("full")

    def test_process_exit_at_recovery_boundaries_and_retry(self):
        for point in ("copy", "policy", "transaction", "journal", "verified", "before", "after", "synced"):
            with self.subTest(point=point):
                if point != "copy":
                    self.seed()
                mode = "sqlite" if point in ("policy", "journal", "before", "synced") else "full"
                original = files(self.profile)
                child = subprocess.run([sys.executable, "-I", "-c", CRASH, self.profile, self.backup,
                                        self.device, self.sha, mode, point], capture_output=True, timeout=10)
                self.assertEqual(child.returncode, 73, child.stderr)
                archive, = self.root.glob(RECOVERY_PREFIX + "*")
                with self.assertRaises(PermissionError), open_core(archive):
                    self.fail("A partial candidate or a preserved original must not start")
                published = point in ("after", "synced")
                self.assertEqual(files(archive if published else self.profile), original)
                if published:
                    self.check_restored(mode)
                else:
                    with open_core(self.profile) as core:
                        self.assertEqual(enabled(core), {READ})
                        self.assertFalse(any(r[2].startswith("recovery.") for r in history(self.database)))
                self.restore(mode)
                self.check_restored(mode)


# Stop in real child processes, without unwinding ExitStack or closing SQLite.
CRASH = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from marvin.server import recovery as r
from marvin.server.runtime import open_core
from marvin.mcp import policy

target, backup, device, sha, mode, point = sys.argv[1:]
target = Path(target)

def stop():
    try:
        with open_core(target):
            os._exit(74)
    except BlockingIOError:
        os._exit(73)

def intercept(obj, name):
    original = getattr(obj, name)
    def call(*args, **kwargs):
        if point == 'copy':
            args[1].write(args[0].read(1024))
            args[1].flush()
            stop()
        if point == 'before':
            stop()
        original(*args, **kwargs)
        if point == 'synced':
            os.fsync(args[0])
        stop()
    return patch.object(obj, name, call)

obj, name = {
    'copy': (r.shutil, 'copyfileobj'),
    'policy': (policy, 'atomic_write'),
    'transaction': (r, 'invalidate_restored_jobs'),
    'journal': (r.PermissionJournal, 'record'),
    'verified': (r, '_prepare'),
    'before': (r, '_publish'),
    'after': (r, '_publish'),
    'synced': (r, '_publish'),
}[point]
with intercept(obj, name):
    r.recover(target, Path(backup), mode=mode, device_id=device, sha256=sha)
"""
