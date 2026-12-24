"""Versioned single-step plans. Only the trusted owner boundary can decide."""

from functools import lru_cache
import time
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, field_serializer

from marvin.core.config import Model
from marvin.core.operations import GamingPlan, Digest, Id, Operation, Operations, SAFE_ERRORS
from marvin.core.storage import audit
from .n8n.catalogue import Change, Head, Revision
from .n8n.manifest import Identifier, Slug


class Binding(Model, frozen=True):
    device_id: str
    instance_id: str
    profile: Digest
    operation_id: Id
    grants: (tuple[Literal["server_operations"], Literal["server_service_change"]]
             | tuple[Literal["server_operations"], Literal["server_command"]]
             | tuple[Literal["server_command"]]
             | tuple[Literal["server_command"], Literal["server_admin"]]
             | tuple[Literal["server_operations"], Literal["server_workflow_change"]]
             | tuple[Literal["server_operations"], Literal["server_gaming"]]
             | tuple[Literal["server_operations"]])
    policy_epoch: int
    expires: int


class SyntheticStep(Model, frozen=True):
    target: Literal["synthetic"] = "synthetic"
    identity: Literal["synthetic-v1"] = "synthetic-v1"
    before: Literal["idle"] = "idle"
    after: Literal["active", "paused"]
    verify: Literal["compare_result"] = "compare_result"


class ServerPlan(Binding, frozen=True):
    version: Literal[1] = 1
    grants: tuple[Literal["server_operations"], Literal["server_service_change"]]
    provider: Literal["linux"] = "linux"
    action: Literal["synthetic_transition"] = "synthetic_transition"
    risk: Literal["control"] = "control"
    steps: tuple[SyntheticStep]
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]


class ShellPlan(Binding, frozen=True):
    version: Literal[1] = 1
    provider: Literal["linux"] = "linux"
    action: Literal["linux_command"] = "linux_command"
    risk: Literal["control"] = "control"
    grants: (tuple[Literal["server_operations"], Literal["server_command"]] | tuple[Literal["server_command"]])
    session: Id
    # Keep the actual command and working directory out of persistent storage.
    steps: tuple[Digest]


class AdminPlan(ShellPlan, frozen=True):
    action: Literal["linux_admin"] = "linux_admin"
    grants: tuple[Literal["server_command"], Literal["server_admin"]]


class RootPlan(ShellPlan, frozen=True):
    action: Literal["linux_root"] = "linux_root"
    script_sha256: Digest
    parameters_sha256: Digest
    challenge: Digest
    approve_by: int


class RegistrationStep(Model, frozen=True):
    before: Head
    change: Change
    revision: int = Field(ge=0)
    digest: Digest

    @field_serializer("change")
    def compact(self, value, info):
        return value.model_dump(mode=info.mode, exclude_none=True)


class RegistrationPlan(Binding, frozen=True):
    version: Literal[1] = 1
    provider: Literal["n8n"] = "n8n"
    action: Literal["catalog_registration"] = "catalog_registration"
    grants: tuple[Literal["server_operations"]] = ("server_operations",)
    risk: Literal["control"] = "control"
    source: Literal["management", "operator"]
    principal: Digest
    steps: tuple[RegistrationStep]
    idempotency_key: Digest


class WorkflowStep(Model, frozen=True):
    workflow_id: Slug
    revision: Revision
    n8n_workflow_id: Identifier
    publication_fingerprint: Digest
    target_digest: Digest
    input_json: str


class WorkflowPlan(Binding, frozen=True):
    version: Literal[1] = 1
    provider: Literal["n8n"] = "n8n"
    action: Literal["workflow_change"] = "workflow_change"
    grants: tuple[Literal["server_operations"], Literal["server_workflow_change"]] = (
        "server_operations", "server_workflow_change")
    risk: Literal["control"] = "control"
    steps: tuple[WorkflowStep]
    principal: Digest
    idempotency_key: str = Field(min_length=1, max_length=128)


class Receipt(Binding, frozen=True):
    digest: Digest
    state: str
    error: str | None
    task_id: Id | None
    summary: Literal["Синтетическая смена состояния"] = "Синтетическая смена состояния"


class OwnerDecision(Binding, frozen=True):
    digest: Digest
    allow: bool


class ServerOperation(Operation):
    plan: ServerPlan | RegistrationPlan | WorkflowPlan | ShellPlan | AdminPlan | RootPlan | GamingPlan

    def binding(self):
        return dict(self.plan.model_dump(include=set(Binding.model_fields)), digest=self.digest)


class SyntheticProvider:
    def __init__(self, access, device_id, instance_id):
        self.access = access
        self.device_id = device_id
        self.instance_id = instance_id

    def inspect(self, plan):
        if plan.device_id != self.device_id:
            raise ValueError("permission_denied")
        for grant in plan.grants:
            self.access.require(grant)

    def authorize(self, plan, epoch):
        if (plan.device_id != self.device_id or plan.instance_id != self.instance_id
                or plan.policy_epoch != epoch):
            raise ValueError("permission_denied")
        for grant in plan.grants:
            self.access.require(grant, epoch)
        if plan.expires <= time.time():
            raise ValueError("expired_plan")

    def simulate(self, step):
        # Pure transition. No lookup of a real service or persistent target.
        return step.after

    def apply(self, plan, index, authorize):
        step = plan.steps[index]
        authorize()
        try:
            observed = self.simulate(step)
        except Exception:
            # Even a "cancelled" error after dispatch cannot prove non-execution.
            raise ValueError("needs_review") from None
        if observed != step.after:
            raise ValueError("needs_review")
        return "applied"

    def reconcile(self, plan, index):
        # No independent observation exists after process loss.
        return "unknown"

    def discard(self, oid):
        # Preparation never stages any resources.
        pass

    def rollback(self, operations, op, key, epoch):
        raise ValueError("unsupported")


class PlanV1:
    # Keep the model_validate_json boundary used by Core's version dispatcher.
    adapter = TypeAdapter(
        Annotated[ServerPlan | RegistrationPlan | WorkflowPlan | ShellPlan | AdminPlan | RootPlan, Field(discriminator="action")]
    )

    def __init__(self):
        # Eight reads per approved change. Reuse only the exact frozen plan,
        # never the digest check, authorization, state or decision.
        self.model_validate_json = lru_cache(maxsize=1)(self.adapter.validate_json)


class ServerOperations(Operations):
    safe_errors = SAFE_ERRORS | {"workflow_publication_changed", "workflow_publication_unverified",
                                 "workflow_limit_exceeded", "catalogue_write_failed", "stale_revision",
                                 "size_limit", "n8n_unavailable", "workflow_disabled", "workflow_not_found"}
    operation_type = ServerOperation

    def __init__(self, jobs, access, device_id, instance_id):
        self.plan_types = {1: PlanV1(), 5: GamingPlan}
        super().__init__(jobs.core, None, lambda epoch: access.require("server_operations", epoch))
        self.jobs = jobs
        # The locked profile's /proc/self/fd number can change on each open.
        self.job_owner = jobs.owner = self.profile
        self.provider = SyntheticProvider(access, device_id, instance_id)
        self.register_provider("synthetic_transition", self.provider)
        from .n8n.change import Changes
        from .n8n.registration import RegistrationProvider

        self.registration = RegistrationProvider(self)
        self.changes = Changes(self)
        self.register_provider("workflow_change", self.changes)
        self.register_provider("catalog_registration", self.registration)

    def _check_operation(self, kind, epoch):
        # The owner granted execution and tracking of Linux commands only.
        # Never toggle the generic Operations right for other providers.
        if kind in ("linux_command", "linux_root", "linux_admin") and getattr(self.providers.get(kind), "unified", False):
            if kind == "linux_admin":
                self.provider.access.require("server_admin", epoch)
            return self.provider.access.require("server_command", epoch)
        return super()._check_operation(kind, epoch)

    def expire_waiting(self, db):
        super().expire_waiting(db)
        for row in db.execute(
            "SELECT id FROM operations WHERE state='awaiting_approval' AND kind='linux_root' "
            "AND json_extract(manifest,'$.approve_by')<=?", (int(time.time()),)
        ).fetchall():
            self._finish(db, row[0], "expired", "expired_plan")

    def _finish(self, db, oid, state, error=None):
        shell = self.providers.get("linux_command")
        if shell is not None:
            summary = shell.finished.pop(oid, None)
            shell.discard(oid)
            if summary is not None:
                status = summary.status
                if status == "exited":
                    if summary.exit_code != 0:
                        state, error = "failed", "nonzero_exit" if summary.signal is None else "signal"
                elif status == "cancelled":
                    state, error = "cancelled", status
                elif status in ("timeout", "launch_failed", "approval_invalid", "precheck_failed",
                                 "guard_unavailable", "recovery_blocked"):
                    state, error = "failed", status
                else:
                    state, error = "needs_review", status
                db.execute("UPDATE jobs SET result=?, checkpoint=1 WHERE id=(SELECT task_id FROM operations WHERE id=?)",
                           (summary.model_dump_json(exclude={"stdout", "stderr"}), oid))
                db.execute("UPDATE operation_steps SET state=? WHERE operation_id=?", (status, oid))
                audit(db, "command." + status, oid)
        super()._finish(db, oid, state, error)

    def _authorize(self, db, op, epoch):
        super()._authorize(db, op, epoch)
        if op.state == "running":
            # The digest binds the plan. Also verify the queue record that
            # carries this decision, including absence of a prior checkpoint.
            linked = db.execute(
                "SELECT 1 FROM jobs WHERE id=? AND owner=? AND kind='operation' AND params=? "
                "AND state IN ('queued','running') AND checkpoint=0",
                (op.task_id, self.profile, op.plan.operation_id),
            ).fetchone()
            if not linked:
                raise ValueError("needs_review")

    def prepare(self, key: str, after: Literal["active", "paused"], epoch=None) -> Receipt:
        epoch = self.check(epoch)
        self.provider.access.require("server_service_change", epoch)
        step = SyntheticStep(after=after)

        def build(oid, profile, expires):
            return ServerPlan(
                device_id=self.provider.device_id, instance_id=self.provider.instance_id,
                profile=profile, operation_id=oid, policy_epoch=epoch, expires=expires,
                grants=("server_operations", "server_service_change"),
                steps=(step,), idempotency_key=key,
            )

        op = self.prepare_provider("synthetic_transition", key, step.model_dump(), build, epoch)
        return self.receipt(op.plan.operation_id)

    def receipt(self, oid: str) -> Receipt:
        with self.core.lock:
            op = self.get(oid, remote=True)
            if not isinstance(op.plan, ServerPlan):
                raise ValueError("unsupported")
            return Receipt(**op.binding(), state=op.state, error=op.error, task_id=op.task_id)

    def decide(self, decision: OwnerDecision, *, operator_uid=None):
        # The caller is the trusted owner boundary. A receipt is never consent.
        if type(decision) is not OwnerDecision or type(decision.allow) is not bool:
            raise ValueError("invalid_decision")
        with self.core.lock:
            op = self.get(decision.operation_id)
            if decision.model_dump(exclude={"allow"}) != op.binding():
                raise ValueError("conflict")
            if isinstance(op.plan, (ShellPlan, WorkflowPlan)):
                raise ValueError("permission_denied")
            if isinstance(op.plan, GamingPlan):
                import os
                if operator_uid != os.geteuid():
                    raise ValueError("permission_denied")
                self.core.run(audit, "gaming.owner_request", f"{operator_uid}:{decision.operation_id}")
            if isinstance(op.plan, RegistrationPlan):
                self.registration.require_operator(operator_uid)
                self.core.run(audit, "catalogue.owner_request", f"{operator_uid}:{decision.operation_id}")
            self._decide(decision)

    def decide_browser(self, decision: OwnerDecision, owner, session, challenge):
        with self.core.lock:
            if owner is None or owner is not self.registration.owner or type(decision) is not OwnerDecision:
                raise ValueError("permission_denied")
            op = self.get(decision.operation_id)
            effect = isinstance(op.plan, WorkflowPlan)
            if (not (effect or isinstance(op.plan, RegistrationPlan) and op.plan.source == "management")
                    or decision.model_dump(exclude={"allow"}) != op.binding()
                    or op.state != "awaiting_approval"):
                raise ValueError("conflict")
            self.providers[op.plan.action].authorize(op.plan, op.plan.policy_epoch)
            owner.consume(session, challenge, op)
            self.core.run(audit, "workflow.owner_browser" if effect else "catalogue.n8n_owner_browser",
                          decision.operation_id)
            self._decide(decision)

    def _decide(self, decision):
        super().decide(decision.operation_id, decision.digest, decision.allow)
        worker = self.jobs.worker
        if decision.allow and worker and not worker.done():
            worker.get_loop().call_soon_threadsafe(self.jobs.wake.set)
