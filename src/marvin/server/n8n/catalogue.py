"""Private, synchronous storage for one n8n provider in an already locked Server profile."""

from hashlib import sha256
import os
import stat
from typing import Annotated, Literal

from pydantic import Field, model_validator

from marvin.core.config import Model, atomic_write
from marvin.core.operations import Digest, canonical, sha
from marvin.server.runtime import Core

from .execution import CompletionLookup, Execution
from .webhook import Webhook
from .manifest import Identifier, Parameter, PublishedManifest, Slug

MAX_BYTES = 4 * 1024 * 1024
Revision = Annotated[int, Field(ge=1)]


class WorkflowInfo(Model, frozen=True):
    id: Slug
    revision: Revision
    title: str
    description: str
    effect: Literal["read", "change"]


class Page(Model, frozen=True):
    items: tuple[WorkflowInfo, ...]
    catalogue_revision: Digest
    cursor: Digest | None


class WorkflowSchema(WorkflowInfo):
    input_schema: Parameter
    output_schema: Parameter
    tool_name: str
    permission: str
    state: Literal["enabled", "unavailable"]
    examples: tuple[str, ...]


class Registration(Model, frozen=True):
    manifest: PublishedManifest
    enabled: bool


class Tombstone(Model, frozen=True):
    # The production path is fully determined by (id, revision) in manifest v1.
    id: Slug
    revision: Revision
    n8n_workflow_id: Identifier


class Change(Model, frozen=True):
    """Internal preconditions only. Authentication and decision belong to Operations."""

    action: Literal["create", "update", "disable", "enable", "remove"]
    registration_id: Slug
    expected_catalogue_revision: int = Field(ge=0)
    expected_revision: Revision | None = None
    manifest: PublishedManifest | None = None

    @model_validator(mode="after")
    def check_target(self):
        if (self.action == "create") != (self.expected_revision is None):
            raise ValueError("invalid_argument")
        if (self.action in {"create", "update", "enable"}) != (self.manifest is not None):
            raise ValueError("invalid_argument")
        if self.manifest and self.manifest.id != self.registration_id:
            raise ValueError("invalid_argument")
        return self


class Snapshot(Model, frozen=True):
    schema_version: int = Field(ge=1, le=1)
    device_id: str
    revision: int = Field(ge=0)
    last_change_digest: Digest | None = None
    registrations: tuple[Registration, ...] = Field(max_length=128)
    tombstones: tuple[Tombstone, ...]

    @model_validator(mode="after")
    def check_history(self):
        # Every slug has a contiguous prefix of retired revisions and at most one live successor.
        if (self.revision == 0) != (self.last_change_digest is None):
            raise ValueError("invalid_history")
        retired = {}
        used = set()
        for item in self.tombstones:
            if item.revision != retired.get(item.id, 0) + 1 or item.n8n_workflow_id in used:
                raise ValueError("invalid_history")
            retired[item.id] = item.revision
            used.add(item.n8n_workflow_id)
        live = set()
        for row in self.registrations:
            target = row.manifest
            if (target.id in live or target.revision != retired.get(target.id, 0) + 1
                    or target.n8n_workflow_id in used):
                raise ValueError("invalid_history")
            live.add(target.id)
            used.add(target.n8n_workflow_id)
        if self.revision < len(used) + len(retired.keys() - live) or (not used and self.revision):
            raise ValueError("invalid_history")
        return self

    def get(self, slug: str) -> Registration | None:
        return next((row for row in self.registrations if row.manifest.id == slug), None)

    def next_revision(self, slug: str) -> int:
        if current := self.get(slug):
            return current.manifest.revision + 1
        return next((t.revision + 1 for t in reversed(self.tombstones) if t.id == slug), 1)

    def encode(self) -> bytes:
        return self.model_dump_json(exclude_none=True).encode("utf-8")

    @property
    def digest(self) -> str:
        return sha256(self.encode()).hexdigest()


class CatalogueError(ValueError):
    def __init__(self, code: str, revision: int | None, *, candidate_digest: str | None = None):
        super().__init__(code)
        self.revision = revision
        self.candidate_digest = candidate_digest


def _transition(before: Snapshot, change: Change, limit: int) -> Snapshot:
    action, slug, target = change.action, change.registration_id, change.manifest
    current = before.get(slug)
    digest = sha(canonical(change.model_dump(mode="json", exclude_none=True)))
    if change.expected_catalogue_revision != before.revision:
        # Only an exact replay of the last committed change can read back its result.
        if change.expected_catalogue_revision == before.revision - 1 and digest == before.last_change_digest:
            return before
        raise CatalogueError("stale_revision", before.revision)
    if action == "create":
        if current is not None:
            raise CatalogueError("conflict", before.revision)
        if len(before.registrations) >= limit:
            raise CatalogueError("workflow_limit_exceeded", before.revision)
    else:
        if current is None:
            raise CatalogueError("workflow_not_found", before.revision)
        if change.expected_revision != current.manifest.revision:
            raise CatalogueError("stale_revision", before.revision)
        if action == "update" and current.enabled:
            raise CatalogueError("conflict", before.revision)

    if action in {"update", "enable"}:
        # Python equality would conflate 1 and 1.0 in typed enums.
        identical = canonical(current.manifest.normalized()) == canonical(target.normalized())
        if action == "update" and identical:
            return before
        if action == "enable" and not identical:
            raise CatalogueError("workflow_publication_changed", before.revision)

    rows = [row for row in before.registrations if row.manifest.id != slug]
    retired = before.tombstones
    if action in {"create", "update"}:
        if target.revision != before.next_revision(slug):
            raise CatalogueError("stale_revision", before.revision)
        if (any(row.manifest.n8n_workflow_id == target.n8n_workflow_id for row in before.registrations)
                or any(t.n8n_workflow_id == target.n8n_workflow_id for t in retired)):
            raise CatalogueError("conflict", before.revision)
        rows.append(Registration(manifest=target, enabled=action == "create"))
    elif action in {"enable", "disable"}:
        enabled = action == "enable"
        if enabled == current.enabled:
            return before
        rows.append(Registration(manifest=current.manifest, enabled=enabled))

    if action in {"remove", "update"}:
        old = current.manifest
        retired += (Tombstone(id=slug, revision=old.revision, n8n_workflow_id=old.n8n_workflow_id),)
    return Snapshot(schema_version=1, device_id=before.device_id, revision=before.revision + 1,
                    last_change_digest=digest,
                    registrations=tuple(sorted(rows, key=lambda row: row.manifest.id)), tombstones=retired)


class WorkflowCatalogue:
    """Use only for the lifetime of open_core. No listener, dispatch or permission changes."""

    def __init__(self, core: Core, *, credential_refs: frozenset[str], max_registered_workflows: int = 32,
                 webhook: Webhook | None = None, completion_lookup: CompletionLookup | None = None):
        if type(max_registered_workflows) is not int or not 1 <= max_registered_workflows <= 128:
            raise ValueError("invalid_argument")
        if type(credential_refs) is not frozenset:
            raise ValueError("invalid_argument")
        self._credential_refs = credential_refs
        self._registry = core.registry
        self._access = core.registry.access
        self._limit = max_registered_workflows
        self._device = core.device_id
        self._lock = self._access.lock
        self._path = core.registry.core.path.parent / "workflows.json"
        self._directory = core._profile_fd
        self._opened = False
        self._current: Snapshot | None = None
        self.execution = Execution(self, webhook, completion_lookup)

    @property
    def snapshot(self) -> Snapshot:
        current = self._current
        if current is None or self._access.policy_problem:
            raise CatalogueError("needs_review", None)
        return current

    def _visible(self):
        self._registry.check("server_workflow_catalog")
        allowed = set()
        for effect, grants in (("read", ("server_workflow_read",)),
                               ("change", ("server_workflow_change", "server_operations"))):
            try:
                self._access.generation(*grants)
            except ValueError:
                continue
            allowed.add(effect)
        return [row.manifest for row in self.snapshot.registrations
                if row.enabled and row.manifest.effect in allowed]

    def find(self, query: str = "", *, cursor: str | None = None, limit: int = 20) -> Page:
        with self._lock:
            visible = self._visible()
            if type(query) is not str or len(query) > 80 or type(limit) is not int or not 1 <= limit <= 20:
                raise ValueError("invalid_argument")
            # A slug/revision uniquely binds the entire contract, including its description.
            revision = sha(canonical([(m.id, m.revision) for m in visible]))
            term = query.strip().casefold()
            matches = [m for m in visible if any(term in value.casefold() for value in (m.id, m.title, m.description))]

            def token(index):
                return sha(canonical([self._access.session_id, revision, term, index]))

            start = 0
            if cursor is not None:
                if type(cursor) is not str or len(cursor) != 64:
                    raise ValueError("invalid_argument")
                start = next((i for i in range(1, len(matches)) if token(i) == cursor), None)
                if start is None:
                    raise ValueError("invalid_argument")
            end = start + limit
            items = tuple(WorkflowInfo(id=m.id, revision=m.revision, title=m.title, description=m.description,
                                       effect=m.effect) for m in matches[start:end])
            return Page(items=items, catalogue_revision=revision, cursor=token(end) if end < len(matches) else None)

    def schema(self, workflow_id: str) -> WorkflowSchema:
        with self._lock:
            visible = self._visible()
            if type(workflow_id) is not str:
                raise ValueError("invalid_argument")
            manifest = next((m for m in visible if m.id == workflow_id), None)
            if manifest is None:
                raise ValueError("workflow_not_found")
            name = "marvin_server_wf_" + manifest.id
            read = manifest.effect == "read"
            args = f"expected_revision={manifest.revision}, input=<input_schema>"
            examples = (f"marvin_server_run_workflow(workflow_id='{manifest.id}', {args})",
                        f"{name}({args})") if read else ()
            return WorkflowSchema(id=manifest.id, revision=manifest.revision, title=manifest.title,
                                  description=manifest.description, effect=manifest.effect, tool_name=name,
                                  permission="server_workflow_" + manifest.effect, examples=examples,
                                  state="enabled" if read and not self.execution.blocked(manifest.id, manifest.revision)
                                  else "unavailable",
                                  input_schema=manifest.input_schema, output_schema=manifest.output_schema)

    def _read(self) -> bytes:
        fd = os.open(self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("unsafe_file")
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("size_limit")
            return data

    def initialize(self) -> Snapshot:
        """Explicit first provisioning only. Never fall back here after a failed load."""
        with self._lock:
            if self._opened or self._access.policy_problem:
                raise CatalogueError("needs_review", None)
            try:
                self._path.lstat()
            except FileNotFoundError:
                pass
            except OSError:
                raise CatalogueError("needs_review", None) from None
            else:
                raise CatalogueError("conflict", None)
            return self._save(Snapshot(schema_version=1, device_id=self._device, revision=0,
                                       registrations=(), tombstones=()), None)

    def load(self, *, expected_digest: str) -> Snapshot:
        """Reopen or reconcile against independent evidence of the last trusted revision."""
        with self._lock:
            self._opened = True
            self.execution.close_admission()
            self._current = None
            if self._access.policy_problem:
                raise CatalogueError("needs_review", None)
            try:
                data = self._read()
                if sha256(data).hexdigest() != expected_digest:
                    raise ValueError("invalid_history")
                saved = Snapshot.model_validate_json(data)
                if saved.device_id != self._device or saved.encode() != data:
                    raise ValueError("invalid_history")
                os.fsync(self._directory)
            except (OSError, ValueError, RecursionError):
                raise CatalogueError("needs_review", None) from None
            self._current = saved
            return saved

    def _verified_bytes(self) -> bytes:
        # Call under the shared lock, including at dispatch and result publication.
        try:
            old = self._read()
            if old != self.snapshot.encode():
                raise ValueError("invalid_history")
            return old
        except (OSError, ValueError):
            self._current = None
            raise CatalogueError("needs_review", None) from None

    def apply(self, change: Change) -> Snapshot:
        with self._lock:
            before = self.snapshot
            old = self._verified_bytes()
            if type(change) is not Change:
                raise CatalogueError("invalid_argument", before.revision)
            try:
                checked = Change.model_validate(change.model_dump(exclude_none=True, warnings="error"))
            except (ValueError, TypeError):
                raise CatalogueError("invalid_argument", before.revision) from None
            if checked.manifest and checked.manifest.credential_ref not in self._credential_refs:
                raise CatalogueError("workflow_publication_unverified", before.revision)
            after = _transition(before, checked, self._limit)
            if after is before:
                return before
            blocked = self.execution.transition_error(checked.action, checked.registration_id, checked.expected_revision)
            if blocked:
                raise CatalogueError(blocked, before.revision)
            return self._save(after, old)

    def _save(self, after: Snapshot, old: bytes | None) -> Snapshot:
        data = after.encode()
        if len(data) > MAX_BYTES:
            raise CatalogueError("size_limit", self.snapshot.revision)
        try:
            atomic_write(self._path, data)
            os.fsync(self._directory)
        except OSError:
            # replace may already have succeeded. Never roll back or replay on uncertainty.
            try:
                unchanged = self._read() == old
            except FileNotFoundError:
                unchanged = old is None
            except (OSError, ValueError):
                unchanged = False
            if unchanged:
                raise CatalogueError("catalogue_write_failed", self._current.revision if old else None) from None
            self._opened = True
            self._current = None
            raise CatalogueError("needs_review", None, candidate_digest=sha256(data).hexdigest()) from None
        self._opened = True
        self._current = after
        return after
