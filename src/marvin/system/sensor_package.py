"""Local-only management of the optional, machine-wide System sensor package."""
import asyncio
import ctypes
import os
from pathlib import Path

from marvin.core.component import ComponentError, check_protection, verified_msi

SERVICE = "MarvinSystemSensors"
VERSION = "1.0.1"
PRODUCT = "{CD3D604B-B447-4A0B-887C-73AA19B79A7C}"
PREVIOUS_PRODUCT = "{784D994C-31F5-4243-A9BB-D1B4897306B1}"
# Setup 2.2 only supports an in-place upgrade from 2.1. Never remove a shared driver.
UPGRADABLE = ("2.1.0", "2.1.0.0")
CURRENT = ("2.2.0", "2.2.0.0")
UPGRADE = "{54650F30-A6BF-4F25-B399-672745265753}"
PAWN_SHA256 = "1f519a22e47187f70a1379a48ca604981c4fcf694f4e65b734aaa74a9fba3032"
BUNDLE = Path(__file__).with_name("components")


def pawn_version():
    if os.name != "nt":
        return None
    import winreg
    try:
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, "DisplayVersion")[0] or "unknown"
    except FileNotFoundError:
        return None
    except OSError:
        return "unknown"


def pawn_compatible(version):
    return version is None or version in (*UPGRADABLE, *CURRENT)


def installed_product():
    if os.name != "nt":
        return None
    from ctypes import wintypes as w
    api = ctypes.WinDLL("msi", winmode=0x800)
    api.MsiEnumRelatedProductsW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPWSTR]
    api.MsiGetProductInfoW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    products = []
    for i in range(16):
        code = ctypes.create_unicode_buffer(39)
        err = api.MsiEnumRelatedProductsW(UPGRADE, 0, i, code)
        if err == 259:
            break
        if err:
            raise OSError(err, "Windows Installer")
        version = ctypes.create_unicode_buffer(80)
        n = w.DWORD(len(version))
        err = api.MsiGetProductInfoW(code.value, "VersionString", version, ctypes.byref(n))
        if err:
            raise OSError(err, "Windows Installer")
        products.append((tuple(int(v) for v in version.value.split(".")), code.value, version.value))
    return max(products) if products else None


def change(action):
    from ctypes import wintypes as w
    api = ctypes.WinDLL("msi", winmode=0x800)
    api.MsiSetInternalUI.argtypes = [w.UINT, ctypes.POINTER(w.HWND)]
    api.MsiInstallProductW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    api.MsiConfigureProductExW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.c_int, w.LPCWSTR]
    from .sensor_client import directory
    base = directory()
    check_protection(base.parent, directory=True)
    if base.exists():
        check_protection(base, directory=True)
        for file in base.iterdir():
            check_protection(file, directory=False)
    present = installed_product()
    wanted = tuple(map(int,VERSION.split(".")))
    if present and present[0] > wanted:
        raise ComponentError("component_incompatible")
    if action == "install" and not pawn_compatible(pawn_version()):
        raise ComponentError("driver_incompatible")
    previous = api.MsiSetInternalUI(2 | 0x200, None)
    try:
        if action == "remove":
            if not present:
                return "removed"
            if present[1].upper() not in {PRODUCT, PREVIOUS_PRODUCT}:
                raise ComponentError("component_incompatible")
            code = api.MsiConfigureProductExW(present[1], 0, 2, "REBOOT=ReallySuppress")
        elif action == "install":
            from ._sensor_digest import SHA256, SIZE
            if not 0 < SIZE <= 32 * 1024**2:
                raise ComponentError("package_invalid")
            with verified_msi(BUNDLE/(SERVICE+".msi"), SIZE, SHA256) as path:
                code = api.MsiInstallProductW(str(path), "REBOOT=ReallySuppress")
        else:
            raise ValueError("invalid_argument")
    finally:
        api.MsiSetInternalUI(previous, None)
    if code in (1602,1223):
        raise ComponentError("declined")
    if code == 1618:
        raise ComponentError("busy")
    if code == 3010:
        return "reboot_required"
    if code:
        raise OSError(code, "Windows Installer")
    current = installed_product()
    if (action == "remove" and current) or (action == "install" and (not current or current[0] != wanted)):
        raise ComponentError("verify_failed")
    return "installed" if current else "removed"


class SensorPackage:
    def __init__(self, module):
        self.module = module
        self.task = None
        self.result = ""

    def allowed(self):
        from marvin.updates import transaction as tx
        return tx.installed() and self.module.jobs.profile.resolve() == tx.PROFILE.resolve() and (BUNDLE/(SERVICE+".msi")).is_file()

    async def command(self, action):
        if action != "status":
            if not self.allowed():
                raise ValueError("permission_denied")
            if not self.task or self.task.done():
                self.result = ""
                self.task = asyncio.create_task(self.apply(action))
        present = await asyncio.to_thread(installed_product)
        driver = await asyncio.to_thread(pawn_version)
        return dict(driverCompatible=pawn_compatible(driver), manage=self.allowed(), version=present[2] if present else "", offered=VERSION,
                    busy=bool(self.task and not self.task.done()), result=self.result)

    async def apply(self, action):
        try:
            self.result = await asyncio.to_thread(change, action)
        except ComponentError as exc:
            self.result = str(exc)
        except (OSError, ValueError, KeyError):
            self.result = "install_failed"
        finally:
            self.module.monitor.inventory_wake.set()
