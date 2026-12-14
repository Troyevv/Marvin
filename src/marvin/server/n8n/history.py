"""Small independent commitments in Core. No workflow payload or second catalogue."""

from dataclasses import dataclass
from hashlib import sha256
import os
import stat

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.core.operations import Digest, Id, canonical, sha
from marvin.core.storage import Store, audit

HEAD = "server.n8n.head"
HOLD = "server.n8n.restore"
PENDING = "server.n8n.pending."
DRIFT = "server.n8n.drift."
MAX_BYTES = 4 * 1024 * 1024


class Head(Model, frozen=True):
    revision: int = Field(ge=0)
    digest: Digest
    operation_id: Id | None = None

    @model_validator(mode="after")
    def check_identity(self):
        if (self.operation_id is None) != (self.revision == 0):
            raise ValueError("needs_review")
        return self


def read_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe_file")
        data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("size_limit")
        return data


def head(db, *, restoring=False):
    if not restoring and db.execute("SELECT 1 FROM local_preferences WHERE name=?", (HOLD,)).fetchone():
        raise ValueError("needs_review")
    row = db.execute("SELECT value FROM local_preferences WHERE name=?", (HEAD,)).fetchone()
    return Head.model_validate_json(row[0]) if row else None


def has_history(db):
    return bool(records(db) or db.execute(
        "SELECT 1 FROM audit WHERE event='catalogue.confirmed' LIMIT 1").fetchone()
        or db.execute("SELECT 1 FROM operations WHERE kind='catalog_registration' LIMIT 1").fetchone())


def confirm(db, previous, current):
    if head(db) != previous:
        raise ValueError("needs_review")
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (HEAD, current.model_dump_json()))
    audit(db, "catalogue.confirmed", current.operation_id or "initialize")


def backup_catalogue(db, profile, directory):
    expected = head(db, restoring=True)
    source = profile / "workflows.json"
    if expected is None and not source.exists():
        return
    data = read_file(source)
    if not expected or sha256(data).hexdigest() != expected.digest:
        raise ValueError("needs_review")
    path = directory / source.name
    path.touch(mode=0o600, exist_ok=False)
    with path.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return expected.digest


def effect_digest(db):
    # A backup predating an already completed POST can have identical pending
    # records AND catalogue head. Include the Operations journal in restore proof.
    rows = db.execute(
        "SELECT o.id,o.request_key,o.digest,j.result FROM operations o "
        "LEFT JOIN jobs j ON j.id=o.task_id WHERE o.kind='workflow_change' ORDER BY o.id")
    digest = sha256()
    for row in rows:
        digest.update(canonical(list(row)).encode())
    return digest.hexdigest()


def records(db):
    return [(name, value) for name, value in db.execute(
        "SELECT name,value FROM local_preferences WHERE name GLOB ? OR name GLOB ? ORDER BY name",
        (PENDING + "*", DRIFT + "*"))]


def target_key(manifest):
    return sha(canonical(manifest.normalized()))


def record(db, request_id, manifest, event, *, dispatched=False, unknown=False):
    slug = manifest.id
    key = PENDING + request_id
    if event == "dispatch":
        db.execute("INSERT INTO local_preferences VALUES (?,?)", (key, slug + ":" + target_key(manifest)))
    elif (dispatched and not unknown) or event.startswith("reconciled."):
        deleted = db.execute("DELETE FROM local_preferences WHERE name=? AND value=?",
                             (key, slug + ":" + target_key(manifest)))
        if deleted.rowcount != 1:
            raise ValueError("needs_review")
    if event == "workflow_publication_changed":
        db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)",
                   (DRIFT + slug, target_key(manifest)))
    audit(db, "workflow." + event + (".unknown" if unknown else ""),
          f"{slug}:{manifest.revision}:{request_id}")


def resume(db, snapshot, execution):
    for name, value in records(db):
        if name.startswith(PENDING):
            slug, _, digest = value.partition(":")
            request_id = name[len(PENDING):]
            row = snapshot.get(slug)
            if not request_id or not row or digest != target_key(row.manifest):
                raise ValueError("needs_review")
            execution._unknown.setdefault(slug, set()).add(request_id)
        else:
            slug = name[len(DRIFT):]
            row = snapshot.get(slug)
            if not row or value != target_key(row.manifest):
                raise ValueError("needs_review")
            execution._changed[slug] = row.manifest.revision
    execution._reopened = False


class Evidence(Model, frozen=True):
    """Latest independently verified history, never supplied by the management client."""
    device_id: str
    head: Head
    outstanding_digest: Digest
    effects_digest: Digest | None = None


@dataclass(frozen=True)
class Staged:
    """A locked recovery candidate without a runtime, Jobs or live grants."""
    device_id: str
    store: Store
    directory_fd: int


def reconcile(core, lookup):
    """Offline, before attachment. A staged restore only accepts an exact pair."""
    proof = Evidence.model_validate(lookup(core.device_id))
    staged = isinstance(core, Staged)
    store = core.store if staged else core.registry.core
    with store.lock:
        from .catalogue import Snapshot

        data = read_file(store.path.parent / "workflows.json")
        saved = Snapshot.model_validate_json(data)
        if (proof.device_id != core.device_id or saved.device_id != proof.device_id
                or proof.head.revision != saved.revision or proof.head.digest != saved.digest
                or saved.encode() != data or (not staged and core.operations.registration.book is not None)):
            raise ValueError("needs_review")
        os.fsync(core.directory_fd if staged else core._profile_fd)

        def check(db):
            prior = head(db, restoring=True)
            effects = effect_digest(db)
            legacy_read_only = (proof.effects_digest is None and effects == sha256().hexdigest()
                                and all(row.manifest.effect == "read" for row in saved.registrations))
            if (not prior or sha(canonical(records(db))) != proof.outstanding_digest
                    or (not legacy_read_only and proof.effects_digest != effects)):
                raise ValueError("needs_review")
            if prior != proof.head:
                # A restore must have the independently attested *complete* pair.
                if staged or db.execute("SELECT 1 FROM local_preferences WHERE name=?", (HOLD,)).fetchone():
                    raise ValueError("needs_review")
                op = core.operations._view(db, proof.head.operation_id)
                if (op.plan.action != "catalog_registration" or op.state != "needs_review"
                        or op.steps not in (["intent"], ["observed_after"])
                        or op.plan.device_id != proof.device_id
                        or not db.execute("SELECT 1 FROM operations WHERE id=? AND decision_hash=digest",
                                          (proof.head.operation_id,)).fetchone()):
                    raise ValueError("needs_review")
                step, = op.plan.steps
                if step.before != prior or step.digest != saved.digest or step.revision != saved.revision:
                    raise ValueError("needs_review")
                confirm(db, prior, proof.head)
                if step.change.action in ("update", "remove"):
                    db.execute("DELETE FROM local_preferences WHERE name=?", (DRIFT + step.change.registration_id,))
            db.execute("DELETE FROM local_preferences WHERE name=?", (HOLD,))
            audit(db, "catalogue.reconciled", proof.head.digest)

        store.run(check)
