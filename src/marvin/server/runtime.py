"""Single-owner Linux bootstrap. No implicit profile or Windows composition."""

from marvin.core.language import tr

import fcntl
import os
import re
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pysqlite3 as sql

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus
from marvin.core.schema import CORE_SCHEMA
from marvin.core.storage import PermissionJournal, Store, audit, verified
from marvin.mcp.access import LocalAccess
from marvin.mcp.policy import GrantPolicy, PolicyFiles

from .descriptor import CATALOG
from .operations import ServerOperations
from .providers import ServerRegistry


# One negative marker per affected grant. Only PolicyFiles can grant access.
_PENDING = "server.policy.pending."


def begin_change(db, grants, scope):
    for grant in grants:
        db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?, ?)", (_PENDING + grant, scope))
        audit(db, "policy.pending", grant)


def finish_change(db, grants, event, targets):
    for grant in grants:
        db.execute("DELETE FROM local_preferences WHERE name=?", (_PENDING + grant,))
    for target in targets:
        audit(db, event, target)


@dataclass(frozen=True)
class Core:
    device_id: str
    instance_id: str
    registry: ServerRegistry
    operations: ServerOperations
    jobs: Jobs
    _journal: PermissionJournal
    _profile_fd: int

    def _recover_policy(self):
        # Before restore_policy, also discard an interrupted new approval.
        store = self.registry.core
        pending = store.run(lambda db: {
            key.removeprefix(_PENDING) for key, in db.execute(
                "SELECT name FROM local_preferences WHERE name GLOB ?", (_PENDING + "*",))
        })
        if not pending:
            return
        access = self.registry.access
        if not pending <= access.catalog.owners.keys():
            raise ValueError(tr("server.runtime", "Unknown permission in pending decision"))
        self._remove_permanent(pending)
        store.run(finish_change, pending, "policy.recovered", pending)

    def _remove_permanent(self, grants):
        access = self.registry.access
        keep = {g for g, flag in access.permanent.items() if flag.value and g not in grants}
        access.write_policy(keep)
        os.fsync(self._profile_fd)

    def _prepare_change(self, changing, scope):
        # Commit intent in SQLite (WAL, synchronous=FULL) before file replacement.
        if changing:
            try:
                self.registry.core.run(begin_change, changing, scope)
            except sql.Error:
                # If only SQLite is unavailable, still persist removals.
                if scope != "always":
                    self._remove_permanent(changing)
                raise

    @contextmanager
    def _policy_change(self, grants, scope, target):
        access, store = self.registry.access, self.registry.core
        with access.lock:
            if access.policy_problem:
                raise ValueError("policy_unavailable")
            changing = {g for g in grants if bool(access.permanent[g].value) != (scope == "always")}
            try:
                try:
                    self._prepare_change(changing, scope)
                    yield access
                    # atomic_write fsyncs the file. Make its rename durable too,
                    # including a retry after an earlier directory sync failure.
                    os.fsync(self._profile_fd)
                    store.run(finish_change, grants, "policy." + scope, (target,))
                except OSError:
                    # A failed fsync can follow a successful in-memory change.
                    for grant in grants:
                        access.set_grant(grant, False)
                        if grant in changing:
                            access.permanent[grant].value = False
                    raise
                finally:
                    self._journal.record()
            except sql.Error:
                access.configure(set())
                access.policy_problem = tr("server.runtime", "Permission log unavailable")
                raise

    def set_policy(self, grant: str, scope: str):
        if grant not in self.registry.access.catalog.owners or scope not in {"session", "always", "denied"}:
            raise ValueError("invalid_policy")
        with self._policy_change({grant}, scope, grant) as access:
            access.set_policy(grant, scope)

    def revoke_policy(self, owner: str):
        grants = {g for g, module in self.registry.access.catalog.owners.items() if module == owner}
        if not grants:
            raise ValueError("invalid_policy")
        with self._policy_change(grants, "revoked", owner) as access:
            access.revoke_policy(owner)


# Private candidates and preserved originals must never be bootstrapped as Core.
RECOVERY_PREFIX = ".marvin-recovery-"


def profile_path(profile: Path):
    if os.geteuid() == 0:
        raise PermissionError(tr("server.runtime", "Running as root is prohibited"))
    profile = profile.absolute()
    if not profile.name or ".." in profile.parts:
        raise ValueError(tr("server.runtime", "Direct profile path required"))
    # Check from the filesystem root down. In a sticky directory (e.g. /tmp)
    # other users cannot rename the next component owned by root or this UID.
    for parent in reversed(profile.parents):
        if parent == parent.parent:
            continue
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise PermissionError(tr("server.runtime", "Untrusted profile parent directory"))
    return profile


@contextmanager
def locked_profile(profile: Path, *, create=True):
    profile = profile_path(profile)
    if create:
        profile.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(profile, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError(tr("server.runtime", "Owned directory with permissions 0700 required"))
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(info, profile.lstat()):
            raise PermissionError(tr("server.runtime", "Profile path changed during locking"))
        # PolicyFiles and Store take paths. Keep them relative to the locked
        # directory even if its original name is replaced after validation.
        locked = Path("/proc/self/fd") / str(fd)
        for path in locked.iterdir():
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077):
                raise PermissionError(tr("server.runtime", "Unsafe profile file"))
        yield locked, fd
    finally:
        os.close(fd)


def read_device(path: Path) -> str:
    # Never run migrations or initialize an empty file to discover whose DB it is.
    with closing(sql.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        device_id = check_device(db)
        verified(db)
        return device_id


def check_device(db) -> str:
    if (db.execute("PRAGMA application_id").fetchone()[0] != CORE_SCHEMA[0]
            or db.execute("PRAGMA user_version").fetchone()[0] != len(CORE_SCHEMA[1])):
        raise ValueError(tr("server.runtime", "Incompatible Core schema"))
    # SQLite quick_check alone also succeeds after a table is dropped.
    tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not {"audit", "local_preferences", "module_policy", "observed_grants",
            "jobs", "operations", "operation_steps"} <= tables:
        raise ValueError(tr("server.runtime", "Incomplete Core schema"))
    row = db.execute("SELECT value FROM local_preferences WHERE name='server.device_id'").fetchone()
    if not row or not isinstance(row[0], str) or UUID(row[0]).version != 4:
        raise ValueError(tr("server.runtime", "Server ID missing"))
    return row[0]


def validate_policy(disk: PolicyFiles):
    # Only a v3 extension can carry server grants. Unlike older Windows
    # writers the server has always persisted an identity for each grant.
    saved = disk.saved
    if saved is None:
        return
    allowed = set(saved.allowed)
    inactive = set(saved.inactive)
    identities = set(saved.grant_ids.values())
    if (saved.version != 3 or saved.base_revision != disk.revision
            or saved.portable_identities is not None or saved.model_extra
            or not (allowed | inactive) <= disk.known or allowed & inactive
            or len(saved.allowed) != len(allowed) or len(saved.inactive) != len(inactive)
            or set(saved.bindings) != allowed or set(saved.grant_ids) != allowed
            or len(identities) != len(allowed)):
        raise ValueError(tr("server.runtime", "Incompatible policy files"))
    # Let LocalAccess park well-formed but obsolete bindings in inactive.
    for binding in saved.bindings.values():
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}/[1-9][0-9]*/[a-z][a-z0-9_]*", binding):
            raise ValueError(tr("server.runtime", "Damaged permission binding"))
    for value in identities:
        identity = UUID(value)
        if identity.version != 4 or identity.hex != value:
            raise ValueError(tr("server.runtime", "Damaged permission ID"))


def server_policy(path: Path):
    # Portable Desktop grants do not belong to a server profile.
    disk = PolicyFiles(path, CATALOG.bindings)
    if disk.raw is None:
        raise ValueError(tr("server.runtime", "Missing access policy"))
    base = GrantPolicy.model_validate_json(disk.raw)
    if base.model_fields_set != {"version", "allowed"} or base.allowed:
        raise ValueError(tr("server.runtime", "Foreign or incomplete access policy"))
    validate_policy(disk)
    return disk


@contextmanager
def open_core(profile: Path, *, create=True):
    if profile.absolute().name.startswith(RECOVERY_PREFIX):
        raise PermissionError(tr("server.runtime", "Cannot run from recovery working directory"))
    with locked_profile(profile, create=create) as (profile, fd):
        fresh = create and not any(profile.iterdir())
        database = profile / "core.sqlite"
        policy = profile / "access-policy.json"
        if fresh:
            device_id = str(uuid4())
            PolicyFiles(policy, CATALOG.bindings).save(set())
            database.touch(mode=0o600, exist_ok=False)
        else:
            device_id = read_device(database)
            server_policy(policy)

        access = LocalAccess(profile, catalog=CATALOG)
        if access.policy_problem:
            raise ValueError(tr("server.runtime", "Damaged access policy"))
        # Policy changes write to Core under access.lock. Operation transactions
        # check access while writing. Use one reentrant lock in both directions.
        with closing(Store(profile, "core", schemas=CATALOG.schemas, lock=access.lock)) as store:
            if fresh:
                store.run(lambda db: db.execute(
                    "INSERT INTO local_preferences VALUES ('server.device_id', ?)", (device_id,)
                ))
                store.verify()
            registry = ServerRegistry({"core": store}, EventBus(), access, device_id)
            journal = PermissionJournal(store, access)
            instance_id = str(uuid4())
            jobs = Jobs({"core": store}, profile)
            operations = ServerOperations(jobs, access, device_id, instance_id)
            jobs.operations = operations
            core = Core(device_id, instance_id, registry, operations, jobs, journal, fd)
            core._recover_policy()
            access.restore_policy()
            journal.record()
            jobs.recover_queue()
            store.run(audit, "server.started", instance_id)
            try:
                yield core
            finally:
                with access.lock:
                    access.configure(set())
                    access.policy_problem = tr("server.runtime", "Server profile closed")
                    journal.record()
                    store.run(audit, "server.stopped", instance_id)
