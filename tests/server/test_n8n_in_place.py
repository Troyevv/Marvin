"""A24. Exercise the registration writer and both sides of the production handoff."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from threading import Event
from unittest.mock import patch

from marvin.server.linux import protected
from marvin.server.n8n import registration, webhook
from marvin.server.n8n.execution import WorkflowError
from marvin.server.n8n.publication import deployment
from marvin.server.operations import OwnerDecision
from test_n8n_execution import CATALOG
from test_n8n_publication import wire
from test_n8n_registration import Fixture, approve, commit, request


class InPlaceTests(Fixture):
    def setUp(self):
        super().setUp()
        self.proof = self.enterContext(patch.object(protected, "deployment", return_value="a" * 64))
        exchange = webhook._exchange

        def loopback(port, *args):
            self.assertEqual(port, 5678)
            return exchange(self.peer.server_port, *args)

        for module in (registration, webhook):
            self.enterContext(patch.object(module, "_exchange", loopback))

    def open(self, new=True, **options):
        self.session = self.enterContext(ExitStack())
        reg = self.session.enter_context(self.opened(new))
        reg.source.port = reg.book.execution._webhook._port = 5678
        self.core.set_policy(CATALOG, "session")
        if new:
            self.assertEqual(commit(reg, request(**options)).state, "succeeded")
        return reg

    def publish(self, version="v2"):
        data = self.graphs["wf1"]
        data["activeVersionId"] = version
        graph = data["activeVersion"]
        graph["versionId"] = version
        graph["nodes"][1]["parameters"]["responseBody"] = version
        graph["workflowPublishHistory"] = [dict(event="activated", workflowId="wf1", versionId=version)]
        return graph

    def pause(self, reg):
        self.assertEqual(commit(reg, request("pause", 1, 1, "pause")).state, "succeeded")
        self.assertFalse(reg.book.snapshot.get("echo").enabled)
        self.assertTrue(reg.paused(reg.book.snapshot.get("echo")))

    def test_preserves_contract_and_route_across_restarts_and_strict_replacement(self):
        reg = self.open()
        old = reg.book.snapshot.get("echo").manifest
        name = reg.book.schema("echo").tool_name
        self.pause(reg)
        self.publish()
        self.session.close()
        reg = self.open(False)
        plan = request("refresh", 2, 1, "accept")
        op = reg.prepare(plan, "operator")
        with self.assertRaisesRegex(WorkflowError, "disabled"):
            reg.book.execution.run("echo", 1, {"text": "old"})
        self.assertFalse(self.peer.posts)
        reg.ops.execute(approve(reg, op))
        self.assertEqual(reg.prepare(plan, "operator").state, "succeeded")
        self.session.close()
        reg = self.open(False)
        new = reg.book.snapshot.get("echo").manifest
        self.assertEqual((new.revision, new.n8n_published_version_id), (2, "v2"))
        self.assertNotEqual(new.publication_fingerprint, old.publication_fingerprint)
        for key in ("id", "n8n_workflow_id", "webhook_path", "title", "description", "effect",
                    "input_schema", "output_schema", "credential_ref"):
            self.assertEqual(getattr(old, key), getattr(new, key))
        self.assertEqual(reg.book.schema("echo").tool_name, name)
        with self.assertRaisesRegex(WorkflowError, "stale_revision"):
            reg.book.execution.run("echo", 1, {"text": "old"})
        reg.book.execution.run("echo", 2, {"text": "new"})
        (path, _, body), = self.peer.posts
        self.assertEqual((path, body["revision"]), ("/webhook/marvin/echo/v1", 2))
        self.assertFalse(reg.book.snapshot.tombstones)
        self.assertEqual(commit(reg, request("disable", 3, 2, "off")).state, "succeeded")
        self.graphs["wf1"].update(active=False, activeVersionId=None)
        self.graphs["wf2"]["activeVersion"]["nodes"][0]["parameters"]["path"] = "marvin/echo/v3"
        self.proof.side_effect = ValueError()
        replacement = request("update", 4, 2, "replace", description="New purpose")
        self.assertEqual(commit(reg, replacement).state, "succeeded")
        row = reg.book.snapshot.get("echo")
        self.assertFalse(row.enabled)
        self.assertIsNone(row.manifest.deployment)
        self.assertEqual(row.manifest.revision, 3)
        retired, = reg.book.snapshot.tombstones
        self.assertEqual((retired.first_revision, retired.revision), (1, 2))

    def test_ordinary_disable_and_early_publication_cannot_authorize_refresh(self):
        reg = self.open()
        old = deepcopy(self.graphs["wf1"])
        self.publish()
        with self.assertRaisesRegex(ValueError, "conflict"):
            reg.prepare(request("refresh", 1, 1, "early"), "operator")
        with self.assertRaisesRegex(ValueError, "publication_changed"):
            reg.prepare(request("pause", 1, 1, "late"), "operator")
        self.graphs["wf1"] = old
        with self.assertRaisesRegex(ValueError, "publication_changed"):
            reg.prepare(request("pause", 1, 1, "again"), "operator")
        commit(reg, request("disable", 1, 1, "off"))
        self.publish()
        with self.assertRaisesRegex(ValueError, "conflict"):
            reg.prepare(request("refresh", 2, 1, "bypass"), "operator")
        self.assertFalse(self.peer.posts)

    def test_incompatible_inputs_drift_and_owner_denial(self):
        reg = self.open()
        self.pause(reg)
        graph = self.publish()
        for field in ("description", "title", "effect", "n8n_workflow_id", "input_schema", "output_schema"):
            with self.assertRaises(ValueError):
                request("refresh", 2, 1, "bad", **{field: getattr(request(), field)})
        hook = graph["nodes"][0]
        for target, key in [(hook["parameters"], "path"), (hook["credentials"]["httpHeaderAuth"], "id")]:
            with patch.dict(target, {key: "other"}), self.assertRaisesRegex(ValueError, "publication_changed"):
                reg.prepare(request("refresh", 2, 1, "bad"), "operator")
        extra = deepcopy(hook)
        extra["name"] = "Second"
        extra["parameters"]["path"] = "marvin/other/v1"
        with patch.dict(graph, nodes=[*graph["nodes"], extra]), self.assertRaisesRegex(ValueError, "publication_changed"):
            reg.prepare(request("refresh", 2, 1, "bad"), "operator")
        with patch.dict(graph, workflowPublishHistory=[]), self.assertRaisesRegex(ValueError, "publication_changed"):
            reg.prepare(request("refresh", 2, 1, "bad"), "operator")
        denied = reg.prepare(request("refresh", 2, 1, "deny"), "operator")
        reg.ops.decide(OwnerDecision(**denied.binding(), allow=False), operator_uid=reg.operator_uid)
        self.assertEqual(reg.ops.get(denied.plan.operation_id).state, "cancelled")
        op = reg.prepare(request("refresh", 2, 1, "approve"), "operator")
        task = approve(reg, op)
        self.publish("v3")
        reg.ops.execute(task)
        self.assertEqual(reg.ops.get(op.plan.operation_id).state, "failed")
        self.assertFalse(reg.book.snapshot.get("echo").enabled)
        self.assertFalse(self.peer.posts)

    def test_no_change_or_unverified_deployment(self):
        reg = self.open(effect="change")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            reg.prepare(request("pause", 1, 1, "pause"), "operator")
        with self.assertRaisesRegex(ValueError, "unverified"):
            deployment(5679, "header-1")
        self.proof.assert_not_called()

    def test_configuration_rechecked_at_decision_and_on_each_call(self):
        reg = self.open()
        self.pause(reg)
        self.publish()
        op = reg.prepare(request("refresh", 2, 1, "accept"), "operator")
        self.proof.side_effect = ValueError()
        with self.assertRaisesRegex(ValueError, "unverified"):
            reg.check_decision(op.plan)
        self.proof.side_effect = None
        reg.ops.execute(approve(reg, op))
        self.proof.side_effect = ValueError()
        with self.assertRaisesRegex(WorkflowError, "unverified") as error:
            reg.book.execution.run("echo", 2, {"text": "blocked"})
        self.assertFalse(error.exception.dispatched)
        self.proof.side_effect = None
        for char in ("b", "a"):
            self.proof.return_value = char * 64
            with self.assertRaisesRegex(WorkflowError, "publication_changed"):
                reg.book.execution.run("echo", 2, {"text": "blocked"})
        self.assertFalse(self.peer.posts)

    def test_unknown_during_drain_is_not_a_completed_pause(self):
        reg = self.open()
        entered, release = Event(), Event()

        def hold(handler, body):
            entered.set()
            release.wait(5)
            handler.answer(200, b"{}")

        self.peer.execute = hold
        with ThreadPoolExecutor(2) as pool:
            call = pool.submit(reg.book.execution.run, "echo", 1, {"text": "in flight"})
            self.assertTrue(entered.wait(4))
            paused = Event()
            drain = reg.book.execution.drain

            def wait(*args, **kwargs):
                paused.set()
                return drain(*args, **kwargs)

            with patch.object(reg.book.execution, "drain", wait):
                op = pool.submit(commit, reg, request("pause", 1, 1, "pause"))
                self.assertTrue(paused.wait(4))
                with self.assertRaisesRegex(WorkflowError, "disabled"):
                    reg.book.execution.run("echo", 1, {"text": "blocked"})
                release.set()
                self.assertTrue(call.exception().unknown)
                self.assertEqual(op.result().state, "partially_succeeded")
        self.assertFalse(reg.paused(reg.book.snapshot.get("echo")))
        self.assertEqual(drain("echo", 1).state, "needs_review")
        self.assertEqual(len(self.peer.posts), 1)

    def test_loss_of_proof_after_production_post_blocks_retry_after_restart(self):
        reg = self.open()
        self.pause(reg)
        self.publish()
        self.assertEqual(commit(reg, request("refresh", 2, 1, "accept")).state, "succeeded")
        self.proof.side_effect = ["a" * 64, ValueError()]
        with self.assertRaisesRegex(WorkflowError, "unverified") as error:
            reg.book.execution.run("echo", 2, {"text": "first"})
        self.assertTrue(error.exception.dispatched)
        self.assertTrue(error.exception.unknown)
        self.session.close()
        self.proof.side_effect = None
        reg = self.open(False)
        with self.assertRaisesRegex(WorkflowError, "needs_review"):
            reg.book.execution.run("echo", 2, {"text": "retry"})
        self.assertEqual(len(self.peer.posts), 1)
