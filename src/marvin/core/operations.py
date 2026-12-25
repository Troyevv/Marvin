"""Durable approved operations. A committed intent always precedes an effect."""

import hashlib
import json
import time
from typing import Annotated, Literal
from uuid import uuid4

import pysqlite3
from pydantic import Field

from .command_plan import CommandPlan, CommandSummary
from .config import Model
from .file_plan import FilePlan
from .lifecycle_plan import LifecyclePlan
from .marker_plan import Scope, Slot, Step, Value
from .models import now
from .storage import audit

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ACTIVE = ("awaiting_approval", "approved", "running")
X4_ERRORS = {
    "x4_dock_blocked",
    "x4_dock_unknown",
    "x4_no_pilot",
    "x4_occupied",
    "x4_order_locked",
    "x4_paused",
    "x4_deadline",
    "x4_group",
    "x4_chain",
    "x4_cancel_locked",
    "x4_exchange",
    "x4_stock",
    "x4_capacity",
    "x4_reserved",
    "x4_rule",
    "x4_refused",
    "x4_incomplete",
    "x4_disconnected",
    "x4_world",
    "x4_unavailable",
}
SAFE_ERRORS = {
    *X4_ERRORS,
    "busy",
    "permission_denied",
    "expired_plan",
    "stale_target",
    "cancelled",
    "unsupported",
    "helper_unavailable",
    "local_action_required",
    "verification_timeout",
    "restart_required",
    "needs_review",
    "conflict",
}


class Plan(Model, frozen=True):
    version: Literal[1] = 1
    operation_id: Id
    profile: Digest
    action: Literal["set_probe_dword"] = "set_probe_dword"
    scope: Scope
    steps: Annotated[tuple[Step, ...], Field(min_length=1, max_length=2)]
    expires: int
    rollback_of: Id | None = None
    idempotency_key: str
    risk: Literal["user_registry", "machine_registry"]
    elevation: bool
    reversible: Literal[True] = True


class GamingStep(Model, frozen=True):
    # Immutable adapter intent. Validation and rendering belong to Gaming.
    effect: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    subject: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    arguments_json: str = Field("", max_length=4096)
    precondition: Digest | None = Field(None, exclude_if=lambda v: v is None)
    caption: str = Field("", max_length=128, exclude_if=lambda v: not v)
    summary: str = Field("", max_length=512, exclude_if=lambda v: not v)
    description: str = Field("", max_length=512)
    value: int | None = None  # Read plans already stored by the initial v5 preview.


class GamingPlan(Model, frozen=True):
    version: Literal[5] = 5
    action: Literal["gaming_action"] = "gaming_action"
    risk: Literal["control"] = "control"
    elevation: Literal[False] = False
    reversible: Literal[False] = False
    rollback_of: None = None
    operation_id: Id
    profile: Digest
    device_id: str
    instance_id: str
    grants: tuple[Literal["operations"], Literal["gaming_read"]] | tuple[Literal["server_operations"], Literal["server_gaming"]]
    policy_epoch: int
    expires: int
    source_id: Id
    permit: Id
    game: str
    producer: str
    stream: str
    stream_epoch: int
    campaign: str
    branch: str
    session: str
    revision: int
    view_revision: Id
    steps: tuple[GamingStep]
    idempotency_key: str


class Operation(Model):
    plan: Plan | FilePlan | LifecyclePlan | CommandPlan
    digest: Digest
    state: str
    error: str | None
    task_id: Id | None
    steps: list[str]


class GamingOperation(Operation):
    # The legacy Operations tools retain their original schemas.
    plan: GamingPlan


def canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def MarkerRegistry():
    # Keep the existing Windows factory/patch point out of headless startup.
    from .markers import MarkerRegistry as Backend

    return Backend()


class Operations:
    safe_errors = SAFE_ERRORS
    plan_types = {1: Plan, 2: FilePlan, 3: LifecyclePlan, 4: CommandPlan, 5: GamingPlan}
    operation_type = Operation

    def __init__(self, core, system, check, backend=None, *, imported_from=None):
        self.providers = {}
        self.system = system
        self.core, self.check = core, check
        self.backend = backend
        if Plan in self.plan_types.values():
            self.backend = backend or MarkerRegistry()
        self.job_owner = core.path.parent.name
        self.proposal_check = None
        self.review_observation = None
        self.profile = sha(str(core.path.parent.resolve()))
        self.history_profile = sha(str(imported_from.resolve())) if imported_from else self.profile

    def register_provider(self, action, provider):
        if action in self.providers or action == "set_probe_dword":
            raise ValueError("conflict")
        self.providers[action] = provider

    def prepare_provider(self, action, key, fingerprint, build, epoch):
        if action not in self.providers:
            raise ValueError("unsupported")
        return self._prepare(action, key, fingerprint, build, epoch, provider=True)

    def _view(self, db, oid, *, history=False):
        row = db.execute("SELECT * FROM operations WHERE id=?", (oid,)).fetchone()
        if row is None:
            raise ValueError("source_unavailable")
        if sha(row["manifest"]) != row["digest"]:
            raise ValueError("conflict")
        model = self.plan_types.get(json.loads(row["manifest"]).get("version", 1))
        if model is None:
            raise ValueError("unsupported")
        plan = model.model_validate_json(row["manifest"])
        allowed = (self.profile, self.history_profile) if history else (self.profile,)
        if plan.operation_id != oid or plan.profile not in allowed:
            raise ValueError("permission_denied")
        steps = [
            r[0]
            for r in db.execute(
                "SELECT state FROM operation_steps WHERE operation_id=? ORDER BY ordinal",
                (oid,),
            )
        ]
        result_type = self.operation_type
        if result_type is Operation and isinstance(plan, GamingPlan):
            result_type = GamingOperation
        return result_type(
            plan=plan,
            digest=row["digest"],
            state=row["state"],
            error=row["error"],
            task_id=row["task_id"],
            steps=steps,
        )

    def history(self, cursor, limit):
        def read(db):
            rows = db.execute(
                "SELECT id,at,event,object_id FROM audit WHERE id>? ORDER BY id LIMIT ?",
                (cursor, limit + 1),
            ).fetchall()
            return {
                "items": [dict(row) for row in rows[:limit]],
                "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            }

        return self.core.run(read)

    def expire_waiting(self, db):
        for row in db.execute(
            "SELECT id FROM operations WHERE state='awaiting_approval' AND json_extract(manifest,'$.expires')<=?",
            (int(time.time()),),
        ).fetchall():
            self._finish(db, row[0], "expired", "expired_plan")

    def can_inspect(self, op):
        if isinstance(op.plan, GamingPlan):
            # Only the scoped gaming status route can disclose a game intent.
            return False
        if isinstance(op.plan, Plan):
            return True
        provider = self.providers.get(op.plan.action)
        if provider:
            try:
                provider.inspect(op.plan)
                return True
            except (OSError, ValueError):
                pass
        return False

    def get(self, oid, remote=False):
        self.core.run(self.expire_waiting)
        op = self.core.run(lambda db: self._view(db, oid, history=True))
        if remote and not self.can_inspect(op):
            raise ValueError("permission_denied")
        return op

    def local_details(self, oid):
        op = self.get(oid)
        data = op.model_dump(mode="json")
        provider = self.providers.get(op.plan.action)
        if provider and isinstance(op.plan, FilePlan):
            data["file_results"] = provider.report(op)
            data["cleanup_targets"] = provider.targets(op.plan)
        if isinstance(op.plan, GamingPlan) and op.plan.game == "x4" and op.state == "cancelled":
            data["denied"] = self.core.run(lambda db: bool(db.execute(
                "SELECT 1 FROM audit WHERE event='operation.denied' AND object_id=?", (oid,)).fetchone()))
        if isinstance(op.plan, CommandPlan) and op.task_id:
            data["command_result"] = self.command_summary(op.task_id)
        return data

    def command_summary(self, task):
        row = self.core.run(lambda db: db.execute(
            "SELECT result FROM jobs WHERE id=? AND kind='operation'", (task,)
        ).fetchone())
        return json.loads(row[0]) if row and row[0] else None

    def page(self, cursor, limit, remote=False):
        def fetch(db):
            self.expire_waiting(db)
            rows = db.execute(
                "SELECT rowid,id FROM operations WHERE rowid>? AND json_extract(manifest,'$.profile') IN (?,?) ORDER BY rowid LIMIT ?",
                (cursor, self.profile, self.history_profile, limit + 1),
            ).fetchall()
            items = [self._view(db, r["id"], history=True) for r in rows[:limit]]
            return {
                "items": [op for op in items if not remote or (not isinstance(op.plan, CommandPlan) and self.can_inspect(op))],
                "next_cursor": rows[limit - 1][0] if len(rows) > limit else None,
            }

        return self.core.run(fetch)

    def _check_operation(self, kind, epoch):
        self.check(epoch)

    def _prepare(self, kind, key, payload, build, epoch, *, provider=False, proposal=None, authorize=None):
        def existing(db):
            self.expire_waiting(db)
            self._check_operation(kind, epoch)
            if authorize:
                authorize()
            old = db.execute(
                "SELECT id,payload FROM operations WHERE owner=? AND kind=? AND request_key=?",
                (self.profile, kind, key),
            ).fetchone()
            if old:
                if old["payload"] != canonical(payload):
                    raise ValueError("conflict")
                previous = self._view(db, old["id"])
                if isinstance(previous.plan, GamingPlan) and provider:
                    self.providers[kind].inspect(previous.plan)
                elif not self.can_inspect(previous):
                    raise ValueError("permission_denied")
                return previous
            if (
                db.execute(
                    "SELECT count(*) FROM operations WHERE state='awaiting_approval'"
                ).fetchone()[0]
                >= 16
            ):
                raise ValueError("queue_full")
            return None

        # Shell discovery and file preconditions may block. Do not retain Core's
        # writer or its lock while a module prepares its immutable manifest.
        prepared = None
        if provider:
            old = self.core.run(existing)
            if old:
                return old
            prepared = build(uuid4().hex, self.profile, int(time.time()) + 300)

        def insert(db):
            old = existing(db)
            if old:
                return old
            if provider:
                plan = prepared
                steps = plan.steps
                self.providers[plan.action].authorize(plan, epoch)
                if isinstance(plan, CommandPlan) and plan.session_id:
                    # Follow-ups do not occupy the bounded local approval queue.
                    if len(self._session_work(db, plan.session_id)) >= 16:
                        raise ValueError("queue_full")
            else:
                scope, steps, parent = build(db)
                if not steps:
                    raise ValueError("conflict")
                expires = int(time.time()) + 300
                if proposal:
                    expires = min(expires, int(proposal["expires"]))
                plan = Plan(
                    operation_id=uuid4().hex,
                    profile=self.profile,
                    scope=scope,
                    steps=tuple(steps),
                    expires=expires,
                    rollback_of=parent,
                    idempotency_key=key,
                    risk="machine_registry" if scope == "machine" else "user_registry",
                    elevation=scope == "machine",
                )
            raw = canonical(plan.model_dump(mode="json"))
            self._check_operation(kind, epoch)
            db.execute(
                "INSERT INTO operations(id,owner,kind,request_key,payload,manifest,digest,epoch,state) VALUES (?,?,?,?,?,?,?,?,'awaiting_approval')",
                (
                    plan.operation_id,
                    self.profile,
                    kind,
                    key,
                    canonical(payload),
                    raw,
                    sha(raw),
                    epoch,
                ),
            )
            db.executemany(
                "INSERT INTO operation_steps VALUES (?,?,'pending')",
                [(plan.operation_id, i) for i in range(len(steps))],
            )
            if proposal:
                authorize()
                db.execute("INSERT INTO operation_proposals VALUES (?,?,?,?,?,?)",
                    (plan.operation_id,sha(raw),proposal["id"],proposal["provider"],proposal["observed"],proposal["reason"]))
            audit(db, "operation.prepared", plan.operation_id)
            if isinstance(plan, CommandPlan) and plan.session_id:
                # The provider has verified this session in the same writer transaction.
                # Never expose a follow-up as a pending local approval.
                self._enqueue(db, plan.operation_id, sha(raw), session=True)
            return self._view(db, plan.operation_id)

        try:
            op = self.core.run(insert)
        finally:
            # Also remove staged text if two concurrent requests bound the same key.
            if prepared is not None and not self.core.run(
                lambda db: db.execute(
                    "SELECT 1 FROM operations WHERE id=?", (prepared.operation_id,)
                ).fetchone()
            ):
                self.providers[kind].discard(prepared.operation_id)
        return op

    def prepare(self, key, scope: Scope, slots: list[Slot], value: Value, epoch, *, proposal=None, authorize=None):
        if len(set(slots)) != len(slots) or (scope == "machine" and len(slots) != 1):
            raise ValueError("invalid_argument")

        def build(db):
            steps = []
            for slot in sorted(slots):
                before = self.backend.read(scope, slot)
                if before != value:
                    steps.append(Step(slot=slot, before=before, after=value))
            return scope, steps, None

        return self._prepare("initiative_set" if proposal else "set", key, [scope, sorted(slots), value], build, epoch, proposal=proposal, authorize=authorize)

    def rollback(self, oid, key, epoch):
        op = self.get(oid)
        if op.plan.profile != self.profile:
            raise ValueError("permission_denied")
        if isinstance(op.plan, (LifecyclePlan, CommandPlan)):
            raise ValueError("unsupported")
        if not isinstance(op.plan, Plan):
            provider = self.providers.get(op.plan.action)
            if provider is None:
                raise ValueError("unsupported")
            return provider.rollback(self, op, key, epoch)

        def build(db):
            op = self._view(db, oid)
            if op.state not in ("succeeded", "partially_succeeded", "cancelled"):
                raise ValueError("conflict")
            steps = []
            for s, state in reversed(list(zip(op.plan.steps, op.steps, strict=True))):
                if state == "applied":
                    saved = self.system.run(
                        lambda db, s=s: db.execute(
                            "SELECT digest,before_value FROM marker_recovery WHERE operation_id=? AND slot=?",
                            (oid, s.slot),
                        ).fetchone()
                    )
                    if saved is None or tuple(saved) != (op.digest, s.before):
                        raise ValueError("needs_review")
                    if self.backend.read(op.plan.scope, s.slot) != s.after:
                        raise ValueError("stale_target")
                    steps.append(Step(slot=s.slot, before=s.after, after=s.before))
            return op.plan.scope, steps, oid

        return self._prepare("rollback", key, oid, build, epoch)

    def _finish(self, db, oid, state, error=None):
        db.execute(
            "UPDATE operations SET state=?,error=? WHERE id=?", (state, error, oid)
        )
        task_state = {"needs_review": "interrupted", "expired": "failed"}.get(
            state, state
        )
        db.execute(
            "UPDATE jobs SET state=?,error=?,updated=? WHERE id=(SELECT task_id FROM operations WHERE id=?)",
            (task_state, error, now(), oid),
        )
        audit(db, "operation." + state, oid)
        if state == "needs_review" and self.review_observation:
            self.review_observation(db, oid)

    def center(self, compact=False, before=0, *, pending_only=False):
        def read(db):
            self.expire_waiting(db)
            pending = db.execute("SELECT count(*) FROM operations WHERE owner=? AND state='awaiting_approval'",
                                 (self.profile,)).fetchone()[0]
            limit = 3 if compact else 20
            rows = db.execute("""SELECT o.id,o.rowid AS sequence,p.source,p.observed,p.reason,p.event_id,
                (SELECT at FROM audit WHERE event='operation.prepared' AND object_id=o.id ORDER BY id LIMIT 1) AS proposed_at
                FROM operations o LEFT JOIN operation_proposals p ON o.id=p.operation_id AND o.digest=p.digest
                WHERE o.owner=? AND (?=0 OR o.state='awaiting_approval') AND (?=0 OR o.rowid<?)
                ORDER BY o.rowid DESC LIMIT ?""",(self.profile,int(compact or pending_only),before,before,limit+1)).fetchall()
            items = []
            for row in rows[:limit]:
                op = self._view(db,row["id"])
                items.append(dict(op.model_dump(mode="json"), source=row["source"], observed=row["observed"],
                                  reason=row["reason"], event_id=row["event_id"], proposed_at=row["proposed_at"]))
            return dict(pending=pending,items=items,next_cursor=rows[limit-1]["sequence"] if len(rows)>limit else None)
        return self.core.run(read)

    def activity(self):
        def fetch(db):
            rows = db.execute(
                "SELECT id FROM operations WHERE owner=? ORDER BY (state='running') DESC, rowid DESC LIMIT 5",
                (self.profile,),
            )
            items = []
            for row in rows:
                try:
                    op = self._view(db, row[0])
                except ValueError:
                    items.append(
                        {
                            "title": "Системная операция",
                            "state": "needs_review",
                            "verified": 0,
                            "total": None,
                            "error": "conflict",
                        }
                    )
                    continue
                goal = "Откат" if op.plan.rollback_of else "Изменение"
                hive = "HKLM" if op.plan.elevation else "HKCU"
                if isinstance(op.plan, GamingPlan):
                    title = "Игровое действие · " + op.plan.game
                elif isinstance(op.plan, FilePlan):
                    title = f"Файловая операция · {len(op.plan.steps)}"
                elif isinstance(op.plan, CommandPlan):
                    title = ("Администратор · " if op.plan.elevation else "Команда · ") + op.plan.steps[0].shell
                elif isinstance(op.plan, LifecyclePlan):
                    step = op.plan.steps[0]
                    verb = {"launch": "Запуск", "close": "Закрытие", "terminate": "Завершение", "uninstall": "Удаление"}[step.method]
                    title = f"{verb} · {step.name}"
                else:
                    slots = ", ".join(step.slot for step in op.plan.steps)
                    title = f"{goal} DWORD {hive} · {slots}"
                items.append(
                    {
                        "id": op.plan.operation_id,
                        "title": title,
                        "state": op.state,
                        "verified": op.steps.count("applied"),
                        "total": len(op.steps),
                        "error": op.error,
                    }
                )
            return items

        return self.core.run(fetch)

    def pending(self, review_id=None, *, local_details=False):
        def fetch(db):
            for row in db.execute(
                """SELECT id,epoch FROM operations WHERE state='awaiting_approval' AND
                   (id=? OR NOT EXISTS (SELECT 1 FROM operation_proposals WHERE operation_id=operations.id))
                   ORDER BY (id=?) DESC,rowid""",(review_id,review_id)
            ).fetchall():
                try:
                    op = self._view(db, row[0])
                    self._authorize(db, op, row[1])
                    data = op.model_dump(mode="json")
                    if local_details and isinstance(op.plan, FilePlan):
                        data["cleanup_targets"] = self.providers[
                            op.plan.action
                        ].targets(op.plan)
                        data["file_preview"] = self.providers[op.plan.action].preview(
                            op.plan
                        )
                    return data
                except ValueError as exc:
                    reason = str(exc)
                    self._finish(
                        db,
                        row[0],
                        "expired" if reason == "expired_plan" else "cancelled",
                        reason if reason in SAFE_ERRORS else "conflict",
                    )
            return None

        return self.core.run(fetch)

    def _authorize(self, db, op, epoch):
        self._check_operation(getattr(op.plan, "action", None), epoch)
        if not isinstance(op.plan, Plan):
            provider = self.providers.get(op.plan.action)
            if provider is None:
                raise ValueError("unsupported")
            provider.authorize(op.plan, epoch)
        deadline = op.plan.expires
        if (
            isinstance(op.plan, FilePlan)
            and op.state == "running"
            and op.plan.steps[0].method == "cleanup_batch"
        ):
            deadline += min(24 * 3600, op.plan.steps[0].target_count * 2)
        if deadline <= time.time():
            raise ValueError("expired_plan")
        proposal = db.execute("SELECT event_id,digest FROM operation_proposals WHERE operation_id=?",
                              (op.plan.operation_id,)).fetchone()
        if proposal:
            if proposal["digest"] != op.digest:
                raise ValueError("conflict")
            if self.proposal_check is None:
                raise ValueError("source_unavailable")
            self.proposal_check(proposal["event_id"])

    def _enqueue(self, db, oid, digest, *, session=False):
        task = uuid4().hex
        db.execute(
            "INSERT INTO jobs(id,owner,kind,params,state,created,updated) VALUES (?,?,'operation',?,'queued',?,?)",
            (task, self.job_owner, oid, now(), now()),
        )
        db.execute(
            "UPDATE operations SET state='approved',task_id=?,decision_hash=?,decision_at=? WHERE id=?",
            (task, digest, now(), oid),
        )
        audit(db, "operation.session_authorized" if session else "operation.approved", oid)

    def decide(self, oid, digest, allow, *, start_session=False, minutes=10):
        def decide(db):
            op = self._view(db, oid)
            if op.state != "awaiting_approval" or op.digest != digest:
                raise ValueError("conflict")
            if start_session and (not allow or not isinstance(op.plan, CommandPlan)
                                  or op.plan.elevation or not op.plan.verification_code):
                raise ValueError("invalid_argument")
            if not allow:
                audit(db, "operation.denied", oid)
                self._finish(db, oid, "cancelled", "permission_denied")
                return
            epoch = db.execute(
                "SELECT epoch FROM operations WHERE id=?", (oid,)
            ).fetchone()[0]
            try:
                self._authorize(db, op, epoch)
            except ValueError as exc:
                if not isinstance(op.plan, GamingPlan) or not op.plan.steps[0].precondition:
                    raise
                # A target can change between the last UI poll and the click.
                # Commit the same terminal result pending() would have recorded.
                reason = str(exc)
                self._finish(db, oid, "expired" if reason == "expired_plan" else "cancelled",
                             reason if reason in SAFE_ERRORS else "conflict")
                return
            self._enqueue(db, oid, digest)
            if start_session:
                provider = self.providers["windows_command"]
                session = provider.new_session(op.plan, epoch, minutes)
                audit(db, "operation.session_started", oid)
                return provider, session

        # Do not publish a session before the approval and job have committed.
        with self.core.lock:
            opened = self.core.run(decide)
            if opened:
                provider, session = opened
                provider.session = session

    def _session_work(self, db, root):
        return db.execute(
            """SELECT id, state, task_id FROM operations WHERE owner=? AND kind='windows_command'
               AND state IN ('approved','running') AND (id=? OR json_extract(manifest,'$.session_id')=?)""",
            (self.profile, root, root),
        ).fetchall()

    def stop_command_session(self, db, root, reason):
        audit(db, "operation.session_" + reason, root)
        for oid, state, task in self._session_work(db, root):
            if state == "running":
                db.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (task,))
                audit(db, "operation.stop_requested", oid)
            else:
                self._finish(db, oid, "cancelled", "cancelled")

    def cancel(self, oid, authorize=None, remote=False):
        def stop(db):
            if authorize:
                authorize()
            op = self._view(db, oid)
            if remote and not self.can_inspect(op):
                raise ValueError("permission_denied")
            if op.state == "running":
                db.execute(
                    "UPDATE jobs SET cancel_requested=1 WHERE id=?", (op.task_id,)
                )
                audit(db, "operation.stop_requested", oid)
            elif op.state in ACTIVE:
                self._finish(db, oid, "cancelled", "cancelled")
            return self._view(db, oid)

        return self.core.run(stop)

    def recover(self):
        def reconcile(db):
            for row in db.execute(
                "SELECT id FROM operations WHERE state IN ('awaiting_approval','approved','running')"
            ).fetchall():
                # An external actor could also have produced the observed value.
                # Record the observation; only a fresh plan can authorize another effect.
                try:
                    op = self._view(db, row[0])
                    for i, (s, status) in enumerate(
                        zip(op.plan.steps, op.steps, strict=True)
                    ):
                        if status == "intent":
                            if not isinstance(op.plan, Plan):
                                handler = self.providers.get(op.plan.action)
                                seen = (
                                    handler.reconcile(op.plan, i)
                                    if handler
                                    else "unknown"
                                )
                                db.execute(
                                    "UPDATE operation_steps SET state=? WHERE operation_id=? AND ordinal=?",
                                    ("observed_" + seen, row[0], i),
                                )
                                continue
                            current = self.backend.read(op.plan.scope, s.slot)
                            seen = (
                                "before"
                                if current == s.before
                                else "after"
                                if current == s.after
                                else "other"
                            )
                            db.execute(
                                "UPDATE operation_steps SET state=? WHERE operation_id=? AND ordinal=?",
                                ("observed_" + seen, row[0], i),
                            )
                except (ValueError, OSError):
                    pass
                self._finish(db, row[0], "needs_review", "needs_review")

        self.core.run(reconcile)

    def _record_command(self, db, oid, task, result):
        # Persist only the outcome. The provider owns the transient streams.
        status = result.status
        if status == "exited":
            state = "succeeded" if result.exit_code == 0 else "failed"
            error = None if result.exit_code == 0 else "nonzero_exit"
        elif status in ("cancelled", "permission_denied", "uac_cancelled"):
            state, error = "cancelled", status
        elif status in ("termination_unverified", "needs_review"):
            state, error = "needs_review", status
        else:
            state, error = "failed", status
        db.execute("UPDATE jobs SET result=?, checkpoint=1 WHERE id=?", (result.model_dump_json(), task))
        db.execute("UPDATE operation_steps SET state=? WHERE operation_id=?", (status, oid))
        audit(db, "command." + status, oid)
        self._finish(db, oid, state, error)
        return state

    def execute(self, task):
        def claim(db):
            row = db.execute(
                "SELECT id,state FROM operations WHERE task_id=?", (task,)
            ).fetchone()
            if row is None or row["state"] != "approved":
                return None
            db.execute("UPDATE operations SET state='running' WHERE id=?", (row["id"],))
            audit(db, "operation.running", row["id"])
            return row["id"]

        oid = self.core.run(claim)
        if not oid:
            return

        def check(db, starting=False):
            op = self._view(db, oid)
            row = db.execute(
                "SELECT o.epoch,o.decision_hash,j.cancel_requested FROM operations o JOIN jobs j ON j.id=o.task_id WHERE o.id=?",
                (oid,),
            ).fetchone()
            if row is None:
                raise ValueError("needs_review")
            if op.state != "running" or row[2]:
                raise ValueError("cancelled")
            if row[1] != op.digest:
                raise ValueError("conflict")
            if starting and op.plan.expires <= time.time():
                raise ValueError("expired_plan")
            self._authorize(db, op, row[0])
            return op

        def command_check(db):
            # The worker already holds the validated frozen command. Compare the
            # exact stored plan on each poll without decoding its JSON again.
            row = db.execute(
                """SELECT o.epoch,o.state,j.cancel_requested FROM operations o
                   JOIN jobs j ON j.id=o.task_id
                   WHERE o.id=? AND j.id=? AND o.digest=? AND o.decision_hash=? AND o.manifest=?""",
                (oid, task, op.digest, op.digest, manifest),
            ).fetchone()
            if row is None:
                raise ValueError("conflict")
            if row[1] != "running" or row[2]:
                raise ValueError("cancelled")
            self._authorize(db, op, row[0])

        def verify(scope, step):
            try:
                observed = self.backend.read(scope, step.slot)
            except (OSError, ValueError) as exc:
                raise ValueError("needs_review") from exc
            if observed != step.after:
                raise ValueError("needs_review")

        completed = 0
        partial = False
        try:
            op = self.core.run(check, True)
            for i, s in enumerate(op.plan.steps):

                def intent(db, i=i):
                    check(db)
                    db.execute(
                        "UPDATE operation_steps SET state='intent' WHERE operation_id=? AND ordinal=?",
                        (oid, i),
                    )
                    audit(db, f"step.{i}.intent", oid)

                outcome = "applied"
                if not isinstance(op.plan, Plan):
                    self.core.run(intent)
                    guard = check
                    if isinstance(op.plan, CommandPlan):
                        manifest = canonical(op.plan.model_dump(mode="json"))
                        guard = command_check
                    outcome = self.providers[op.plan.action].apply(
                        op.plan, i, lambda: self.core.run(guard)
                    )
                    if isinstance(outcome, CommandSummary):
                        return self.core.run(self._record_command, oid, task, outcome)
                else:
                    if self.backend.read(op.plan.scope, s.slot) != s.before:
                        raise ValueError("stale_target")
                    self.system.run(
                        lambda db, s=s: db.execute(
                            "INSERT INTO marker_recovery VALUES (?,?,?,?)",
                            (oid, op.digest, s.slot, s.before),
                        )
                    )
                    self.core.run(intent)
                    self.backend.apply(
                        op.plan, s, op.digest, lambda: self.core.run(check)
                    )

                    verify(op.plan.scope, s)

                def record(db, i=i):
                    db.execute(
                        "UPDATE operation_steps SET state=? WHERE operation_id=? AND ordinal=?",
                        (outcome, oid, i),
                    )
                    db.execute(
                        "UPDATE jobs SET checkpoint=?,updated=? WHERE id=?",
                        (i + 1, now(), task),
                    )
                    audit(db, f"step.{i}.{outcome}", oid)

                self.core.run(record)
                completed += int(outcome == "applied")
                partial |= outcome == "partial"
            if isinstance(op.plan, Plan):
                for step in op.plan.steps:
                    verify(op.plan.scope, step)
            state = (
                "succeeded"
                if completed == len(op.plan.steps)
                else "partially_succeeded"
                if completed or partial
                else "failed"
            )
            self.core.run(self._finish, oid, state)
        except (ValueError, OSError, pysqlite3.Error) as exc:
            error = str(exc) if str(exc) in self.safe_errors else "needs_review"
            state = (
                "needs_review"
                if error in {"needs_review", "local_action_required", "verification_timeout", "restart_required"}
                else "partially_succeeded"
                if completed
                else {"expired_plan": "expired", "cancelled": "cancelled"}.get(
                    error, "failed"
                )
            )

            def finish_failure(db):
                if state != "needs_review":
                    db.execute(
                        "UPDATE operation_steps SET state='not_applied' WHERE operation_id=? AND state='intent'",
                        (oid,),
                    )
                self._finish(db, oid, state, error)

            self.core.run(finish_failure)
        return state
