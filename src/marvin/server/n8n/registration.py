"""Single-step Operations provider. Only GET is available during registration."""

from contextlib import nullcontext
from hashlib import sha256
import re
from time import monotonic, time
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.core.operations import canonical, sha
from ..operations import RegistrationPlan, RegistrationStep
from .catalogue import Action, Change, Pause, Revision
from .history import MAX_BYTES, read_file
from .manifest import Identifier, Manifest, Parameter, Slug, Text
from .publication import CHANGED, UNVERIFIED, WEBHOOK, _decode, candidates, check_publication, deployment, matches_template
from .webhook import _exchange


class Proposal(Model, frozen=True):
    action: Action
    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_catalogue_revision: int = Field(ge=0)
    registration_id: Slug | None = None
    expected_revision: Revision | None = None
    n8n_workflow_id: Identifier | None = None
    title: Text | None = None
    description: Text | None = None
    effect: Literal["read", "change"] | None = None
    input_schema: Parameter | None = None
    output_schema: Parameter | None = None

    @model_validator(mode="before")
    @classmethod
    def fields(cls, data):
        if not isinstance(data, dict) or not ({"input_fields", "output_fields"} & data.keys()):
            return data
        data = data.copy()
        for side in ("input", "output"):
            fields = data.pop(side + "_fields", None)
            if type(fields) is not list or len(fields) > 32 or side + "_schema" in data:
                raise ValueError("invalid_argument")
            properties, required = {}, []
            for field in fields:
                if (type(field) is not dict or set(field) != {"name", "required", "schema"}
                        or type(field["name"]) is not str or field["name"] in properties
                        or type(field["required"]) is not bool):
                    raise ValueError("invalid_argument")
                properties[field["name"]] = field["schema"]
                if field["required"]:
                    required.append(field["name"])
            data[side + "_schema"] = dict(type="object", properties=properties, required=required,
                                           additionalProperties=False)
        return data

    @model_validator(mode="after")
    def shape(self):
        for field in ("n8n_workflow_id", "title", "description", "effect", "input_schema", "output_schema"):
            if (getattr(self, field) is not None) != (self.action in ("create", "update")):
                raise ValueError("invalid_argument")
        if (self.expected_revision is None) != (self.action == "create"):
            raise ValueError("invalid_argument")
        if self.action != "create" and not self.registration_id:
            raise ValueError("invalid_argument")
        return self


class Publications:
    """Fixed loopback origin and separate scoped keys. No Webhook execution key."""

    def __init__(self, *, port, read_key, list_key, allowed_ids, header_ids, home_template=False):
        if (type(port) is not int or not 1 <= port <= 65535 or read_key == list_key
                or any(not re.fullmatch(rb"[!-~]{1,4096}", k) for k in (read_key, list_key))
                or len(set(header_ids.values())) != len(header_ids)):
            raise ValueError("invalid_argument")
        self.port = port
        self.keys = read_key, list_key
        self.home_template = home_template
        self.allowed = frozenset(allowed_ids)
        self.headers = dict(header_ids)

    def _get(self, identifier):
        if not self.home_template and identifier not in self.allowed:
            raise ValueError("permission_denied")
        try:
            return _exchange(self.port, f"/api/v1/workflows/{identifier}?excludePinnedData=true",
                             {"X-N8N-API-KEY": self.keys[0]}, monotonic() + 3, nullcontext)
        except (OSError, ValueError):
            raise ValueError(UNVERIFIED) from None

    def list(self):
        result = []
        cursor = None
        end = monotonic() + 3
        for _ in range(8):
            params = dict(active="true", excludePinnedData="true", limit=20)
            if cursor:
                params["cursor"] = cursor
            body = _exchange(self.port, "/api/v1/workflows?" + urlencode(params),
                             {"X-N8N-API-KEY": self.keys[1]}, end, nullcontext)
            result.extend(candidates(body, allowed_ids=self.allowed,
                                     template_headers=self.headers if self.home_template else None))
            cursor = _decode(body).get("nextCursor")
            if cursor is None:
                return result
            if type(cursor) is not str or not 1 <= len(cursor) <= 1024:
                raise ValueError(UNVERIFIED)
        raise ValueError("size_limit")

    def bind(self, proposal, snapshot):
        if self.home_template and not any(
                item.n8n_workflow_id == proposal.n8n_workflow_id for item in self.list()):
            raise ValueError("permission_denied")
        body = self._get(proposal.n8n_workflow_id)
        data = _decode(body)
        if self.home_template and not matches_template(data, self.headers):
            raise ValueError(UNVERIFIED)
        try:
            hook, = (node for node in data["activeVersion"]["nodes"]
                     if node["type"] == WEBHOOK and not node.get("disabled"))
            path = hook["parameters"]["path"]
            slug = path.split("/")[1]
            credential = hook["credentials"]["httpHeaderAuth"]["id"]
            alias, = (key for key, value in self.headers.items() if credential == value)
            current = snapshot.get(slug)
            revision = snapshot.next_revision(slug)
            if current and proposal.action == "update" and current.manifest.n8n_workflow_id == proposal.n8n_workflow_id:
                revision = current.manifest.revision  # P2-B checks exact no-op only.
            manifest = Manifest(schema_version=1, id=slug, revision=revision, webhook_path=path,
                                n8n_workflow_id=proposal.n8n_workflow_id,
                                n8n_published_version_id=data["activeVersionId"], credential_ref=alias,
                                title=proposal.title, description=proposal.description, effect=proposal.effect,
                                input_schema=proposal.input_schema, output_schema=proposal.output_schema)
        except (ValueError, TypeError, AttributeError, KeyError, IndexError):
            raise ValueError(UNVERIFIED) from None
        return check_publication(manifest, body, allowed_ids=self._admitted(manifest), header_ids=self.headers)

    def _admitted(self, manifest):
        # Home targets were selected by template. Every later GET must match the pinned graph.
        return frozenset({manifest.n8n_workflow_id}) if self.home_template else self.allowed

    def refresh(self, row):
        old = row.manifest
        body = self._get(old.n8n_workflow_id)
        values = old.normalized()
        del values["publication_fingerprint"]
        values.update(revision=old.revision + 1, deployment=row.pause.deployment,
                      n8n_published_version_id=_decode(body).get("activeVersionId"))
        try:
            target = Manifest(**values)
        except ValueError:
            raise ValueError(UNVERIFIED) from None
        return check_publication(target, body, allowed_ids=self._admitted(target), header_ids=self.headers)

    def verify(self, manifest):
        if manifest.deployment:
            deployment(self.port, self.headers.get(manifest.credential_ref), manifest.deployment)
        return check_publication(manifest, self._get(manifest.n8n_workflow_id),
                                 allowed_ids=self._admitted(manifest), header_ids=self.headers)

    def require_unpublished(self, manifest):
        data = _decode(self._get(manifest.n8n_workflow_id))
        if (data.get("id") != manifest.n8n_workflow_id or data.get("active") is not False
                or "activeVersionId" not in data or data["activeVersionId"] is not None):
            raise ValueError(UNVERIFIED)


class RegistrationProvider:
    def __init__(self, operations):
        self.ops = operations
        self.checks = {}
        self.owner = self.book = self.source = self.operator_uid = self.management = None

    def attach(self, book, source, *, operator_uid, management=None):
        if (book._registry.core is not self.ops.core or self.book is not None or book._head is None
                or type(operator_uid) is not int or operator_uid <= 0):
            raise ValueError("invalid_provider")
        self.book, self.source = book, source
        self.operator_uid, self.management = operator_uid, management

    def require_operator(self, uid):
        if type(uid) is not int or uid != self.operator_uid:
            raise ValueError("permission_denied")

    def _principal(self, source):
        if self.book is None:
            raise ValueError("permission_denied")
        if source == "operator":
            return sha(f"operator:{self.operator_uid}")
        if source == "management" and self.management:
            return self.management
        raise ValueError("permission_denied")

    def inspect(self, plan):
        # The temporary Operations grant of a shell-only bootstrap cannot
        # authorize registration through the existing n8n routes.
        shell = self.ops.providers.get("linux_command")
        if shell and "server_operations" in shell.temporary:
            raise ValueError("permission_denied")
        self.ops.check(None)
        if plan.device_id != self.ops.provider.device_id:
            raise ValueError("permission_denied")

    def authorize(self, plan, epoch):
        self.inspect(plan)
        self.ops.provider.authorize(plan, epoch)
        self.ops.provider.access.require_module("n8n", epoch)
        if self._principal(plan.source) != plan.principal:
            raise ValueError("permission_denied")
        step, = plan.steps
        if self.book._head != step.before or self.book.snapshot.revision != step.before.revision:
            raise ValueError("stale_revision")
        if plan.source == "management":
            # Called by Operations inside the existing insert transaction, under Core.lock.
            count = self.ops.core.db.execute(
                "SELECT count(*) FROM operations WHERE kind='catalog_registration' "
                "AND state='awaiting_approval' AND id<>? AND json_extract(manifest,'$.principal')=?",
                (plan.operation_id, plan.principal)).fetchone()[0]
            if count >= 8 and not self.ops.core.db.execute(
                    "SELECT 1 FROM operations WHERE id=?", (plan.operation_id,)).fetchone():
                raise ValueError("busy")

    def invalidate(self, db, manifest):
        self.ops.changes.invalidate(db, manifest.id, CHANGED)
        rows = db.execute(
            "SELECT id FROM operations WHERE kind='catalog_registration' "
            "AND state IN ('awaiting_approval','approved') "
            "AND json_extract(manifest,'$.steps[0].change.manifest.publication_fingerprint')=?",
            (manifest.publication_fingerprint,),
        ).fetchall()
        for row in rows:
            self.ops._finish(db, row[0], "failed", CHANGED)

    def verify(self, manifest):
        error = None
        try:
            self.source.verify(manifest)
        except ValueError as exc:
            error = CHANGED if str(exc) == CHANGED else UNVERIFIED
            raise
        finally:
            with self.ops.core.lock:
                row = self.book.snapshot.get(manifest.id)
                if (row and row.manifest.revision == manifest.revision
                        and row.manifest.publication_fingerprint == manifest.publication_fingerprint):
                    self.checks[manifest.id] = (manifest.revision, int(time()), error)
                    if error == CHANGED:
                        execution = self.book.execution
                        execution._changed[manifest.id] = manifest.revision
                        execution._audit(uuid4().hex, manifest, CHANGED)
                elif error == CHANGED:
                    self.ops.core.run(self.invalidate, manifest)

    def paused(self, row):
        if row is None or not row.pause or row.enabled:
            return False
        op = self.ops.get(row.pause.operation_id)
        if op.state != "succeeded" or not isinstance(op.plan, RegistrationPlan):
            return False
        change = op.plan.steps[0].change
        return (change.action == "pause" and change.pause == row.pause
                and change.registration_id == row.manifest.id and change.expected_revision == row.manifest.revision)

    def _check_target(self, change, snapshot, *, bound=False):
        # Disabling must remain possible even during an n8n outage.
        row = snapshot.get(change.registration_id)
        if change.action != "create" and (not row or row.manifest.revision != change.expected_revision):
            raise ValueError("stale_revision")
        if change.action == "pause":
            old = row.manifest
            self.verify(old)
            if not old.deployment:
                deployment(self.source.port, self.source.headers.get(old.credential_ref), change.pause.deployment)
        if change.action in ("remove", "update", "refresh"):
            if row.enabled or (change.action == "refresh" and not self.paused(row)):
                raise ValueError("conflict")
            if self.book.execution.drain(row.manifest.id, row.manifest.revision).state != "drained":
                raise ValueError("busy")
            if change.action == "remove" or (change.action == "update"
                                             and change.manifest.revision != row.manifest.revision):
                self.source.require_unpublished(row.manifest)
        if change.manifest and not bound:
            self.verify(change.manifest)

    def check_decision(self, plan):
        with self.ops.core.lock:
            self.authorize(plan, plan.policy_epoch)
            snapshot = self.book.snapshot
        self._check_target(plan.steps[0].change, snapshot)

    def plan(self, proposal, operation_id=None):
        with self.ops.core.lock:
            book = self.book
            before = book.snapshot
            if proposal.expected_catalogue_revision != before.revision:
                raise ValueError("stale_revision")
            head = book._head
        slug = proposal.registration_id
        target = pause = None
        if proposal.action in ("create", "update"):
            target = self.source.bind(proposal, before)
            slug = slug or target.id
        elif proposal.action in ("enable", "pause", "refresh"):
            row = before.get(slug)
            if row is None:
                raise ValueError("workflow_not_found")
            old = row.manifest
            if proposal.action == "enable":
                target = old
            elif old.effect != "read" or not book.execution.read_enabled:
                raise ValueError("permission_denied")
            elif proposal.action == "pause":
                digest = deployment(self.source.port, self.source.headers.get(old.credential_ref), old.deployment)
                pause = Pause(operation_id=operation_id, deployment=digest)
            elif self.paused(row):
                target = self.source.refresh(row)
            else:
                raise ValueError("conflict")
        change = Change(action=proposal.action, pause=pause, registration_id=slug, manifest=target,
                        expected_catalogue_revision=before.revision, expected_revision=proposal.expected_revision)
        # Operations persists sorted JSON. Preview the same property order that
        # the worker will read back, without rewriting existing catalogue rows.
        change = Change.model_validate_json(canonical(change.model_dump(mode="json", exclude_none=True)))
        with self.ops.core.lock:
            if before is not book.snapshot:
                raise ValueError("stale_revision")
            book._verified_bytes()
            after = book.preview(change)
            data = after.encode()
            if len(data) > MAX_BYTES:
                raise ValueError("size_limit")
        self._check_target(change, before, bound=proposal.action in ("create", "update"))
        return RegistrationStep(before=head, revision=after.revision, digest=sha256(data).hexdigest(), change=change)

    def prepare(self, proposal, source):
        epoch = self.ops.check(None)
        principal = self._principal(source)
        key = sha(canonical([principal, proposal.idempotency_key]))
        payload = sha(canonical(proposal.model_dump(mode="json", exclude_none=True)))

        def build(oid, profile, expires):
            step = self.plan(proposal, oid)
            return RegistrationPlan(operation_id=oid, profile=profile, expires=expires,
                                    policy_epoch=epoch, instance_id=self.ops.provider.instance_id,
                                    device_id=self.ops.provider.device_id, source=source,
                                    principal=principal, idempotency_key=key, steps=(step,))

        return self.ops.prepare_provider("catalog_registration", key, payload, build, epoch)

    def apply(self, plan, index, authorize):
        step, = plan.steps
        before = self.book.snapshot
        self._check_target(step.change, before)
        self.book._commit(step, plan.operation_id, authorize)
        if step.change.action == "pause":
            # The writer has closed admission. Never hold Core.lock while waiting for a running read.
            old = before.get(step.change.registration_id).manifest
            try:
                if self.book.execution.drain(old.id, old.revision, timeout=30).state != "drained":
                    return "partial"
                snapshot = self.book.snapshot
                row = snapshot.get(old.id)
                if not row or row.pause != step.change.pause:
                    return "partial"
                self._check_target(step.change, snapshot)
            except ValueError:
                return "partial"
        if step.change.action in ("update", "remove", "refresh"):
            with self.ops.core.lock:
                self.checks.pop(step.change.registration_id, None)
        return "applied"

    def reconcile(self, plan, index):
        # Observation only. Never complete a write or reissue consent on startup.
        step, = plan.steps
        try:
            digest = sha256(read_file(self.ops.core.path.parent / "workflows.json")).hexdigest()
            if digest == step.before.digest:
                return "before"
            return "after" if digest == step.digest else "unknown"
        except (OSError, ValueError):
            return "unknown"

    def discard(self, oid):
        pass

    def rollback(self, *args):
        raise ValueError("unsupported")
