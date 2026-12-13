"""Offline recovery of one Linux server profile from a trusted Store.backup snapshot."""

import argparse
import ctypes
import hashlib
import os
import secrets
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

from .n8n import history
from .credentials import FINGERPRINT, fingerprint
from .runtime import (
    CATALOG, RECOVERY_PREFIX, _PENDING, check_device, locked_profile, profile_path,
    open_core, read_device, server_policy,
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
            return policy, fingerprint(db)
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


def _prepare(stage, backup, checksum, device_id, mode, current, output):
    database = stage / "core.sqlite"
    _copy(backup, database, checksum)
    if read_device(database) != device_id:
        raise ValueError("Копия другого устройства")
    # Never import a service binding from the snapshot, even if it looks valid.
    current, digest = current or (None, None)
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
        if output is not None:
            digest = _generate(output)
        # Treat a companion file as evidence only. A legacy SQLite-only backup
        # remains usable for Core, with workflow access locked.
        companion = backup.with_name("workflows.json")
        if store.run(lambda db: history.head(db, restoring=True)) and companion.exists():
            store.run(history.backup_catalogue, backup.parent, stage)
        store.run(_invalidate, mode, checksum, grants, digest, device_id)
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


def _output(profile, path):
    output = profile_path(path)
    if output.is_relative_to(profile) or any(p.startswith(RECOVERY_PREFIX) for p in output.parts):
        raise ValueError("Ключ должен храниться отдельно от профиля")
    return output


def _generate(output):
    # Make the complete key durable BEFORE committing its digest. Never
    # overwrite an existing credential or remove a potentially committed key.
    parent = os.open(output.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Для выдачи ключа нужен отдельный закрытый каталог")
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
        raise ValueError("Ротация в аварийном каталоге запрещена")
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
            raise ValueError("Другое устройство")
        with closing(Store(locked, "core", schemas=CATALOG.schemas)) as store:
            store.run(_bind, _generate(output), device_id)
    return device_id


def recover(profile: Path, backup: Path, *, mode: str, device_id: str, sha256: str, new_route_key=None):
    profile = profile_path(profile)
    if mode not in {"sqlite", "full"} or profile.name.startswith(RECOVERY_PREFIX):
        raise ValueError("Неверный режим или профиль")
    if new_route_key is not None:
        if mode != "full":
            raise ValueError("Режим sqlite сохраняет текущую привязку")
        new_route_key = _output(profile, new_route_key)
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
            _prepare(stage, backup, sha256, device_id, mode, current, new_route_key)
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
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--mode", required=True, choices=("sqlite", "full", "rotate"))
    parser.add_argument("--device-id")
    parser.add_argument("--sha256")
    parser.add_argument("--new-route-key", type=Path, help="Путь к новому файлу для LoadCredential=")
    args = parser.parse_args()
    try:
        if args.mode == "rotate":
            if not args.new_route_key or args.backup or args.sha256:
                parser.error("Для rotate укажите --new-route-key без параметров снимка")
            device_id = rotate(args.profile, args.new_route_key, device_id=args.device_id)
            print(f"Привязка маршрута обновлена. device_id={device_id}")
            return
        if not args.backup or not args.device_id or not args.sha256:
            parser.error("Для восстановления нужны --backup, --device-id и --sha256")
        archive = recover(**vars(args))
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Операция не подтверждена ({type(exc).__name__}). "
                       "Проверьте профиль и закрытые каталоги .marvin-recovery-* до запуска.\n")
    print("Профиль восстановлен.")
    if archive:
        print(f"Исходные данные сохранены в {archive}")


if __name__ == "__main__":
    main()
