"""Offline recovery of one Linux server profile from a trusted Store.backup snapshot."""

import argparse
import ctypes
import hashlib
import os
import shutil
import stat
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

import pysqlite3 as sql

from marvin.core.config import atomic_write
from marvin.core.storage import PermissionJournal, Store, audit, invalidate_restored_jobs, verified
from marvin.mcp.access import LocalAccess
from marvin.mcp.policy import PolicyFiles

from .runtime import (
    CATALOG, RECOVERY_PREFIX, _PENDING, check_device, locked_profile, profile_path,
    read_device, server_policy,
)


def _current(profile, mode, device_id):
    path = profile / "core.sqlite"
    # Inspect committed WAL pages after a crash. With no journal, avoid even
    # creating SQLite sidecars in the stopped original.
    journal = any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal"))
    uri = path.as_uri() + ("?mode=ro" if journal else "?mode=ro&immutable=1")
    try:
        with closing(sql.connect(uri, uri=True)) as db:
            row = db.execute("SELECT value FROM local_preferences WHERE name='server.device_id'").fetchone()
            if row and row[0] != device_id:
                raise ValueError("Другое устройство")
            if mode == "full":
                return None
            check_device(db)
            verified(db)
            if db.execute("SELECT 1 FROM local_preferences WHERE name GLOB ?", (_PENDING + "*",)).fetchone():
                raise ValueError("Незавершённое решение о правах")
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
                    raise ValueError("Политика не подтверждена текущим журналом")
            return policy
    except sql.Error:
        if mode != "full":
            raise


def _copy(backup, dest, checksum):
    if any(backup.with_name(backup.name + suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError("Нужен отдельный снимок SQLite")
    fd = os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise PermissionError("Нужна закрытая копия владельца")
        dest.touch(mode=0o600, exist_ok=False)
        with dest.open("wb") as target:
            shutil.copyfileobj(source, target)
    with dest.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
            raise ValueError("Контрольная сумма не совпадает")


def _invalidate(db, mode, checksum, grants):
    # Pending decisions in a historical snapshot belong to that snapshot
    # alone. In particular, they must not revoke a newer, reissued grant.
    db.execute("DELETE FROM local_preferences WHERE name GLOB ?", (_PENDING + "*",))
    db.execute("UPDATE operation_steps SET state='observed_unknown' WHERE state='intent'")
    invalidate_restored_jobs(db)
    # A normal restart may already have moved an approved operation to review.
    db.execute("UPDATE operations SET decision_hash=NULL WHERE state='needs_review' AND decision_hash IS NOT NULL")
    audit(db, "recovery." + mode, checksum)
    for grant in sorted(grants):
        audit(db, "recovery.kept", grant)


def _prepare(stage, backup, checksum, device_id, mode, current):
    database = stage / "core.sqlite"
    _copy(backup, database, checksum)
    if read_device(database) != device_id:
        raise ValueError("Копия другого устройства")
    # PolicyFiles binds the extension to the inode of its base file.
    policy = PolicyFiles(stage / "access-policy.json", CATALOG.bindings)
    if current:
        policy.grant_ids = current.grant_ids.copy()
        policy.inactive = current.inactive.copy()
    grants = policy.save(current.allowed if current else set())
    saved = server_policy(policy.path)
    if saved.allowed != grants or saved.grant_ids != policy.grant_ids:
        raise ValueError("Не удалось проверить политику")
    if current and (key := current.path.with_name("mcp-route.key")).exists():
        from .transport import route_secret

        atomic_write(stage / key.name, route_secret(key))
    with closing(Store(stage, "core", schemas=CATALOG.schemas)) as store:
        store.run(_invalidate, mode, checksum, grants)
        # Recovery runs offline. Effective rights stay closed until normal startup.
        PermissionJournal(store, LocalAccess(catalog=CATALOG)).record()
        store.verify()
    for path in stage.iterdir():
        with path.open("rb") as stream:
            os.fsync(stream.fileno())


def _publish(parent_fd, candidate, target, existing):
    # Linux renameat2: a directory exchange has no gap in which normal
    # startup could create a fresh profile. Never fall back to two renames.
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise OSError("Требуется renameat2")
    flags = 2 if existing else 1  # RENAME_EXCHANGE / RENAME_NOREPLACE
    if rename(parent_fd, os.fsencode(candidate), parent_fd, os.fsencode(target), flags):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def recover(profile: Path, backup: Path, *, mode: str, device_id: str, sha256: str):
    profile = profile_path(profile)
    if mode not in {"sqlite", "full"} or profile.name.startswith(RECOVERY_PREFIX):
        raise ValueError("Неверный режим или профиль")
    if backup.resolve().is_relative_to(profile):
        raise ValueError("Храните снимок отдельно от профиля")
    with ExitStack() as stack:
        parent_fd = os.open(profile.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, parent_fd)
        existing = os.path.lexists(profile)
        current = None
        if existing or mode == "sqlite":
            original, old_fd = stack.enter_context(locked_profile(profile, create=False))
            current = _current(original, mode, device_id)
        candidate = Path(tempfile.mkdtemp(prefix=RECOVERY_PREFIX, dir=profile.parent))
        stage, fd = stack.enter_context(locked_profile(candidate, create=False))
        try:
            _prepare(stage, backup, sha256, device_id, mode, current)
            os.fsync(fd)
            os.fsync(parent_fd)
            if existing and not os.path.samestat(os.fstat(old_fd), profile.lstat()):
                raise PermissionError("Исходный профиль изменился")
            if not os.path.samestat(os.fstat(fd), candidate.lstat()):
                raise PermissionError("Кандидат изменился")
        except BaseException:
            if os.path.samestat(os.fstat(fd), candidate.lstat()):
                shutil.rmtree(candidate)
            raise
        # Both directory locks survive publication. From here on candidate
        # may contain the only copy of newer audit data. Never clean it up.
        _publish(parent_fd, candidate.name, profile.name, existing)
        os.fsync(parent_fd)
        return candidate if existing else None


def main():
    parser = argparse.ArgumentParser(description="Восстановление остановленного Marvin Server")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=("sqlite", "full"))
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--sha256", required=True)
    try:
        archive = recover(**vars(parser.parse_args()))
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Восстановление не подтверждено ({type(exc).__name__}). "
                       "Проверьте профиль и закрытые каталоги .marvin-recovery-* до запуска.\n")
    print("Профиль восстановлен.")
    if archive:
        print(f"Исходные данные сохранены в {archive}")


if __name__ == "__main__":
    main()
