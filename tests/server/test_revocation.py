"""Crash boundaries of local policy changes on the installed Linux wheel."""

import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pysqlite3 as sql

from marvin.server.runtime import open_core


SERVICE = "server_service_change"
CHANGE = "server_config_change"
OTHER = "server_workflow_read"


class RevocationTests(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server"
        self.modules = self.profile / "access-policy.modules.json"

    def crash(self, action, fault):
        # Exit inside the policy writer or immediately after the failed call.
        # No context-manager cleanup, retry or normal SQLite close in the child.
        result = subprocess.run([sys.executable, "-I", "-c", """
import os, sys
from pathlib import Path
from unittest.mock import patch
from marvin.server.runtime import open_core
from marvin.mcp import policy

profile, action, fault = sys.argv[1:]
grant = 'server_service_change'
with open_core(Path(profile)) as core:
    access = core.registry.access
    core.set_policy('server_workflow_read', 'always')
    core.set_policy('server_config_change', 'always')
    if action != 'always':
        core.set_policy(grant, 'always')
        access.require(grant)
    if fault == 'after_commit':
        with patch.object(core._journal, 'record', side_effect=lambda: os._exit(71)):
            core.set_policy(grant, 'denied')
        raise AssertionError("journal not reached")
    write = policy.atomic_write

    def interrupt(path, data):
        if fault == 'before_write':
            os._exit(71)
        if fault == 'after_replace':
            write(path, data)
            os._exit(71)
        raise OSError(28, 'ENOSPC')

    with patch.object(policy, 'atomic_write', interrupt):
        try:
            if action == 'owner':
                core.revoke_policy('linux')
            else:
                core.set_policy(grant, action)
        except OSError as error:
            assert fault == 'write_error' and error.errno == 28
            assert not access.live[grant].value
            os._exit(71)
""", self.profile, action, fault], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 71, result.stderr)

    def events(self):
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            return db.execute("SELECT event, object_id FROM audit WHERE event LIKE 'policy.%' ORDER BY id").fetchall()

    def assert_closed_after_restart(self, owner=False):
        old = json.loads(self.modules.read_bytes())["grant_ids"]
        for _ in range(2):
            with open_core(self.profile) as core:
                access = core.registry.access
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    access.require(SERVICE)
                self.assertEqual(access.grant_identity(OTHER), old[OTHER])
                if owner:
                    with self.assertRaisesRegex(ValueError, "permission_denied"):
                        access.require(CHANGE)
                else:
                    self.assertEqual(access.grant_identity(CHANGE), old[CHANGE])
        self.assertNotIn(SERVICE, json.loads(self.modules.read_bytes())["allowed"])

    def test_failed_revoke_then_process_crash_cannot_restore_old_grant(self):
        self.crash("denied", "write_error")
        old = json.loads(self.modules.read_bytes())["grant_ids"][SERVICE]
        self.assertNotIn(("policy.denied", SERVICE), self.events())
        self.assert_closed_after_restart()
        self.assertEqual(self.events().count(("policy.recovered", SERVICE)), 1)
        with open_core(self.profile) as core:
            core.set_policy(SERVICE, "always")
            self.assertNotEqual(core.registry.access.grant_identity(SERVICE), old)

    def test_crash_before_write_and_after_replace(self):
        for action, fault in (("denied", "before_write"), ("denied", "after_replace"),
                              ("session", "write_error"), ("owner", "write_error"),
                              ("always", "after_replace")):
            with self.subTest(action=action, fault=fault):
                self.profile = self.profile.parent / (action + fault)
                self.modules = self.profile / "access-policy.modules.json"
                self.crash(action, fault)
                success = ("policy.revoked", "linux") if action == "owner" else ("policy." + action, SERVICE)
                self.assertNotIn(success, self.events())
                self.assert_closed_after_restart(owner=action == "owner")
                self.assertNotIn(success, self.events())
                self.assertIn(("policy.recovered", SERVICE), self.events())

    def test_crash_after_commit_before_journal_keeps_completed_revocation(self):
        self.crash("denied", "after_commit")
        self.assertNotIn(SERVICE, json.loads(self.modules.read_bytes())["allowed"])
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            self.assertEqual(db.execute(
                "SELECT enabled FROM observed_grants WHERE grant_name=?", (SERVICE,)).fetchone(), (1,))
        self.assert_closed_after_restart()
        self.assertEqual(self.events().count(("policy.denied", SERVICE)), 1)
        self.assertNotIn(("policy.recovered", SERVICE), self.events())

    def test_failed_repair_blocks_start_until_durable(self):
        self.crash("denied", "write_error")
        with patch("marvin.mcp.policy.atomic_write", side_effect=OSError), self.assertRaises(OSError):
            with open_core(self.profile):
                self.fail("restored stale grant")
        self.assertNotIn(("policy.recovered", SERVICE), self.events())
        self.assert_closed_after_restart()

    def test_directory_sync_failure_cannot_confirm_revoke(self):
        with open_core(self.profile) as core:
            core.set_policy(SERVICE, "always")
            with patch("os.fsync", side_effect=[None, OSError]), self.assertRaises(OSError):
                core.set_policy(SERVICE, "denied")
            self.assertNotIn(("policy.denied", SERVICE), self.events())
            with self.assertRaises(ValueError):
                core.registry.access.require(SERVICE)
        with open_core(self.profile) as core:
            with self.assertRaises(ValueError):
                core.registry.access.require(SERVICE)
        self.assertIn(("policy.recovered", SERVICE), self.events())

    def test_sqlite_failure_before_intent_still_removes_file_grant(self):
        with open_core(self.profile) as core:
            core.set_policy(SERVICE, "always")
            core.registry.core.run(lambda db: db.execute("PRAGMA query_only=ON"))
            try:
                with self.assertRaises(sql.Error):
                    core.set_policy(SERVICE, "denied")
                with self.assertRaises(ValueError):
                    core.registry.access.require(SERVICE)
            finally:
                core.registry.core.run(lambda db: db.execute("PRAGMA query_only=OFF"))
        self.assertNotIn(("policy.denied", SERVICE), self.events())
        with open_core(self.profile) as core:
            with self.assertRaises(ValueError):
                core.registry.access.require(SERVICE)

    def test_final_audit_failure_rolls_back_marker_removal(self):
        with open_core(self.profile) as core:
            core.set_policy(SERVICE, "always")
            core.registry.core.run(lambda db: db.execute("""
                CREATE TEMP TRIGGER fail_audit BEFORE INSERT ON audit
                WHEN NEW.event='policy.denied'
                BEGIN SELECT RAISE(ABORT, 'injected audit error'); END
            """))
            with self.assertRaises(sql.Error):
                core.set_policy(SERVICE, "denied")
            with self.assertRaises(ValueError):
                core.registry.access.require(SERVICE)
        self.assertNotIn(("policy.denied", SERVICE), self.events())
        with open_core(self.profile) as core:
            with self.assertRaises(ValueError):
                core.registry.access.require(SERVICE)
        self.assertIn(("policy.recovered", SERVICE), self.events())
