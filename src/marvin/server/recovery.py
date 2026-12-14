"""Offline recovery of one Linux server profile from a trusted Store.backup snapshot."""

from marvin.core.language import entrypoint, tr

import argparse
import ctypes
import hashlib
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import ExitStack, closing
from itertools import zip_longest
from pathlib import Path

import pysqlite3 as sql

from marvin.core.config import atomic_write
from marvin.core.operations import canonical, sha
from marvin.core.storage import PermissionJournal, Store, audit, invalidate_restored_jobs, verified
from marvin.mcp.access import LocalAccess
from marvin.mcp.policy import PolicyFiles

from .n8n import history
from .credentials import FINGERPRINT, fingerprint
from .runtime import (
    CATALOG, RECOVERY_PREFIX, _PENDING, check_device, locked_profile, profile_path,
    open_core, read_device, server_policy,
)


class RecoveryError(ValueError):
    """Only constant operator-facing diagnostics, never external error text."""


def verify_initial(profile, digest):
    """Verify a completed, unpublished first profile as marvin without creating sidecars."""
    with locked_profile(profile, create=False) as (locked, _):
        if any(item.name not in {"core.sqlite", "access-policy.json", "access-policy.modules.json"}
               for item in locked.iterdir()):
            raise RecoveryError(tr("server.recovery", "Unexpected initial profile files"))
        policy = server_policy(locked / "access-policy.json")
        with closing(sql.connect((locked / "core.sqlite").as_uri() + "?immutable=1", uri=True)) as db:
            verified(db)
            check_device(db)
            if policy.allowed or policy.inactive or fingerprint(db) != digest or history.has_history(db):
                raise RecoveryError(tr("server.recovery", "Cannot verify initial profile state and key binding"))


def _unit():
    try:
        output = subprocess.check_output(
            ["/usr/bin/systemctl", "--system", "show", "marvin-server.service",
             "--property=ActiveState,InvocationID,Result"], text=True, timeout=5,
            env={"PATH": "/usr/bin:/bin"})
    except subprocess.SubprocessError as exc:
        raise RecoveryError(tr("server.recovery", "Could not verify service")) from exc
    return dict(line.split("=", 1) for line in output.splitlines())


def _wait_stop():
    # Pin the live invocation in this process, never in a reusable file or CLI argument.
    unit = _unit()
    invocation = unit.get("InvocationID", "")
    if unit.get("ActiveState") != "active" or not re.fullmatch("[a-f0-9]{32}", invocation) or not int(invocation, 16):
        raise RecoveryError(tr("server.recovery", "No active instance"))
    print(tr("server.recovery", "Instance recorded. Stop marvin-server.service in another console."), flush=True)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        time.sleep(1)
        unit = _unit()
        if unit.get("ActiveState") == "inactive" and unit.get("Result") == "success":
            return invocation
        if unit.get("ActiveState") not in ("active", "deactivating") or unit.get("InvocationID") != invocation:
            break
    raise RecoveryError(tr("server.recovery", "Orderly shutdown unconfirmed"))


def _handoff(db, invocation):
    events = db.execute("SELECT event,object_id FROM audit WHERE event IN "
                        "('server.started','server.handoff','server.stopped') ORDER BY id DESC LIMIT 3").fetchall()
    if len(events) != 3:
        raise RecoveryError(tr("server.recovery", "needs_review: shutdown of this specific Server instance unconfirmed"))
    instance = events[0][1]
    if events != [("server.stopped", instance), ("server.handoff", invocation + ":" + instance),
                  ("server.started", instance)] or db.execute(
                      "SELECT event FROM audit ORDER BY id DESC LIMIT 1").fetchone() != ("server.stopped",):
        raise RecoveryError(tr("server.recovery", "needs_review: shutdown of this specific Server instance unconfirmed"))


def _registrations(db, device_id):
    # Follow every confirmed transition, including disable, remove and refresh.
    from .operations import RegistrationPlan

    prior = None
    rows = db.execute("SELECT a.object_id, o.manifest, o.digest, o.decision_hash, o.state "
                      "FROM audit a LEFT JOIN operations o ON o.id=a.object_id AND o.kind='catalog_registration' "
                      "WHERE a.event='catalogue.confirmed' ORDER BY a.id")
    for oid, manifest, digest, decision, state in rows:
        if oid == "initialize" and prior is None:
            from .n8n.catalogue import Snapshot

            initial = Snapshot(schema_version=1, device_id=device_id, revision=0, registrations=(), tombstones=())
            prior = history.Head(revision=0, digest=initial.digest)
            continue
        if not manifest or sha(manifest) != digest or decision != digest or state != "succeeded":
            raise ValueError("needs_review")
        plan = RegistrationPlan.model_validate_json(manifest)
        step, = plan.steps
        if (plan.device_id != device_id or plan.operation_id != oid or step.before != prior
                or step.revision != step.before.revision + 1):
            raise ValueError("needs_review")
        prior = history.Head(revision=step.revision, digest=step.digest, operation_id=oid)
    return prior


def _evidence(db, candidate, profile, device_id):
    """The backup must precede this stop on the same branch of history."""
    from .n8n.catalogue import Snapshot

    current = history.head(db)
    if (not current or current != history.head(candidate) or current != _registrations(db, device_id)
            or history.records(db) or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("needs_review")
    data = history.read_file(profile / "workflows.json")
    saved = Snapshot.model_validate_json(data)
    if (saved.encode() != data or saved.device_id != device_id or current.digest != saved.digest
            or current.revision != saved.revision):
        raise ValueError("needs_review")
    # Compare the whole audit prefix, including revocations and recovery boundaries.
    audit_rows = "SELECT id,at,event,object_id FROM audit ORDER BY id"
    source = db.execute(audit_rows)
    for index, row in enumerate(candidate.execute(audit_rows), 1):
        if row[0] != index or next(source, None) != tuple(row):
            raise ValueError("needs_review")
    # A second copy of the just stopped database cannot be its own witness.
    if (not any(row[2] == "server.started" for row in source)
            or db.execute("SELECT count(*)=max(id) FROM audit").fetchone() != (1,)):
        raise ValueError("needs_review")
    # A matching head alone can hide a completed change, a superseded
    # approval or a missing idempotency key. Never splice two ledgers.
    query = ("SELECT o.*, j.*, s.* FROM operations o LEFT JOIN jobs j ON j.id=o.task_id "
             "LEFT JOIN operation_steps s ON s.operation_id=o.id "
             "WHERE o.kind IN ('catalog_registration','workflow_change') ORDER BY o.id,s.ordinal")
    for live, old in zip_longest(db.execute(query), candidate.execute(query)):
        if live is None or old is None or live != tuple(old):
            raise ValueError("needs_review")
    if db.execute("SELECT 1 FROM operations WHERE kind IN ('catalog_registration','workflow_change') "
                  "AND state IN ('awaiting_approval','approved','running','needs_review') LIMIT 1").fetchone():
        raise ValueError("needs_review")
    return history.Evidence(device_id=device_id, head=current, outstanding_digest=sha(canonical(history.records(db))),
                            effects_digest=history.effect_digest(db))


def _current(profile, mode, device_id, stack, invocation):
    path = profile / "core.sqlite"
    # Inspect committed WAL pages after a crash. With no journal, avoid even
    # creating SQLite sidecars in the stopped original.
    journal = any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal"))
    uri = path.as_uri() + ("?mode=ro" if journal else "?mode=ro&immutable=1")
    try:
        db = stack.enter_context(closing(sql.connect(uri, uri=True)))
        db.execute("BEGIN")
        row = db.execute("SELECT value FROM local_preferences WHERE name='server.device_id'").fetchone()
        if row and row[0] != device_id:
            raise RecoveryError(tr("server.recovery", "Different device"))
        if mode == "full":
            return None
        check_device(db)
        verified(db)
        if db.execute("SELECT 1 FROM local_preferences WHERE name GLOB ?", (_PENDING + "*",)).fetchone():
            raise RecoveryError(tr("server.recovery", "Incomplete permission decision"))
        policy = server_policy(profile / "access-policy.json")
        # Audit can veto a stale file, never grant access. A previous
        # recovery is a boundary between independent histories.
        for grant in policy.allowed:
            last = db.execute("""
                SELECT event FROM audit WHERE
                  (object_id=? AND event IN ('policy.always','policy.session','policy.denied',
                                             'policy.recovered','recovery.kept'))
                  OR (object_id=? AND event='policy.revoked')
                  OR event IN ('recovery.sqlite','recovery.full')
                ORDER BY id DESC LIMIT 1
            """, (grant, CATALOG.owners[grant])).fetchone()
            if not last or last[0] not in ("policy.always", "recovery.kept"):
                raise RecoveryError(tr("server.recovery", "Current log does not confirm policy"))
        if invocation:
            _handoff(db, invocation)
        return policy, fingerprint(db), db if invocation else None
    except sql.Error:
        if mode != "full":
            raise


def _copy(backup, dest, checksum):
    if any(backup.with_name(backup.name + suffix).exists() for suffix in ("-wal", "-journal")):
        raise RecoveryError(tr("server.recovery", "Separate SQLite snapshot required"))
    fd = os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise PermissionError(tr("server.recovery", "Private owner backup required"))
        dest.touch(mode=0o600, exist_ok=False)
        with dest.open("wb") as target:
            shutil.copyfileobj(source, target)
    with dest.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
            raise RecoveryError(tr("server.recovery", "Checksum mismatch"))


def _bind(db, digest, device_id):
    db.execute("DELETE FROM local_preferences WHERE name=?", (FINGERPRINT,))
    if digest:
        db.execute("INSERT INTO local_preferences VALUES (?, ?)", (FINGERPRINT, digest))
    audit(db, "route.bound" if digest else "route.unbound", device_id)


def _invalidate(db, mode, checksum, grants, digest, device_id):
    # Pending decisions in a historical snapshot belong to that snapshot
    # alone. In particular, they must not revoke a newer, reissued grant.
    db.execute("DELETE FROM local_preferences WHERE name GLOB ?", (_PENDING + "*",))
    db.execute("UPDATE operation_steps SET state='observed_unknown' WHERE state='intent'")
    invalidate_restored_jobs(db)
    # Even a consistent historical pair cannot prove continuity of later executions.
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (history.HOLD, checksum))
    # A normal restart may already have moved an approved operation to review.
    db.execute("UPDATE operations SET decision_hash=NULL WHERE state='needs_review' AND decision_hash IS NOT NULL")
    audit(db, "recovery." + mode, checksum)
    _bind(db, digest, device_id)
    for grant in sorted(grants):
        audit(db, "recovery.kept", grant)


def _prepare(stage, backup, checksum, device_id, mode, current, output, fd):
    database = stage / "core.sqlite"
    _copy(backup, database, checksum)
    if read_device(database) != device_id:
        raise RecoveryError(tr("server.recovery", "Backup from another device"))
    # Never import a service binding from the snapshot, even if it looks valid.
    current, digest, source = current or (None, None, None)
    # PolicyFiles binds the extension to the inode of its base file.
    policy = PolicyFiles(stage / "access-policy.json", CATALOG.bindings)
    if current:
        policy.grant_ids = current.grant_ids.copy()
        policy.inactive = current.inactive.copy()
    grants = policy.save(current.allowed if current else set())
    saved = server_policy(policy.path)
    if saved.allowed != grants or saved.grant_ids != policy.grant_ids or saved.inactive != policy.inactive:
        raise ValueError(tr("server.recovery", "Could not verify policy"))
    if current and (key := current.path.with_name("mcp-route.key")).exists():
        from .transport import route_secret

        atomic_write(stage / key.name, route_secret(key))
    with closing(Store(stage, "core", schemas=CATALOG.schemas)) as store:
        if output is not None:
            digest = _generate(output)
        # Treat a companion file as evidence only. A legacy SQLite-only backup
        # remains usable for Core, with workflow access locked.
        companion = backup.with_name("workflows.json")
        if store.run(lambda db: history.head(db, restoring=True)) and companion.exists():
            store.run(history.backup_catalogue, backup.parent, stage)
        proof = None
        if source is not None and companion.exists():
            try:
                proof = _evidence(source, store.db, current.path.parent, device_id)
            except (ValueError, OSError, RecursionError):
                pass  # Restore Core only. HOLD is unconditional below.
        store.run(_invalidate, mode, checksum, grants, digest, device_id)
        # Recovery runs offline. Effective rights stay closed until normal startup.
        PermissionJournal(store, LocalAccess(catalog=CATALOG)).record()
        store.verify()
        if proof:
            try:
                history.reconcile(history.Staged(device_id, store, fd), lambda _: proof)
            except ValueError:
                proof = None
        if source is not None and not proof:
            store.run(audit, "catalogue.needs_review", checksum)
        reconciled = bool(proof)
    for path in stage.iterdir():
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    return reconciled


def _publish(parent_fd, candidate, target, existing):
    # Linux renameat2: a directory exchange has no gap in which normal
    # startup could create a fresh profile. Never fall back to two renames.
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise OSError(tr("server.recovery", "renameat2 required"))
    flags = 2 if existing else 1  # RENAME_EXCHANGE / RENAME_NOREPLACE
    if rename(parent_fd, os.fsencode(candidate), parent_fd, os.fsencode(target), flags):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _output(profile, path):
    output = profile_path(path)
    if output.is_relative_to(profile) or any(p.startswith(RECOVERY_PREFIX) for p in output.parts):
        raise ValueError(tr("server.recovery", "Store key separately from profile"))
    return output


def _generate(output):
    # Make the complete key durable BEFORE committing its digest. Never
    # overwrite an existing credential or remove a potentially committed key.
    parent = os.open(output.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError(tr("server.recovery", "Key issuance requires a separate private directory"))
        key = secrets.token_hex(32).encode()
        fd, name = tempfile.mkstemp(dir=output.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(key)
                stream.flush()
                os.fsync(stream.fileno())
            _publish(parent, Path(name).name, output.name, False)
            os.fsync(parent)
        finally:
            Path(name).unlink(missing_ok=True)
        return hashlib.sha256(key).hexdigest()
    finally:
        os.close(parent)


def rotate(profile: Path, new_route_key: Path, *, device_id=None):
    profile = profile_path(profile)
    if profile.name.startswith(RECOVERY_PREFIX):
        raise ValueError(tr("server.recovery", "Rotation forbidden in recovery directory"))
    output = _output(profile, new_route_key)
    if device_id is None:
        # Initial offline provisioning only. Never enroll an existing profile
        # without explicitly naming its device.
        profile.mkdir(mode=0o700)
        with open_core(profile) as core:
            core.registry.core.run(_bind, _generate(output), core.device_id)
            return core.device_id
    with locked_profile(profile, create=False) as (locked, _):
        if read_device(locked / "core.sqlite") != device_id:
            raise RecoveryError(tr("server.recovery", "Different device"))
        with closing(Store(locked, "core", schemas=CATALOG.schemas)) as store:
            store.run(_bind, _generate(output), device_id)
    return device_id


def recover(profile: Path, backup: Path, *, mode: str, device_id: str, sha256: str, new_route_key=None, wait_stop=False):
    profile = profile_path(profile)
    if mode not in {"sqlite", "full"} or profile.name.startswith(RECOVERY_PREFIX):
        raise ValueError(tr("server.recovery", "Invalid mode or profile"))
    if new_route_key is not None:
        if mode != "full":
            raise ValueError(tr("server.recovery", "sqlite mode retains current binding"))
        new_route_key = _output(profile, new_route_key)
    if backup.resolve().is_relative_to(profile):
        raise ValueError(tr("server.recovery", "Keep snapshot outside profile"))
    if wait_stop and mode != "sqlite":
        raise RecoveryError(tr("server.recovery", "Shutdown wait available only for sqlite"))
    invocation = _wait_stop() if wait_stop else None
    with ExitStack() as stack:
        parent_fd = os.open(profile.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, parent_fd)
        existing = os.path.lexists(profile)
        current = None
        if existing or mode == "sqlite":
            original, old_fd = stack.enter_context(locked_profile(profile, create=False))
            current = _current(original, mode, device_id, stack, invocation)
        candidate = Path(tempfile.mkdtemp(prefix=RECOVERY_PREFIX, dir=profile.parent))
        stage, fd = stack.enter_context(locked_profile(candidate, create=False))
        try:
            reconciled = _prepare(stage, backup, sha256, device_id, mode, current, new_route_key, fd)
            os.fsync(fd)
            os.fsync(parent_fd)
            if existing and not os.path.samestat(os.fstat(old_fd), profile.lstat()):
                raise PermissionError(tr("server.recovery", "Source profile changed"))
            if not os.path.samestat(os.fstat(fd), candidate.lstat()):
                raise PermissionError(tr("server.recovery", "Candidate changed"))
        except BaseException:
            if os.path.samestat(os.fstat(fd), candidate.lstat()):
                shutil.rmtree(candidate)
            raise
        # Both directory locks survive publication. From here on candidate
        # may contain the only copy of newer audit data. Never clean it up.
        _publish(parent_fd, candidate.name, profile.name, existing)
        os.fsync(parent_fd)
        if reconciled:
            print(tr("server.recovery", "Workflow catalogue verified."))
        elif wait_stop:
            print(tr("server.recovery", "Workflow catalogue closed (needs_review). Registration and operation history unconfirmed. Preserve original profile. Do not initialise again."))
        else:
            print(tr("server.recovery", "Only Core restored. Workflows unverified. Catalogue closed (needs_review)."))
        return candidate if existing else None


@entrypoint
def main():
    from marvin.core import language
    initial = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    initial.add_argument("--profile", type=Path, default=Path("/var/lib/marvin-server/state"))
    language.activate(language.resolve(language.server_profile(initial.parse_known_args()[0].profile)))
    parser = argparse.ArgumentParser(description=tr("server.recovery", "Recover stopped Marvin Server"))
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--mode", required=True, choices=("sqlite", "full", "rotate"))
    parser.add_argument("--device-id")
    parser.add_argument("--sha256")
    parser.add_argument("--wait-stop", action="store_true", help=tr("server.recovery", "Verify workflows on orderly shutdown (sqlite)"))
    parser.add_argument("--new-route-key", type=Path, help=tr("server.recovery", "New file path for LoadCredential="))
    args = parser.parse_args()
    try:
        if args.mode == "rotate":
            if not args.new_route_key or args.backup or args.sha256 or args.wait_stop:
                parser.error(tr("server.recovery", "For rotate specify --new-route-key without snapshot parameters"))
            device_id = rotate(args.profile, args.new_route_key, device_id=args.device_id)
            print(tr("server.recovery", "Route binding updated. device_id={0}").format(device_id))
            return
        if not args.backup or not args.device_id or not args.sha256:
            parser.error(tr("server.recovery", "Recovery requires --backup, --device-id and --sha256"))
        archive = recover(**vars(args))
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        reason = str(exc) if isinstance(exc, RecoveryError) else type(exc).__name__
        parser.exit(1, tr("server.recovery", "Operation unconfirmed ({0}). Check profile and private .marvin-recovery-* directories before startup.\n").format(reason))
    print(tr("server.recovery", "Profile restored."))
    if archive:
        print(tr("server.recovery", "Original data retained in {0}").format(archive))


if __name__ == "__main__":
    main()
