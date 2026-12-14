"""Operations and Jobs with actual owner forms and an isolated n8n HTTP peer."""

from concurrent.futures import ThreadPoolExecutor
import json
import re
import threading
from unittest.mock import patch

from marvin.server.n8n import history
from marvin.server.n8n.management import Management
from marvin.server.n8n.owner import Owner, derive
from marvin.server.n8n.provider import CANCEL, GET, LIST, PREPARE, RUN, WorkflowProvider
from marvin.server.operations import OwnerDecision
from test_n8n_execution import CATALOG, CHANGE, success
from test_n8n_registration import Fixture, attach, commit, request, wire
import test_shell


def enable(reg):
    api = Management(reg, host="localhost", peer="127.0.0.1", read_token=b"r"*40, propose_token=b"p"*40)
    salt = b"x"*16
    owner = reg.owner = api.owner = Owner(api, "https://owner.test", "https://forms.test",
                                         salt + derive("owner", salt))
    reg.book.execution.change_enabled = True
    return owner


def form(owner, session, oid, choice="approve"):
    page = owner.handle(oid, session, None)
    fields = dict(re.findall('type="hidden" name="(.*?)" value="(.*?)"', page.body.decode()))
    return dict(fields, choice=choice)


class Effects(Fixture):
    def start(self, reg):
        self.core.set_policy(CHANGE, "session")
        owner = self.owner = enable(reg)
        self.token = owner.login("owner")
        if not reg.book.snapshot.registrations:
            self.assertEqual(commit(reg, request(effect="change")).state, "succeeded")
        self.changes = reg.ops.changes
        return reg.ops

    def prepare(self, key="key"):
        return self.changes.prepare("echo", 1, {"text": "test"}, key)

    def decide(self, op, choice="approve"):
        oid = op.plan.operation_id
        fields = form(self.owner, self.token, oid, choice)
        self.owner.handle(oid, self.token, fields)
        return self.changes.receipt(oid)

    def test_owner_only_and_parallel_replay(self):
        with self.opened(True) as reg:
            ops = self.start(reg)
            with ThreadPoolExecutor(4) as pool:
                plans = list(pool.map(lambda _: self.prepare(), range(4)))
            op = plans[0]
            self.assertTrue(all(plan == op for plan in plans))
            with self.assertRaisesRegex(ValueError, "conflict"):
                self.changes.prepare("echo", 1, {"text": "other"}, "key")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                ops.decide(OwnerDecision(**op.binding(), allow=True), operator_uid=reg.operator_uid)
            self.assertFalse(self.peer.posts)
            receipt = self.decide(op)
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(ops.execute, [receipt.task_id]*4))
            current = self.changes.receipt(receipt.operation_id, include_result=True)
            self.assertEqual(current["state"], "succeeded", current)
            self.assertTrue(current["dispatched"])
            self.assertEqual(len(self.peer.posts), 1)
            self.assertEqual(self.prepare().state, "succeeded")
            self.assertFalse(ops.core.run(history.records))
        with self.opened() as reg:
            self.start(reg)
            self.assertEqual(self.prepare().plan.operation_id, receipt.operation_id)
            reg.ops.execute(receipt.task_id)
            self.assertEqual(len(self.peer.posts), 1)

    def test_owner_challenge_bound_to_exact_input_and_publication(self):
        with self.opened(True) as reg:
            self.start(reg)
            op = self.changes.prepare("echo", 1, {"text": "<script>input</script>"}, "unique")
            oid = op.plan.operation_id
            page = self.owner.handle(oid, self.token, None).body.decode()
            self.assertIn("&lt;script&gt;input&lt;/script&gt;", page)
            self.assertNotIn("<script>", page)
            fields = form(self.owner, self.token, oid)
            for update in (dict(challenge="wrong"), dict(digest="0"*64)):
                with self.assertRaises(ValueError):
                    self.owner.handle(oid, self.token, fields | update)
            self.graphs["wf1"]["settings"]["timezone"] = "Europe/Paris"
            with self.assertRaisesRegex(ValueError, "publication_changed"):
                self.owner.handle(oid, self.token, fields)
            self.assertEqual(reg.ops.get(oid).error, "workflow_publication_changed")
            self.assertFalse(self.peer.posts)

    def test_denial_expiry_disable_and_late_approval(self):
        with self.opened(True) as reg:
            self.start(reg)
            self.assertEqual(self.decide(self.prepare(), "deny").state, "cancelled")
            op = self.prepare("late")
            oid = op.plan.operation_id
            choice = form(self.owner, self.token, oid)
            with patch("time.time", return_value=op.plan.expires+1):
                with self.assertRaises(ValueError):
                    self.owner.handle(oid, self.token, choice)
            self.assertEqual(reg.ops.get(oid).state, "expired")
            pending = self.prepare("pending")
            queued = self.decide(self.prepare("approved"))
            self.assertEqual(commit(reg, request("disable", 1, 1, "off")).state, "succeeded")
            self.assertEqual(commit(reg, request("enable", 2, 1, "on")).state, "succeeded")
            self.assertEqual(reg.ops.get(pending.plan.operation_id).error, "workflow_disabled")
            reg.ops.execute(queued.task_id)
            self.assertFalse(self.peer.posts)

    def test_revocation_before_post_and_drift(self):
        with self.opened(True) as reg:
            ops = self.start(reg)
            approved = self.decide(self.prepare())
            verify = self.peer.verify

            def revoke(h):
                self.core.set_policy(CHANGE, "denied")
                self.core.set_policy(CHANGE, "session")
                verify(h)

            self.peer.verify = revoke
            ops.execute(approved.task_id)
            self.assertEqual(ops.get(approved.operation_id).error, "permission_denied")
            self.peer.verify = verify
            sibling = self.prepare("another")
            approved = self.decide(self.prepare("drift"))
            self.graphs["wf1"]["settings"]["timezone"] = "Europe/Paris"
            ops.execute(approved.task_id)
            for oid in (approved.operation_id, sibling.plan.operation_id):
                self.assertEqual(ops.get(oid).error, "workflow_publication_changed")
            self.assertFalse(self.peer.posts)

    def test_post_then_revoke_is_uncertain(self):
        with self.opened(True) as reg:
            ops = self.start(reg)
            approved = self.decide(self.prepare())

            def revoke(h, body):
                self.core.set_policy(CHANGE, "denied")
                h.answer(200, wire(success(body)))

            self.peer.execute = revoke
            ops.execute(approved.task_id)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.changes.receipt(approved.operation_id)
            self.core.set_policy(CHANGE, "session")
            item = self.changes.receipt(approved.operation_id, cancel=True, include_result=True)
            self.assertEqual((item["dispatched"], item["state"], item["result"]), (True, "needs_review", None))
            self.assertEqual(len(self.peer.posts), 1)

    def test_loss_restart_and_independent_reconciliation(self):
        with self.opened(True) as reg:
            ops = self.start(reg)
            approved = self.decide(self.prepare())
            self.peer.execute = lambda h, body: h.close_connection
            ops.execute(approved.task_id)
            self.assertEqual(self.prepare().state, "needs_review")
            self.assertEqual(len(self.peer.posts), 1)
        evidence = {}
        with self.opened(lookup=evidence.get) as reg:
            ops = self.start(reg)
            oid = approved.operation_id
            self.assertTrue(self.changes.receipt(oid).dispatched)
            with self.assertRaisesRegex(ValueError, "needs_review"):
                self.prepare("different")
            manifest = reg.book.snapshot.get("echo").manifest
            evidence[oid] = dict(request_id=oid, device_id=self.core.device_id, workflow_id="echo",
                                 revision=1, n8n_workflow_id="wf1", publication_fingerprint="0"*64,
                                 execution_id="external", outcome="succeeded")
            evidence[oid]["device_id"] = "wrong"
            with self.assertRaisesRegex(ValueError, "needs_review"):
                reg.book.execution.reconcile("echo", oid)
            evidence[oid].update(device_id=self.core.device_id,
                                 publication_fingerprint=manifest.publication_fingerprint)
            reg.book.execution.reconcile("echo", oid)
            self.assertEqual(self.changes.receipt(oid).reconciled, "succeeded")
            self.assertEqual(self.prepare().plan.operation_id, oid)
            ops.execute(approved.task_id)
            self.assertFalse(ops.core.run(history.records))
            self.assertEqual(len(self.peer.posts), 1)

    def test_digest_and_decision_link_are_checked_before_post(self):
        for field in ("digest", "decision_hash"):
            with self.subTest(field=field):
                self.profile = self.root / field
                with self.opened(True) as reg:
                    ops = self.start(reg)
                    approved = self.decide(self.prepare())
                    ops.core.run(lambda db: db.execute("UPDATE operations SET " + field + "=? WHERE id=?",
                                                       ("0"*64, approved.operation_id)))
                    ops.execute(approved.task_id)
                    self.assertFalse(self.peer.posts)

    def test_uncertain_completion_cannot_be_cleared_by_an_audit_failure(self):
        with self.opened(True) as reg:
            ops = self.start(reg)
            approved = self.decide(self.prepare())
            record = history.record

            def fail(db, rid, manifest, event, **kwargs):
                if event == "ok":
                    raise ValueError("needs_review")
                record(db, rid, manifest, event, **kwargs)

            with patch.object(history, "record", fail):
                ops.execute(approved.task_id)
            self.assertEqual(self.changes.receipt(approved.operation_id).state, "needs_review")
        with self.opened() as reg:
            self.start(reg)
            with self.assertRaisesRegex(ValueError, "needs_review"):
                self.prepare("other")
            self.assertEqual(len(self.peer.posts), 1)

    def test_restore_cannot_forget_a_completed_change_with_the_same_catalogue_head(self):
        from pathlib import Path
        import subprocess
        import sys
        from marvin.core.operations import canonical, sha
        from marvin.server.recovery import recover
        from marvin.server.runtime import open_core

        with self.opened(True) as reg:
            self.start(reg)
        script = Path("packaging/server/deploy/backup.py").resolve()
        output = subprocess.check_output([sys.executable, "-I", str(script), str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        with self.opened() as reg:
            ops = self.start(reg)
            ops.execute(self.decide(self.prepare()).task_id)
            self.assertEqual(self.prepare().state, "succeeded")
            proof = history.Evidence(device_id=self.core.device_id, head=ops.core.run(history.head),
                                     outstanding_digest=sha(canonical(ops.core.run(history.records))),
                                     effects_digest=ops.core.run(history.effect_digest))
        recover(self.profile, Path(files["backup"]), mode="full", device_id=proof.device_id, sha256=files["sha256"])
        with open_core(self.profile) as core:
            with self.assertRaisesRegex(ValueError, "needs_review"):
                history.reconcile(core, lambda _: proof)
            with self.assertRaisesRegex(ValueError, "needs_review"):
                attach(core, self.peer.server_port)
        self.assertEqual(len(self.peer.posts), 1)

    def test_planned_restore_after_completed_change_stays_closed(self):
        from pathlib import Path
        import subprocess
        import sys
        from marvin.core.storage import audit
        from marvin.server.recovery import recover
        from marvin.server.runtime import open_core

        with self.opened(True) as reg:
            self.start(reg)
        output = subprocess.check_output([sys.executable, "-I", "packaging/server/deploy/backup.py",
                                          str(self.profile)], text=True)
        files = dict(line.split("=", 1) for line in output.splitlines())
        invocation = "a3" * 16
        with self.opened() as reg:
            ops = self.start(reg)
            ops.execute(self.decide(self.prepare()).task_id)
            self.assertEqual(self.prepare().state, "succeeded")
            self.assertFalse(ops.core.run(history.records))
            ops.core.run(audit, "server.handoff", invocation + ":" + self.core.instance_id)
        with patch("marvin.server.recovery._wait_stop", return_value=invocation):
            recover(self.profile, Path(files["backup"]), mode="sqlite", wait_stop=True,
                    device_id=files["device_id"], sha256=files["sha256"])
        with open_core(self.profile) as core:
            with self.assertRaisesRegex(ValueError, "needs_review"):
                attach(core, self.peer.server_port)
        self.assertEqual(len(self.peer.posts), 1)

    def test_process_loss_either_side_of_send_never_rearms_a_change(self):
        import subprocess
        import sys

        script = """
import os, sys
from pathlib import Path
sys.path.insert(0,'tests/server')
from test_n8n_change import *
from marvin.server.runtime import open_core
from marvin.server.n8n import webhook
point, profile, port = sys.argv[1:]
with open_core(Path(profile)) as core:
    reg = attach(core, int(port), True)
    case = Effects()
    case.core = core
    ops = case.start(reg)
    approved = case.decide(case.prepare())
    if point == 'before':
        original = webhook.http.HTTPConnection.request
        def crash(conn, method, *args):
            if method == 'POST':
                os._exit(81)
            return original(conn, method, *args)
        webhook.http.HTTPConnection.request = crash
    elif point == 'after':
        webhook._reply = lambda *_: os._exit(81)
    elif point == 'approved':
        os._exit(81)
    ops.execute(approved.task_id)
"""
        for point in ("approved", "before", "after"):
            self.profile = self.root / point
            result = subprocess.run([sys.executable, "-I", "-c", script, point, str(self.profile),
                                     str(self.peer.server_port)], timeout=30)
            self.assertEqual(result.returncode, 81)
            with self.opened() as reg:
                ops = self.start(reg)
                op = self.prepare()
                self.assertEqual(op.state, "needs_review")
                ops.execute(op.task_id)
                self.assertEqual(self.changes.receipt(op.plan.operation_id).dispatched, point != "approved")
                if point != "approved":
                    with self.assertRaisesRegex(ValueError, "needs_review"):
                        self.prepare("other")
                self.assertEqual(len(self.peer.posts), int(point == "after"))


class Routes(test_shell.ShellFixture):
    async def test_real_gateway_selects_only_trusted_origin(self):
        from http.server import ThreadingHTTPServer
        from jsonschema import validate
        from test_n8n_execution import Peer
        from test_n8n_publication import publication

        peer = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Peer))
        peer.posts, peer.gets = [], []
        peer.verify = lambda h: h.answer(200, wire(publication()))
        peer.execute = lambda h, body: h.answer(200, wire(success(body)))
        thread = threading.Thread(target=peer.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(peer.shutdown)
        reg = attach(self.core, peer.server_port, True)
        enable(reg)
        self.core.set_policy(CHANGE, "session")
        self.core.set_policy(CATALOG, "session")
        await self.enterAsyncContext(self.core.registry.provider(WorkflowProvider(reg.book)))
        self.assertEqual(commit(reg, request(effect="change")).state, "succeeded")
        async with self.clients():
            await self.form("open")
            linux = await self.call(test_shell.RUN, **self.command("while [ ! -f done ]; do sleep 0.1; done; printf private"))
            lookup = dict(operation_id=linux["operation_id"])
            await self.wait(linux, running=True)
            tools = {t.name: t for t in (await self.normal.list_tools()).tools}
            self.assertIn(PREPARE, tools)
            for name in (GET, CANCEL):
                self.assertIn(CHANGE, tools[name].description)
                for args in (lookup, lookup | {"route": "linux"}):
                    reply = await self.normal.call_tool(name, args)
                    self.assertTrue(reply.isError)
                    self.assertNotIn("private", str(reply.structuredContent))
            (self.profile.parent / "done").touch()
            self.assertEqual((await self.wait(linux))["state"], "succeeded")
            self.assertEqual((await self.call(GET, **lookup))["stdout"], "private")
            data = dict(workflow_id="echo", expected_revision=1, input={"text": "OK"})
            self.assertTrue((await self.normal.call_tool(RUN, data)).isError)
            named = "marvin_server_wf_echo"
            args = dict(data, idempotency_key="unique")
            validate(args, tools[PREPARE].inputSchema)
            first = (await self.normal.call_tool(PREPARE, args)).structuredContent
            del args["workflow_id"]
            validate(args, tools[named].inputSchema)
            second = (await self.normal.call_tool(named, args)).structuredContent
            self.assertEqual(first["data"], second["data"])
            self.assertFalse(peer.posts)
            change = dict(operation_id=first["data"]["operation_id"])
            for name in (GET, CANCEL):
                self.assertTrue((await self.admin.call_tool(name, change)).isError)
            page = (await self.normal.call_tool(LIST, {})).structuredContent
            self.assertEqual(page["data"]["items"], [first["data"]])
            self.assertNotIn(linux["operation_id"], str(page))
            result = (await self.normal.call_tool(GET, change)).structuredContent
            validate(result, tools[GET].outputSchema)
            self.assertEqual(result["data"]["state"], "awaiting_approval")
            self.assertEqual((await self.normal.call_tool(CANCEL, change)).structuredContent["data"]["state"],
                             "cancelled")
            self.assertFalse(peer.posts)
