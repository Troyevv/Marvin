"""Bootstrap of the machine-wide component. Only Windows Installer requests elevation."""

from marvin.core.language import messages, tr

import hashlib
import os
import platform
import stat
import struct
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .config import atomic_write

# Windows CI run 46890165679, artifact 15609510704. The pin binds the x64 MR13
# protocol, native image, and offline database containing its embedded cabinet.
PACKAGE = Path(__file__).resolve().parents[1] / "components" / "MarvinMarkerHelper.msi"
MSI_SHA256 = "3e188828c73b1e7d8277e1a2039213f15c155fc127af08c069afef014f59d918"
EXE_SHA256 = "6b7f8346a24537b98107eb73c26e48a98a42e0cf85781cfb32d11b1714f530cd"
PRODUCT = "{F45A4468-A1D6-4DC5-B269-671147BD6F8A}"
EXE_SIZE = 127488
MSI_SIZE = 131072

@messages
def MESSAGES():
    return {
        "checking": tr("core.component", "Checking machine operation worker."),
        "installing": tr("core.component", "Windows is installing the component. Approve the Windows UAC prompt."),
        "ready": tr("core.component", "Machine operation worker ready."),
        "optional": tr("core.component", "An optional Windows component is available for machine operations."),
        "declined": tr("core.component", "Installation cancelled. User operations remain available."),
        "unsafe": tr("core.component", "Windows could not verify worker directory or file security."),
        "package_invalid": tr("core.component", "Bundled Marvin package integrity check failed."),
        "verify_failed": tr("core.component", "Installed file failed version or integrity check."),
        "unsupported": tr("core.component", "Machine operations require Windows x64."),
        "unavailable": tr("core.component", "Could not verify or install component."),
        "busy": tr("core.component", "Windows Installer is installing another package."),
    }


class ComponentError(ValueError):
    pass


def target():
    from win32com.shell import shell, shellcon

    root = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, None, 0))
    return root / "MarvinMarkerHelper" / "MarvinMarkerHelper.exe"


def check_protection(path, *, directory):
    import win32security as sec

    info = path.lstat()
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or (
        not stat.S_ISDIR(info.st_mode)
        if directory
        else not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
    ):
        raise ComponentError("unsafe")
    trusted = {
        "S-1-5-18",
        "S-1-5-32-544",
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    }
    sd = sec.GetNamedSecurityInfo(
        str(path),
        sec.SE_FILE_OBJECT,
        sec.OWNER_SECURITY_INFORMATION | sec.DACL_SECURITY_INFORMATION,
    )
    acl = sd.GetSecurityDescriptorDacl()
    if (
        acl is None
        or sec.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) not in trusted
    ):
        raise ComponentError("unsafe")
    for i in range(acl.GetAceCount()):
        (kind, flags), mask, *rest = acl.GetAce(i)
        if kind == 1:  # ACCESS_DENIED_ACE
            continue
        if kind != 0:
            raise ComponentError("unsafe")
        sid = sec.ConvertSidToStringSid(rest[-1])
        if flags & 8 and sid == "S-1-3-0":  # CREATOR OWNER, inherit-only
            continue
        if mask & 0x500D0156 and sid not in trusted:
            raise ComponentError("unsafe")


def installed():
    if (
        os.name != "nt"
        or struct.calcsize("P") != 8
        or platform.machine().upper() not in ("AMD64", "X86_64")
    ):
        raise ComponentError("unsupported")
    exe = target()
    check_protection(exe.parent.parent, directory=True)
    try:
        check_protection(exe.parent, directory=True)
        check_protection(exe, directory=False)
    except FileNotFoundError:
        return False
    with exe.open("rb") as stream:
        data = stream.read(EXE_SIZE + 1)
    return len(data) == EXE_SIZE and hashlib.sha256(data).hexdigest() == EXE_SHA256


@contextmanager
def verified_msi(package=None, expected_size=None, expected_digest=None):
    import win32con as con
    import win32file as files

    package = PACKAGE if package is None else package
    expected_size = MSI_SIZE if expected_size is None else expected_size
    expected_digest = MSI_SHA256 if expected_digest is None else expected_digest
    # Stage on local storage. Pin every path component against rename and open
    # reparse points themselves. Keep the verified MSI read-only until MSI returns.
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as locks:
        path = Path(tmp) / package.name
        if (
            not path.drive
            or path.drive.startswith("\\\\")
            or files.GetDriveType(path.anchor) != con.DRIVE_FIXED
        ):
            raise ComponentError("package_invalid")
        with package.open("rb") as stream:
            data = stream.read(expected_size + 1)
        if len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_digest:
            raise ComponentError("package_invalid")
        path.write_bytes(data)
        ancestors = list(reversed(path.parents))[1:]
        for p in [*ancestors, path]:
            flags = 0x00200000  # FILE_FLAG_OPEN_REPARSE_POINT
            if p != path:
                flags |= con.FILE_FLAG_BACKUP_SEMANTICS
            access = con.GENERIC_READ if p == path else 0x80  # FILE_READ_ATTRIBUTES
            handle = files.CreateFile(
                str(p),
                access,
                con.FILE_SHARE_READ,
                None,
                con.OPEN_EXISTING,
                flags,
                None,
            )
            locks.callback(handle.Close)
            info = files.GetFileInformationByHandle(handle)
            if info[0] & con.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ComponentError("package_invalid")
        _, locked = files.ReadFile(handle, expected_size + 1)
        if hashlib.sha256(locked).hexdigest() != expected_digest:
            raise ComponentError("package_invalid")
        yield path


def install():
    import ctypes
    from ctypes import wintypes

    msi = ctypes.WinDLL("msi", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    msi.MsiSetInternalUI.argtypes = [wintypes.UINT, ctypes.POINTER(wintypes.HWND)]
    msi.MsiQueryProductStateW.argtypes = [wintypes.LPCWSTR]
    msi.MsiInstallProductW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    with verified_msi() as path:
        old_ui = msi.MsiSetInternalUI(2 | 0x200, None)  # NONE | UACONLY
        try:
            properties = "REBOOT=ReallySuppress REINSTALLMODE=amus"
            if msi.MsiQueryProductStateW(PRODUCT) == 5:
                properties = "REBOOT=ReallySuppress REINSTALL=ALL REINSTALLMODE=vamus"
            code = msi.MsiInstallProductW(str(path), properties)
        finally:
            msi.MsiSetInternalUI(old_ui, None)
    if code in (1223, 1602):
        raise ComponentError("declined")
    if code == 1618:
        raise ComponentError("busy")
    if code not in (0, 3010):
        raise OSError(code, "Windows Installer")


class Components:
    def __init__(self, profile):
        self.deferred = profile / "helper-install-declined"
        self.lock = threading.Lock()
        self.state = "checking" if os.name == "nt" else "unsupported"
        self.detail = ""
        self.explicit_install = False
        self.started = False
        self.worker = None

    def _status(self, state, detail=""):
        with self.lock:
            self.state, self.detail = state, detail

    def status(self):
        with self.lock:
            return {
                "state": self.state,
                "message": MESSAGES[self.state] + self.detail,
                "retry": self.state
                not in {"checking", "installing", "ready", "unsupported"},
            }

    def start(self, retry=False):
        # Called by the runtime event loop only. No UAC from MCP or status polls.
        if (
            os.name != "nt"
            or (self.started and not retry)
            or (self.worker and self.worker.is_alive())
        ):
            return
        self.started = True
        self._status("checking")
        self.worker = threading.Thread(
            target=self.prepare, args=(retry,), name="marvin-components", daemon=True
        )
        self.worker.start()

    def prepare(self, retry):
        try:
            if installed():
                self._status("ready")
                return
            if (
                not retry
                and self.deferred.exists()
                and self.deferred.read_bytes() == MSI_SHA256.encode()
            ):
                self._status("declined")
                return
            if self.explicit_install and not retry:
                self._status("optional")
                return
            self._status("installing")
            install()
            if not installed():
                raise ComponentError("verify_failed")
            self.deferred.unlink(missing_ok=True)
            self._status("ready")
        except ComponentError as exc:
            state = str(exc)
            self._status(state)
            if state == "declined":
                try:
                    atomic_write(self.deferred, MSI_SHA256.encode())
                except OSError:
                    pass
        except Exception as exc:  # noqa: BLE001 - this optional component cannot stop the runtime
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            self._status("unavailable", tr("core.component", " Windows code: {0}.").format(code) if code else "")
