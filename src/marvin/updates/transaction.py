"""Per-user update journal. The worker runs from the previous, independent bundle."""
import json
import ctypes
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import psutil
import pysqlite3 as sql
from PySide6.QtCore import QCoreApplication, QLockFile

from marvin.core.config import prepare_profile
from marvin.core.storage import SCHEMAS, Store, invalidate_restored_jobs, snapshot
from marvin.ui import startup_trace
from .result import diagnostic, error_code, safe_blockers
from .feed import MANIFEST, UpdateError, check_space, digest, signed_release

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
    return os.name == "nt" and Path(sys.executable).resolve().parent == CURRENT / "python"


def move(source, destination, *, replace=False):
    if os.name == "nt":
        flags = 8 | int(replace)  # MOVEFILE_WRITE_THROUGH | optional REPLACE_EXISTING
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if not kernel.MoveFileExW(str(source), str(destination), flags):
            error = ctypes.WinError(ctypes.get_last_error())
            error.funcname = "MoveFileExW"
            raise error
    elif replace:
        os.replace(source, destination)
    else:
        source.rename(destination)


def write(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(data, ensure_ascii=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        move(Path(name), path, replace=True)
    finally:
        Path(name).unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_bytes())


# The optional viewer only consumes milestones. Closing it cannot affect Velopack.
_progress = None
_viewer_lock = threading.Lock()
_stage = ("waiting", 0.0)


def _launch_viewer(options):
    global _progress
    phase, since = _stage
    try:
        _progress = subprocess.Popen(
            [str(Path(sys.executable).with_name("python.exe")), "-I", "-m",
             "marvin.updates.progress", options["theme"], phase, json.dumps(options), str(since)],
            stdin=subprocess.PIPE, cwd=WORK, creationflags=CREATE_FLAGS)
        startup_trace.mark("worker.viewer_started", viewer_pid=_progress.pid, phase=phase)
    except (OSError, ValueError) as error:
        startup_trace.mark("worker.viewer_failed", error=type(error).__name__)
        _progress = None
    return _progress


def _watch_viewer(child, options):
    # The coordinator owns the only writer. Wait on the actual child handle,
    # including during blocking Velopack calls. Bound consecutive crash loops.
    failures = 0
    while child:
        start = time.monotonic()
        child.wait()
        with _viewer_lock:
            if _progress is not child:
                return
            try:
                child.stdin.close()
            except OSError:
                pass
            failures = failures + 1 if time.monotonic() - start < 10 else 0
            startup_trace.mark("worker.viewer_lost", viewer_pid=child.pid)
            if failures > 2 or not JOURNAL.exists():
                return
            child = _launch_viewer(options)


def _start_viewer(state):
    global _stage
    phase = state["phase"] if state["phase"] in {"waiting", "commit"} else "recovery"
    _stage = phase, time.monotonic()
    try:
        prefs = read(PROFILE / "appearance.json")
        if not isinstance(prefs, dict):
            prefs = {}
    except (ValueError, OSError):
        prefs = {}
    release = state.get("new", {})
    options = dict(theme="covas" if prefs.get("assistant") == "covas" else "marvin",
                   animations=prefs.get("animations") is not False,
                   current=state.get("old", {}).get("version", ""),
                   target=release.get("version", ""), channel=release.get("channel", ""),
                   interrupted=state["phase"] if state["phase"] != "waiting" else "",
                   receipt=str(WORK / "panel-return.json"))
    child = _launch_viewer(options)
    if child:
        threading.Thread(target=_watch_viewer, args=(child, options), daemon=True).start()


def show_phase(phase):
    global _stage
    with _viewer_lock:
        if phase != _stage[0]:
            _stage = phase, time.monotonic()
        _send_phase(phase)


def _send_phase(phase):
    if _progress is not None:
        try:
            _progress.stdin.write((phase + "\n").encode("ascii"))
            _progress.stdin.flush()
            startup_trace.mark("worker.sent", phase=phase)
        except (OSError, ValueError):
            startup_trace.mark("worker.pipe_failed", phase=phase)


def record(phase, **fields):
    state = read(JOURNAL)
    state.update(fields, phase=phase)
    write(JOURNAL, state)
    startup_trace.mark("worker.journal", phase=phase)
    show_phase(phase)
    return state


@contextmanager
def exclusive(path, timeout=0):
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(timeout):
        raise UpdateError("Профиль или обновление заняты")
    try:
        yield
    finally:
        lock.unlock()


def ordinary(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise UpdateError(f"Ссылка в каталоге обновления: {path.name}")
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


def check_auxiliary_database(path, db):
    from marvin.system.file_analytics_migration import INDEX_DATABASE, inspect_index_database
    from marvin.core.catalog import CATALOG
    expected = CATALOG.auxiliary_databases.get(path.stem)
    if expected is None:
        raise UpdateError(f"Неизвестная база {path.name}")
    identity = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if path.stem == INDEX_DATABASE[0]:
        try:
            # Published v1/v2 migrate to an in-place retirement marker. The old
            # coordinator still requires this exact file until update commit.
            return inspect_index_database(db)
        except (ValueError, sql.DatabaseError) as exc:
            raise UpdateError(f"Несовместимая база {path.name}") from exc
    if (identity, version) != expected:
        raise UpdateError(f"Несовместимая база {path.name}")
    return version


def duplicate_profile(source, target):
    ordinary(source)
    if (source / "backups").exists():
        ordinary(source / "backups")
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
        if path.name.endswith(("-wal", "-shm", "-journal")) and path.name.rsplit("-", 1)[0].endswith(".sqlite"):
            continue
        if path.suffix == ".sqlite":
            with closing(sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if path.parent == source and path.stem not in SCHEMAS:
                    check_auxiliary_database(path, db)
                snapshot(db, dest)
        elif path == source / "access-policy.json":
            # PolicyFiles binds permanent grants to this file's identity. Its only writer
            # uses atomic replacement. Both generations keep their own directory entry.
            os.link(path, dest)
        else:
            shutil.copyfile(path, dest)
            with dest.open("rb+") as stream:
                os.fsync(stream.fileno())
            shutil.copystat(path, dest)


def verify_stage(stage, original):
    for relative, checksum in original.items():
        if relative.endswith((".sqlite-wal", ".sqlite-journal")):
            continue  # committed WAL pages were folded into the standalone SQLite copy
        file = stage / relative
        if not file.is_file() or (file.suffix != ".sqlite" and digest(file) != checksum):
            raise UpdateError(f"Неполная рабочая копия профиля: {relative}")


def first_profile(legacy):
    initialized = PROFILE.parent / "initialized.json"
    if initialized.exists():
        if not PROFILE.is_dir():
            raise RuntimeError("Каталог установленного профиля недоступен. Откройте восстановление Marvin.")
        return
    prepare_profile(PROFILE.parent)
    with exclusive(PROFILE.parent / "first-install.lock"):
        # Record the Setup-delivered bytes at first launch, before ordinary use.
        prepare_profile(WORK)
        with exclusive(WORK / "install.lock"):
            previous_package()
        if not PROFILE.exists():
            if legacy.exists():
                temporary = PROFILE.parent / "importing"
                if temporary.exists():
                    shutil.rmtree(temporary)
                with exclusive(legacy / "runtime.lock"):
                    check_space(PROFILE.parent, size(legacy, profile=True) * 2)
                    duplicate_profile(legacy, temporary)
                    verify_stage(temporary, inventory(legacy))
                    migrate(temporary)
                    with closing(Store(temporary, "core")) as core:
                        core.run(invalidate_restored_jobs)
                    move(temporary, PROFILE)
            else:
                prepare_profile(PROFILE)
        write(initialized, {"profile": PROFILE.name})


def inventory(profile):
    # The donor is offline. Preserve raw database and WAL bytes as well as
    # unknown durable files. SQLite recreates shared-memory index files.
    return {p.relative_to(profile).as_posix(): digest(p) for p in files(profile, profile=True)
            if not p.name.endswith(".sqlite-shm")}


def database_files(profile):
    return {path.name: path.stat().st_ino for path in profile.glob("*.sqlite")}


def require_databases(profile, expected):
    actual = database_files(profile)
    for name, identity in expected.items():
        if actual.get(name) != identity:
            raise UpdateError(f"Рабочая база отсутствует или заменена: {name}")


def migrate(profile):
    from marvin.core.config import load
    from marvin.mcp.policy import PolicyFiles
    from marvin.core.catalog import CATALOG
    from marvin.system.file_analytics_migration import preflight_legacy_index, retire_legacy_index

    legacy_index = preflight_legacy_index(profile)
    load(profile)
    PolicyFiles(profile / "access-policy.json", CATALOG.bindings)
    for path in profile.glob("*.sqlite"):
        if path.stem not in SCHEMAS:
            with closing(sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                check_auxiliary_database(path, db)
    for name in SCHEMAS:
        with closing(Store(profile, name, migration_backup=False)) as store:
            store.verify()
            if store.db.execute("PRAGMA foreign_key_check").fetchone():
                raise UpdateError(f"Нарушена связь данных {name}")
    if legacy_index is not None:
        with closing(Store(profile, "system", migration_backup=False)) as system:
            retire_legacy_index(system, profile)


@contextmanager
def locked_package(path):
    """Allow Velopack to read the verified bytes but prevent write/delete until it exits."""
    import win32con
    import win32file
    handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                  None, win32con.OPEN_EXISTING, 0, None)
    try:
        yield
    finally:
        handle.Close()


def validate_package(package, release):
    with ZipFile(package) as archive:
        if sum(item.file_size for item in archive.infolist()) != release.unpacked:
            raise UpdateError("Размер распакованной сборки не совпадает")
        spec, = [name for name in archive.namelist() if "/" not in name and name.endswith(".nuspec")]
        root = ElementTree.fromstring(archive.read(spec))
        meta = root.find("{*}metadata")
        if (meta.findtext("{*}id"), meta.findtext("{*}version")) != ("MarvinApp", release.version[1:]):
            raise UpdateError("Манифест Velopack относится к другой сборке")
        from marvin.core.component import MSI_SHA256
        helper, = [n for n in archive.namelist() if n.endswith("/marvin/components/MarvinMarkerHelper.msi")]
        with archive.open(helper) as stream:
            import hashlib
            if hashlib.file_digest(stream, "sha256").hexdigest() != MSI_SHA256:
                raise UpdateError("Изменён машинный исполнитель. Требуется совместимый переход.")
        marker, = [n for n in archive.namelist() if n.startswith("lib/") and n.count("/") == 2 and n.endswith("/VERSION.txt")]
        if (archive.read(marker).decode().strip() != release.version or
                archive.read(marker.removesuffix("VERSION.txt") + "REVISION.txt").decode().strip() != release.revision):
            raise UpdateError("Ревизия пакета не совпадает с подписью")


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
            raise UpdateError("Версия установки расходится с подтверждённой")
        path = ROOT / "packages" / info["filename"]
        if digest(path) != info["sha256"]:
            raise UpdateError("Повреждён локальный пакет восстановления")
        return path, info
    # First install: the package here was written by the trusted initial Setup.
    matches = []
    for path in (ROOT / "packages").glob("*.nupkg"):
        with ZipFile(path) as archive:
            versions = [n for n in archive.namelist() if n.startswith("lib/") and n.count("/") == 2 and n.endswith("/VERSION.txt")]
            if len(versions) == 1:
                prefix = versions[0].removesuffix("VERSION.txt")
                if (archive.read(versions[0]).decode().strip() == version
                        and archive.read(prefix + "REVISION.txt") == (CURRENT / "REVISION.txt").read_bytes()
                        and archive.read(prefix + "update-key.txt") == (CURRENT / "update-key.txt").read_bytes()):
                    matches.append(path)
    path, = matches
    info = dict(version=version, filename=path.name, sha256=digest(path))
    write(pinned, info)
    return path, info


def remove_preparation(other):
    if len(other.name) != 32 or not other.is_dir():
        return
    ordinary(other)
    if (other / "profile").exists():
        return
    if (other / "rolled-back").exists():
        # The restored runtime can prepare again before the old coordinator
        # exits. Keep the marker until its private runner can be removed.
        runner = other / "runner"
        if runner.exists():
            ordinary(runner)
            if any(p.info["exe"] and Path(p.info["exe"]).is_relative_to(runner)
                   for p in psutil.process_iter(["exe"])):
                return
            try:
                shutil.rmtree(runner)
            except PermissionError as error:
                if getattr(error, "winerror", None) in {5, 32, 33}:
                    return
                raise
    elif not (other / "preparing").exists():
        return
    shutil.rmtree(other)


def prepare(release, port):
    prepare_profile(WORK)
    with exclusive(WORK / "install.lock"):
        if JOURNAL.exists():
            raise UpdateError("Сначала завершите восстановление")
        cleanup_retired()
        for other in WORK.iterdir():
            remove_preparation(other)
        previous, old = previous_package()
        check_space(WORK, size(PROFILE, profile=True) * 2 + release.unpacked + size(CURRENT))
        txn = WORK / uuid.uuid4().hex
        txn.mkdir()
        (txn / "preparing").touch()
        try:
            # Windows image locks follow a file across every hardlink. The running
            # coordinator must never share DLL file identities with a rotating bundle.
            shutil.copytree(CURRENT, txn / "runner", ignore=shutil.ignore_patterns("__pycache__"))
            os.link(previous, txn / "previous.nupkg")
            archive_updater(previous, txn / "old-update.exe")
            state = dict(id=txn.name, phase="waiting", old=old, new=release.model_dump(),
                         port=port, nonce=uuid.uuid4().hex, owner=os.getpid(),
                         started=psutil.Process().create_time())
            recovery_shortcut(txn)
            return txn, state
        except BaseException:
            shutil.rmtree(txn, ignore_errors=True)
            raise


class AcceptanceBusy(UpdateError):
    pass


@contextmanager
def exclude_acceptance():
    from marvin.pr_testing import session

    if not session.ROOT.exists():
        prepare_profile(session.ROOT)
    lock = QLockFile(str(session.ROOT / "session.lock"))
    lock.setStaleLockTime(0)
    if session.ACTIVE.exists() or not lock.tryLock(0):
        raise AcceptanceBusy("открыта или завершается приёмка PR")
    try:
        yield
    finally:
        lock.unlock()


def begin(txn, state):
    with exclusive(WORK / "entry.lock", 45000), exclude_acceptance(), exclusive(WORK / "install.lock"):
        if JOURNAL.exists():
            raise UpdateError("Обновление уже выполняется")
        state["members"] = participants(state)
        startup_trace.begin_update()
        startup_trace.mark("update.handoff")
        write(JOURNAL, state)
        startup_trace.mark("update.journal", phase="waiting")
        try:
            worker_process = spawn_worker(txn)
        except OSError as error:
            startup_trace.mark("update.worker_failed", error=type(error).__name__)
            JOURNAL.unlink()
            raise
        (txn / "preparing").unlink(missing_ok=True)
        return worker_process


def autostart(enable=None):
    """The installed user's opt-in, outside both the rotating bundle and dev profiles."""
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    name = "MarvinApp"
    command = f'"{ROOT / "Update.exe"}" start'
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if enable is not None else 0)) as key:
        try:
            current, _ = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            current = None
        if enable is None:
            return current == command
        if current not in {None, command}:
            raise UpdateError("Параметр запуска Marvin в Windows уже используется")
        if enable:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
        elif current is not None:
            winreg.DeleteValue(key, name)
        return enable


def save_recovery_link(path, executable, directory):
    import pythoncom
    from win32com.shell import shell
    # PyWin32's Unicode IShellLinkW and IPersistFile use UTF-16 end to end.
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(str(executable))
    link.SetArguments("-I -m marvin.updates.transaction")
    link.SetWorkingDirectory(str(directory))
    link.SetDescription("Восстановление Marvin")
    temporary = path.with_name(uuid.uuid4().hex + ".lnk")
    try:
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(temporary), 1)
        move(temporary, path, replace=True)
    finally:
        temporary.unlink(missing_ok=True)


def recovery_shortcut(txn):
    import pythoncom
    from win32com.shell import shell, shellcon
    pythoncom.CoInitialize()
    try:
        programs = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0))
        save_recovery_link(programs / "Восстановление Marvin.lnk", txn / "runner/python/pythonw.exe", WORK)
    finally:
        pythoncom.CoUninitialize()


def spawn_worker(txn):
    return subprocess.Popen([str(txn / "runner/python/pythonw.exe"), "-I", "-m", __name__.replace("__main__", "marvin.updates.transaction")],
                            cwd=WORK, creationflags=CREATE_FLAGS)


def _is_viewer_process(process, txn):
    actual = Path(process.exe())
    expected = txn / "runner/python/python.exe"
    if actual.name.lower() != "python.exe" or process.cmdline()[1:4] != ["-I", "-m", "marvin.updates.progress"]:
        return False
    # Windows can preserve an 8.3 spelling in the process image path.
    # Compare canonical paths, not file IDs shared by different hardlinks.
    return actual == expected or actual.resolve(strict=True) == expected.resolve(strict=True)


def viewer_window(txn):
    """Match the native top-level window of this exact runner, never a title alone."""
    if os.name != "nt":
        return None
    import pywintypes
    import win32gui
    import win32process

    found = []
    def visit(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindowText(hwnd) != "Обновление Marvin":
                return True
            process = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
            if _is_viewer_process(process, txn):
                found.append(hwnd)
        except (OSError, RuntimeError, psutil.Error, pywintypes.error):
            pass
        return True

    win32gui.EnumWindows(visit, None)
    return found[0] if found else None


def wait_for_viewer(txn, child, timeout=10):
    """Keep the old panel until the first visible viewer, without waiting for paint."""
    if os.name != "nt":
        return
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline and child.poll() is None:
            hwnd = viewer_window(txn)
            if hwnd:
                startup_trace.mark("update.viewer_visible", hwnd=hwnd)
                return
            time.sleep(.08)
    except Exception as error:
        startup_trace.mark("update.viewer_check_failed", error=type(error).__name__)
    startup_trace.mark("update.viewer_unavailable")


def restore_viewer(txn):
    if os.name != "nt":
        return False
    import pywintypes
    import win32con
    import win32gui
    try:
        hwnd = viewer_window(txn)
        if hwnd:
            # Only a user reopening Marvin may request foreground activation.
            ctypes.windll.user32.ShowWindowAsync(ctypes.c_void_p(hwnd), win32con.SW_RESTORE)
            if not ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(hwnd)):
                ctypes.windll.user32.FlashWindow(ctypes.c_void_p(hwnd), True)
            startup_trace.mark("worker.reopened", hwnd=hwnd)
            return True
    except (OSError, pywintypes.error):
        pass
    return False


def restart_pending():
    state = read(JOURNAL)
    if len(state["id"]) != 32 or uuid.UUID(hex=state["id"]).hex != state["id"]:
        raise UpdateError("Повреждён журнал обновления")
    txn = WORK / state["id"]
    if not restore_viewer(txn):
        spawn_worker(txn)


def apply(engine, package):
    subprocess.run([str(engine), "--silent", "--rootDir", str(ROOT), "apply", "--norestart", "--package", str(package)],
                   check=True, cwd=WORK, creationflags=CREATE_FLAGS)


def cleanup_retired():
    last = WORK / "last.json"
    if not last.exists():
        return
    state = read(last)
    retire = state.get("retire")
    if not retire:
        return
    if uuid.UUID(hex=retire).hex != retire or retire == state["id"]:
        raise UpdateError("Не удалось подтвердить каталог предыдущей автокопии")
    directory = WORK / retire
    if directory.exists():
        shutil.rmtree(directory)
    write(last, {"id": state["id"]})


def rotate(txn):
    last = WORK / "last.json"
    previous = read(last)["id"] if last.exists() else None
    if previous != txn.name:
        write(last, {"id": txn.name, "retire": previous})
    # Locked old backups may be removed on the next preparation. Keep the
    # obligation durable so repeated updates can never accumulate generations.
    try:
        cleanup_retired()
    except OSError:
        pass


def current_version():
    return (CURRENT / "VERSION.txt").read_text().strip()


def operation(txn, state, phase, outcome):
    return dict(id=txn.name, previous=state["old"]["version"], target=state["new"].get("version"),
                channel=state["new"].get("channel"), phase=phase, outcome=outcome, time=time.time(),
                blockers=safe_blockers(state.get("blockers")),
                stores=state.get("stores", []), running=state.get("running", []), code=state.get("failure_code", ""))


def rollback(txn, state):
    # Re-entry from any pre-commit phase converges on the original directories.
    if read(JOURNAL)["phase"] == "commit":
        raise UpdateError("Новая версия уже принимает данные, автоматический откат запрещён")
    old = state["old"]
    if digest(txn / "previous.nupkg") != old["sha256"]:
        raise UpdateError("Повреждён пакет возврата")
    original = txn / "profile" if (txn / "profile").is_dir() else PROFILE
    manifest = txn / "profile-inventory.json"
    if manifest.exists() and inventory(original) != read(manifest):
        raise UpdateError("Нарушена целостность предыдущего профиля. Оригиналы сохранены.")
    if (txn / "profile").is_dir():
        if PROFILE.exists():
            if (PROFILE / "backups").exists() and not (txn / "profile/backups").exists():
                move(PROFILE / "backups", txn / "profile/backups")
            move(PROFILE, txn / "rejected-profile")
        move(txn / "profile", PROFILE)
    with locked_package(txn / "previous.nupkg"):
        if digest(txn / "previous.nupkg") != old["sha256"]:
            raise UpdateError("Пакет возврата изменился")
        archive_updater(txn / "previous.nupkg", txn / "old-update.exe")
        switched = read(JOURNAL)["phase"] in {"apply", "switch", "probe"}
        if (switched or not (CURRENT / "Marvin.exe").is_file() or not (CURRENT / "VERSION.txt").is_file()
                or current_version() != old["version"]):
            # A power loss may leave valid version text among mixed binaries. Keep
            # the damaged generation aside and bootstrap Velopack with only the
            # known package's locator, never running a hook from the damaged tree.
            replace_engine(txn / "old-update.exe")
            if CURRENT.exists():
                damaged = txn / "damaged-bundle"
                if damaged.exists():
                    damaged = txn / "interrupted-repair"
                    if damaged.exists():
                        shutil.rmtree(damaged)
                move(CURRENT, damaged)
            CURRENT.mkdir()
            with ZipFile(txn / "previous.nupkg") as archive:
                spec, = [name for name in archive.namelist() if "/" not in name and name.endswith(".nuspec")]
                (CURRENT / "sq.version").write_bytes(archive.read(spec))
            apply(txn / "old-update.exe", txn / "previous.nupkg")
    # Restore the engine even if apply failed halfway before switching current.
    replace_engine(txn / "old-update.exe")
    if current_version() != old["version"]:
        raise RuntimeError("Не удалось восстановить предыдущий Marvin")
    cached = ROOT / "packages" / old["filename"]
    if not cached.exists():
        os.link(txn / "previous.nupkg", cached)
    write(WORK / "installed.json", old)
    phase = read(JOURNAL)["phase"]
    switched = phase in {"apply", "switch", "probe"}
    write(WORK / "result.json", dict(message="Предыдущая версия восстановлена" if switched else "Обновление отложено",
                                     failed=state["new"]["sha256"] if switched else "",
                                     operation=operation(txn, state, state.get("failure_phase", phase),
                                                         "restored" if switched else "deferred")))
    (txn / "rolled-back").touch()
    JOURNAL.unlink()
    shutil.rmtree(txn / "rejected-profile", ignore_errors=True)
    shutil.rmtree(txn / "stage", ignore_errors=True)
    for name in ("damaged-bundle", "interrupted-repair"):
        shutil.rmtree(txn / name, ignore_errors=True)


def replace_engine(source):
    dest = ROOT / "Update.exe"
    if dest.exists() and digest(dest) == digest(source):
        return
    tmp = ROOT / "Update.next"
    shutil.copyfile(source, tmp)
    if digest(tmp) != digest(source):
        raise UpdateError("Повреждена копия updater")
    move(tmp, dest, replace=True)


def lock_profile():
    return exclusive(PROFILE / "runtime.lock", 45000)


IMAGES = {"runtime": "python/python.exe", "panel": "python/pythonw.exe", "launcher": "Marvin.exe"}


def participants(state):
    members = {"runtime": [state["owner"], state["started"]]}
    for role, pid in (("launcher", os.getppid()), ("panel", state.get("panel"))):
        if pid:
            try:
                members[role] = [pid, psutil.Process(pid).create_time()]
            except psutil.Error:
                pass  # The final image scan is independent of this snapshot.
    return members


def verified(role, pair):
    from marvin.pr_testing.session import _launch_identity

    try:
        proc = psutil.Process(pair[0])
        if (proc.create_time() == pair[1] and Path(proc.exe()).resolve() == CURRENT / IMAGES[role]
                and _launch_identity(proc.pid) == _launch_identity(os.getpid()) and proc.is_running()):
            return proc
    except (psutil.Error, OSError):
        pass
    return None


class ProcessBlocker(UpdateError):
    def __init__(self, blockers):
        super().__init__("Процессы установленной версии ещё работают. Перезапуск отложен.")
        self.blockers = blockers


def current_blockers(members, expired=False):
    blockers = []
    # psutil caches Process objects (including image paths) across scans.
    psutil.process_iter.cache_clear()
    for proc in psutil.process_iter(["exe", "create_time"], ad_value=None):
        image = proc.info["exe"]
        if not image:
            continue
        path = Path(image)
        if not path.is_relative_to(CURRENT):
            if "~" not in image or not (path := path.resolve()).is_relative_to(CURRENT):
                continue
        pair = [proc.pid, proc.info["create_time"]]
        role = next((name for name, saved in members.items()
                     if saved == pair and name in IMAGES and verified(name, saved)), "unknown")
        relative = path.relative_to(CURRENT).as_posix()
        blockers.append(dict(reason="current_busy", role=role, pid=proc.pid, started=pair[1],
                             exe=relative, expired=expired))
        if len(blockers) == 8:
            break
    return blockers


def wait_for_exit(members):
    deadline = time.monotonic() + 45
    while True:
        expired = time.monotonic() >= deadline
        blockers = current_blockers(members, expired)
        if not blockers:
            return
        if expired or any(item["role"] == "unknown" for item in blockers):
            raise ProcessBlocker(blockers)
        time.sleep(.15)


def execute(txn, state):
    root = txn / "runner"
    release = signed_release((CACHE / MANIFEST).read_bytes(), (CACHE / (MANIFEST + ".sig")).read_bytes(),
                             (root / "update-key.txt").read_bytes())
    if release.model_dump() != state["new"]:
        raise UpdateError("Согласованный пакет изменился")
    package = CACHE / release.filename
    if package.stat().st_size != release.size or digest(package) != release.sha256:
        raise UpdateError("Повреждён пакет перед установкой")
    members = state["members"]
    if owner := verified("runtime", members["runtime"]):
        try:
            owner.wait(90)
        except psutil.NoSuchProcess:
            pass
        except psutil.TimeoutExpired as exc:
            raise ProcessBlocker(current_blockers(members, True)) from exc
    if not (txn / "stopped").is_file() or read(txn / "stopped").get("nonce") != state["nonce"]:
        raise UpdateError("Старая версия не подтвердила завершение задач. Пакет не применён.")
    with lock_profile():
        check_space(WORK, size(PROFILE, profile=True) * 2 + release.unpacked)
        if any(not (PROFILE / (name + ".sqlite")).is_file() for name in state["stores"]):
            raise UpdateError("После остановки отсутствует база работающего хранилища")
        record("copy")
        duplicate_profile(PROFILE, txn / "stage")
        original = inventory(PROFILE)
        verify_stage(txn / "stage", original)
        write(txn / "profile-inventory.json", original)
    wait_for_exit(members)
    with locked_package(package):
        if digest(package) != release.sha256:
            raise UpdateError("Пакет изменён перед применением")
        validate_package(package, release)
        archive_updater(package, txn / "new-update.exe")
        # Validation can take seconds. Scan again before committing to apply,
        # including unrelated executables that appeared during validation.
        if blockers := current_blockers(members):
            raise ProcessBlocker(blockers)
        record("apply")
        apply(txn / "new-update.exe", package)
    replace_engine(txn / "new-update.exe")
    if current_version() != release.version:
        raise UpdateError("Установлена неожиданная версия")
    show_phase("migrate")
    previous_databases = database_files(txn / "stage")
    subprocess.run([str(CURRENT / "python/python.exe"), "-I", "-m", "marvin.updates.transaction", "migrate", str(txn / "stage")],
                   check=True, creationflags=CREATE_FLAGS)
    verify_stage(txn / "stage", read(txn / "profile-inventory.json"))
    require_databases(txn / "stage", previous_databases)
    record("switch", databases=database_files(txn / "stage"))
    # Do not rename a directory containing an open Windows QLockFile. The
    # maintenance guard used by every new launch spans both directory renames.
    with lock_profile():
        pass
    move(PROFILE, txn / "profile")
    move(txn / "stage", PROFILE)
    if (txn / "profile/backups").is_dir():
        move(txn / "profile/backups", PROFILE / "backups")
    record("probe")
    env = os.environ.copy()
    env["MARVIN_UPDATE_PROBE"] = state["nonce"]
    proc = subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], env=env)
    try:
        until = time.monotonic() + 90
        while time.monotonic() < until:
            if proc.poll() is not None:
                raise RuntimeError("Новая версия не запустилась")
            if (txn / "ready").is_file():
                ready = read(txn / "ready")
                if (ready["nonce"], ready["version"], ready["revision"]) != (state["nonce"], release.version, release.revision):
                    raise UpdateError("Ответ новой версии не совпадает с параметрами транзакции")
                if not set(SCHEMAS).issubset(ready["schemas"]):
                    raise UpdateError("Новая версия не подтвердила схемы хранилищ")
                # Use the independent worker as the named-pipe peer. Qt's
                # blocking reads can hold the GIL of a same-process server.
                from marvin.core import ipc
                try:
                    reply = ipc.request(PROFILE, "status")
                except (ConnectionError, FileNotFoundError):
                    time.sleep(.15)
                    continue
                if reply != {"nonce": state["nonce"]}:
                    raise UpdateError("Приложение не подтвердило готовность по IPC")
                break
            time.sleep(0.15)
        else:
            raise TimeoutError("Истекло время проверки новой версии")
        dest = ROOT / "packages" / release.filename
        if dest.exists() and digest(dest) != release.sha256:
            raise UpdateError("Конфликт кешированных пакетов")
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
    write(WORK / "result.json", dict(message="Обновление установлено", failed="",
                                     operation=operation(txn, state, "commit", "installed")))
    rotate(txn)
    old_cache = ROOT / "packages" / state["old"]["filename"]
    if old_cache.name != new["filename"]:
        old_cache.unlink(missing_ok=True)
    for path in CACHE.iterdir():
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass  # the next download clears its own cache before use
    JOURNAL.unlink()


def record_error(error, phase, operation_id=None):
    write(WORK / "error.json", dict(
        phase=phase, stage=_stage[0], operation=operation_id, code=error_code(error),
        blockers=safe_blockers(getattr(error, "blockers", None)),
    ))


def worker():
    startup_trace.begin_update()
    startup_trace.mark("worker.start")
    application = QCoreApplication.instance() or QCoreApplication([])
    lock = QLockFile(str(WORK / "worker.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        startup_trace.mark("worker.busy")
        restore_viewer(Path(sys.executable).resolve().parents[2])
        return
    try:
        if not JOURNAL.exists():
            return
        state = read(JOURNAL)
        txn = WORK / state["id"]
        if txn.resolve() != Path(sys.executable).resolve().parents[2]:
            raise UpdateError("Несовместимый координатор восстановления")
        global _progress
        try:
            _start_viewer(state)
        except Exception as error:
            startup_trace.mark("worker.viewer_failed", error=type(error).__name__)
        try:
            if state["phase"] == "waiting":
                execute(txn, state)
            if read(JOURNAL)["phase"] == "commit":
                finish_commit(txn, state)
                startup_trace.mark("worker.committed")
                show_phase("returning")
                if state["phase"] == "commit":
                    subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], cwd=ROOT,
                                     env={**os.environ, "MARVIN_UPDATE_RETURN": "committed"})
                return
        except Exception as error:
            startup_trace.mark("worker.install_failed", error=type(error).__name__)
            state["failure_code"] = error_code(error)
            if _stage[0] == "migrate":
                state["failure_phase"] = "migrate"
            state["blockers"] = safe_blockers(getattr(error, "blockers", None))
            record_error(error, read(JOURNAL)["phase"], txn.name)
            if read(JOURNAL)["phase"] == "commit":
                raise
        if PROFILE.exists():
            with lock_profile():
                pass
        show_phase("recovery")
        rollback(txn, state)
        startup_trace.mark("worker.rolled_back")
        show_phase("restored")
        subprocess.Popen([str(CURRENT / "Marvin.exe"), "--port", str(state["port"])], cwd=ROOT,
                         env={**os.environ, "MARVIN_UPDATE_RETURN": "recovered"})
    finally:
        with _viewer_lock:
            if _progress:
                try:
                    _progress.stdin.close()
                except OSError:
                    pass
                _progress = None
        startup_trace.mark("worker.exit")
        lock.unlock()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "migrate":
        if not installed() or not JOURNAL.is_file():
            raise UpdateError("Миграция доступна только для текущего обновления установленной копии")
        state = read(JOURNAL)
        stage = WORK / uuid.UUID(hex=state["id"]).hex / "stage"
        if state["phase"] != "apply" or Path(sys.argv[2]).resolve() != stage:
            raise UpdateError("Неверный каталог пробной миграции")
        migrate(stage)
    elif len(sys.argv) == 1:
        try:
            worker()
        except Exception as error:
            from marvin._windows_launcher import show_error
            try:
                journal = read(JOURNAL)
                op = operation(WORK / journal["id"], journal, journal["phase"], "unknown")
            except (OSError, KeyError, TypeError, ValueError):
                op = dict(outcome="unknown", time=time.time())
            record_error(error, "recovery", op.get("id"))
            op["code"] = error_code(error)
            report = diagnostic(op, "Откройте «Восстановление Marvin» из меню «Пуск».")
            show_error("Не удалось завершить восстановление Marvin.\n"
                       "Нажмите Ctrl+C, чтобы скопировать диагностику.\n\n" + report)
            raise
    else:
        raise SystemExit(2)
