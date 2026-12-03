"""Per-user update journal. The worker runs from the previous, independent bundle."""
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from zipfile import ZipFile

import psutil
import pysqlite3 as sql
from PySide6.QtCore import QLockFile

from marvin.core.config import atomic_write, prepare_profile
from marvin.core.storage import SCHEMAS, Store, snapshot
from .feed import MANIFEST, check_space, digest, signed_release

LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home()))
ROOT = LOCAL / "MarvinApp"
CURRENT = ROOT / "current"
DATA = LOCAL / "Marvin"
PROFILE = DATA / "installed" / "user"
WORK = DATA / "updates"
JOURNAL = WORK / "transaction.json"
CACHE = WORK / "download"
CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def installed():
    return (os.name == "nt" and Path(sys.executable).resolve().parent == CURRENT / "python"
            and (ROOT / "Update.exe").is_file() and (CURRENT / "update-key.txt").is_file())


def write(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False).encode())


def read(path):
    return json.loads(path.read_bytes())


def record(phase, **fields):
    state = read(JOURNAL)
    state.update(fields, phase=phase)
    write(JOURNAL, state)
    return state


@contextmanager
def exclusive(path, timeout=0):
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(timeout):
        raise ValueError("Профиль или обновление заняты")
    try:
        yield
    finally:
        lock.unlock()


def ordinary(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Ссылка в каталоге обновления: {path.name}")
    return info


def files(root, *, profile=False):
    ordinary(root)
    for directory, dirs, names in os.walk(root, onerror=lambda error: _raise(error)):
        base = Path(directory)
        if profile and base == root:
            dirs[:] = [d for d in dirs if d != "backups"]
        for d in dirs:
            ordinary(base / d)
        for name in names:
            p = base / name
            ordinary(p)
            if profile and (p == root / "runtime.lock" or p == root / "instance.json"):
                continue
            yield p


def _raise(error):
    raise error


def size(root, **kwargs):
    return sum(p.stat().st_size for p in files(root, **kwargs))


def duplicate_profile(source, target):
    target.mkdir()
    for directory, dirs, _ in os.walk(source):
        base = Path(directory)
        if base == source:
            dirs[:] = [d for d in dirs if d != "backups"]
        for d in dirs:
            ordinary(base / d)
            (target / (base / d).relative_to(source)).mkdir(exist_ok=True)
    for path in files(source, profile=True):
        dest = target / path.relative_to(source)
        if path.name.endswith(("-wal", "-shm", "-journal")) and path.with_name(path.name.rsplit("-", 1)[0]).is_file():
            continue
        if path.suffix == ".sqlite":
            if path.parent == source and path.stem not in SCHEMAS:
                raise ValueError(f"Неизвестная база {path.name}")
            with closing(sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                snapshot(db, dest)
        elif path == source / "access-policy.json":
            # PolicyFiles binds permanent grants to this file's identity. Its only writer
            # uses atomic replacement. Both generations keep their own directory entry.
            os.link(path, dest)
        else:
            shutil.copy2(path, dest)


def first_profile(legacy):
    if PROFILE.exists():
        return
    prepare_profile(PROFILE.parent)
    with exclusive(PROFILE.parent / "first-install.lock"):
        if PROFILE.exists() or not legacy.exists():
            return
        temporary = PROFILE.parent / "importing"
        if temporary.exists():
            shutil.rmtree(temporary)
        with exclusive(legacy / "runtime.lock"):
            check_space(PROFILE.parent, size(legacy, profile=True) * 2)
            duplicate_profile(legacy, temporary)
            migrate(temporary)
            temporary.rename(PROFILE)


def migrate(profile):
    from marvin.core.config import load
    from marvin.mcp.policy import PolicyFiles
    from marvin.core.catalog import CATALOG

    load(profile)
    PolicyFiles(profile / "access-policy.json", CATALOG.bindings)
    for path in profile.glob("*.sqlite"):
        if path.stem not in SCHEMAS:
            raise ValueError(f"У сборки отсутствует владелец {path.name}")
    for name in SCHEMAS:
        with closing(Store(profile, name, migration_backup=False)) as store:
            store.verify()
            if store.db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError(f"Нарушена связь данных {name}")


def archive_updater(package, path):
    with ZipFile(package) as archive:
        member, = [m for m in archive.namelist() if m.endswith("/Squirrel.exe") or m == "Squirrel.exe"]
        with archive.open(member) as source, path.open("wb") as target:
            shutil.copyfileobj(source, target)


def previous_package():
    version = (CURRENT / "VERSION.txt").read_text().strip()
    pinned = WORK / "installed.json"
    if pinned.exists():
        info = read(pinned)
        if info["version"] != version:
            raise ValueError("Версия установки расходится с подтверждённой")
        path = ROOT / "packages" / info["filename"]
        if digest(path) != info["sha256"]:
            raise ValueError("Повреждён локальный пакет восстановления")
        return path, info
    # First install: the package here was written by the trusted initial Setup.
    matches = []
    for path in (ROOT / "packages").glob("*.nupkg"):
        with ZipFile(path) as archive:
            versions = [n for n in archive.namelist() if n.startswith("lib/") and n.count("/") == 2 and n.endswith("/VERSION.txt")]
            if len(versions) == 1 and archive.read(versions[0]).decode().strip() == version:
                matches.append(path)
    path, = matches
    info = dict(version=version, filename=path.name, sha256=digest(path))
    write(pinned, info)
    return path, info


def start(release, port):
    prepare_profile(WORK)
    with exclusive(WORK / "install.lock"):
        for other in WORK.iterdir():
            if other.is_dir() and len(other.name) == 32 and (other / "rolled-back").exists():
                shutil.rmtree(other)
        if JOURNAL.exists():
            raise ValueError("Сначала завершите восстановление")
        previous, old = previous_package()
        check_space(WORK, size(PROFILE, profile=True) * 2 + release.unpacked + previous.stat().st_size)
        txn = WORK / uuid.uuid4().hex
        txn.mkdir()
        try:
            # Immutable program files can be hard-linked on the same NTFS volume.
            for p in files(CURRENT):
                pass  # reject junctions in program trees before linking
            shutil.copytree(CURRENT, txn / "runner", copy_function=os.link)
            os.link(previous, txn / "previous.nupkg")
            archive_updater(previous, txn / "old-update.exe")
            state = dict(id=txn.name, phase="waiting", old=old, new=release.model_dump(),
                         port=port, nonce=uuid.uuid4().hex, owner=os.getpid(),
                         started=psutil.Process().create_time())
            write(JOURNAL, state)
            recovery_shortcut(txn)
            spawn_worker(txn)
        except BaseException:
            JOURNAL.unlink(missing_ok=True)
            shutil.rmtree(txn)
            raise


def recovery_shortcut(txn):
    from win32com.client import Dispatch
    shell = Dispatch("WScript.Shell")
    link = shell.CreateShortcut(str(Path(shell.SpecialFolders("Programs")) / "Восстановление Marvin.lnk"))
    link.TargetPath = str(txn / "runner/python/pythonw.exe")
    link.Arguments = "-I -m marvin.updates.transaction"
    link.WorkingDirectory = str(WORK)
    link.Save()


def spawn_worker(txn):
    return subprocess.Popen([str(txn / "runner/python/pythonw.exe"), "-I", "-m", __name__.replace("__main__", "marvin.updates.transaction")],
                            cwd=WORK, creationflags=CREATE_FLAGS)


def restart_pending():
    state = read(JOURNAL)
    if len(state["id"]) != 32 or uuid.UUID(hex=state["id"]).hex != state["id"]:
        raise ValueError("Повреждён журнал обновления")
    txn = WORK / state["id"]
    spawn_worker(txn)


def apply(engine, package):
    subprocess.run([str(engine), "--silent", "--rootDir", str(ROOT), "apply", "--norestart", "--package", str(package)],
                   check=True, cwd=WORK, creationflags=CREATE_FLAGS)


def rotate(txn):
    last = WORK / "last.json"
    previous = read(last)["id"] if last.exists() else None
    write(last, {"id": txn.name})
    if previous and previous != txn.name and uuid.UUID(hex=previous).hex == previous:
        shutil.rmtree(WORK / previous, ignore_errors=True)


def current_version():
    return (CURRENT / "VERSION.txt").read_text().strip()


def rollback(txn, state):
    # Re-entry from any pre-commit phase converges on the original directories.
    old = state["old"]
    if digest(txn / "previous.nupkg") != old["sha256"]:
        raise ValueError("Повреждён пакет возврата")
    if (txn / "profile").is_dir():
        if PROFILE.exists():
            if (PROFILE / "backups").exists() and not (txn / "profile/backups").exists():
                (PROFILE / "backups").rename(txn / "profile/backups")
            PROFILE.rename(txn / "rejected-profile")
        (txn / "profile").rename(PROFILE)
    if not CURRENT.exists():
        shutil.copytree(txn / "runner", CURRENT, copy_function=os.link)
    if current_version() != old["version"]:
        apply(txn / "old-update.exe", txn / "previous.nupkg")
    # Restore the engine even if apply failed halfway before switching current.
    replace_engine(txn / "old-update.exe")
    if current_version() != old["version"]:
        raise RuntimeError("Не удалось восстановить предыдущий Marvin")
    cached = ROOT / "packages" / old["filename"]
    if not cached.exists():
        os.link(txn / "previous.nupkg", cached)
    write(WORK / "installed.json", old)
    write(WORK / "result.json", dict(message="Предыдущая версия восстановлена", failed=state["new"]["sha256"]))
    (txn / "rolled-back").touch()
    JOURNAL.unlink()
    shutil.rmtree(txn / "rejected-profile", ignore_errors=True)
    shutil.rmtree(txn / "stage", ignore_errors=True)


def replace_engine(source):
    dest = ROOT / "Update.exe"
    if dest.exists() and digest(dest) == digest(source):
        return
    tmp = ROOT / "Update.next"
    shutil.copyfile(source, tmp)
    if digest(tmp) != digest(source):
        raise ValueError("Повреждена копия updater")
    os.replace(tmp, dest)


def lock_profile():
    return exclusive(PROFILE / "runtime.lock", 45000)


def execute(txn, state):
    root = txn / "runner"
    release = signed_release((CACHE / MANIFEST).read_bytes(), (CACHE / (MANIFEST + ".sig")).read_bytes(),
                             (root / "update-key.txt").read_bytes())
    if release.model_dump() != state["new"]:
        raise ValueError("Согласованный пакет изменился")
    package = CACHE / release.filename
    if package.stat().st_size != release.size or digest(package) != release.sha256:
        raise ValueError("Повреждён пакет перед установкой")
    try:
        owner = psutil.Process(state["owner"])
        if owner.create_time() == state["started"]:
            owner.wait(90)
    except psutil.NoSuchProcess:
        pass
    with lock_profile():
        check_space(WORK, size(PROFILE, profile=True) * 2 + release.unpacked)
        record("copy")
        duplicate_profile(PROFILE, txn / "stage")
    # All packaged entry points consult the journal before acquiring runtime.lock.
    # A legacy ZIP can still take the old lock. Verify ownership again before swap.
    record("apply")
    archive_updater(package, txn / "new-update.exe")
    apply(txn / "new-update.exe", package)
    replace_engine(txn / "new-update.exe")
    if current_version() != release.version:
        raise ValueError("Установлена неожиданная версия")
    subprocess.run([str(CURRENT / "python/python.exe"), "-I", "-m", "marvin.updates.transaction", "migrate", str(txn / "stage")],
                   check=True, creationflags=CREATE_FLAGS)
    record("switch")
    # Do not rename a directory containing an open Windows QLockFile. The
    # maintenance guard used by every new launch spans both directory renames.
    with lock_profile():
        pass
    PROFILE.rename(txn / "profile")
    (txn / "stage").rename(PROFILE)
    if (txn / "profile/backups").is_dir():
        (txn / "profile/backups").rename(PROFILE / "backups")
    record("probe")
    env = os.environ.copy()
    env["MARVIN_UPDATE_PROBE"] = state["nonce"]
    proc = subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], env=env)
    try:
        until = time.monotonic() + 90
        while time.monotonic() < until:
            if proc.poll() is not None:
                raise RuntimeError("Новая версия не запустилась")
            if (txn / "ready").is_file() and (txn / "ready").read_text() == state["nonce"]:
                break
            time.sleep(0.15)
        else:
            raise TimeoutError("Истекло время проверки новой версии")
        dest = ROOT / "packages" / release.filename
        if dest.exists() and digest(dest) != release.sha256:
            raise ValueError("Конфликт кешированных пакетов")
        if not dest.exists():
            os.link(package, dest)
        record("commit")
    except BaseException:
        (txn / "abort").touch()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Новая версия не завершилась. Необходимо восстановление после перезапуска.") from None
        raise


def finish_commit(txn, state):
    new = state["new"]
    write(WORK / "installed.json", {k: new[k] for k in ("version", "filename", "sha256")})
    write(WORK / "result.json", dict(message="Обновление установлено", failed=""))
    rotate(txn)
    old_cache = ROOT / "packages" / state["old"]["filename"]
    if old_cache.name != new["filename"]:
        old_cache.unlink(missing_ok=True)
    JOURNAL.unlink()
    for path in CACHE.iterdir():
        if path.is_file():
            path.unlink()


def worker():
    with exclusive(WORK / "worker.lock"):
        if not JOURNAL.exists():
            return
        state = read(JOURNAL)
        txn = WORK / state["id"]
        if txn.resolve() != Path(sys.executable).resolve().parents[2]:
            raise ValueError("Несовместимый координатор восстановления")
        try:
            if state["phase"] == "waiting":
                execute(txn, state)
            if read(JOURNAL)["phase"] == "commit":
                finish_commit(txn, state)
                if state["phase"] == "commit":
                    subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], cwd=ROOT)
                return
        except Exception as error:
            write(WORK / "error.json", dict(message=str(error)))
            if read(JOURNAL)["phase"] == "commit":
                raise
        if PROFILE.exists():
            with lock_profile():
                pass
        rollback(txn, state)
        subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], cwd=ROOT)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "migrate":
        migrate(Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        worker()
    else:
        raise SystemExit(2)
