"""Validate the unpacked distribution from a disposable native Windows desktop."""

from marvin.core import language
import hashlib
import ctypes
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

import pysqlite3
import socksio  # noqa: F401
import win32crypt  # noqa: F401
import win32gui
import win32process
import winrt.windows.graphics.capture.interop  # noqa: F401
import winrt.windows.graphics.directx.direct3d11.interop  # noqa: F401
import winrt.windows.graphics.imaging  # noqa: F401
import winrt.windows.media.control  # noqa: F401
from PySide6.QtCore import QCoreApplication, QLibraryInfo
from PySide6.QtSvg import QSvgRenderer

import marvin
from marvin.core import ipc
from marvin.core.catalog import CATALOG
from marvin.core.component import MSI_SHA256, PACKAGE
from marvin.ui.identity import ASSETS
from marvin.version import application_version


def check_bundle(root, version, revision):
    assert shutil.which("python.exe") is None
    assert Path(sys.executable).resolve() == root / "python/python.exe"
    assert Path(marvin.__file__).resolve().is_relative_to(root / "python")
    assert (root / "REVISION.txt").read_text().strip() == revision
    assert (root / "VERSION.txt").read_text().strip() == application_version() == version
    assert {"core", "system", "desktop", "edgpt", "dot", "codex", "media"} <= set(CATALOG.modules)
    assert hashlib.sha256(PACKAGE.read_bytes()).hexdigest() == MSI_SHA256
    assert pysqlite3.sqlite_version
    package = Path(marvin.__file__).parent
    for path in ("core/locale/ru/LC_MESSAGES/marvin.mo", "ui/marvin_ru.qm", "release-notes.en.json",
                 "edgpt/locales/outfitting.en.json", "edgpt/locales/materials.en.json",
                 "edgpt/locales/commodities.en.json", "edgpt/locales/engineering.en.json"):
        assert (package / path).is_file(), path
    # Load only the library shipped with this installed System package. The full
    # VHDX acceptance exercises its scan API with an ordinary account.
    scanner_path = Path(marvin.__file__).parent / "system" / "MarvinDirectoryScan.dll"
    scanner = ctypes.WinDLL(str(scanner_path), winmode=0x800)
    assert scanner.marvin_scan_abi() == 1
    for profile in ("marvin", "covas"):
        for asset in ("icon", "wordmark"):
            assert QSvgRenderer(str(ASSETS / f"{profile}-{asset}.svg")).isValid()

    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    assert plugins.is_relative_to(root / "python")
    assert (plugins / "platforms/qwindows.dll").is_file()
    assert (root / "python/msvcp140.dll").is_file()
    assert (root / "python/vcruntime140.dll").is_file()

    pe = (root / "Marvin.exe").read_bytes()
    assert pe[:2] == b"MZ"
    header = struct.unpack_from("<I", pe, 0x3C)[0]
    assert pe[header:header + 4] == b"PE\0\0"
    assert struct.unpack_from("<H", pe, header + 4)[0] == 0x8664  # AMD64
    assert struct.unpack_from("<H", pe, header + 24 + 68)[0] == 2  # GUI subsystem


def visible_panel(pid):
    windows = []
    expected = "MARVIN · " + ("Центр управления" if language.system_language() == "ru" else "Control Center")

    def visit(hwnd, _):
        if (
            win32gui.IsWindowVisible(hwnd)
            and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
            and win32gui.GetWindowText(hwnd) == expected
        ):
            windows.append(hwnd)
        return True

    win32gui.EnumWindows(visit, None)
    return bool(windows)


def check_startup(root):
    profile = Path(os.environ["LOCALAPPDATA"]) / "Marvin/user"
    profile.mkdir(parents=True)
    # Test startup without consenting to the machine-wide helper installation.
    (profile / "helper-install-declined").write_text(MSI_SHA256, encoding="ascii")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    command = [str(root / "Marvin.exe"), "--port", str(port)]
    with subprocess.Popen(command) as process:
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Marvin.exe exited during startup: {process.returncode}")
                try:
                    status = ipc.request(profile, "status")
                except (FileNotFoundError, ConnectionError):
                    time.sleep(0.25)
                    continue
                if status["ui_pid"] and visible_panel(status["ui_pid"]):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("No native Marvin window after launching the EXE")
            assert language.resolve(profile) == language.system_language()
            assert status["onboarding"]["mode"] == "new"
            assert not status["settings"]["tunnel_id"] and not status["settings"]["connect_at_start"]
            assert not list(profile.glob("*.dpapi"))
            assert status["mcp"] == "listening"
            assert status["sqlite"] == pysqlite3.sqlite_version
            assert (profile / "core.sqlite").is_file()
            assert not (root / "core.sqlite").exists()
            subprocess.run(command, check=True, timeout=20)
            assert ipc.request(profile, "status")["pid"] == status["pid"]
            subprocess.run(command + ["--stop"], check=True, timeout=20)
            assert process.wait(timeout=20) == 0
            assert not (profile / "instance.json").exists()
        finally:
            if process.poll() is None:
                subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(process.pid)], check=False)


if __name__ == "__main__":
    app = QCoreApplication([])
    bundle = Path(sys.argv[1]).resolve()
    check_bundle(bundle, *sys.argv[2:])
    try:
        check_startup(bundle)
    finally:
        # Only the disposable user owns this profile. Preserve diagnostic
        # output before its logon ends, without reopening the ACL for CI.
        data = Path(os.environ["LOCALAPPDATA"]) / "Marvin"
        for log in (data / "launcher.log", data / "user/runtime.log"):
            if log.is_file():
                for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-50:]:
                    print(line)
    print("Windows x64 package checks passed: native window, IPC, single instance, shutdown and bundled resources")
