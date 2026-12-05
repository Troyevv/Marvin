"""Enumerate a pinned, ACL-readable directory. Never open a file stream for reading."""

from functools import cache
import os
import stat
import struct
import time

from .file_scope import _directory_identity, is_link, require_normalized_handle, temp_provider_directory
from .index_store import BY_EXT


def allocated_special(path, fid):
    import ctypes as c
    from ctypes import wintypes as w
    import pywintypes
    import win32file

    try:
        # Keep the leaf from being replaced while querying its allocated bytes.
        h = win32file.CreateFile(str(path), 0x80, 3, None, 3, 0x00200000, None)
        try:
            require_normalized_handle(h, path)
            attrs, *_, high, low = win32file.GetFileInformationByHandle(h)
            if attrs & 0x400 or ((high & 0xFFFFFFFF) << 32 | (low & 0xFFFFFFFF)) != fid:
                return None
            api = c.WinDLL("kernel32", use_last_error=True)
            upper = w.DWORD()
            read = api.GetCompressedFileSizeW
            read.restype = w.DWORD
            c.set_last_error(0)
            lower = read(str(path), c.byref(upper))
            return (
                None
                if lower == 0xFFFFFFFF and c.get_last_error()
                else upper.value << 32 | lower
            )
        finally:
            h.Close()
    except (OSError, ValueError, pywintypes.error):
        return None


def link_sizes(scope, token, relative, fid):
    """NTFS directory entries for *other* hard links can retain obsolete sizes."""
    import ctypes as c
    from ctypes import wintypes as w
    import win32file

    with scope.pinned(relative, token) as path:
        h = win32file.CreateFile(str(path), 0x80, 3, None, 3, 0x00200000, None)
        try:
            require_normalized_handle(h, path)
            attrs, *_, high, low = win32file.GetFileInformationByHandle(h)
            if attrs & (0x10 | 0x400) or (
                (high & 0xFFFFFFFF) << 32 | (low & 0xFFFFFFFF)
            ) != int(fid):
                raise ValueError("stale_target")
            api = c.WinDLL("kernel32", use_last_error=True)
            data = c.create_string_buffer(24)
            if not api.GetFileInformationByHandleEx(
                w.HANDLE(int(h)), 1, data, len(data)
            ):
                raise c.WinError(c.get_last_error())
            allocated, logical = struct.unpack_from("<qq", data)
            if attrs & (0x200 | 0x800):
                allocated = allocated_special(path, int(fid))
            return logical, allocated
        finally:
            h.Close()


# FILE_ID_EXTD_DIR_INFO is aligned to eight bytes; FileName starts at offset 88.
_HEADER = struct.Struct("<II6qII8x16s")
_FILETIME_EPOCH = 116444736000000000


def _unix_ns(filetime):
    # FILETIME can describe years outside SQLite's signed nanosecond range.
    ns = (filetime - _FILETIME_EPOCH) * 100
    return ns if -(1 << 63) <= ns < (1 << 63) else None


def directory_page(raw):
    pos = 0
    while len(raw) - pos >= _HEADER.size:
        following, _, created, _, modified, _, size, allocated, attrs, length, file_id = (
            _HEADER.unpack_from(raw, pos)
        )
        end = pos + _HEADER.size + length
        if not length or length % 2 or end > len(raw):
            raise OSError("invalid_directory_record")
        if following and (
            following % 8
            or pos + following < end
            or pos + following + _HEADER.size > len(raw)
        ):
            raise OSError("invalid_directory_offset")
        name = bytes(raw[pos + _HEADER.size : end]).decode("utf-16le")
        # Never use or expose a link target, including junctions and mount points.
        if name not in {".", ".."} and not attrs & 0x400:
            yield (
                name, int.from_bytes(file_id, "little"), bool(attrs & 0x10),
                size, allocated, _unix_ns(modified), _unix_ns(created),
                bool(attrs & (0x200 | 0x800)),
            )
        if not following:
            return
        pos += following
    raise OSError("invalid_directory_record")


@cache
def _directory_query():
    import ctypes as c
    from ctypes import wintypes as w

    api = c.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    api.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    api.restype = w.BOOL
    return api


def windows(folder, handle):
    import ctypes as c

    query = _directory_query()
    buffer = c.create_string_buffer(64 * 1024)
    # One pinned LIST_DIRECTORY handle covers both ACL checks and every page.
    mode = 20  # FileIdExtdDirectoryRestartInfo, then FileIdExtdDirectoryInfo.
    while query(int(handle), mode, buffer, len(buffer)):
        mode = 19
        yield from directory_page(memoryview(buffer).cast("B"))
    code = c.get_last_error()
    if mode == 20 and code in (1, 50, 87):
        # An unsupported information class on a driver/FS. Never replay a
        # partially emitted listing or reinterpret an ACL denial as unsupported.
        yield from portable(folder)
    elif code not in (18, 38):
        raise c.WinError(code)


def portable(folder):
    with os.scandir(folder) as listing:
        for entry in listing:
            try:
                # Windows DirEntry.stat() returns zero for st_ino/st_dev.
                info = (
                    os.lstat(entry.path)
                    if os.name == "nt"
                    else entry.stat(follow_symlinks=False)
                )
            except FileNotFoundError:
                continue
            if is_link(info) or not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
            ):
                continue
            physical = info.st_blocks * 512 if hasattr(info, "st_blocks") else None
            yield (
                entry.name,
                info.st_ino,
                stat.S_ISDIR(info.st_mode),
                info.st_size,
                physical,
                info.st_mtime_ns,
                getattr(info, "st_birthtime_ns", None),
                bool(getattr(info, "st_file_attributes", 0) & (0x200 | 0x800)),
            )


def classification(name, directory, modified, providers, observed):
    _, dot, ext = name.rpartition(".")
    suffix = (dot + ext).casefold() if dot and ext else ""
    temp = (
        not directory
        and modified is not None
        and suffix in providers
        and observed - modified / 1e9 >= 7 * 86400
    )
    category = "Временные файлы" if temp else BY_EXT.get(suffix[1:], "Прочее")
    return category, temp


def records(scope, token, rel, authorize, expected_fid=None):
    with scope.pinned_listing(rel, token) as (folder, handle):
        if expected_fid is not None and str(_directory_identity(folder, handle)[1]) != str(expected_fid):
            raise FileNotFoundError("directory_identity_changed")
        observed = time.time()
        excluded = scope.excluded_children(folder)
        providers = temp_provider_directory(folder)
        entries = windows(folder, handle) if handle is not None else portable(folder)
        for k, (
            name,
            fid,
            directory,
            size,
            allocated,
            modified,
            created,
            special,
        ) in enumerate(entries):
            if k % 128 == 0:
                authorize()
            if (
                name.startswith(".")
                or name.casefold() in scope.reserved_names
                or os.path.normcase(name) in excluded
            ):
                continue
            if not fid:
                # Some filesystems expose no stable ID. Never label a dropped
                # directory as fully indexed or deduplicate unrelated files.
                raise OSError("file_identity_unavailable")
            if special and not directory:
                allocated = allocated_special(folder / name, fid)
            category, temp = classification(name, directory, modified, providers, observed)
            yield (
                name,
                str(fid),
                directory,
                0 if directory else size,
                None if directory else allocated,
                modified,
                created,
                category,
                temp,
            )
