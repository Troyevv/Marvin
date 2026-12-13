"""One owner decision and at most one webhook handoff per Operations key."""

import json
from time import monotonic
from typing import Literal

from pydantic import Field

from marvin.core.config import Model
from marvin.core.operations import Digest, Id, canonical, sha
from ..operations import WorkflowPlan, WorkflowStep
from .execution import WorkflowError, _Attempt
from .history import target_key
from .manifest import Slug

CHANGE = "server_workflow_change"
OPERATIONS = "server_operations"


class Receipt(Model):
    operation_id: Id
    workflow_id: Slug
    revision: int
    digest: Digest
    expires_at: int = Field(description="Approval deadline, Unix seconds UTC")
    state: str
    task_id: Id | None
    error: str | None
    approval_url: str | None
    dispatched: bool
    reconciled: Literal["succeeded", "failed"] | None


class Lookup(Model):
    operation_id: Id


class ListQuery(Model):
    cursor: int = Field(default=0, ge=0, le=2**63 - 1)
    limit: int = Field(default=10, ge=1, le=20)


class Receipts(Model):
    items: list[Receipt]
    next_cursor: int | None


class Changes:
    def __init__(self, ops):
        self.ops = ops
        self.reg = ops.registration

    def available(self, book):
        return (book is not None and book is self.reg.book and book.execution.change_enabled
                and book.execution._webhook is not None
                and self.reg.owner is not None and self.reg.owner.management is not None
                and self.reg.management == self.reg.owner.management.principal)

    def principal(self):
        if not self.available(self.reg.book):
            raise ValueError("permission_denied")
        return sha(canonical([self.reg.owner.origin, self.reg.management]))

    def inspect(self, plan):
        self.reg.inspect(plan)
        self.ops.provider.access.require(CHANGE)

    def authorize(self, plan, epoch):
        self.inspect(plan)
        self.ops.provider.authorize(plan, epoch)
        book = self.reg.book
        if self.principal() != plan.principal:
            raise ValueError("permission_denied")
        step, = plan.steps
        row = book.execution._target(step.workflow_id, step.revision, "change")
        if (target_key(row.manifest) != step.target_digest
                or row.manifest.n8n_workflow_id != step.n8n_workflow_id
                or row.manifest.publication_fingerprint != step.publication_fingerprint):
            raise ValueError("stale_revision")
        return row

    def check_decision(self, plan):
        with self.ops.core.lock:
            row = self.authorize(plan, plan.policy_epoch)
        self.reg.verify(row.manifest)

    def prepare(self, slug, revision, data, key, check_current=None):
        epoch = self.ops.check(None)
        self.ops.provider.access.require(CHANGE, epoch)
        payload = sha(canonical([slug, revision, data]))

        def build(oid, profile, expires):
            with self.ops.core.lock:
                book = self.reg.book
                principal = self.principal()
                target = book.execution._target(slug, revision, "change").manifest
                book._verified_bytes()
            checked = target.validate_input(data)
            self.reg.verify(target)
            step = WorkflowStep(workflow_id=slug, revision=revision, target_digest=target_key(target),
                                n8n_workflow_id=target.n8n_workflow_id,
                                publication_fingerprint=target.publication_fingerprint,
                                input_json=canonical(checked))
            return WorkflowPlan(device_id=self.ops.provider.device_id, instance_id=self.ops.provider.instance_id,
                                profile=profile, operation_id=oid, policy_epoch=epoch, expires=expires,
                                steps=(step,), principal=principal, idempotency_key=key)

        def check():
            self.ops.provider.access.require(CHANGE, epoch)
            if check_current:
                check_current()

        return self.ops._prepare("workflow_change", key, payload, build, epoch, provider=True, authorize=check)

    def receipt(self, oid, *, cancel=False, include_result=False):
        with self.ops.core.lock:
            op = self.ops.get(oid, remote=True)
            if not isinstance(op.plan, WorkflowPlan):
                raise ValueError("permission_denied")
            step, = op.plan.steps
            job = None
            if op.task_id:
                row = self.ops.core.run(lambda db: db.execute(
                    "SELECT result FROM jobs WHERE id=? AND params=? AND owner=? AND kind='operation'",
                    (op.task_id, oid, self.ops.profile)).fetchone())
                if not row:
                    raise ValueError("needs_review")
                if row[0]:
                    job = json.loads(row[0])
            if cancel and not job:
                op = self.ops.cancel(oid, remote=True)
            url = None
            if op.state == "awaiting_approval" and self.available(self.reg.book):
                url = self.reg.owner.url(oid)
            summary = Receipt(operation_id=oid, workflow_id=step.workflow_id, revision=step.revision,
                              digest=op.digest, expires_at=op.plan.expires, state=op.state,
                              task_id=op.task_id, error=op.error, approval_url=url,
                              dispatched=bool(job), reconciled=job.get("reconciled") if job else None)
            if include_result:
                data = job.get("result") if job and op.state == "succeeded" else None
                return dict(**summary.model_dump(), result=data)
            return summary

    def listing(self, query):
        with self.ops.core.lock:
            page = self.ops.page(query.cursor, query.limit, remote=True)
            items = [self.receipt(op.plan.operation_id) for op in page["items"]
                     if isinstance(op.plan, WorkflowPlan)]
            return Receipts(items=items, next_cursor=page["next_cursor"])

    def invalidate(self, db, slug, reason):
        rows = db.execute(
            "SELECT id FROM operations WHERE kind='workflow_change' "
            "AND state IN ('awaiting_approval','approved') "
            "AND json_extract(manifest,'$.steps[0].workflow_id')=?", (slug,)).fetchall()
        for row in rows:
            self.ops._finish(db, row[0], "failed", reason)

    def record(self, db, oid, event, result):
        # Same transaction as history.record. A non-null job result permanently
        # consumes dispatch, including a crash before the first byte was sent.
        if event == "dispatch":
            changed = db.execute(
                "UPDATE jobs SET result=? WHERE id=(SELECT task_id FROM operations WHERE id=?) "
                "AND result IS NULL AND checkpoint=0", (canonical(dict(dispatched=True)), oid))
            if changed.rowcount != 1:
                raise ValueError("needs_review")
        elif event == "ok" or event.startswith("reconciled."):
            receipt = dict(dispatched=True, result=result)
            if event != "ok":
                receipt["reconciled"] = event.split(".")[1]
            changed = db.execute(
                "UPDATE jobs SET result=? WHERE id=(SELECT task_id FROM operations WHERE id=?) "
                "AND result=?", (canonical(receipt), oid, canonical(dict(dispatched=True))))
            if changed.rowcount != 1:
                raise ValueError("needs_review")

    def apply(self, plan, index, authorize):
        started = monotonic()
        oid = plan.operation_id
        step, = plan.steps
        inputs = json.loads(step.input_json)
        attempt = _Attempt(oid, step.workflow_id)
        with self.ops.core.lock:
            row = self.authorize(plan, plan.policy_epoch)
            execution = self.reg.book.execution
            if oid in execution._active:
                raise ValueError("busy")
            execution._active[oid] = attempt

        def check():
            current = authorize()
            if current.plan != plan or current.steps != ["intent"]:
                raise ValueError("conflict")

        try:
            execution._invoke(row, attempt, inputs, started, plan.policy_epoch, check, plan)
        except WorkflowError as exc:
            if exc.dispatched:
                raise ValueError("needs_review") from None
            raise
        return "applied"

    def reconcile(self, plan, index):
        # Startup cannot infer an external effect. Execution.reconcile accepts
        # independent evidence only, never a caller's assertion or another POST.
        return "unknown"

    def discard(self, oid):
        pass

    def rollback(self, *args):
        raise ValueError("unsupported")
