"""Short-lived coordinator belonging to the installed build, outside every candidate."""
import hashlib
import os
import shutil
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from uuid import uuid4

import psutil
import pysqlite3 as sql
from PySide6.QtCore import QLockFile

from marvin.core import ipc
from marvin.core.component import MSI_SHA256
from marvin.core.config import atomic_write, prepare_profile
from marvin.core.storage import invalidate_restored_jobs
from marvin.core.tunnel import WindowsChild
from marvin.mcp.policy import read_base
from marvin.updates import transaction as tx
from marvin.updates.feed import check_space
from .isolation import MARKER
from .compatibility import StorageError, module_name, preflight

ROOT = tx.DATA / "pr-testing"
INSTALLED_PYTHON = tx.CURRENT / "python"
ACTIVE = ROOT / "active.json"
RETURN = ROOT / "return"
REPORT = ROOT / "acceptance.json"


class LaunchError(ValueError):
    pass


class ReturnError(ValueError):
    pass


class ReceiptError(ReturnError):
    def __init__(self, report):
        super().__init__("Не удалось сохранить отчёт. Повторите проверку возврата.")
        self.report = report


def reopen():
    """Restore the supervisor that owns session.lock, never the emergency shortcut."""
    if os.name != "nt" or not (ROOT / "session.lock").exists():
        return False
    import ctypes
    import win32gui
    import win32process
    import win32con
    import pywintypes

    try:
        pid, _, _ = QLockFile(str(ROOT / "session.lock")).getLockInfo()
        if not pid or Path(psutil.Process(pid).exe()).resolve().parent != INSTALLED_PYTHON.resolve():
            return False
        found = []
        def visit(hwnd, _):
            try:
                # Qt can append the application display name, e.g. " - COVAS".
                if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                        and win32gui.IsWindowVisible(hwnd)
                        and win32gui.GetWindowText(hwnd).partition(" - ")[0] == "Marvin · Приёмка PR"):
                    found.append(hwnd)
            except pywintypes.error:
                pass  # An unrelated window disappeared during enumeration.
            return True
        win32gui.EnumWindows(visit, None)
        if found:
            hwnd = ctypes.c_void_p(found[0])
            ctypes.windll.user32.ShowWindowAsync(hwnd, win32con.SW_RESTORE)
            if not ctypes.windll.user32.SetForegroundWindow(hwnd):
                ctypes.windll.user32.FlashWindow(hwnd, True)
            return True
    except (OSError, RuntimeError, TypeError, ValueError, psutil.Error, pywintypes.error):
        pass
    return False


def installed_entry():
    """Called under the installed entry lock. A normal shortcut requests return."""
    if not ACTIVE.is_file():
        return False
    lock = QLockFile(str(ROOT / "session.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        RETURN.touch()
        return True
    try:
        # Closing the job terminates the complete tree asynchronously. Wait for
        # its writers before opening the working profile, including after reboot.
        for profile in ROOT.glob("session-*/profile"):
            with tx.exclusive(profile / "runtime.lock", 30000):
                pass
        ACTIVE.unlink(missing_ok=True)
        RETURN.unlink(missing_ok=True)
    finally:
        lock.unlock()
    return False


def diagnostic(stage, exc):
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
    detail = f"{stage}/{type(exc).__name__}/{code}"
    try:
        # Never include paths, arguments, the panel capability or exception text.
        tx.write(ROOT / "diagnostic.json", dict(time=time.time(), error=detail))
    except OSError:
        pass
    return detail


def cleanup(directory):
    """Only under session.lock. Never follow a redirected workspace or touch a live profile."""
    if directory.parent != ROOT or not re.fullmatch(r"session-[a-z0-9_]{8}", directory.name):
        return ""
    try:
        tx.ordinary(directory)
        for item in directory.iterdir():
            if item.name == "profile":
                tx.ordinary(item)
                with tx.exclusive(item / "runtime.lock"):
                    pass
            elif not item.name.isdecimal():
                return ""
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        return diagnostic("cleanup", exc)
    return ""


@contextmanager
def workspace():
    # A failed cleanup must never replace a handoff result or prevent restoration.
    directory = Path(tempfile.mkdtemp(prefix="session-", dir=ROOT))
    try:
        prepare_profile(directory)
        yield directory
    finally:
        cleanup(directory)


def _startup(proc):
    # The supervisor outlives the installed panel, so only wait for the first
    # Qt event. The read runs in the panel's existing worker pool.
    deadline = time.monotonic() + 30
    while proc.poll() is None:
        if os.name == "nt":
            import _winapi
            import msvcrt
            try:
                available, _ = _winapi.PeekNamedPipe(msvcrt.get_osfhandle(proc.stdout.fileno()), 0)
            except BrokenPipeError:
                break
        else:
            import select
            available = select.select([proc.stdout], [], [], 0)[0]
        if available:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("window")
        time.sleep(.05)
    reply = proc.stdout.readline(128).strip()
    if reply == b"ready":
        return
    if reply == b"busy":
        raise ValueError("Окно приёмки PR уже открыто или заблокировано. Проверьте окна Marvin (session.lock).")
    code = reply.decode("ascii") if re.fullmatch(rb"[A-Za-z]+/[A-Za-z]+/[0-9]+", reply) else f"exit/{proc.poll()}"
    raise ValueError(f"Не удалось открыть окно приёмки PR ({code}). Проверьте доступ к папке pr-testing.")


def _launch_environment():
    # A probe belongs to one installed update, never to a PR or its return.
    env = os.environ.copy()
    for key in ("CONTROL_PLANE_API_KEY", "MARVIN_UPDATE_PROBE", "MARVIN_UPDATE_RETURN", "MARVIN_PR_RETRY"):
        env.pop(key, None)
    return env


@contextmanager
def window_admission():
    # The supervisor needs entry.lock again on return. Never wait for its
    # session.lock under entry.lock, including on the updater side.
    with ExitStack() as lifetime:
        with tx.exclusive(tx.WORK / "entry.lock", 5000):
            if tx.JOURNAL.exists():
                raise tx.UpdateError("Идёт обновление Marvin")
            lifetime.enter_context(tx.exclusive(ROOT / "session.lock"))
        yield


def open_window(theme, token):
    if not tx.installed():
        raise ValueError("Режим доступен в установленной версии Marvin")
    try:
        prepare_profile(ROOT)
        if reopen():
            return
        # Pass the capability privately. The return pipe only carries a short status.
        # Do not let a paused launch spawn a fresh image after the final scan.
        # Release entry.lock before the child needs it for its ready reply.
        with tx.exclusive(tx.WORK / "entry.lock", 5000):
            if tx.JOURNAL.exists():
                raise ValueError("Дождитесь завершения обновления Marvin.")
            proc = subprocess.Popen([sys.executable, "-I", "-m", "marvin.pr_testing.window", theme],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=_launch_environment(),
                                    creationflags=tx.CREATE_FLAGS)
        with proc.stdout:
            with proc.stdin:
                proc.stdin.write(token.encode("ascii"))
            _startup(proc)
    except OSError as exc:
        detail = diagnostic("launch", exc)
        raise ValueError(f"Не удалось запустить приёмку PR ({detail}). Проверьте доступ к папке pr-testing.") from None


def local_only(bundle):
    """Classify only the verified, extracted archive, never the PR title or date."""
    package = bundle / "python/Lib/site-packages/marvin"
    capability = package / "pr_testing/isolation.py"
    if capability.is_file():
        if "DOT_EVENTS_ISOLATION = 1" in capability.read_text("utf-8").splitlines():
            return False
    else:
        # Audited legacy Tunnel.start (86436c6) must publish marvin.yaml via
        # os.replace before spawning a client, including manual connection tests.
        tunnel = package / "core/tunnel.py"
        if tunnel.is_file() and hashlib.sha256(tunnel.read_text("utf-8").encode()).hexdigest() == (
            "c1c57bf6136804bc7beb3a9c3fd7778e62cb81aa549d34c691e52f61c5366cfb"
        ):
            return True
    raise ValueError("Нельзя гарантировать изоляцию Dot Events в этой сборке. Выберите другую ревизию.")


def offline_profile(profile):
    if not (profile / MARKER).is_file() or profile.resolve() == tx.PROFILE.resolve():
        raise ValueError("Ожидалась изолированная копия профиля")
    for path in profile.iterdir():
        if (path.name.casefold() in {"settings.json", "connection-commit.json"}
                or path.match("settings.*.json") or path.match("key-*.dpapi")):
            path.unlink()
    directory = profile / "tunnel-profiles"
    if directory.exists():
        shutil.rmtree(directory)
    # The audited client requires this exact directory on every start.
    # A regular file prevents mkdir(exist_ok=True) even after manual re-entry.
    directory.touch(exist_ok=False)


def copy_profile(source, target):
    # Caller owns the original runtime lock until every test process has exited.
    size = tx.size(source, profile=True)
    check_space(target.parent, size * 2)
    tx.duplicate_profile(source, target)
    tx.verify_stage(target, tx.inventory(source))
    (target / MARKER).touch()
    # Strip primary credentials, rotation receipts and unfinished staged writes.
    for path in target.iterdir():
        if path.name.lstrip(".").casefold().startswith(("steam.dpapi", "steam-lab.dpapi")):
            path.unlink()
        if path.name.lstrip(".").casefold().startswith("dot-") and "subscription.bin" in path.name.casefold():
            path.unlink()
    # duplicate_profile links the portable grant file for updater compatibility.
    # Give this copy an independent inode while preserving only valid grant IDs.
    base = target / "access-policy.json"
    if base.exists():
        raw, previous_revision = read_base(base)
        atomic_write(base, raw)
        sidecar = target / "access-policy.modules.json"
        if sidecar.exists():
            data = tx.read(sidecar)
            if data.get("base_revision") == previous_revision:
                revision = read_base(base)[1]
                data["base_revision"] = revision
                portable = data.get("portable_identities")
                if isinstance(portable, dict) and portable.get("base_revision") == previous_revision:
                    portable["base_revision"] = revision
                tx.write(sidecar, data)
    (target / "helper-install-declined").write_text(MSI_SHA256, encoding="ascii")
    with closing(sql.connect(target / "core.sqlite")) as db, db:
        invalidate_restored_jobs(db)
        db.execute("UPDATE messages SET delivery='expired' WHERE delivery='queued'")
    if (target / "dot.sqlite").exists():
        from marvin.dot.service import get, put

        with closing(sql.connect(target / "dot.sqlite")) as db, db:
            db.execute("DELETE FROM settings WHERE name IN ('device','initiative_setup_request') "
                       "OR name LIKE 'disconnect:%' OR name LIKE 'revoked_receiver.%'")
            db.execute("UPDATE requests SET device=''")
            db.execute("UPDATE briefing_requests SET receiver=NULL, token_hash=NULL")
            db.execute("UPDATE significant_events SET receiver=NULL")
            db.execute("UPDATE requests SET state='cancelled' WHERE state IN ('pending','sent','running')")
            db.execute("UPDATE briefing_requests SET state='cancelled' "
                       "WHERE state IN ('waiting','sending','retry','delivered','running')")
            db.execute("UPDATE significant_events SET grant_id=NULL,reply_by=NULL,state='revoked' "
                       "WHERE state IN ('pending_work','waiting','sending','delivered','answered')")
            db.execute("UPDATE delegations SET state='interrupted',finished=? WHERE finished IS NULL", (time.time(),))
            db.execute("UPDATE discovery_research SET grant_id='' WHERE state='open'")
            db.execute("UPDATE discovery_queue SET notify=0")
            # The original owner will catch up on game journals. Automatic delivery
            # from both timelines would duplicate external effects after return.
            for name, changes in (("preferences", {"frequency": "new"}),
                                  ("initiative", {"level": "off", "delegate": False, "discovery": False})):
                put(db, name, get(db, name, {}) | changes)
    return size


def check_profile(build, bundle, *, active=False):
    try:
        return preflight(build, bundle)
    except StorageError as exc:
        outcome = "Текущий тест продолжается." if active else "Рабочий Marvin продолжает работу."
        detail = f"{exc} {outcome}"
        try:
            report = tx.read(REPORT) if REPORT.is_file() else {}
            report["preparation"] = dict(pr=build.pr, revision=build.revision, result=detail)
            tx.write(REPORT, report)
        except (ValueError, OSError, TypeError):
            pass
        raise StorageError(detail) from exc


def launch_test(bundle, profile, port):
    env = _launch_environment()
    return WindowsChild([str(bundle / "Marvin.exe"), "--profile", str(profile), "--port", str(port)], env, bundle)


def stop_test(child, profile):
    try:
        if child.poll() is None:
            try:
                ipc.request(profile, "shutdown")
            except (ConnectionError, OSError, ValueError):
                pass
            deadline = time.monotonic() + 12
            while child.poll() is None and time.monotonic() < deadline:
                time.sleep(.1)
    finally:
        child.stop()  # also closes orphaned descendants after a crash or timeout


def monitor(build, bundle, profile, port, expected, incoming, notify):
    notify("Запуск тестовой сборки")
    child = launch_test(bundle, profile, port)
    try:
        deadline = time.monotonic() + 90
        runtime_pid = None
        while child.poll() is None and not RETURN.exists():
            if runtime_pid is None:
                if time.monotonic() >= deadline:
                    raise ValueError("Тестовая сборка не подтвердила запуск окна и runtime")
                try:
                    state = ipc.request(profile, "status")
                except (ConnectionError, FileNotFoundError, TimeoutError):
                    time.sleep(.3)
                    continue
                missing = expected.difference(item["name"] for item in state["storage"])
                if missing:
                    raise StorageError("Не открыты хранилища " + ", ".join(map(module_name, sorted(missing))) + ".")
                if state["ui_pid"] and (state["mcp"] == "listening" or state.get("server_connected")):
                    panel_pid = psutil.Process(state["ui_pid"])
                    runtime_pid = psutil.Process(state["pid"])
                    # Older candidates can have a different IPC fingerprint.
                    # They already start with a panel. Never bypass that check.
                    try:
                        ipc.request(profile, "open_ui")
                    except ValueError:
                        pass
                    notify(f"Тестовый режим · PR #{build.pr} · {build.version}")
            elif not runtime_pid.is_running() or not panel_pid.is_running():
                raise ValueError("Тестовый runtime завершился")
            try:
                return incoming.get(timeout=.35)
            except queue.Empty:
                pass
        if not RETURN.exists():
            raise ValueError("Тестовая сборка завершилась")
    finally:
        try:
            notify("Остановка тестовой сборки")
        finally:
            stop_test(child, profile)


def _launch_identity(pid):
    """Compare the real primary tokens, never settings or the candidate's token."""
    import pywintypes
    import win32api
    import win32security as sec

    try:
        with closing(win32api.OpenProcess(0x1000, False, pid)) as process, closing(
                sec.OpenProcessToken(process, 8)) as token:
            info = sec.GetTokenInformation
            sid = info(token, sec.TokenIntegrityLevel)[0]
            return (info(token, sec.TokenUser)[0], info(token, sec.TokenSessionId),
                    info(token, sec.TokenElevationType), bool(info(token, sec.TokenElevation)),
                    sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1))
    except pywintypes.error as exc:
        raise PermissionError("Не удалось проверить права процесса Marvin.") from exc


def _same_launch(status, original):
    try:
        _, _, _, elevated, level = original
        return (not elevated and level == 0x2000
                and original == _launch_identity(status["pid"])
                and original == _launch_identity(status["ui_pid"]))
    except (OSError, KeyError, TypeError):
        return False


def require_owner_panel():
    """Only the live installed UI can parent a protected preparation."""
    if tx.installed() and not ACTIVE.exists():
        pid, _, _ = QLockFile(str(ROOT / "session.lock")).getLockInfo()
        parent = psutil.Process().parent()
        status = ipc.request(tx.PROFILE, "status")
        if (pid == os.getpid() and parent and parent.pid == status.get("ui_pid")
                and Path(parent.exe()).resolve().parent == INSTALLED_PYTHON.resolve()
                and status.get("updates", {}).get("enabled")
                and _same_launch(status, _launch_identity(os.getpid()))):
            return
    raise StorageError("Откройте приёмку заново из установленного Marvin.")


def product_ready(original=None):
    try:
        status = ipc.request(tx.PROFILE, "status")
        return bool(status.get("updates", {}).get("enabled") and status.get("ui_pid")
                    and (status.get("mcp") == "listening" or status.get("server_connected"))
                    and (not tx.installed() or _same_launch(status, original or _launch_identity(os.getpid()))))
    except (OSError, ValueError):
        return False


def confirm_product(original=None):
    if not product_ready(original):
        raise ReturnError("Откройте штатный ярлык Marvin и повторите проверку.")
    ipc.request(tx.PROFILE, "open_ui")


def retry_allowed(token, digest):
    """Only the failed session's still-running supervisor may request another handoff."""
    if not digest or not re.fullmatch("[0-9a-f]{64}", digest) or not tx.installed() or not secrets.compare_digest(
            hashlib.sha256(token.encode("ascii")).hexdigest(), digest):
        return False
    try:
        # psutil.parent checks creation order, excluding a reused parent PID.
        launcher = psutil.Process().parent()
        if not launcher or Path(launcher.exe()).resolve() != tx.CURRENT / "Marvin.exe":
            return False
        supervisor = launcher.parent()
        pid, _, _ = QLockFile(str(ROOT / "session.lock")).getLockInfo()
        return bool(supervisor and supervisor.pid == pid
                    and Path(supervisor.exe()).resolve() == INSTALLED_PYTHON / "pythonw.exe"
                    and supervisor.cmdline()[1:4] == ["-I", "-m", "marvin.pr_testing.window"]
                    and _launch_identity(pid) == _launch_identity(os.getpid())
                    and supervisor.is_running())
    except (OSError, ValueError, TypeError, RuntimeError, psutil.Error):
        return False


def restore_product(port, original=None, retry_token=None):
    if original is not None and _launch_identity(os.getpid()) != original:
        raise ReturnError("Изменились права переключателя. Откройте штатный ярлык Marvin.")
    if retry_token:
        launch_product(port, retry_token)
    else:
        launch_product(port)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            confirm_product(original)
            return
        except (OSError, ValueError):
            time.sleep(.3)
    raise ReturnError("Откройте штатный ярлык Marvin и повторите проверку.")


def run_session(first, incoming, token, notify):
    # A single dialog owns this lock for the entire selection / switch / return.
    offline = local_only(first[1])
    if warning := check_profile(*first):
        raise StorageError(warning)
    original = _launch_identity(os.getpid()) if tx.installed() else None
    if original is not None and not _same_launch(ipc.request(tx.PROFILE, "status"), original):
        raise LaunchError("Права переключателя и рабочего Marvin не совпадают или не подтверждены. "
                          "Рабочий сеанс сохранён. Откройте приёмку из основной панели.")
    session_id = uuid4().hex
    history = []
    with tx.exclusive(tx.WORK / "entry.lock", 5000):
        if tx.JOURNAL.exists() or ACTIVE.exists():
            raise ValueError("Уже идёт переключение или обновление")
        tx.write(ACTIVE, {"id": session_id})
    port = 8765
    stopped = ROOT / (session_id + ".stopped")
    result = "Возврат по запросу"
    restored = False
    failed = False
    try:
        notify("Завершение работы продуктового Marvin")
        state = ipc.request(tx.PROFILE, "pr_handoff", panel_token=token, session=session_id)
        port = state["port"]
        with tx.exclusive(tx.PROFILE / "runtime.lock", 90000):
            if not stopped.exists():
                raise ValueError("Рабочий Marvin не подтвердил остановку модулей")
            current = first
            while current and not RETURN.exists():
                build, bundle = current
                started = time.monotonic()
                with workspace() as tmp:
                    profile = tmp / "profile"
                    notify("Копирование закрытого рабочего профиля")
                    size = copy_profile(tx.PROFILE, profile)
                    if RETURN.exists():
                        break
                    tx.write(profile / MARKER, {"pr": build.pr, "version": build.version})
                    entry = dict(local_only=offline, pr=build.pr, head=build.head, revision=build.revision,
                                 artifact=build.artifact, bytes=size)
                    history.append(entry)
                    def status(message):
                        if message.startswith("Тестовый режим"):
                            if offline:
                                message += " · без туннеля"
                            entry["startup_seconds"] = round(time.monotonic() - started, 2)
                            tx.write(REPORT, dict(builds=history, result=message))
                        notify(message)
                    if offline:
                        offline_profile(profile)
                    current = monitor(build, bundle, profile, state["port"], set(state["stores"]), incoming, status)
                    if current:
                        offline = local_only(current[1])
    except Exception as exc:
        failed = True
        result = str(exc) if isinstance(exc, StorageError) else type(exc).__name__
        raise
    finally:
        # Relaunch before optional report I/O. The original path, channel and
        # executable come solely from the installed bootstrap.
        with tx.exclusive(tx.WORK / "entry.lock", 45000):
            ACTIVE.unlink(missing_ok=True)
        try:
            notify("Возврат к рабочей версии")
            if failed and original is not None and stopped.is_file():
                restore_product(port, original, token)
            else:
                restore_product(port, original)
            restored = True
        except Exception as exc:
            result = "Возврат пока не подтверждён. Откройте штатный ярлык Marvin и повторите проверку."
            raise ReturnError(result) from exc
        finally:
            stopped.unlink(missing_ok=True)
            RETURN.unlink(missing_ok=True)
            report = dict(session=session_id, builds=history, result=result, product_ready=restored)
            try:
                tx.write(REPORT, report)
            except OSError as exc:
                raise ReceiptError(report) from exc


def launch_product(port, retry_token=None):
    env = _launch_environment()
    if retry_token:
        # A verifier, never the old panel capability. Consumed only by the
        # restored runtime, never passed to a candidate or written to disk.
        env["MARVIN_PR_RETRY"] = hashlib.sha256(retry_token.encode("ascii")).hexdigest()
    subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)], cwd=tx.CURRENT,
                     env=env, creationflags=tx.CREATE_FLAGS)
