"""Operation state machine with fault injection, plus explicitly opt-in real Windows probes."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from marvin.core.markers import MarkerRegistry
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess


class Markers:
    def __init__(self):
        self.values = {}
        self.after = lambda: None

    def read(self, scope, slot):
        return self.values.get((scope, slot))

    def apply(self, plan, step, digest, authorize):
        if self.read(plan.scope, step.slot) != step.before:
            raise ValueError("stale_target")
        authorize()
        self.values[plan.scope, step.slot] = step.after
        self.after()


class OperationTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.core = Store(Path(tmp), "core")
        self.addCleanup(self.core.close)
        self.access = LocalAccess()
        self.access.configure({"operations"})
        self.system = Store(Path(tmp), "system")
        self.addCleanup(self.system.close)
        self.markers = Markers()
        self.ops = Operations(
            self.core,
            self.system,
            lambda e: self.access.require("operations", e),
            self.markers,
        )
        self.epoch = self.access.require("operations")

    def plan(self, key="test", slots=("A", "B"), value=1):
        return self.ops.prepare(key, "user", list(slots), value, self.epoch)

    def approve(self, plan):
        self.ops.decide(plan.plan.operation_id, plan.digest, True)
        return self.ops.get(plan.plan.operation_id).task_id

    def test_imported_history_keeps_ids_without_inheriting_pending_authority(self):
        old = self.plan()
        imported = Operations(self.core, self.system, self.ops.check, self.markers,
                              imported_from=self.core.path.parent)
        # The copied database's active owner is now the installed profile.
        from marvin.core.operations import sha
        imported.profile = sha(str(self.core.path.parent / "installed"))
        self.assertEqual(imported.get(old.plan.operation_id).digest, old.digest)
        self.assertEqual(imported.page(0, 10)["items"][0].plan.operation_id, old.plan.operation_id)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            imported.decide(old.plan.operation_id, old.digest, True)
        self.assertIsNone(imported.get(old.plan.operation_id).task_id)

    def test_duplicate_approval_and_recovery_material(self):
        with ThreadPoolExecutor(4) as pool:
            plans = list(pool.map(lambda _: self.plan(), range(4)))
        p = plans[0]
        self.assertTrue(all(op == p for op in plans))
        self.assertIsNone(p.task_id)
        self.assertEqual(self.markers.values, {})
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plan(value=0)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.ops.decide(p.plan.operation_id, "0" * 64, True)
        task = self.approve(p)
        self.assertNotEqual(task, p.plan.operation_id)
        self.assertEqual(self.plan().task_id, task)
        self.ops.execute(task)
        self.ops.execute(task)
        self.assertEqual(
            self.ops.get(p.plan.operation_id).steps, ["applied", "applied"]
        )
        self.markers.values["user", "B"] = 0
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.ops.rollback(p.plan.operation_id, "undo", self.epoch)
        self.markers.values["user", "B"] = 1
        undo = self.ops.rollback(p.plan.operation_id, "undo", self.epoch)
        self.assertNotEqual(undo.digest, p.digest)
        self.ops.execute(self.approve(undo))
        self.assertIsNone(self.markers.read("user", "A"))
        self.assertEqual(
            self.ops.rollback(p.plan.operation_id, "undo", self.epoch).state,
            "succeeded",
        )

    def test_unverified_effect_requires_review_and_is_never_replayed(self):
        from marvin.core.initiative import review
        self.ops.review_observation = review
        for failure in ("mismatch", "unreadable"):
            with self.subTest(failure=failure):
                plan = self.plan(failure)
                task = self.approve(plan)
                after = None if failure == "mismatch" else ValueError("stale_target")
                with (
                    patch.object(self.markers, "read", side_effect=[None, after]),
                    patch.object(self.markers, "apply") as apply,
                ):
                    self.ops.execute(task)
                    self.ops.execute(task)
                    apply.assert_called_once()
                op = self.ops.get(plan.plan.operation_id)
                self.assertEqual(
                    (op.state, op.steps), ("needs_review", ["intent", "pending"])
                )
                self.assertEqual(self.ops.activity()[0]["verified"], 0)
                self.assertEqual(self.core.run(lambda db: db.execute("""SELECT count(*) FROM observation_outbox
                    WHERE json_extract(observation,'$.kind')='core.operation_needs_review'
                    AND json_extract(observation,'$.facts.operation_id')=?""", (plan.plan.operation_id,)).fetchone()[0]), 1)

    def test_stop_and_revoke_between_steps(self):
        for which in ("stop", "revoke"):
            with self.subTest(which=which):
                self.markers.values.clear()
                p = self.plan(which)
                self.markers.after = (
                    (lambda p=p: self.ops.cancel(p.plan.operation_id))
                    if which == "stop"
                    else (lambda: self.access.configure(set()))
                )
                self.ops.execute(self.approve(p))
                op = self.ops.get(p.plan.operation_id)
                self.assertEqual(op.state, "partially_succeeded")
                self.assertEqual(op.steps[0], "applied")
                self.assertIsNone(self.markers.read("user", "B"))
                self.assertEqual(
                    op.error, "cancelled" if which == "stop" else "permission_denied"
                )

    def test_expiry_is_visible_on_first_list(self):
        self.plan()
        with patch("marvin.core.operations.time.time", return_value=time.time() + 301):
            self.assertEqual(self.ops.page(0, 10)["items"][0].state, "expired")

    def test_expiry_and_tamper(self):
        p = self.plan()
        with patch("marvin.core.operations.time.time", return_value=time.time() + 301):
            with self.assertRaisesRegex(ValueError, "expired_plan"):
                self.approve(p)
            self.assertIsNone(self.ops.pending())
        self.assertEqual(self.ops.get(p.plan.operation_id).state, "expired")
        another = self.plan("new")
        task = self.approve(another)
        self.core.run(
            lambda db: db.execute(
                "UPDATE operations SET manifest=replace(manifest,'user_registry','machine_registry') WHERE task_id=?",
                (task,),
            )
        )
        self.ops.execute(task)
        self.assertEqual(self.markers.values, {})
        self.assertEqual(
            self.core.db.execute(
                "SELECT state FROM operations WHERE task_id=?", (task,)
            ).fetchone()[0],
            "failed",
        )

    def test_crash_on_either_side_of_effect(self):
        class Crash(BaseException):
            pass

        for phase in ("before", "after"):
            p = self.plan(phase, ("A",))
            task = self.approve(p)
            apply = self.markers.apply

            def interrupted(*args, phase=phase, apply=apply):
                if phase == "after":
                    apply(*args)
                raise Crash()

            with (
                patch.object(self.markers, "apply", side_effect=interrupted),
                self.assertRaises(Crash),
            ):
                self.ops.execute(task)
            self.ops.recover()
            op = self.ops.get(p.plan.operation_id)
            self.assertEqual(op.state, "needs_review")
            self.assertEqual(op.steps, ["observed_" + phase])
            self.ops.execute(task)
            self.assertEqual(self.ops.get(p.plan.operation_id), op)

    def test_crash_after_committed_step_preserves_checkpoint(self):
        p = self.plan()
        task = self.approve(p)
        read = self.markers.read

        def stop_before_second(scope, slot):
            if slot == "B":
                raise SystemExit()
            return read(scope, slot)

        with (
            patch.object(self.markers, "read", side_effect=stop_before_second),
            self.assertRaises(SystemExit),
        ):
            self.ops.execute(task)
        self.ops.recover()
        self.ops.execute(task)
        op = self.ops.get(p.plan.operation_id)
        self.assertEqual((op.state, op.steps), ("needs_review", ["applied", "pending"]))
        self.assertIsNone(read("user", "B"))

    def test_late_elevation_cannot_reuse_stopped_request(self):
        from marvin.core.elevation import wait_for_launch

        waiting, answer, closed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        class Handle:
            Close = staticmethod(closed.set)

        def launch():
            waiting.set()
            answer.wait(3)
            return Handle()

        def revoke():
            if waiting.wait(2):
                raise ValueError("cancelled")

        try:
            with self.assertRaisesRegex(ValueError, "cancelled"):
                wait_for_launch(launch, revoke)
            with self.assertRaisesRegex(ValueError, "busy"):
                wait_for_launch(launch, lambda: None)
        finally:
            answer.set()
        self.assertTrue(closed.wait(2))

    def test_recovery_storage_and_audit_required_before_effect(self):
        p = self.plan()
        task = self.approve(p)
        with patch.object(self.system, "run", side_effect=OSError("storage failure")):
            self.ops.execute(task)
        self.assertEqual(self.markers.values, {})
        self.assertEqual(self.ops.get(p.plan.operation_id).state, "needs_review")
        q = self.plan("second")
        task = self.approve(q)
        self.core.db.execute(
            "CREATE TRIGGER refuse_intent BEFORE INSERT ON audit WHEN NEW.event='step.0.intent' BEGIN SELECT RAISE(ABORT,'blocked'); END"
        )
        self.ops.execute(task)
        self.assertEqual(self.markers.values, {})
        self.assertEqual(self.ops.get(q.plan.operation_id).state, "needs_review")

    @unittest.skipUnless(
        os.name == "nt" and os.getenv("MARVIN_TEST_MACHINE_MARKER") == "1",
        "disposable Windows runner",
    )
    def test_uac_cancel_does_not_apply(self):
        from PySide6.QtCore import QCoreApplication
        from pywintypes import error
        from win32com.shell import shell

        app = QCoreApplication.instance() or QCoreApplication([])
        self.assertIsNotNone(app)
        self.ops.backend = MarkerRegistry()
        p = self.ops.prepare("deny-uac", "machine", ["A"], 1, self.epoch)
        with patch.object(
            shell,
            "ShellExecuteEx",
            side_effect=error(1223, "ShellExecuteEx", "cancelled"),
        ):
            self.ops.execute(self.approve(p))
        op = self.ops.get(p.plan.operation_id)
        self.assertEqual((op.state, op.error), ("failed", "permission_denied"))
        self.assertIsNone(self.ops.backend.read("machine", "A"))

    def test_approved_backup_cannot_replay(self):
        p = self.plan()
        task = self.approve(p)
        backup = self.core.path.parent / "backup.sqlite"
        self.core.backup(backup)
        self.ops.recover()
        self.assertEqual(self.ops.get(p.plan.operation_id).state, "needs_review")
        self.core.restore(backup)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.approve(p)
        self.ops.execute(task)
        self.assertEqual(self.markers.values, {})
        self.assertEqual(self.ops.get(p.plan.operation_id).state, "needs_review")

    @unittest.skipUnless(
        os.name == "nt" and os.getenv("MARVIN_TEST_MACHINE_MARKER") == "1",
        "disposable Windows runner",
    )
    def test_native_registry_and_helper(self):
        from PySide6.QtCore import QCoreApplication

        from marvin.core.elevation import installed_helper

        app = QCoreApplication.instance() or QCoreApplication([])
        self.assertIsNotNone(app)
        exe = installed_helper()
        self.assertEqual(subprocess.run([exe, "invalid"], check=False).returncode, 2)
        self.ops.backend = MarkerRegistry()
        for scope in ("user", "machine"):
            with self.subTest(scope=scope):
                self.assertIsNone(
                    self.ops.backend.read(scope, "A"),
                    "requires unused disposable acceptance value",
                )
                p = self.ops.prepare(scope, scope, ["A"], 1, self.epoch)
                self.ops.execute(self.approve(p))
                self.assertEqual(
                    self.ops.get(p.plan.operation_id).state,
                    "succeeded",
                    self.ops.get(p.plan.operation_id),
                )
                self.assertEqual(self.ops.backend.read(scope, "A"), 1)
                undo = self.ops.rollback(
                    p.plan.operation_id, "undo-" + scope, self.epoch
                )
                self.ops.execute(self.approve(undo))
                self.assertEqual(
                    self.ops.get(undo.plan.operation_id).state, "succeeded"
                )
                self.assertIsNone(self.ops.backend.read(scope, "A"))
