"""Enumerate a pinned, ACL-readable directory. Never open a file stream for reading."""

import os
from pathlib import Path
import stat
import struct
import time

from .file_scope import is_link, require_normalized_handle, temp_provider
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


def windows(folder):
    import ctypes as c
    from ctypes import wintypes as w
    import win32file

    h = win32file.CreateFile(str(folder), 1, 7, None, 3, 0x02200000, None)
    try:
        require_normalized_handle(h, folder)
        api = c.WinDLL("kernel32", use_last_error=True)
        buffer = c.create_string_buffer(64 * 1024)
        mode = 20  # FileIdExtdDirectoryRestartInfo followed by FileIdExtdDirectoryInfo.
        while api.GetFileInformationByHandleEx(
            w.HANDLE(int(h)), mode, buffer, len(buffer)
        ):
            mode = 19
            raw, pos = buffer.raw, 0
            while True:
                (
                    following,
                    _,
                    created,
                    _,
                    modified,
                    _,
                    logical,
                    allocated,
                    attrs,
                    length,
                ) = struct.unpack_from("<II6qII", raw, pos)
                if length % 2 or pos + 88 + length > len(raw):
                    raise OSError("invalid_directory_record")
                name = raw[pos + 88 : pos + 88 + length].decode("utf-16le")
                fid = int.from_bytes(raw[pos + 72 : pos + 88], "little")
                if name not in {".", ".."} and not attrs & 0x400:
                    yield (
                        name,
                        fid,
                        bool(attrs & 0x10),
                        logical,
                        allocated,
                        (modified - 116444736000000000) * 100,
                        (created - 116444736000000000) * 100,
                        bool(attrs & (0x200 | 0x800)),
                    )
                if not following:
                    break
                if following < 88 + length or pos + following + 88 > len(raw):
                    raise OSError("invalid_directory_offset")
                pos += following
        code = c.get_last_error()
        if code not in (18, 38):  # ERROR_NO_MORE_FILES or ERROR_HANDLE_EOF
            raise c.WinError(code)
    finally:
        h.Close()


def portable(folder):
    with os.scandir(folder) as listing:
        for entry in listing:
            try:
                info = entry.stat(follow_symlinks=False)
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
                False,
            )


def records(scope, token, rel, authorize):
    with scope.pinned(rel, token, directory=True) as folder:
        observed = time.time()

        def entries():
            if os.name == "nt":
                try:
                    yield from windows(folder)
                    return
                except OSError as exc:
                    if exc.winerror not in (1, 50, 87):
                        raise
            yield from portable(folder)

        for k, (
            name,
            fid,
            directory,
            size,
            allocated,
            modified,
            created,
            special,
        ) in enumerate(entries()):
            if k % 128 == 0:
                authorize()
            path = folder / name
            if not fid or scope.blocked_child(folder,name):
                continue
            if special and not directory:
                allocated = allocated_special(path, fid)
            temp = (
                not directory
                and temp_provider(path, modified / 1e9, observed) is not None
            )
            category = (
                "Временные файлы"
                if temp
                else BY_EXT.get(path.suffix[1:].casefold(), "Прочее")
            )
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
