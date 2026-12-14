"""Refuse privileged runtimes before profile initialization."""

from marvin.core.language import tr

import os
import time

from marvin.core import ipc
from marvin.system.native_directory_scan import require_ordinary_token
from . import transaction as tx
from .feed import UpdateError


class LaunchDenied(UpdateError):
    """Expected startup refusal, shown without a traceback."""


def handoff(args, profile, installed):
    try:
        require_ordinary_token()
        return False
    except PermissionError:
        pass

    if not (args.dev or args.headless or args.restore or args.module or args.stop
            or args.status or args.audit is not None or args.profile):
        nonce = os.environ.get("MARVIN_UPDATE_PROBE")
        if installed and nonce:
            return legacy_probe(nonce)
        try:
            from marvin.pr_testing.session import _launch_identity
            status = ipc.request(profile, "status")
            owner, session, _, high, level = _launch_identity(status["pid"])
            if (not high and level == 0x2000 and
                    (owner, session) == _launch_identity(os.getpid())[:2]):
                ipc.request(profile, "open_ui")
                return True
        except (OSError, ValueError, KeyError, TypeError):
            pass
    raise LaunchDenied(tr("updates.admin", "Marvin requires standard privileges. Double-click normally without Run as administrator. Windows will request UAC approval for individual operations."))


def ordinary_shell():
    """Never ask a different logon or an elevated shell to open the candidate."""
    import ctypes
    import win32process
    from marvin.pr_testing.session import _launch_identity

    hwnd = ctypes.windll.user32.GetShellWindow()
    if not hwnd:
        return False
    try:
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        owner, session, kind, high, level = _launch_identity(pid)
        return (not high and kind in (1, 3) and level == 0x2000 and
                (owner, session) == _launch_identity(os.getpid())[:2])
    except OSError:
        return False


def legacy_probe(nonce):
    """The old coordinator watches this launcher until the ordinary probe commits."""
    import subprocess
    import win32api
    from pathlib import Path
    from uuid import UUID

    # Serialize publication with resume_probe, which runs under entry.lock.
    with tx.exclusive(tx.WORK / "entry.lock", 45000):
        state = tx.read(tx.JOURNAL)
        if state["phase"] != "probe" or state["nonce"] != nonce or UUID(hex=nonce).hex != nonce:
            raise LaunchDenied(tr("updates.admin", "Unknown update verification session."))
        txn = tx.WORK / UUID(hex=state["id"]).hex
        marker = txn / "ordinary-probe"
        with marker.open("x", encoding="ascii") as output:
            output.write(nonce)
    try:
        # Only the installed path, never caller arguments or probe secrets.
        if ordinary_shell():
            from marvin.pr_testing.session import _launch_environment
            subprocess.Popen([str(Path(win32api.GetWindowsDirectory()) / "explorer.exe"),
                              str(tx.CURRENT / "Marvin.exe")], env=_launch_environment())
        # Secondary logons can have no shell of their own. Keep the existing
        # watchdog running even if the user does not dismiss the instruction.
        hint_at = time.monotonic() + 10
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline and tx.JOURNAL.exists():
            if (txn / "abort").exists():
                # Never acknowledge an abort while a delegated runtime holds the DB.
                with tx.lock_profile():
                    break
            if hint_at and time.monotonic() >= hint_at and marker.exists():
                import ctypes
                import threading
                threading.Thread(target=ctypes.windll.user32.MessageBoxW, daemon=True, args=(
                    None, tr("updates.admin", "To finish the update, double-click Marvin normally in the same Windows account without administrator privileges."),
                    tr("updates.admin", "Marvin · Update"), 0x40)).start()
                hint_at = None
            time.sleep(.15)
    finally:
        marker.unlink(missing_ok=True)
    return True


def resume_probe(args):
    """Only a normal shortcut launch can accept the legacy worker's handoff."""
    from uuid import UUID

    if args.headless or args.restore or args.module or args.stop or args.status or args.audit is not None or args.profile:
        return
    state = tx.read(tx.JOURNAL)
    if state["phase"] != "probe":
        return
    marker = tx.WORK / UUID(hex=state["id"]).hex / "ordinary-probe"
    try:
        nonce = marker.read_text(encoding="ascii")
    except FileNotFoundError:
        return
    if nonce != state["nonce"] or UUID(hex=nonce).hex != nonce:
        raise LaunchDenied(tr("updates.admin", "Unknown update verification session."))
    marker.unlink()
    args.port = state["port"]
    os.environ["MARVIN_UPDATE_PROBE"] = nonce
