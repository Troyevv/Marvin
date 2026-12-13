"""Actual signing protocol, private P2-G and MCP. No privilege elevation in this test."""

import asyncio
from base64 import b64decode, urlsafe_b64decode, urlsafe_b64encode
import re
import time
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
import httpx

from marvin.core.operations import sha
from marvin.server import root_worker as worker
from marvin.server.n8n.owner import ADMIN, ROOT
from marvin.server.operations import OwnerDecision
from marvin.server.root_review import Reviewer
from test_shell import CANCEL, GET, ORIGIN, RUN, ShellFixture

PREPARE = "marvin_server_prepare_root_script"
TRUST = "https://approve.test"


class RootFixture(ShellFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = self.profile.parent
        self.shell.review_origin = TRUST
        self.worker(self.folder / "root.sock", worker, "ROOT_SOCKET", "/system.slice/marvin-root@0-123.service")
        self.enterContext(patch.object(worker, "APPROVERS", self.folder))
        self.trusted = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=Reviewer(TRUST, ORIGIN)), base_url=TRUST,
            headers={"Origin": ORIGIN}))
        self.pc = self.enroll()
        self.phone = self.enroll()
        await self.form("open")

    def enroll(self):
        private = ec.generate_private_key(ec.SECP256R1())
        key = private.public_key().public_bytes(serialization.Encoding.X962,
                                               serialization.PublicFormat.UncompressedPoint).hex()
        (self.folder / sha(key)).write_text(key)
        return private, sha(key)

    def script(self, script="echo once >> count", key="root", timeout=10):
        return dict(script=script, args=["literal $(false)", "аргумент"], cwd=str(self.folder),
                    idempotency_key=key, timeout_seconds=timeout)

    async def review(self, receipt, device=None):
        private, kid = device or self.pc
        page = await self.browser.get(ADMIN)
        packet = re.search('name="review" value="([^"]+)"', page.text)[1]
        review = worker.Review.model_validate_json(urlsafe_b64decode(packet))
        trusted = await self.trusted.post("/review", data={"review": packet})
        self.assertEqual(trusted.status_code, 200, trusted.text)
        self.assertIn("frame-ancestors 'none'", trusted.headers["content-security-policy"])
        self.assertIn(receipt["plan_sha256"], trusted.text)
        self.assertIn(receipt["script_sha256"], trusted.text)
        self.assertIn(receipt["parameters_sha256"], trusted.text)
        self.assertNotIn("<script>bad", trusted.text)
        message = b64decode(re.search('data-message="([^"]+)"', trusted.text)[1])
        self.assertEqual(message, worker.signing_bytes(review.plan))
        r, s = utils.decode_dss_signature(private.sign(message, ec.ECDSA(hashes.SHA256())))
        fields = dict(re.findall('name="([a-z_]+)" value="([^"]+)"', trusted.text))
        fields.update(choice="approve", key_id=kid, signature=f"{r:064x}{s:064x}")
        return fields

    async def post(self, fields, status=303, origin=TRUST):
        result = await self.browser.post(ROOT, data=fields, headers={"Origin": origin})
        self.assertEqual(result.status_code, status, result.text)

    async def approved(self, args, device=None):
        op = await self.call(PREPARE, **args)
        await self.post(await self.review(op, device))
        return op


class RootTests(RootFixture):
    async def test_browser_only_bound_once_and_streams(self):
        async with self.clients():
            args = self.script("echo once >> count; printf '%s' \"$1\"; echo '<script>bad' >&2; exit 7")
            self.assertTrue((await self.normal.call_tool(PREPARE, args)).isError)
            self.assertTrue((await self.admin.call_tool(RUN, args)).isError)
            op = await self.call(PREPARE, **args)
            self.assertEqual((op["state"], op["job_id"]), ("awaiting_approval", None))
            self.assertEqual((await self.call(PREPARE, **args))["operation_id"], op["operation_id"])
            self.assertTrue((await self.admin.call_tool(PREPARE, args | {"cwd": "/"})).isError)
            self.assertFalse((self.folder / "count").exists())
            active = self.core.operations.get(op["operation_id"])
            with self.assertRaises(ValueError):
                self.core.operations.decide(OwnerDecision(**active.binding(), allow=True))
            fields = await self.review(op)
            await self.post(fields, 403, ORIGIN)
            await self.post(fields | {"digest": "0"*64}, 403)
            await self.post(fields | {"challenge": "wrong"}, 403)
            await self.post(fields)
            await self.post(fields, 403)
            done = await self.wait(op)
            self.assertEqual((done["state"], done["exit_code"]), ("failed", 7))
            self.assertEqual((done["stdout"], done["stderr"]), ("literal $(false)", "<script>bad\n"))
            self.assertEqual((await self.call(PREPARE, **args))["job_id"], done["job_id"])
            self.assertEqual((self.folder / "count").read_text(), "once\n")
            for path in self.profile.glob("core.sqlite*"):
                for marker in (b"<script>bad", b"literal $(false)", fields["signature"].encode()):
                    self.assertNotIn(marker, path.read_bytes())

    async def test_deny_close_and_ordinary_while_waiting(self):
        async with self.clients():
            op = await self.call(PREPARE, **self.script())
            fields = await self.review(op)
            normal = await self.call(RUN, **self.command("printf ordinary"))
            self.assertEqual((await self.wait(normal))["stdout"], "ordinary")
            await self.post(fields | {"choice": "deny", "signature": "", "key_id": ""})
            self.assertEqual((await self.wait(op))["state"], "cancelled")
            await self.post(fields, 403)
            op = await self.call(PREPARE, **self.script(key="next"))
            fields = await self.review(op)
            await self.form("close")
            await self.form("open")
            await self.post(fields, 403)
            self.assertEqual((await self.wait(op))["state"], "cancelled")
            self.assertFalse((self.folder / "count").exists())

    async def test_revoke_rebind_and_fresh_worker_challenge(self):
        async with self.clients():
            first = await self.call(PREPARE, **self.script())
            stale = await self.review(first)
            (self.folder / self.pc[1]).unlink()
            await self.post(stale)
            self.assertEqual((await self.wait(first))["status"], "approval_invalid")
            second = await self.call(PREPARE, **self.script(key="second"))
            current = await self.review(second, self.phone)
            await self.post(current | {"signature": stale["signature"]})
            self.assertEqual((await self.wait(second))["status"], "approval_invalid")
            self.assertFalse((self.folder / "count").exists())
            for key, device in [("third", self.phone), ("fourth", self.enroll())]:
                job = await self.approved(self.script(key=key), device)
                self.assertEqual((await self.wait(job))["exit_code"], 0)
            self.assertEqual((self.folder / "count").read_text(), "once\nonce\n")

    async def test_worker_rechecks_entire_signed_plan_and_deadline(self):
        async with self.clients():
            op = await self.call(PREPARE, **self.script())
            fields = await self.review(op)
            original, command = self.shell.root_review(op["operation_id"])
            plan = original.plan
            proof = worker.Proof(key_id=fields["key_id"], signature=fields["signature"])
            request = worker.SignedScript(plan=plan, command=command, proof=proof)
            deadline = time.monotonic() + 30
            worker.verify(request, plan.challenge, deadline)
            with self.assertRaises(ValueError):
                worker.verify(request, "0"*64, deadline)
            with self.assertRaises(ValueError):
                worker.verify(request, plan.challenge, time.monotonic() - 1)
            for change in ({"script": "false"}, {"args": ("other",)}, {"timeout_seconds": 1}, {"cwd": "/"}):
                changed = command.model_copy(update=change)
                with self.assertRaises(ValueError):
                    worker.verify(request.model_copy(update={"command": changed}), plan.challenge, deadline)
                forged = plan.model_copy(update=dict(script_sha256=sha(changed.script),
                    parameters_sha256=sha(changed.parameters()), steps=(changed.fingerprint(),)))
                with self.assertRaises(InvalidSignature):
                    worker.verify(request.model_copy(update=dict(command=changed, plan=forged)), plan.challenge, deadline)
            with patch.object(time, "time", return_value=plan.approve_by + 1):
                with self.assertRaises(ValueError):
                    worker.verify(request, plan.challenge, deadline)
                await self.post(fields, 403)
            self.assertEqual((await self.wait(op))["state"], "expired")
            self.assertFalse((self.folder / "count").exists())

    async def test_limits_timeout_cancel_and_revoke(self):
        async with self.clients():
            bounded = await self.approved(self.script("head -c 80000 /dev/zero; head -c 90000 /dev/zero >&2"))
            done = await self.wait(bounded)
            for stream in ("stdout", "stderr"):
                self.assertTrue(done[stream + "_truncated"])
                self.assertEqual(len(done[stream]), 32768)
            timed = await self.approved(self.script("sleep 30", "timeout", 1))
            self.assertEqual((await self.wait(timed))["status"], "timeout")
            for action in ("cancel", "close"):
                active = await self.approved(self.script(f"touch {action}; sleep 30", action, 40))
                async with asyncio.timeout(5):
                    while not (self.folder / action).exists():
                        await asyncio.sleep(.02)
                    self.assertEqual((await self.wait(active, True))["job_state"], "running")
                    self.assertEqual((await self.wait(bounded))["exit_code"], 0)
                    if action == "cancel":
                        await self.call(CANCEL, operation_id=active["operation_id"])
                    else:
                        await self.form("close")
                        await self.form("open")
                    self.assertEqual((await self.wait(active))["state"], "cancelled")

    async def test_review_origin_cannot_be_framed_or_echo_replaced_parameters(self):
        with self.assertRaises(ValueError):
            Reviewer(ORIGIN + ":18444", ORIGIN)
        async with self.clients():
            self.assertTrue((await self.admin.call_tool(PREPARE, self.script("echo \u202e"))).isError)
            await self.call(PREPARE, **self.script())
            reply = await self.browser.get(ADMIN)
            encoded = re.search('name="review" value="([^"]+)"', reply.text)[1]
            wrong = await self.trusted.post("/review", data={"review": encoded},
                                            headers={"Origin": "https://other.test"})
            self.assertEqual(wrong.status_code, 403)
            review = worker.Review.model_validate_json(urlsafe_b64decode(encoded))
            altered = review.model_copy(update={"command": review.command.model_copy(update={"cwd": "/"})})
            packet = urlsafe_b64encode(altered.model_dump_json().encode()).decode()
            self.assertEqual((await self.trusted.post("/review", data={"review": packet})).status_code, 403)
            enroll = await self.trusted.get("/")
            self.assertEqual(enroll.status_code, 200)
            self.assertIn("frame-ancestors 'none'", enroll.headers["content-security-policy"])
            self.assertEqual(enroll.headers["cross-origin-opener-policy"], "same-origin")
            self.assertNotIn("name=secret", enroll.text)

    async def test_replay_valid_signature_under_next_challenge(self):
        async with self.clients():
            op = await self.call(PREPARE, **self.script())
            first = await self.review(op)
            await self.post(first)
            self.assertEqual((await self.wait(op))["state"], "succeeded")
            again = await self.call(PREPARE, **self.script(key="next"))
            second = await self.review(again)
            await self.post(second | {"signature": first["signature"]})
            self.assertEqual((await self.wait(again))["status"], "approval_invalid")
            self.assertEqual((self.folder / "count").read_text(), "once\n")

    async def test_no_retry_if_connection_lost(self):
        async with self.clients():
            args = self.script()
            op = await self.call(PREPARE, **args)
            with patch.object(worker.Output, "model_dump_json", side_effect=OSError):
                await self.post(await self.review(op))
                done = await self.wait(op)
            self.assertEqual((done["state"], done["job_state"]), ("needs_review", "interrupted"))
            again = await self.call(PREPARE, **args)
            self.assertEqual(again["job_id"], done["job_id"])
            self.assertEqual((self.folder / "count").read_text(), "once\n")
            self.assertTrue((await self.normal.call_tool(GET, {"operation_id": op["operation_id"]})).isError)
