"""Opt-in UAC for the existing Windows bundle. Never elevate a CLI job or a helper."""

import ctypes
import os
from pathlib import Path
import subprocess
import sys

from . import transaction as tx
from .feed import UpdateError


class LaunchDenied(UpdateError):
    """Expected UAC refusal. Never continue in the rejected process."""


def elevated():
    return os.name == "nt" and bool(ctypes.windll.shell32.IsUserAnAdmin())


def owner():
    import win32api
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        return win32security.ConvertSidToStringSid(sid)
    finally:
        token.Close()


def requested():
    try:
        return tx.read(tx.WORK / "preferences.json").get("admin") is True
    except (OSError, ValueError, AttributeError):
        return False


def choose_test():
    return ctypes.windll.user32.MessageBoxW(
        None, "Запустить тестовую сборку Marvin от администратора для локального анализа NTFS? "
        "Windows запросит подтверждение. Выберите «Нет» для обычного запуска. "
        "Настройки установленного Marvin не изменятся.",
        "Marvin · Приёмка pull request", 0x124) == 6  # Yes/No, default No


def start(bundle, params, wait):
    import pywintypes
    import win32event
    from win32com.shell import shell, shellcon

    try:
        result = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | 0x100,  # SEE_MASK_NOASYNC
            lpVerb="runas", lpFile=str(bundle / "Marvin.exe"), lpDirectory=str(bundle),
            lpParameters=subprocess.list2cmdline(params), nShow=1)
    except (OSError, pywintypes.error) as exc:
        if getattr(exc, "winerror", None) == 1223:  # User declined UAC. Stay in this ordinary process.
            return False
        raise
    process = result["hProcess"]
    try:
        if wait:  # PR Testing supervises the original bundled launcher.
            win32event.WaitForSingleObject(process, win32event.INFINITE)
    finally:
        process.Close()
    return True


def handoff(args, profile, installed):
    """Called before acquiring entry/runtime locks. Rebuild a closed argument list."""
    if args.test_parent is not None and (not args.admin_owner or installed or args.test_parent <= 0):
        raise UpdateError("Неизвестный сеанс приёмки")
    if args.admin_owner:
        if owner() != args.admin_owner:
            raise LaunchDenied("Windows выбрала другую учётную запись. Подтвердите UAC в исходной учётной записи Marvin.")
        if not elevated():
            raise LaunchDenied("Windows не предоставила права администратора. "
                               "Откройте Marvin обычным способом и повторите запуск с подтверждением UAC.")
        return False
    if (os.name != "nt" or args.dev or args.headless or args.restore or args.module or args.stop
            or args.status or args.audit is not None or os.environ.get("MARVIN_UPDATE_PROBE")
            or elevated() or (profile / "runtime.lock").exists()):
        return False
    testing = (not installed and profile.parent.parent == tx.DATA / "pr-testing"
               and profile.match("session-*/profile") and (profile / ".pr-testing").is_file())
    if installed:
        # The coordinator inherited the original panel's token. Do not retry
        # a saved UAC preference that the owner declined for this session.
        if getattr(args, "pr_return", False):
            return False
        if (tx.JOURNAL.exists() or (tx.DATA / "pr-testing" / "active.json").exists()
                or not requested()):
            return False
        bundle = tx.CURRENT
    elif testing:
        bundle = Path(sys.executable).resolve().parents[1]
        if not (bundle / "Marvin.exe").is_file() or not choose_test():
            return False
    else:
        return False
    params = ["--port", str(args.port), "--admin-owner", owner()]
    if testing:
        params += ["--profile", str(profile), "--test-parent", str(os.getpid())]
    return start(bundle, params, testing)
