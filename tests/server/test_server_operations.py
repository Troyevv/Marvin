"""Operations and Jobs in the installed headless distribution."""

import asyncio
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from marvin.core.operations import canonical, sha
from marvin.server.operations import OwnerDecision, ServerPlan
from marvin.server.runtime import open_core


GRANTS = ("server_operations", "server_service_change")


def decision(receipt, allow=True, **changes):
    values = receipt.model_dump(include=set(OwnerDecision.model_fields))
    return OwnerDecision(**(values | changes), allow=allow)


def events(ops, oid):
    return [r["event"] for r in ops.history(0, 1000)["items"] if r["object_id"] == oid]


class ServerOperationsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = self.enterContext(open_core(self.root / "profile"))
        self.ops = self.core.operations
        self.jobs = self.core.jobs
        for grant in GRANTS:
            self.core.set_policy(grant, "session")

    def approve(self, key):
        receipt = self.ops.prepare(key, "active")
        self.ops.decide(decision(receipt))
        return self.ops.receipt(receipt.operation_id)

    def test_exact_plan_receipt_and_owner_binding(self):
        r = self.ops.prepare("private-key", "paused")
        plan = self.ops.get(r.operation_id).plan
        self.assertIsInstance(plan, ServerPlan)
        self.assertEqual((plan.version, plan.grants, plan.steps[0].after), (1, GRANTS, "paused"))
        self.assertEqual(sha(canonical(plan.model_dump(mode="json"))), r.digest)
        self.assertEqual(r.device_id, self.core.device_id)
        self.assertEqual(r.instance_id, self.core.instance_id)
        self.assertEqual(r.profile, sha(str((self.root / "profile").resolve())))
        for hidden in ("private-key", "paused", "steps"):
            self.assertNotIn(hidden, r.model_dump_json())
        for wrong in ({"version": 2}, {"action": "start"}, {"grants": GRANTS[:1]},
                      {"steps": ()}, {"shell": "invalid"}):
            with self.assertRaises(ValueError):
                ServerPlan.model_validate(plan.model_dump() | wrong)
        with self.assertRaises(ValueError):
            decision(r, allow="true")
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.ops.prepare("private-key", "active")
        second = self.ops.prepare("other", "active")
        with open_core(self.root / "other") as other:
            with self.assertRaises(ValueError):
                other.operations.decide(decision(r))
            for changes in (dict(device_id=other.device_id), dict(instance_id=other.instance_id),
                            dict(profile=other.operations.profile), dict(digest="0" * 64),
                            dict(operation_id=second.operation_id), dict(expires=r.expires + 1),
                            dict(policy_epoch=r.policy_epoch + 1)):
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "conflict"):
                    self.ops.decide(decision(r, **changes))
        self.assertEqual(self.jobs.recent(), [])
        self.ops.decide(decision(r, False))
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.ops.decide(decision(r))
        self.assertEqual(events(self.ops, r.operation_id),
                         ["operation.prepared", "operation.denied", "operation.cancelled"])

    def test_concurrent_retries_approve_and_execute_once(self):
        def approve(r):
            try:
                self.ops.decide(decision(r))
            except ValueError as exc:
                return str(exc)
            return "ok"

        with ThreadPoolExecutor(6) as pool:
            receipts = list(pool.map(lambda _: self.ops.prepare("same", "active"), range(12)))
            r = receipts[0]
            self.assertTrue(all(x == r for x in receipts))
            self.assertCountEqual(pool.map(approve, receipts), ["ok"] + ["conflict"] * 11)
            task = self.ops.receipt(r.operation_id).task_id
            with patch.object(self.ops.provider, "simulate", return_value="active") as simulate:
                list(pool.map(self.ops.execute, [task] * 12))
                simulate.assert_called_once()
        self.assertEqual(len(self.jobs.recent()), 1)
        self.assertEqual(self.jobs.get(task)["checkpoint"], 1)
        self.assertEqual(self.ops.prepare("same", "active").state, "succeeded")
        self.assertEqual(events(self.ops, r.operation_id), [
            "operation.prepared", "operation.approved", "operation.running",
            "step.0.intent", "step.0.applied", "operation.succeeded",
        ])

    def test_expiry_before_decision_and_before_execution(self):
        waiting = self.ops.prepare("waiting", "active")
        queued = self.approve("queued")
        with patch("marvin.core.operations.time.time", return_value=queued.expires), \
                patch.object(self.ops.provider, "simulate") as simulate:
            with self.assertRaises(ValueError):
                self.ops.decide(decision(waiting))
            self.ops.execute(queued.task_id)
            simulate.assert_not_called()
        for r in (waiting, queued):
            self.assertEqual(self.ops.get(r.operation_id).state, "expired")
            self.assertEqual(events(self.ops, r.operation_id)[-1], "operation.expired")

    def test_each_permission_required_continuously(self):
        for grant in GRANTS:
            r = self.ops.prepare(grant, "active")
            self.core.set_policy(grant, "denied")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.ops.prepare("blocked", "paused")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.ops.receipt(r.operation_id)
            self.core.set_policy(grant, "session")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.ops.decide(decision(r))
        r = self.approve("unrelated")
        self.core.set_policy("server_read", "session")
        self.ops.execute(r.task_id)
        self.assertEqual(self.jobs.get(r.task_id)["state"], "succeeded")

    def test_cancel_or_revoke_after_intent_before_dispatch(self):
        apply = self.ops.provider.apply
        for action in (*GRANTS, "cancel", "expiry"):
            r = self.approve(action)
            ready, resume = Event(), Event()

            def pause(*args):
                ready.set()
                if not resume.wait(5):
                    raise AssertionError("policy change blocked by dispatch")
                return apply(*args)

            with self.subTest(action=action), ThreadPoolExecutor(1) as pool, \
                    patch.object(self.ops.provider, "apply", pause), \
                    patch.object(self.ops.provider, "simulate") as simulate:
                running = pool.submit(self.ops.execute, r.task_id)
                self.assertTrue(ready.wait(5))
                self.assertEqual(self.ops.get(r.operation_id).steps, ["intent"])
                if action == "cancel":
                    self.jobs.cancel(r.task_id)
                elif action in GRANTS:
                    self.core.set_policy(action, "denied")
                    self.core.set_policy(action, "session")
                with patch("marvin.core.operations.time.time",
                           return_value=r.expires if action == "expiry" else r.expires - 1):
                    resume.set()
                    running.result(5)
                simulate.assert_not_called()
                op = self.ops.get(r.operation_id)
                self.assertEqual(op.steps, ["not_applied"])
                self.assertEqual(op.error, {"cancel": "cancelled", "expiry": "expired_plan"}.get(
                    action, "permission_denied"))

    def test_cancel_before_claim_and_uncertain_response_after_dispatch(self):
        r = self.approve("queued")
        self.jobs.cancel(r.task_id)
        self.ops.execute(r.task_id)
        self.assertEqual(self.jobs.get(r.task_id)["state"], "cancelled")
        self.assertEqual(self.ops.get(r.operation_id).steps, ["pending"])
        r = self.approve("lost")

        def lost(step):
            self.jobs.cancel(r.task_id)
            raise ValueError("cancelled")

        with patch.object(self.ops.provider, "simulate", side_effect=lost) as simulate:
            self.ops.execute(r.task_id)
            self.ops.execute(r.task_id)
            simulate.assert_called_once()
        self.assertEqual(self.ops.receipt(r.operation_id).state, "needs_review")
        self.assertEqual(self.jobs.get(r.task_id)["state"], "interrupted")
        self.assertEqual(events(self.ops, r.operation_id)[-2:],
                         ["operation.stop_requested", "operation.needs_review"])

    def test_stale_job_or_decision_cannot_dispatch(self):
        for column, value in (("operations.decision_hash", "0" * 64), ("operations.epoch", 0),
                              ("jobs.owner", "other"), ("jobs.params", "other"),
                              ("jobs.state", "interrupted"), ("jobs.checkpoint", 1)):
            with self.subTest(column=column), patch.object(self.ops.provider, "simulate") as simulate:
                r = self.approve(column)
                table, field = column.split(".")
                identifier = r.task_id if table == "jobs" else r.operation_id
                self.core.registry.core.run(lambda db: db.execute(
                    f"UPDATE {table} SET {field}=? WHERE id=?", (value, identifier)))
                self.ops.execute(r.task_id)
                simulate.assert_not_called()
                self.assertNotEqual(self.ops.get(r.operation_id).state, "succeeded")

    def test_wrong_observation_is_not_success(self):
        r = self.approve("wrong")
        with patch.object(self.ops.provider, "simulate", return_value="paused"):
            self.ops.execute(r.task_id)
        self.assertEqual(self.ops.receipt(r.operation_id).state, "needs_review")
        self.assertEqual(self.jobs.get(r.task_id)["checkpoint"], 0)

    def test_worker_wakes_on_cross_thread_decision(self):
        async def run():
            await self.jobs.start()
            try:
                for key in ("first", "next"):
                    r = self.ops.prepare(key, "active")
                    await asyncio.to_thread(self.ops.decide, decision(r))
                    async with asyncio.timeout(5):
                        while self.ops.receipt(r.operation_id).state != "succeeded":
                            await asyncio.sleep(0.01)
            finally:
                await self.jobs.stop()

        asyncio.run(run())


# Kill the interpreter without closing SQLite or running any finally blocks.
CRASH = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from marvin.core.operations import audit
from marvin.server.operations import OwnerDecision
from marvin.server.runtime import open_core

def stop(point):
    if point == sys.argv[2]:
        os._exit(73)

def interrupted(db, event, oid):
    audit(db, event, oid)
    stop("uncommitted_" + event)

with open_core(Path(sys.argv[1])) as core:
    ops = core.operations
    for grant in ("server_operations", "server_service_change"):
        core.set_policy(grant, "always")
    r = ops.prepare("same", "active")
    d = OwnerDecision(**ops.get(r.operation_id).binding(), allow=True)
    print(d.model_dump_json(), flush=True)
    stop("prepared")
    with patch("marvin.core.operations.audit", interrupted):
        ops.decide(d)
        stop("queued")
        job = core.registry.core.run(core.jobs.claim)
        stop("claimed")
        def simulate(step):
            stop("intent")
            print("simulated", flush=True)
            return step.after
        ops.provider.simulate = simulate
        ops.execute(job[0])
        stop("finished")
"""


class CrashTests(unittest.TestCase):
    def test_restored_approved_snapshot_cannot_repeat_completed_step(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = root / "server"
        with open_core(profile) as core:
            for grant in GRANTS:
                core.set_policy(grant, "always")
            r = core.operations.prepare("snapshot", "active")
            core.operations.decide(decision(r))
            task = core.operations.receipt(r.operation_id).task_id
            core.registry.core.backup(root / "approved.sqlite")
            core.operations.execute(task)
            self.assertEqual(core.jobs.get(task)["state"], "succeeded")
        # Even with identical device, profile path, permanent grants and digest.
        (root / "approved.sqlite").replace(profile / "core.sqlite")
        with open_core(profile) as restored:
            ops = restored.operations
            self.assertEqual(restored.device_id, r.device_id)
            self.assertEqual(ops.profile, r.profile)
            self.assertNotEqual(restored.instance_id, r.instance_id)
            with self.assertRaises(ValueError):
                ops.decide(decision(r))
            with patch.object(ops.provider, "simulate") as simulate:
                ops.execute(task)
                simulate.assert_not_called()
            self.assertEqual(ops.receipt(r.operation_id).state, "needs_review")
            self.assertEqual(restored.jobs.get(task)["state"], "interrupted")

    def test_queue_and_audit_at_each_crash_boundary(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for point, step in (
            ("prepared", "pending"), ("uncommitted_operation.approved", "pending"),
            ("queued", "pending"), ("claimed", "pending"),
            ("uncommitted_step.0.intent", "pending"), ("intent", "observed_unknown"),
            ("uncommitted_step.0.applied", "observed_unknown"),
            ("uncommitted_operation.succeeded", "applied"), ("finished", "applied"),
        ):
            with self.subTest(point=point):
                profile = root / point
                child = subprocess.run([sys.executable, "-I", "-c", CRASH, str(profile), point],
                                       capture_output=True, text=True, timeout=10)
                self.assertEqual(child.returncode, 73, child.stderr)
                lines = child.stdout.splitlines()
                d = OwnerDecision.model_validate_json(lines[0])
                self.assertEqual(lines[1:], ["simulated"] if point in (
                    "uncommitted_step.0.applied", "uncommitted_operation.succeeded", "finished") else [])
                # Keep an extra descriptor open so job ownership cannot rely on its number.
                with (profile / "core.sqlite").open("rb"), open_core(profile) as core:
                    ops = core.operations
                    self.assertNotEqual(core.instance_id, d.instance_id)
                    self.assertEqual(core.device_id, d.device_id)
                    with patch.object(ops.provider, "simulate") as simulate:
                        op = ops.get(d.operation_id)
                        self.assertEqual(op.steps, [step])
                        self.assertEqual(op.state, "succeeded" if point == "finished" else "needs_review")
                        self.assertEqual(ops.prepare("same", "active").operation_id, d.operation_id)
                        with self.assertRaises(ValueError):
                            ops.decide(d)
                        log = events(ops, d.operation_id)
                        self.assertEqual(log[-1], "operation." + op.state)
                        self.assertEqual(log.count("step.0.intent"), int(step != "pending"))
                        self.assertEqual(log.count("step.0.applied"), int(step == "applied"))
                        self.assertEqual(log.count("operation.approved"), int(op.task_id is not None))
                        if point in ("prepared", "uncommitted_operation.approved"):
                            self.assertIsNone(op.task_id)
                            self.assertEqual(core.jobs.recent(), [])
                        else:
                            job = core.jobs.get(op.task_id)
                            self.assertEqual(job["state"], "succeeded" if point == "finished" else "interrupted")
                            self.assertEqual(job["checkpoint"], int(step == "applied"))
                            ops.execute(op.task_id)
                        self.assertIsNone(core.registry.core.run(core.jobs.claim))
                        simulate.assert_not_called()
                with open_core(profile) as again:
                    self.assertEqual(events(again.operations, d.operation_id), log)
