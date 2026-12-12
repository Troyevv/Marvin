"""Single-owner Linux bootstrap. No implicit profile or Windows composition."""

import fcntl
import os
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pysqlite3 as sql

from marvin.core.contract import Catalog, Manifest, Permission
from marvin.core.modules import EventBus, Registry
from marvin.core.schema import CORE_SCHEMA
from marvin.core.storage import PermissionJournal, Store, audit, verified
from marvin.mcp.access import LocalAccess
from marvin.mcp.policy import GrantPolicy, PolicyFiles

CATALOG = Catalog((Manifest("core", 1, builtin=True, schema=CORE_SCHEMA, permissions=(
    Permission("server_read", "Чтение сведений о сервере", "read"),
)),))


@dataclass(frozen=True)
class Core:
    device_id: str
    instance_id: str
    registry: Registry
    journal: PermissionJournal


@contextmanager
def locked_profile(profile: Path):
    if os.geteuid() == 0:
        raise PermissionError("Запуск от root запрещён")
    profile = profile.absolute()
    if not profile.name or ".." in profile.parts:
        raise ValueError("Нужен прямой путь к профилю")
    # Check from the filesystem root down. In a sticky directory (e.g. /tmp)
    # other users cannot rename the next component owned by root or this UID.
    for parent in reversed(profile.parents):
        if parent == parent.parent:
            continue
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise PermissionError("Недоверенный родительский каталог профиля")
    profile.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(profile, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Требуется собственный каталог с правами 0700")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(info, profile.lstat()):
            raise PermissionError("Путь профиля изменился при блокировке")
        # PolicyFiles and Store take paths. Keep them relative to the locked
        # directory even if its original name is replaced after validation.
        locked = Path("/proc/self/fd") / str(fd)
        for path in locked.iterdir():
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077):
                raise PermissionError("Небезопасный файл профиля")
        yield locked
    finally:
        os.close(fd)


def read_device(path: Path) -> str:
    # Never run migrations or initialize an empty file to discover whose DB it is.
    with closing(sql.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if (db.execute("PRAGMA application_id").fetchone()[0] != CORE_SCHEMA[0]
                or db.execute("PRAGMA user_version").fetchone()[0] != len(CORE_SCHEMA[1])):
            raise ValueError("Несовместимая схема Core")
        verified(db)
        # SQLite quick_check alone also succeeds after a table is dropped.
        tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not {"audit", "local_preferences", "module_policy", "observed_grants",
                "jobs", "operations", "operation_steps"} <= tables:
            raise ValueError("Неполная схема Core")
        row = db.execute("SELECT value FROM local_preferences WHERE name='server.device_id'").fetchone()
        if not row or not isinstance(row[0], str) or UUID(row[0]).version != 4:
            raise ValueError("Нет идентификатора сервера")
        return row[0]


@contextmanager
def open_core(profile: Path):
    with locked_profile(profile) as profile:
        fresh = not any(profile.iterdir())
        database = profile / "core.sqlite"
        policy = profile / "access-policy.json"
        if fresh:
            device_id = str(uuid4())
            PolicyFiles(policy, CATALOG.bindings).save(set())
            database.touch(mode=0o600, exist_ok=False)
        else:
            # Portable Desktop grants do not belong to a server profile.
            base = GrantPolicy.model_validate_json(policy.read_bytes())
            if base.model_fields_set != {"version", "allowed"} or base.allowed:
                raise ValueError("Чужая или неполная политика доступа")
            # A server has no legacy writer. Refuse an inconsistent pair before
            # LocalAccess can migrate it or rebind grants from another profile.
            disk = PolicyFiles(policy, CATALOG.bindings)
            if disk.needs_migration or (disk.saved and disk.saved.base_revision != disk.revision):
                raise ValueError("Несовместимые файлы политики")
            device_id = read_device(database)

        access = LocalAccess(profile, catalog=CATALOG)
        if access.policy_problem:
            raise ValueError("Повреждена политика доступа")
        with closing(Store(profile, "core", schemas=CATALOG.schemas)) as store:
            if fresh:
                store.run(lambda db: db.execute(
                    "INSERT INTO local_preferences VALUES ('server.device_id', ?)", (device_id,)
                ))
                store.verify()
            registry = Registry({"core": store}, EventBus(), access)
            journal = PermissionJournal(store, access)
            instance_id = str(uuid4())
            access.restore_policy()
            journal.record()
            store.run(audit, "server.started", instance_id)
            try:
                yield Core(device_id, instance_id, registry, journal)
            finally:
                access.configure(set())
                journal.record()
                store.run(audit, "server.stopped", instance_id)
