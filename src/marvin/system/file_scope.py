"""Locally selected volume boundary and handle checks shared by every file provider."""

from collections.abc import MutableSet
from contextlib import contextmanager, ExitStack
from functools import cache
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys
import tempfile
import threading
from uuid import uuid4

from pydantic import Field
from typing import Literal
from marvin.core.config import Model
from marvin.core.file_plan import FileIdentity, Identifier


class SavedScope(Model):
    id: Identifier
    path: str
    device: int
    inode: int
    volume_guid: str | None = None


class SavedScopes(Model):
    version: Literal[1]
    default: Identifier | None
    scopes: list[SavedScope] = Field(max_length=128)


class FileTargetDenied(ValueError):
    """Keep the original denial code without passing file names to diagnostics."""

    def __init__(self, reason):
        super().__init__("permission_denied")
        self.reason = reason
        self.index = None


@contextmanager
def filesystem_errors():
    if os.name != "nt":
        yield
        return
    import ctypes
    import pywintypes

    try:
        yield
    except pywintypes.error as exc:
        # pywin32 exceptions need not inherit OSError. Normalize them at the
        # filesystem boundary so a denied directory is an individual scan skip.
        raise ctypes.WinError(exc.winerror) from exc


def stamp(st):
    return FileIdentity(
        device=st.st_dev,
        inode=st.st_ino,
        size=st.st_size,
        modified_ns=st.st_mtime_ns,
        changed_ns=st.st_ctime_ns,
    )


def is_link(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & 0x400
    )


def directories(path):
    return [*reversed(path.parents), path]


def local_path(path):
    path = Path(path)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path).startswith(("//", "\\\\"))
    ):
        raise ValueError("invalid_argument")
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) not in (2, 3, 6):
            raise ValueError("permission_denied")
    return path


@cache
def _final_name_api():
    import ctypes
    from ctypes import wintypes

    fn = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    fn.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    fn.restype = wintypes.DWORD
    return fn


def require_normalized_handle(handle, path):
    """Compare the normalized DOS name of the opened object, including its leaf."""
    import ctypes

    fn = _final_name_api()
    buffer = ctypes.create_unicode_buffer(512)
    length = fn(int(handle), buffer, len(buffer), 0)
    if len(buffer) <= length <= 32768:
        buffer = ctypes.create_unicode_buffer(length)
        length = fn(int(handle), buffer, len(buffer), 0)
    if not length:
        raise ctypes.WinError(ctypes.get_last_error())
    if length >= len(buffer):
        raise ValueError("permission_denied")
    name = buffer.value
    prefix = chr(92) * 2 + "?" + chr(92)
    if not name.startswith(prefix):
        raise ValueError("permission_denied")
    actual = Path(name[len(prefix) :])
    if (
        not actual.drive.endswith(":")
        or actual != path
        or actual.parts[1:] != path.parts[1:]
    ):
        raise ValueError("permission_denied")


@cache
def _identity_query():
    import ctypes
    from ctypes import wintypes

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    query.restype = wintypes.BOOL
    return query


def handle_identity(handle):
    """Read FILE_ID_INFO from the held handle, or None for an unsupported provider."""
    import ctypes

    data = ctypes.create_string_buffer(24)
    if _identity_query()(int(handle), 18, data, len(data)):
        return int.from_bytes(data.raw[:8], "little"), int.from_bytes(data.raw[8:], "little")
    error = ctypes.get_last_error()
    if error in (1, 50, 87):
        return None
    raise ctypes.WinError(error)


def _directory_identity(path, listing_handle):
    # directory_lock has already checked the normalized name, directory flag and
    # every reparse attribute on this non-renameable handle. FILE_ID_INFO matches
    # CPython's 64-bit st_dev and 128-bit st_ino on Windows.
    if listing_handle is not None:
        identity = handle_identity(listing_handle)
        if identity is not None and all(identity):
            return identity
    info = path.stat(follow_symlinks=False)
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("permission_denied")
    return info.st_dev, info.st_ino


@contextmanager
def directory_lock(path, *, list_contents=False, add_file=False):
    if os.name != "nt":
        yield
        return
    import win32file
    import win32con as wc

    # Open the directory entry itself and exclude FILE_SHARE_DELETE so an ancestor
    # cannot be renamed or replaced while a child is inspected or mutated.
    access = 0x80 | (0x01 if list_contents else 0) | (0x02 if add_file else 0)
    h = win32file.CreateFile(str(path), access, 3, None, wc.OPEN_EXISTING, 0x02200000, None)
    try:
        require_normalized_handle(h, path)
        attrs = win32file.GetFileInformationByHandle(h)[0]
        if attrs & 0x400 or not attrs & 0x10:
            raise ValueError("permission_denied")
        yield h
    finally:
        h.Close()


def check_add_file(parent):
    """Request FILE_ADD_FILE on the pinned directory without creating a probe file."""
    try:
        with filesystem_errors(), directory_lock(parent, add_file=True):
            pass
    except PermissionError as exc:
        if exc.winerror == 5:
            raise FileTargetDenied("add_file") from exc
        raise


def volume_guid(path):
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    name = ctypes.create_unicode_buffer(128)
    query = api.GetVolumeNameForVolumeMountPointW
    query.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    return name.value if query(str(path.anchor), name, len(name)) else None


class _PrivateRoots(MutableSet):
    """Monotonic stamp, including a change immediately followed by restoration."""

    def __init__(self, roots):
        self._roots = frozenset(roots)
        self.generation = 0
        self._lock = threading.Lock()

    def __contains__(self, root):
        return root in self._roots

    def __iter__(self):
        return iter(self._roots)

    def __len__(self):
        return len(self._roots)

    def add(self, root):
        with self._lock:
            if root not in self._roots:
                self.generation += 1
                self._roots = self._roots | {root}

    def discard(self, root):
        with self._lock:
            if root in self._roots:
                self.generation += 1
                self._roots = self._roots - {root}


class FileScope:
    def __init__(self, profile, *, persist=False):
        self.lock = threading.RLock()
        self.root = None
        self.selection = None
        self.identity = None
        self.entries = {}
        self.volumes = {}
        self.settings = Path(profile) / "file-scopes.json" if persist else None
        self.protected = {
            Path(profile).resolve(),
            Path(__file__).resolve().parents[2],
            Path(sys.prefix).resolve(),
            Path(sys.base_prefix).resolve(),
        }
        # Source checkouts, installed code and the portable distribution are protected.
        code = Path(__file__).resolve()
        self.protected.update(
            p
            for p in code.parents
            if (p / ".git").exists() or (p / "Marvin.exe").exists()
        )
        self.os_roots = set()
        self.private_roots = _PrivateRoots(self.protected)
        for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            if os.environ.get(var):
                directory = Path(os.environ[var]).resolve()
                self.protected.add(directory)
                if var != "ProgramData":
                    self.os_roots.add(directory)
        if os.environ.get("LOCALAPPDATA"):
            private = Path(os.environ["LOCALAPPDATA"]) / "Marvin"
            self.private_roots.add(private)
            self.protected.add(private)

        self.load_error = None
        if self.settings and self.settings.exists():
            try:
                saved = SavedScopes.model_validate_json(self.settings.read_bytes())
                entries = {
                    e.id: (Path(e.path), (e.device, e.inode)) for e in saved.scopes
                }
                if (saved.default is not None and saved.default not in entries) or len(entries) != len(saved.scopes) or any(
                    not p.is_absolute() or ".." in p.parts for p, _ in entries.values()
                ):
                    raise ValueError("invalid_scope_file")
                self.volumes = {e.id: e.volume_guid for e in saved.scopes if e.volume_guid}
                self.entries = entries
                self._default(saved.default)
            except (OSError, ValueError):
                self.load_error = (
                    "Не удалось прочитать сохранённые области. Доступ к файлам закрыт."
                )

    def _default(self, token):
        self.selection = (
            token if token in self.entries else next(iter(self.entries), None)
        )
        self.root, self.identity = self.entries.get(self.selection, (None, None))

    def _save(self, entries, default):
        if self.load_error:
            raise ValueError("permission_denied")
        if self.settings:
            from marvin.core.config import atomic_write

            data = dict(
                version=1,
                default=default,
                scopes=[
                    dict(id=k, path=str(p), device=identity[0], inode=identity[1], volume_guid=self.volumes.get(k))
                    for k, (p, identity) in entries.items()
                ],
            )
            atomic_write(self.settings, json.dumps(data).encode())
        self.entries = entries
        self.volumes = {key: value for key, value in self.volumes.items() if key in entries}
        self._default(default)

    def list(self):
        with self.lock:
            return [
                dict(id=k, path=str(p), default=k == self.selection)
                for k, (p, _) in self.entries.items()
            ]

    def revoke(self, token):
        with self.lock:
            if token not in self.entries:
                return
            entries = self.entries.copy()
            del entries[token]
            self._save(
                entries,
                self.selection
                if self.selection in entries
                else next(iter(entries), None),
            )

    def identity_for(self, token):
        with self.lock:
            if token not in self.entries:
                raise ValueError("permission_denied")
            return self.entries[token][1]

    def fixed_disks(self):
        if os.name != "nt":
            raise ValueError("unsupported")
        import win32api, win32file

        return [
            path
            for path in win32api.GetLogicalDriveStrings().split(chr(0))
            if path and win32file.GetDriveType(path) == 3
        ]

    def aggregate_only(self, path):
        return (
            any(path.is_relative_to(p) for p in self.os_roots)
            and not any(path.is_relative_to(p) for p in self.private_roots)
            and not any(part.startswith(".") for part in path.parts)
        )

    reserved_names = frozenset({"$recycle.bin", "system volume information", "startup", "winsxs"})

    def excluded_children(self, folder):
        # A pinned, already-authorized parent excludes all its protected ancestors.
        # Compare child names using the host filesystem's path case convention.
        return {os.path.normcase(p.name) for p in self.protected if p.parent == folder}

    def blocked(self, path):
        return any(path.is_relative_to(p) for p in self.protected) or any(
            part.startswith(".")
            or part.casefold()
            in self.reserved_names
            for part in path.parts
        )

    def blocked_metadata(self, path):
        """Reading metadata does not grant the more restrictive mutation policy.

        Ordinary Windows ACLs decide access to OS/hidden directories. Marvin's
        own code, profiles and security material remain private in both paths.
        """
        return any(path.is_relative_to(p) for p in self.private_roots)

    def profile_directory(self, directory):
        return (directory / "core.sqlite").is_file() and any(
            (directory / name).is_file()
            for name in ("system.sqlite", "instance.json", "settings.json")
        )

    def select(self, path):
        with self.lock:
            if not path:
                self._save({}, None)
                return
            entries = self.entries.copy()
            token = self._add(entries, path)
            self._save(entries, token)
            return token

    def confirm_fixed(self, paths):
        with self.lock:
            if not paths or set(paths) != set(self.fixed_disks()):
                raise ValueError("stale_target")
            entries = self.entries.copy()
            for path in paths:
                token = self._add(entries, path)
            self._save(entries, self.selection or token)

    def _add(self, entries, path):
        root = local_path(path)
        if self.blocked_metadata(root) or any(is_link(p.lstat()) for p in directories(root)):
            raise ValueError("permission_denied")
        actual = root.resolve(strict=True)
        if os.name == "nt" and actual != root:
            raise ValueError("permission_denied")
        root = actual
        with directory_lock(root):
            st = root.stat()
            guid = volume_guid(root)
        if self.blocked_metadata(root) or any(
            self.profile_directory(p) for p in directories(root)
        ):
            raise ValueError("permission_denied")
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("invalid_argument")
        identity = (st.st_dev, st.st_ino)
        token = next(
            (k for k, (p, ident) in entries.items() if p == root and ident == identity),
            None,
        )
        if token is None:
            for k, v in list(entries.items()):
                if v[0] == root:
                    del entries[k]
            if len(entries) >= 128:
                raise ValueError("size_limit")
            token = uuid4().hex
            entries[token] = (root, identity)
        if guid:
            self.volumes[token] = guid
        return token

    def reconnect(self, token):
        # Called on disconnection only. Reattach the same directory on the same
        # volume. A drive letter alone is never sufficient to move a grant.
        with self.lock:
            old, token = self.current(token)
            guid = self.volumes.get(token)
            if not guid or volume_guid(old) == guid or os.name != "nt":
                return False
            import win32api

            for mount in win32api.GetLogicalDriveStrings().split(chr(0)):
                if not mount:
                    continue
                new = Path(mount).joinpath(*old.parts[1:])
                if volume_guid(new) != guid:
                    continue
                try:
                    local_path(new)
                    with ExitStack() as stack:
                        stack.enter_context(filesystem_errors())
                        for part in directories(new):
                            stack.enter_context(directory_lock(part))
                            if self.blocked(part) or self.profile_directory(part):
                                raise ValueError("permission_denied")
                        info = new.stat()
                        if (info.st_dev, info.st_ino) != self.identity_for(token):
                            continue
                        entries = self.entries.copy()
                        entries[token] = new, self.identity_for(token)
                        self._save(entries, self.selection)
                        return True
                except (OSError,ValueError):
                    continue
            return False

    def current(self, token=None):
        with self.lock:
            token = self.selection if token is None else token
            if token not in self.entries:
                raise ValueError("permission_denied")
            return self.entries[token][0], token

    def path(self, rel, selection, inventory=False, *, metadata=False):
        root, token = self.current(selection)
        parts = rel.replace("\\", "/").split("/")
        if rel == ".":
            parts = []
        if any(
            not p
            or p in {".", ".."}
            or any(ord(c) < 32 or c in ':*?"<>|' for c in p)
            or p.endswith((" ", "."))
            or PureWindowsPath(p).is_reserved()
            for p in parts
        ):
            raise ValueError("invalid_argument")
        path = root.joinpath(*parts)
        blocked = self.blocked_metadata(path) if metadata else self.blocked(path)
        if blocked and not (inventory and not metadata and self.aggregate_only(path)):
            raise FileTargetDenied("protected")
        return path

    @contextmanager
    def pinned(self, rel, selection, directory=False, inventory=False):
        with self._pin(rel, selection, directory, inventory, listing=False) as (path, _):
            yield path

    def pinned_listing(self, rel, selection):
        """Return the pinned directory and its ACL-authorized listing handle (Windows)."""
        return self._pin(rel, selection, directory=True, inventory=False, listing=True)

    @contextmanager
    def metadata_pinned(self, rel, selection, *, directory=False, listing=False):
        """Read-only boundary; never use this to authorize a file operation."""
        with self._pin(rel, selection, directory, False, listing=listing, metadata=True) as (path, _):
            yield path

    def metadata_listing(self, rel, selection):
        return self._pin(rel, selection, True, False, listing=True, metadata=True)

    @contextmanager
    def _pin(self, rel, selection, directory, inventory, *, listing, metadata=False):
        with ExitStack() as stack:
            stack.enter_context(filesystem_errors())
            with self.lock:
                path = self.path(rel, selection, inventory, metadata=metadata)
                root, _ = self.current(selection)
                local_path(root)
                identity = self.identity_for(selection)
                parent = path if directory else path.parent
                if not parent.is_relative_to(root):
                    raise ValueError("permission_denied")
                for p in directories(parent):
                    handle = stack.enter_context(
                        directory_lock(p, list_contents=listing and p == parent)
                    )
                    component = _directory_identity(p, handle if listing else None)
                    # The Windows lock already compared the kernel's normalized
                    # path to p and prevents renaming each pinned component.
                    if self.profile_directory(p):
                        raise ValueError("permission_denied")
                    if p.is_relative_to(root):
                        normalized = p if listing and os.name == "nt" else p.resolve(strict=True)
                        blocked = self.blocked_metadata(normalized) if metadata else self.blocked(normalized)
                        if blocked and not (inventory and not metadata and self.aggregate_only(normalized)):
                            raise ValueError("permission_denied")
                    if p == root and component != identity:
                        raise ValueError("stale_target")
                    if p.is_relative_to(root) and component[0] != identity[0]:
                        raise ValueError("permission_denied")
            yield path, handle


def native_stamp(handle):
    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [
            ("created", c.c_int64),
            ("accessed", c.c_int64),
            ("written", c.c_int64),
            ("changed", c.c_int64),
            ("attributes", w.DWORD),
        ]

    info = Basic()
    api = c.WinDLL("kernel32", use_last_error=True)
    if not api.GetFileInformationByHandleEx(
        w.HANDLE(int(handle)), 0, c.byref(info), c.sizeof(info)
    ):
        raise c.WinError(c.get_last_error())
    # Python 3.12 st_ctime on Windows is creation time. NT change time also detects
    # a write whose size and last-write timestamp were restored after planning.
    import win32file

    attrs, _, _, _, volume, size_hi, size_lo, links, index_hi, index_lo = (
        win32file.GetFileInformationByHandle(handle)
    )
    if links != 1 or attrs & (0x10 | 0x400):
        raise ValueError("permission_denied")
    return FileIdentity(
        device=volume & 0xFFFFFFFF,
        inode=(index_hi & 0xFFFFFFFF) << 32 | (index_lo & 0xFFFFFFFF),
        size=(size_hi & 0xFFFFFFFF) << 32 | (size_lo & 0xFFFFFFFF),
        modified_ns=(info.written - 116444736000000000) * 100,
        changed_ns=info.changed * 100,
    )


def stream_identity(stream):
    st = os.fstat(stream.fileno())
    if os.name == "nt":
        import msvcrt

        return native_stamp(msvcrt.get_osfhandle(stream.fileno()))
    return stamp(st)


@filesystem_errors()
def file_info(path):
    st = path.stat(follow_symlinks=False)
    if is_link(st) or not stat.S_ISREG(st.st_mode):
        raise FileTargetDenied("link_or_special")
    if st.st_nlink != 1:
        raise FileTargetDenied("hardlink")
    if os.name == "nt":
        import win32file

        handle = win32file.CreateFile(str(path), 0x80, 7, None, 3, 0x00200000, None)
        try:
            require_normalized_handle(handle, path)
            if win32file.GetFileInformationByHandle(handle)[0] & (0x10 | 0x400):
                raise ValueError("permission_denied")
            return native_stamp(handle)
        finally:
            handle.Close()
    return stamp(st)


@cache
def _temp_path_api():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    query = kernel.GetTempPathW
    query.argtypes = (wintypes.DWORD, wintypes.LPWSTR)
    query.restype = wintypes.DWORD
    return query


def _user_temp_directory():
    if os.name != "nt":
        return Path(tempfile.gettempdir())
    import ctypes

    # Match the native snapshot's provider, not Python's separately cached
    # TMPDIR/TEMP/TMP choice. Re-read it before each proposed/current effect.
    buffer = ctypes.create_unicode_buffer(32768)
    length = _temp_path_api()(len(buffer), buffer)
    return Path(buffer.value) if 0 < length < len(buffer) else None


def temp_provider_directory(folder):
    providers = {}
    temporary = _user_temp_directory()
    if temporary is not None and folder == temporary:
        providers[".tmp"] = "user_temp"
    local = os.environ.get("LOCALAPPDATA")
    if local and folder == Path(local) / "CrashDumps":
        providers[".dmp"] = "user_crash_dumps"
    return providers


def temp_provider(path, modified, now):
    if now - modified < 7 * 86400:
        return None
    return temp_provider_directory(path.parent).get(path.suffix.casefold())


@contextmanager
def open_file(
    path,
    *,
    write=False,
    create=False,
    on_created=None,
    delete_access=False,
    shell=False,
    append_reader=False,
):
    """Exclude writers except for explicitly shared, read-only append streams."""
    if append_reader and (write or create or delete_access or shell):
        raise ValueError("invalid_argument")
    if os.name == "nt":
        import msvcrt
        import win32file
        import win32con as wc

        access = (
            wc.GENERIC_READ
            | (wc.GENERIC_WRITE if write else 0)
            | (0x10000 if delete_access else 0)
        )
        handle = win32file.CreateFile(
            str(path),
            access,
            1 | (4 if shell else 0) | (wc.FILE_SHARE_WRITE if append_reader else 0),
            None,
            wc.CREATE_NEW if create else wc.OPEN_EXISTING,
            0x00200000,
            None,
        )
        try:
            if create and on_created:
                on_created()
            require_normalized_handle(handle, path)
            attrs = win32file.GetFileInformationByHandle(handle)[0]
            if attrs & (0x400 | 0x10):
                raise ValueError("permission_denied")
            fd = msvcrt.open_osfhandle(
                handle.Detach(), os.O_BINARY | (os.O_RDWR if write else os.O_RDONLY)
            )
        finally:
            handle.Close()
    else:
        flags = os.O_RDWR if write else os.O_RDONLY
        fd = os.open(
            path,
            flags | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if create else 0),
            0o600,
        )
        if create and on_created:
            on_created()
    with os.fdopen(fd, "r+b" if write else "rb", buffering=0) as stream:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or is_link(st):
            raise ValueError("permission_denied")
        yield stream


def remove_or_move(stream, path, destination):
    if os.name != "nt":
        if destination is None:
            path.unlink()
        else:
            os.link(path, destination)
            path.unlink()
        return
    import msvcrt

    update_name(msvcrt.get_osfhandle(stream.fileno()), destination)


def update_name(handle, destination):
    import ctypes as c
    from ctypes import wintypes as w

    if destination is None:
        value = c.c_ubyte(1)
        mode = 4  # FileDispositionInfo
    else:
        name = str(destination)
        length = len(name.encode("utf-16-le"))

        class Rename(c.Structure):
            _fields_ = [
                ("replace", c.c_uint32),
                ("root", w.HANDLE),
                ("length", w.DWORD),
                ("name", c.c_wchar * (length // 2 + 1)),
            ]

        value = Rename(0, None, length, name)
        mode = 3  # FileRenameInfo with ReplaceIfExists=False
    fn = c.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    if not fn(
        w.HANDLE(int(handle)),
        mode,
        c.byref(value),
        c.sizeof(value),
    ):
        raise c.WinError(c.get_last_error())


def remove_empty_directory(path, expected, authorize):
    if os.name == "nt":
        import win32file

        handle = win32file.CreateFile(str(path), 0x10080, 3, None, 3, 0x02200000, None)
        try:
            require_normalized_handle(handle, path)
            attrs = win32file.GetFileInformationByHandle(handle)[0]
            current = path.lstat()
            if (
                attrs & 0x400
                or not attrs & 0x10
                or (current.st_dev, current.st_ino) != (expected.device, expected.inode)
            ):
                raise ValueError("stale_target")
            if next(path.iterdir(), None) is not None:
                raise ValueError("stale_target")
            authorize()
            update_name(handle, None)
        finally:
            handle.Close()
    else:
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (
            expected.device,
            expected.inode,
        ) or not stat.S_ISDIR(current.st_mode):
            raise ValueError("stale_target")
        if next(path.iterdir(), None) is not None:
            raise ValueError("stale_target")
        authorize()
        path.rmdir()
