"""Limited Windows Installer provider for a single current-user product registration."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import re
import subprocess

GUID = re.compile(r"\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}")
USER_UNMANAGED = 2


def property_value(product, context, name):
    read = ctypes.WinDLL("msi").MsiGetProductInfoExW
    read.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR,
                     wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    buf = ctypes.create_unicode_buffer(2048)
    length = wintypes.DWORD(len(buf))
    status = read(product, None, context, name, buf, ctypes.byref(length))
    if status == 1605:  # ERROR_UNKNOWN_PRODUCT, distinct from access/query errors
        return None
    if status:
        raise ValueError("source_unavailable")
    return buf.value


def registration(product):
    import win32api
    from .lifecycle import target

    if not GUID.fullmatch(product):
        raise ValueError("unsupported")
    state = property_value(product, USER_UNMANAGED, "State")
    if state is None:
        return None
    # msiexec /x accepts a product code, not a context. Decline ambiguity.
    if state != "5" or any(property_value(product, ctx, "State") is not None for ctx in (1, 4)):
        raise ValueError("unsupported")

    def get(name):
        return property_value(product, USER_UNMANAGED, name)

    package = get("PackageCode")
    cached = Path(get("LocalPackage") or "")
    name = get("InstalledProductName")
    if (not name or "marvin" in name.casefold() or not GUID.fullmatch(package or "")
            or cached.parent.resolve() != (Path(win32api.GetWindowsDirectory()) / "Installer").resolve()
            or cached.suffix.lower() != ".msi" or not cached.is_file()):
        raise ValueError("unsupported")
    return target(name=name, source="Windows Installer · HKCU", identity=product,
                  version=get("VersionString"), publisher=get("Publisher"), package_code=package,
                  actions=["uninstall"])


def arp_present(product):
    import winreg
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + product,
                                0, winreg.KEY_READ | view):
                return True
        except FileNotFoundError:
            continue
    return False


def uninstall(step, authorize):
    import win32api

    row = registration(step.identity)
    if row is None or row.step("uninstall") != step:
        raise ValueError("stale_target")
    system = Path(win32api.GetSystemDirectory())
    exe = str(system / "msiexec.exe")
    authorize()
    try:
        proc = subprocess.Popen([exe, "/x", step.identity, "/quiet", "/norestart",
                                 "REBOOT=ReallySuppress", "MSIRESTARTMANAGERCONTROL=DisableShutdown"],
                                executable=exe, cwd=system, stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as exc:
        raise ValueError("cancelled" if exc.winerror == 1223 else "permission_denied") from exc
    try:
        status = proc.wait(timeout=90)
    except subprocess.TimeoutExpired as exc:
        # Windows Installer can still be servicing the transaction.
        raise ValueError("verification_timeout") from exc
    try:
        absent = property_value(step.identity, USER_UNMANAGED, "State") is None
        entry = arp_present(step.identity)
    except (ValueError, OSError) as exc:
        raise ValueError("needs_review") from exc
    if status in (3010, 1641):
        raise ValueError("restart_required")
    if absent and not entry and status == 0:
        return "applied"
    if absent or not entry:
        return "partial"
    if status in (1602, 1223):
        raise ValueError("cancelled")
    if status in (1601, 1603, 1618, 1925):
        raise ValueError("local_action_required")
    raise ValueError("needs_review")
