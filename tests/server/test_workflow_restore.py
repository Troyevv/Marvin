"""Offline handoff with real SQLite, registrations, provider admission and directory exchange."""

from contextlib import closing
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import pysqlite3 as sql

from marvin.core.storage import audit
from marvin.server import recovery
from marvin.server.n8n import history
from marvin.server.runtime import open_core
from test_n8n_registration import Fixture, attach, commit, request

INVOCATION = "19" * 16


class WorkflowRestore(Fixture):
    def setUp(self):
        super().setUp()
        with self.opened(True) as reg:
            self.device = self.core.device_id
            self.core.set_policy("server_read", "always")
            self.op = commit(reg, request())
        script = Path("packaging/server/deploy/backup.py").resolve()
        output = subprocess.check_output([sys.executable, "-I", str(script), str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        self.backup = Path(files["backup"])
        self.args = dict(mode="sqlite", device_id=self.device, sha256=files["sha256"])

    def stop(self, change=None):
        with self.opened() as reg:
            if change:
                change(reg)
            self.core.registry.core.run(audit, "server.handoff", INVOCATION + ":" + self.core.instance_id)

    def restore(self):
        with patch.object(recovery, "_wait_stop", return_value=INVOCATION):
            return recovery.recover(self.profile, self.backup, wait_stop=True, **self.args)

    def blocked(self):
        with open_core(self.profile) as core:
            with self.assertRaisesRegex(ValueError, "needs_review"):
                attach(core, self.peer.server_port)
        self.assertEqual(self.peer.posts, [])

    def test_live_handoff_reconciles_before_publish_without_reviving_grants(self):
        self.stop(lambda _: self.core.set_policy("server_read", "denied"))
        publish = recovery._publish

        def inspect(parent, candidate, *args):
            dbfile = self.root / candidate / "core.sqlite"
            with closing(sql.connect(dbfile.as_uri() + "?immutable=1", uri=True)) as db:
                self.assertEqual(history.head(db).operation_id, self.op.plan.operation_id)
                self.assertTrue(db.execute("SELECT 1 FROM audit WHERE event='catalogue.reconciled'").fetchone())
            publish(parent, candidate, *args)

        with patch.object(recovery, "_publish", inspect):
            self.restore()
        with open_core(self.profile) as core:
            self.assertFalse(core.registry.access.live["server_read"].value)
            self.assertTrue(attach(core, self.peer.server_port).book.snapshot.get("echo").enabled)

    def test_second_copy_of_current_database_is_not_an_older_backup(self):
        self.stop()
        script = Path("packaging/server/deploy/backup.py").resolve()
        output = subprocess.check_output([sys.executable, "-I", str(script), str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        self.backup = Path(files["backup"])
        self.args["sha256"] = files["sha256"]
        self.restore()
        self.blocked()

    def test_an_old_approval_cannot_repair_a_broken_confirmation_chain(self):
        self.stop()
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            db.execute("UPDATE operations SET decision_hash=NULL WHERE id=?", (self.op.plan.operation_id,))
            db.commit()
        self.restore()
        self.blocked()

    def test_no_witness_never_opens_a_matching_pair(self):
        self.stop()
        recovery.recover(self.profile, self.backup, **self.args)
        self.blocked()

    def test_newer_removal_not_resurrected(self):
        def remove(reg):
            commit(reg, request("disable", 1, 1, "off"))
            self.graphs["wf1"].update(active=False, activeVersionId=None)
            self.assertEqual(commit(reg, request("remove", 2, 1, "gone")).state, "succeeded")
        self.stop(remove)
        self.restore()
        self.blocked()

    def test_prior_restore_hold_cannot_be_laundered(self):
        recovery.recover(self.profile, self.backup, **self.args)
        with open_core(self.profile) as core:
            core.registry.core.run(audit, "server.handoff", INVOCATION + ":" + core.instance_id)
        self.restore()
        self.blocked()

    def test_different_instance_cannot_publish(self):
        self.stop()
        with open_core(self.profile):
            pass
        with patch.object(recovery, "_publish") as publish, self.assertRaisesRegex(ValueError, "needs_review"):
            self.restore()
        publish.assert_not_called()

    def test_missing_companion_does_not_prevent_core_recovery(self):
        self.stop()
        self.backup.with_name("workflows.json").unlink()
        self.restore()
        self.blocked()

    def test_clean_sqlite_is_not_evidence_of_unbroken_history(self):
        self.stop()
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            db.execute("UPDATE audit SET at='replaced' WHERE id=1")
            db.commit()
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.restore()
        self.blocked()

    def test_unresolved_dispatch_stays_closed(self):
        self.stop(lambda reg: reg.ops.core.run(history.record, "attempt", reg.book.snapshot.get("echo").manifest,
                                               "dispatch"))
        self.restore()
        self.blocked()

    def test_pending_owner_decision_stays_closed(self):
        self.stop(lambda reg: reg.prepare(request("disable", 1, 1, "off"), "operator"))
        self.restore()
        self.blocked()

    def test_denied_reconcile_keeps_hold(self):
        self.stop()
        with patch.object(history, "reconcile", side_effect=ValueError("needs_review")) as check:
            self.restore()
        check.assert_called_once()
        self.blocked()

    def test_bad_source_file_even_with_same_sqlite_head(self):
        self.stop()
        (self.profile / "workflows.json").write_bytes(b"{}")
        self.restore()
        self.blocked()

    def test_replaced_operation_result_is_not_accepted(self):
        self.stop()
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            db.execute("UPDATE jobs SET result='{}' WHERE id=?", (self.op.task_id,))
            db.commit()
        self.restore()
        self.blocked()

    def test_mode_full_cannot_use_live_handoff(self):
        self.args["mode"] = "full"
        with self.assertRaisesRegex(ValueError, "sqlite"):
            self.restore()


class HandoffTests(unittest.TestCase):
    def test_restart_or_failed_stop_is_not_a_handoff(self):
        active = {"ActiveState": "active", "InvocationID": INVOCATION}
        for last in ({"ActiveState": "inactive", "Result": "timeout"},
                     dict(active, InvocationID="22"*16), {"ActiveState": "failed"}):
            with (self.subTest(last=last), patch.object(recovery, "_unit", side_effect=[active, last]),
                  patch.object(recovery.time, "sleep"), self.assertRaises(ValueError)):
                recovery._wait_stop()
