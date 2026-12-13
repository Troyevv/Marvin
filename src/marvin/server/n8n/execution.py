"""Shared synchronous execution, including the guarded handoff from Operations."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from marvin.core.config import Model
from marvin.core.operations import Digest
from marvin.core.storage import sql
from . import history
from marvin.mcp.results import call_id

from .manifest import Identifier, Slug
from .publication import CHANGED, UNVERIFIED
from .webhook import INVALID, DomainError, Invocation, Webhook, remaining

if TYPE_CHECKING:
    from .catalogue import WorkflowCatalogue


READ = "server_workflow_read"
LIMIT = 4


class _Completion(Model, frozen=True):
    request_id: str
    device_id: str
    workflow_id: Slug
    revision: int
    n8n_workflow_id: Identifier
    publication_fingerprint: Digest
    execution_id: Identifier
    outcome: Literal["succeeded", "failed"]


CompletionLookup = Callable[[str], dict | None]


class Drain(Model, frozen=True):
    state: Literal["drained", "draining", "needs_review"]
    active: tuple[str, ...]
    unknown: tuple[str, ...]


class WorkflowResult(Model, frozen=True):
    request_id: str
    workflow_id: str
    revision: int
    data: dict


class WorkflowError(ValueError):
    def __init__(self, code, request_id, *, dispatched=False, unknown=False, domain_code=None, fields=()):
        super().__init__(code)
        self.request_id = request_id
        self.dispatched = dispatched
        self.unknown = unknown
        self.domain_code = domain_code
        self.fields = fields


@dataclass
class _Attempt:
    request_id: str
    slug: str
    finished: Event = field(default_factory=Event)
    dispatched: bool = False
    answered: bool = False
    domain_code: str | None = None

    @property
    def unknown(self):
        return self.dispatched and not self.answered


class Execution:
    def __init__(self, catalogue: "WorkflowCatalogue", webhook: Webhook | None, lookup: CompletionLookup | None):
        self._lookup = lookup
        self._catalogue = catalogue
        self._registry = catalogue._registry
        self._lock = self._registry.access.lock
        self._webhook = webhook
        self.read_enabled = webhook is not None
        self.change_enabled = False
        self._reopened = False
        self._active: dict[str, _Attempt] = {}
        self._unknown: dict[str, set[str]] = {}
        self._changed: dict[str, int] = {}

    def _inflight(self, slug):
        return [a for a in self._active.values() if a.slug == slug]

    def close_admission(self):
        # A file digest alone cannot prove continuity of consent or remote executions.
        # Only a successful independent Core check may resume admission.
        with self._lock:
            self._reopened = True

    def blocked(self, slug, revision):
        if self._reopened or self._unknown.get(slug):
            return "needs_review"
        if self._changed.get(slug) == revision:
            return CHANGED
        row = self._catalogue.snapshot.get(slug)
        if self._webhook is None or (row and row.manifest.effect == "read" and not self.read_enabled):
            return UNVERIFIED
        return None

    def transition_error(self, action, slug, revision):
        # Called by the catalogue writer under the same Core lock as dispatch.
        if action in ("pause", "refresh") and self._changed.get(slug) == revision:
            return CHANGED
        if action in ("disable", "pause"):
            return None
        if self._inflight(slug):
            return "busy"
        if self._webhook is not None and self._reopened:
            return "needs_review"
        if self._unknown.get(slug):
            return "needs_review"
        if action == "enable" and self._changed.get(slug) == revision:
            return CHANGED
        return None

    def drain(self, workflow_id: str, expected_revision: int, *, timeout: float = 0) -> Drain:
        """Wait only after disable. A local timeout never cancels a remote execution."""
        if (type(workflow_id) is not str or type(expected_revision) is not int
                or type(timeout) not in (float, int) or not 0 <= timeout <= 30):
            raise ValueError("invalid_argument")
        end = monotonic() + timeout
        with self._lock:
            row = self._catalogue.snapshot.get(workflow_id)
            if row is None or row.manifest.revision != expected_revision:
                raise ValueError("stale_revision")
            if row.enabled:
                raise ValueError("conflict")
            pending = self._inflight(workflow_id)
        for attempt in pending:
            attempt.finished.wait(max(0, end - monotonic()))
        with self._lock:
            if self._catalogue.snapshot.get(workflow_id) is not row:
                raise ValueError("stale_revision")
            active = tuple(a.request_id for a in self._inflight(workflow_id))
            unknown = tuple(sorted(self._unknown.get(workflow_id, ())))
            state = "needs_review" if unknown or self._reopened else "draining" if active else "drained"
            return Drain(state=state, active=active, unknown=unknown)

    def reconcile(self, workflow_id: str, request_id: str):
        """Only the trusted composition can supply independent execution records."""
        if type(workflow_id) is not str or type(request_id) is not str:
            raise ValueError("invalid_argument")
        with self._lock:
            row = self._catalogue.snapshot.get(workflow_id)
            if (self._lookup is None or self._reopened or row is None
                    or request_id not in self._unknown.get(workflow_id, ())):
                raise ValueError("needs_review")
        try:
            completed = _Completion.model_validate(self._lookup(request_id))
        except (OSError, TypeError, ValueError):
            raise ValueError("needs_review") from None

        with self._lock:
            manifest = row.manifest
            if (self._reopened or self._catalogue.snapshot.get(workflow_id) is not row
                    or request_id not in self._unknown.get(workflow_id, ())
                    or completed.request_id != request_id or completed.device_id != self._registry.device_id
                    or completed.workflow_id != workflow_id or completed.revision != manifest.revision):
                raise ValueError("needs_review")
            if (completed.n8n_workflow_id != manifest.n8n_workflow_id
                    or completed.publication_fingerprint != manifest.publication_fingerprint):
                self._changed[workflow_id] = manifest.revision
                self._audit(request_id, manifest, CHANGED)
                raise ValueError(CHANGED)
            self._catalogue._verified_bytes()
            self._audit(request_id, manifest, "reconciled." + completed.outcome)
            self._unknown[workflow_id].remove(request_id)
            if not self._unknown[workflow_id]:
                del self._unknown[workflow_id]

    def _target(self, slug, revision, effect="read"):
        if type(slug) is not str or type(revision) is not int or revision < 1:
            raise ValueError("invalid_argument")
        row = self._catalogue.snapshot.get(slug)
        if row is None:
            raise ValueError("workflow_not_found")
        if row.manifest.effect != effect:
            raise ValueError("permission_denied")
        if not row.enabled:
            raise ValueError("workflow_disabled")
        if row.manifest.revision != revision:
            raise ValueError("stale_revision")
        if blocked := self.blocked(slug, revision):
            raise ValueError(blocked)
        return row

    def _audit(self, request_id, manifest, event, attempt=None, result=None):
        def write(db):
            if event == CHANGED and self._catalogue._head:
                self._catalogue._operations.registration.invalidate(db, manifest)
            if manifest.effect == "change":
                self._catalogue._operations.changes.record(db, request_id, event, result)
            history.record(db, request_id, manifest, event,
                           dispatched=bool(attempt and attempt.dispatched),
                           unknown=bool(attempt and attempt.unknown and event != "ok"))
        try:
            self._registry.core.run(write)
        except (sql.Error, ValueError):
            self.close_admission()
            raise ValueError("needs_review") from None

    def run(self, workflow_id: str, expected_revision: int, input: dict, *,
            check_current: Callable[[], None] | None = None) -> WorkflowResult:
        started = monotonic()
        attempt = _Attempt(call_id.get() or uuid4().hex, workflow_id)
        with self._lock:
            try:
                epoch = self._registry.check(READ)
                row = self._target(workflow_id, expected_revision)
                if len(self._active) >= LIMIT or attempt.request_id in self._active:
                    raise ValueError("busy")
            except ValueError as exc:
                raise WorkflowError(str(exc), attempt.request_id) from None
            self._active[attempt.request_id] = attempt

        return self._invoke(row, attempt, input, started, epoch, check_current)

    def _invoke(self, row, attempt, input, started, epoch, check_current, plan=None):
        manifest = row.manifest
        workflow_id, expected_revision = manifest.id, manifest.revision
        deadline = started + manifest.timeout_ms / 1000

        def recheck():
            if plan is None:
                self._registry.check(READ, epoch)
            if self._target(workflow_id, expected_revision, manifest.effect) is not row:
                # A disable/enable cycle replaces the row even if the version did not change.
                raise ValueError("stale_revision")
            if check_current is not None:
                check_current()
            remaining(deadline)

        @contextmanager
        def guard(post):
            with self._lock:
                recheck()
                if post:
                    self._catalogue._verified_bytes()
                    self._audit(attempt.request_id, manifest, "dispatch")
                    # From the durable handoff even a deadline is ambiguous.
                    attempt.dispatched = True
                    if plan is not None:
                        recheck()
                    remaining(deadline)
                yield

        try:
            checked = manifest.validate_input(input)
            payload = json.dumps(checked, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            call = Invocation(manifest, attempt.request_id, self._registry.device_id, payload,
                              plan.idempotency_key if plan else None)
            hook = self._webhook
            hook.verify(manifest, deadline, guard)
            with self._lock:
                recheck()
            # Only a validated completion for this request_id resolves the attempt.
            result = hook._post(call, deadline, guard)
            attempt.answered = plan is None
            with self._lock:
                recheck()
            # An observation after POST can detect drift. It cannot prove which graph ran.
            hook.verify(manifest, deadline, guard)
            with self._lock:
                recheck()
                self._catalogue._verified_bytes()
                remaining(deadline)
                if isinstance(result, DomainError):
                    attempt.domain_code = result.code
                    raise ValueError("workflow_failed")
                # A change is resolved only when the outcome and the audit
                # commit together. On rollback retain the pending marker.
                self._audit(attempt.request_id, manifest, "ok", attempt, result)
                attempt.answered = True
                return WorkflowResult(request_id=call.request_id, workflow_id=workflow_id,
                                      revision=expected_revision, data=result)
        except (ValueError, OSError, sql.Error) as exc:
            code = "workflow_timeout" if isinstance(exc, TimeoutError) else str(exc)
            if code not in {CHANGED, UNVERIFIED, INVALID, "workflow_timeout", "workflow_failed",
                            "workflow_disabled", "workflow_not_found", "stale_revision", "needs_review",
                            "cancelled", "expired_plan", "conflict",
                            "permission_denied", "invalid_argument", "size_limit", "n8n_unavailable",
                            "workflow_endpoint_unavailable", "workflow_auth_failed"}:
                code = INVALID
            with self._lock:
                if code == CHANGED:
                    self._changed[workflow_id] = expected_revision
                if attempt.unknown:
                    self._unknown.setdefault(workflow_id, set()).add(attempt.request_id)
                try:
                    self._audit(attempt.request_id, manifest, code, attempt)
                except ValueError:
                    code = "needs_review"
            fields = getattr(exc, "fields", ()) if code == "invalid_argument" else ()
            raise WorkflowError(code, attempt.request_id, dispatched=attempt.dispatched,
                                unknown=attempt.unknown, domain_code=attempt.domain_code, fields=fields) from None
        finally:
            with self._lock:
                del self._active[attempt.request_id]
                attempt.finished.set()
