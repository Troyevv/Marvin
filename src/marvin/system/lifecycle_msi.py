"""Limited Windows Installer provider for a single current-user product registration."""

import ctypes
from ctypes import wintypes
from pathlib import Path
import re
import subprocess
from marvin.core.ordinary import OrdinaryChild, elevated
from .lifecycle_inventory import target
from .file_scope import file_info

GUID = re.compile(r"\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}")
USER_UNMANAGED = 2


def current_products():
    """Enumerate per-user registrations even when there is no separate ARP key."""
    enum = ctypes.WinDLL("msi").MsiEnumProductsExW
    product = ctypes.create_unicode_buffer(39)
    context = wintypes.DWORD()
    for index in range(1024):
        status = enum(
            None,
            None,
            USER_UNMANAGED,
            index,
            product,
            ctypes.byref(context),
            None,
            None,
        )
        if status == 259:  # ERROR_NO_MORE_ITEMS
            return
        if status or context.value != USER_UNMANAGED:
            raise ValueError("source_unavailable")
        yield product.value.upper()
    raise ValueError("size_limit")


def property_value(product, context, name):
    read = ctypes.WinDLL("msi").MsiGetProductInfoExW
    read.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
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

    if not GUID.fullmatch(product):
        raise ValueError("unsupported")
    state = property_value(product, USER_UNMANAGED, "State")
    if state is None:
        return None
    # msiexec /x accepts a product code, not a context. Decline ambiguity.
    if state != "5" or any(
        property_value(product, ctx, "State") is not None for ctx in (1, 4)
    ):
        raise ValueError("unsupported")

    def get(name):
        return property_value(product, USER_UNMANAGED, name)

    package = get("PackageCode")
    cached = Path(get("LocalPackage") or "")
    name = get("InstalledProductName")
    if (
        not name
        or "marvin" in name.casefold()
        or not GUID.fullmatch(package or "")
        or cached.parent.resolve()
        != (Path(win32api.GetWindowsDirectory()) / "Installer").resolve()
        or cached.suffix.lower() != ".msi"
        or not cached.is_file()
    ):
        raise ValueError("unsupported")
    # ARP and Installer registration are discovery hints. Verify the product and
    # package codes against the read-only cached database before offering removal.
    import _msi

    try:
        before = file_info(cached)
        database = _msi.OpenDatabase(str(cached), _msi.MSIDBOPEN_READONLY)
        try:
            revision = database.GetSummaryInformation(0).GetProperty(9)
            view = database.OpenView(
                "SELECT `Value` FROM `Property` WHERE `Property` = 'ProductCode'"
            )
            view.Execute(None)
            record = view.Fetch()
            if (
                not record
                or record.GetString(1).upper() != product
                or not isinstance(revision, bytes)
                or revision.upper() != package.upper().encode("ascii")
            ):
                raise ValueError("unsupported")
            for prop in ("ARPSYSTEMCOMPONENT", "ARPNOREMOVE"):
                view = database.OpenView(
                    f"SELECT `Value` FROM `Property` WHERE `Property` = '{prop}'"
                )
                view.Execute(None)
                record = view.Fetch()
                if record and record.GetString(1) not in ("", "0"):
                    raise ValueError("unsupported")
        finally:
            database.Close()
        if before != file_info(cached):
            raise ValueError("stale_target")
    except _msi.MSIError as exc:
        raise ValueError("unsupported") from exc
    return target(
        material=before.model_dump(),
        name=name,
        source="Windows Installer · пользователь",
        identity=product,
        version=get("VersionString"),
        publisher=get("Publisher"),
        package_code=package,
        actions=["uninstall"],
    )


def arp_present(product):
    import winreg

    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + product,
                0,
                winreg.KEY_READ | view,
            ):
                return True
        except FileNotFoundError:
            continue
    return False


def start_uninstall(product, authorize):
    import win32api

    system = Path(win32api.GetSystemDirectory())
    exe = str(system / "msiexec.exe")
    authorize()
    try:
        argv = [exe, "/x", product, "/quiet", "/norestart", "REBOOT=ReallySuppress",
                "MSIRESTARTMANAGERCONTROL=DisableShutdown"]
        if elevated():
            return OrdinaryChild(argv, None, system)
        return subprocess.Popen(
            argv,
            executable=exe,
            cwd=system,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as exc:
        raise ValueError(
            "cancelled" if getattr(exc, "winerror", None) == 1223 else "permission_denied"
        ) from exc


def uninstall(step, authorize):
    row = registration(step.identity)
    if row is None or row.step("uninstall") != step:
        raise ValueError("stale_target")
    previous_entry = arp_present(step.identity)
    proc = start_uninstall(step.identity, authorize)
    try:
        status = proc.wait(timeout=90)
    except subprocess.TimeoutExpired as exc:
        # Windows Installer can still be servicing the transaction.
        raise ValueError("verification_timeout") from exc
    finally:
        if isinstance(proc, OrdinaryChild):
            proc.close()
    try:
        absent = property_value(step.identity, USER_UNMANAGED, "State") is None
        entry = arp_present(step.identity)
    except (ValueError, OSError) as exc:
        raise ValueError("needs_review") from exc
    if status in (3010, 1641):
        raise ValueError("restart_required")
    if absent and not entry and status == 0:
        return "applied"
    if absent or (previous_entry and not entry):
        return "partial"
    if status in (1602, 1223):
        raise ValueError("cancelled")
    if status in (1601, 1603, 1618, 1625, 1925):
        raise ValueError("local_action_required")
    raise ValueError("needs_review")
