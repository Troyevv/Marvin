"""Registration via actual Core Operations, the one writer and an isolated API peer."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from marvin.core.operations import canonical, sha
from marvin.server.n8n import history
from marvin.server.n8n.catalogue import WorkflowCatalogue
from marvin.server.n8n.registration import Proposal, Publications
from marvin.server.operations import OwnerDecision
from marvin.server.runtime import open_core
from test_n8n_execution import Peer, config, success
from test_n8n_mcp import version_two
from test_n8n_publication import publication, wire


def request(action="create", cat=0, revision=None, key="one", **updates):
    data = dict(action=action, expected_catalogue_revision=cat, idempotency_key=key)
    if action != "create":
        data.update(registration_id="echo", expected_revision=revision)
    if action in ("create", "update"):
        schema = dict(type="object", properties={"text": {"type": "string"}},
                      required=["text"], additionalProperties=False)
        data.update(title="Echo", description="Test", effect="read", input_schema=schema,
                    output_schema=schema, n8n_workflow_id="wf1" if action == "create" else "wf2")
    return Proposal(**(data | updates))


def attach(core, port, provision=False, lookup=None):
    source = Publications(port=port, read_key=b"synthetic-api", list_key=b"synthetic-list",
                          allowed_ids={"wf1", "wf2"}, header_ids={"echo": "header-1"})
    book = WorkflowCatalogue(core, credential_refs=frozenset({"echo"}),
                             webhook=config(port, allowed_ids=source.allowed), completion_lookup=lookup)
    book.connect(provision=provision)
    core.set_policy("server_operations", "session")
    core.set_policy("server_workflow_read", "session")
    reg = core.operations.registration
    reg.attach(book, source, operator_uid=os.geteuid())
    return reg


def approve(reg, op):
    reg.ops.decide(OwnerDecision(**op.binding(), allow=True), operator_uid=os.geteuid())
    return reg.ops.get(op.plan.operation_id).task_id


def commit(reg, proposal):
    op = reg.prepare(proposal, "operator")
    reg.ops.execute(approve(reg, op))
    return reg.ops.get(op.plan.operation_id)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "profile"
        self.peer = peer = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Peer))
        peer.posts, peer.gets = [], []
        peer.probes = []
        peer.readiness = 200, wire({"status": "ok"})
        self.graphs = {"wf1": publication(), "wf2": version_two()[0]}
        peer.verify = lambda h: h.answer(200, wire(self.graphs[h.path.split("?")[0].split("/")[-1]]))
        peer.execute = lambda h, body: h.answer(200, wire(success(body)))
        thread = threading.Thread(target=peer.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(peer.shutdown)

    @contextmanager
    def opened(self, new=False, lookup=None):
        with open_core(self.profile) as core:
            self.core = core
            yield attach(core, self.peer.server_port, new, lookup)


class RegistrationTests(Fixture):
    def test_unsorted_output_fields_survive_canonical_plan(self):
        schema = dict(type="object", additionalProperties=False, required=["label", "count"],
                      properties={"label": {"type": "string"}, "count": {"type": "integer"}})
        with self.opened(True) as reg:
            op = commit(reg, request(output_schema=schema))
            self.assertEqual(op.state, "succeeded", op.error)
            self.assertEqual(reg.book.snapshot.digest, op.plan.steps[0].digest)

    def test_lifecycle_and_exact_replay(self):
        with self.opened(True) as reg:
            created = commit(reg, request())
            self.assertEqual(created.state, "succeeded")
            self.assertEqual(created.plan.grants, ("server_operations",))
            self.assertEqual(created.digest, sha(canonical(created.plan.model_dump(mode="json"))))
            self.assertEqual(reg.prepare(request(), "operator"), created)
            with self.assertRaisesRegex(ValueError, "conflict"):
                reg.prepare(request(title="Other"), "operator")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                reg.book.apply(created.plan.steps[0].change)
            self.assertEqual(commit(reg, request("disable", 1, 1, "off")).state, "succeeded")
            with self.assertRaisesRegex(ValueError, "unverified"):
                reg.prepare(request("update", 2, 1, "new"), "operator")
            self.graphs["wf1"].update(active=False, activeVersionId=None)
            self.assertEqual(commit(reg, request("update", 2, 1, "new")).state, "succeeded")
            self.assertEqual(commit(reg, request("enable", 3, 2, "on")).state, "succeeded")
            self.assertTrue(reg.book.snapshot.get("echo").enabled)
            self.assertEqual(commit(reg, request("disable", 4, 2, "off2")).state, "succeeded")
            self.graphs["wf2"].update(active=False, activeVersionId=None)
            removed = commit(reg, request("remove", 5, 2, "remove"))
            self.assertEqual(removed.state, "succeeded")
            self.assertEqual(reg.ops.core.run(history.head).operation_id, removed.plan.operation_id)
        with self.opened() as reg:
            self.assertEqual(reg.book.snapshot.revision, 6)
            self.assertEqual(reg.book.snapshot.next_revision("echo"), 3)
        self.assertFalse(self.peer.posts)

    def test_concurrent_decisions_and_stale_commit(self):
        with self.opened(True) as reg:
            with ThreadPoolExecutor(4) as pool:
                ops = list(pool.map(lambda _: reg.prepare(request(), "operator"), range(4)))
                self.assertEqual(len({op.digest for op in ops}), 1)
                other = reg.prepare(request(key="other"), "operator")
                tasks = [pool.submit(approve, reg, op) for op in ops]
                self.assertEqual(sum(t.exception() is None for t in tasks), 1)
                task = next(t.result() for t in tasks if not t.exception())
                second = approve(reg, other)
                list(pool.map(reg.ops.execute, (task, task, second)))
            self.assertEqual(reg.book.snapshot.revision, 1)
            states = [reg.ops.get(op.plan.operation_id).state for op in (other, ops[0])]
            self.assertCountEqual(states, ["failed", "succeeded"])
            self.assertFalse(self.peer.posts)

    def test_drift_and_revocation_after_approval(self):
        with self.opened(True) as reg:
            for key in ("drift", "revoke"):
                op = reg.prepare(request(key=key), "operator")
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    reg.ops.decide(OwnerDecision(**op.binding(), allow=True), operator_uid=os.geteuid() + 1)
                task = approve(reg, op)
                if key == "drift":
                    self.graphs["wf1"]["settings"]["timezone"] = "Asia/Tokyo"
                else:
                    self.core.set_policy("server_operations", "denied")
                    self.core.set_policy("server_operations", "session")
                reg.ops.execute(task)
                failed = reg.ops.get(op.plan.operation_id)
                self.assertEqual(failed.state, "failed")
                self.assertEqual(failed.error, "workflow_publication_changed" if key == "drift" else "permission_denied")
                self.assertEqual(reg.book.snapshot.revision, 0)
                self.graphs["wf1"] = publication()
            self.assertFalse(self.peer.posts)

    def test_disable_during_dispatch_blocks_revision_until_drain(self):
        entered, release = threading.Event(), threading.Event()

        def wait(handler, body):
            entered.set()
            release.wait(5)
            handler.answer(200, wire(success(body)))

        self.peer.execute = wait
        with self.opened(True) as reg, ThreadPoolExecutor(1) as pool:
            commit(reg, request())
            job = pool.submit(reg.book.execution.run, "echo", 1, {"text": "safe"})
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(len(reg.ops.core.run(history.records)), 1)
                self.assertEqual(commit(reg, request("disable", 1, 1, "off")).state, "succeeded")
                self.assertEqual(reg.book.execution.drain("echo", 1).state, "draining")
                with self.assertRaisesRegex(ValueError, "busy"):
                    reg.prepare(request("remove", 2, 1, "retire"), "operator")
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, "workflow_disabled"):
                job.result(5)
            self.assertEqual(reg.book.execution.drain("echo", 1).state, "drained")
            self.assertEqual(reg.ops.core.run(history.records), [])
            self.assertEqual(len(self.peer.posts), 1)

    def test_revoke_management_while_commit_checks_publication(self):
        with self.opened(True) as reg:
            reg.management = sha("synthetic")
            op = reg.prepare(request(), "management")
            task = approve(reg, op)
            original = self.peer.verify

            def revoke(handler):
                with reg.ops.core.lock:
                    reg.management = None
                original(handler)

            self.peer.verify = revoke
            reg.ops.execute(task)
            self.assertEqual(reg.ops.get(op.plan.operation_id).error, "permission_denied")
            self.assertEqual(reg.book.snapshot.revision, 0)
            self.assertFalse(self.peer.posts)

    def test_cached_plan_does_not_authorize_replaced_bytes_or_digest(self):
        with self.opened(True) as reg:
            for replace_digest in (True, False):
                op = reg.prepare(request(key=str(replace_digest)), "operator")
                task = approve(reg, op)
                changed = op.plan.model_dump(mode="json")
                changed["steps"][0]["change"]["manifest"]["title"] = "Tampered"
                raw = canonical(changed)
                reg.ops.core.run(lambda db: db.execute(
                    "UPDATE operations SET manifest=?,digest=? WHERE id=?",
                    (raw, sha(raw) if replace_digest else op.digest, op.plan.operation_id)))
                reg.ops.execute(task)
                self.assertEqual(reg.book.snapshot.revision, 0)
                self.assertEqual(reg.ops.core.run(lambda db: db.execute(
                    "SELECT state FROM operations WHERE id=?", (op.plan.operation_id,)).fetchone()[0]), "failed")
        self.assertFalse(self.peer.posts)

    def test_drift_invalidates_sibling_plans_even_after_republication(self):
        with self.opened(True) as reg:
            one, two, three = [reg.prepare(request(key=k), "operator") for k in ("a", "b", "c")]
            first, second = approve(reg, one), approve(reg, two)
            self.graphs["wf1"]["settings"]["timezone"] = "Asia/Tokyo"
            reg.ops.execute(first)
            self.graphs["wf1"] = publication()
            reg.ops.execute(second)
            with self.assertRaisesRegex(ValueError, "conflict"):
                approve(reg, three)
            for op in (one, two, three):
                self.assertEqual(reg.ops.get(op.plan.operation_id).error, "workflow_publication_changed")
            self.assertEqual(reg.book.snapshot.revision, 0)

    def test_missing_head_cannot_be_reprovisioned_or_replay_pending(self):
        with self.opened(True) as reg:
            pending = reg.prepare(request(), "operator")
        with self.opened() as reg:
            self.assertEqual(reg.prepare(request(), "operator").state, "needs_review")
            with self.assertRaisesRegex(ValueError, "conflict"):
                approve(reg, pending)
            reg.ops.core.run(lambda db: db.execute("DELETE FROM local_preferences WHERE name=?", (history.HEAD,)))
            reg.book._path.unlink()
        with self.assertRaisesRegex(ValueError, "needs_review"), self.opened(True):
            pass

    def test_unconfirmed_file_closes_source(self):
        with self.opened(True) as reg:
            with patch.object(history, "confirm", side_effect=OSError()):
                result = commit(reg, request())
            self.assertEqual(result.state, "needs_review")
            self.assertEqual(reg.ops.core.run(history.head).revision, 0)
            with self.assertRaisesRegex(ValueError, "needs_review"):
                _ = reg.book.snapshot
        with self.assertRaisesRegex(ValueError, "needs_review"), self.opened():
            pass


CRASH = """
import os, sys
sys.path.insert(0, 'tests/server')
from test_n8n_registration import *
from marvin.server.n8n import catalogue
point, path, port = sys.argv[1:]
with open_core(Path(path)) as core:
    reg = attach(core, int(port), True)
    if point in ('before', 'after', 'confirmed'):
        op = reg.prepare(request(), 'operator')
        task = approve(reg, op)
        if point == 'before':
            catalogue.atomic_write = lambda *_: os._exit(81)
        if point == 'after':
            history.confirm = lambda *_: os._exit(81)
        if point == 'confirmed':
            original = reg.apply
            def crash(*args):
                original(*args)
                os._exit(81)
            reg.apply = crash
        reg.ops.execute(task)
    else:
        commit(reg, request())
        if point == 'handoff':
            from marvin.server.n8n import webhook
            original = webhook.http.HTTPConnection.request
            def crash(conn, method, *args):
                if method == 'POST':
                    os._exit(81)
                return original(conn, method, *args)
            webhook.http.HTTPConnection.request = crash
        else:
            original = history.record
            def crash(db, rid, manifest, event, **kwargs):
                if event == 'ok':
                    os._exit(81)
                original(db, rid, manifest, event, **kwargs)
            history.record = crash
        reg.book.execution.run('echo', 1, {'text':'sensitive-input'})
"""


class RecoveryTests(Fixture):
    def crash(self, point):
        result = subprocess.run([sys.executable, "-I", "-c", CRASH, point,
                                 str(self.profile), str(self.peer.server_port)], timeout=35)
        self.assertEqual(result.returncode, 81)

    def test_no_commit_replay_and_independent_reconciliation(self):
        for point in ("before", "after", "confirmed"):
            with self.subTest(point=point):
                self.profile = self.root / point
                self.crash(point)
                with open_core(self.profile) as core:
                    oid = core.registry.core.run(lambda db: db.execute("SELECT id FROM operations").fetchone()[0])
                    op = core.operations.get(oid)
                    self.assertEqual(op.state, "needs_review")
                    self.assertEqual(op.steps, ["observed_before" if point == "before" else "observed_after"])
                    if point == "after":
                        with self.assertRaisesRegex(ValueError, "needs_review"):
                            attach(core, self.peer.server_port)
                        step = op.plan.steps[0]
                        proof = dict(device_id=core.device_id, outstanding_digest=sha("[]"),
                                     head=dict(operation_id=oid, revision=step.revision, digest=step.digest))
                        with self.assertRaisesRegex(ValueError, "needs_review"):
                            history.reconcile(core, lambda _: proof | {"outstanding_digest": "0"*64})
                        history.reconcile(core, lambda _: proof)
                    reg = attach(core, self.peer.server_port)
                    self.assertEqual(reg.book.snapshot.revision, int(point != "before"))
                    self.assertEqual(reg.prepare(request(), "operator").state, "needs_review")
        self.assertFalse(self.peer.posts)

    def test_crash_on_either_side_of_post_never_retries(self):
        for point in ("handoff", "answered"):
            self.profile = self.root / point
            self.crash(point)
            with self.opened() as reg:
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    reg.book.execution.run("echo", 1, {"text": "x"})
                self.assertEqual(commit(reg, request("disable", 1, 1, "off")).state, "succeeded")
                drain = reg.book.execution.drain("echo", 1)
                self.assertEqual(drain.state, "needs_review")
                self.assertEqual(len(drain.unknown), 1)
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    reg.book.execution.reconcile("echo", drain.unknown[0])
                self.assertNotIn("sensitive-input", str(reg.ops.core.run(history.records)))
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    reg.prepare(request("enable", 2, 1, "on"), "operator")
        self.assertEqual(len(self.peer.posts), 1)

    def test_unknown_and_drift_survive_restart(self):
        completed = {}
        self.peer.execute = lambda h, _: h.answer(403)
        with self.opened(True) as reg:
            commit(reg, request())
            with self.assertRaisesRegex(ValueError, "auth_failed") as failure:
                reg.book.execution.run("echo", 1, {"text": "x"})
            rid = failure.exception.request_id
            manifest = reg.book.snapshot.get("echo").manifest
            completed[rid] = dict(device_id=self.core.device_id, request_id=rid, workflow_id="echo", revision=1,
                                  n8n_workflow_id="wf1", publication_fingerprint=manifest.publication_fingerprint,
                                  execution_id="synthetic", outcome="failed")
        with self.opened(lookup=completed.get) as reg:
            reg.book.execution.reconcile("echo", rid)
            self.assertFalse(reg.ops.core.run(history.records))
            self.graphs["wf1"]["settings"]["timezone"] = "Asia/Tokyo"
            with self.assertRaisesRegex(ValueError, "publication_changed"):
                reg.book.execution.run("echo", 1, {"text": "x"})
        self.graphs["wf1"] = publication()
        with self.opened() as reg:
            with self.assertRaisesRegex(ValueError, "publication_changed"):
                reg.book.execution.run("echo", 1, {"text": "x"})
        self.assertEqual(len(self.peer.posts), 1)

    def test_restore_requires_exact_external_evidence_including_outstanding_attempts(self):
        from marvin.server.recovery import recover

        self.peer.execute = lambda h, _: h.answer(403)
        with self.opened(True) as reg:
            commit(reg, request())
            with self.assertRaisesRegex(ValueError, "auth_failed"):
                reg.book.execution.run("echo", 1, {"text": "x"})
            proof = history.Evidence(device_id=self.core.device_id, head=reg.ops.core.run(history.head),
                                     outstanding_digest=sha(canonical(reg.ops.core.run(history.records))))
        script = Path("packaging/server/deploy/backup.py").resolve()
        output = subprocess.check_output([sys.executable, "-I", str(script), str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        recover(self.profile, Path(files["backup"]), mode="full", device_id=proof.device_id, sha256=files["sha256"])
        with open_core(self.profile) as core:
            with self.assertRaisesRegex(ValueError, "needs_review"):
                history.reconcile(core, lambda _: proof.model_copy(update={"outstanding_digest": sha("[]")}))
            with self.assertRaisesRegex(ValueError, "needs_review"):
                attach(core, self.peer.server_port)
            history.reconcile(core, lambda _: proof)
            reg = attach(core, self.peer.server_port)
            with self.assertRaisesRegex(ValueError, "needs_review"):
                reg.book.execution.run("echo", 1, {"text": "x"})
        self.assertEqual(len(self.peer.posts), 1)

    def test_consistent_but_stale_backup_cannot_reopen_workflows(self):
        from marvin.server.recovery import recover
        from hashlib import sha256

        with self.opened(True) as reg:
            commit(reg, request())
            device = self.core.device_id
        script = Path("packaging/server/deploy/backup.py").resolve()
        output = subprocess.check_output([sys.executable, "-I", str(script), str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        backup = Path(files["backup"])
        self.assertEqual(sha256(backup.with_name("workflows.json").read_bytes()).hexdigest(),
                         files["workflows_sha256"])
        with self.opened() as reg:
            commit(reg, request("disable", 1, 1, "off"))
            latest = reg.ops.core.run(history.head)
        for mode in ("sqlite", "full"):
            recover(self.profile, backup, mode=mode, device_id=device, sha256=files["sha256"])
            with open_core(self.profile) as core:
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    attach(core, self.peer.server_port)
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    history.reconcile(core, lambda _: dict(device_id=device, head=latest, outstanding_digest=sha("[]")))
                with self.assertRaisesRegex(ValueError, "needs_review"):
                    attach(core, self.peer.server_port, True)
        self.assertFalse(self.peer.posts)
