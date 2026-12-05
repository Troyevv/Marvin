"""Check current metadata access for the bounded set of names in a ranked report."""

from functools import cache
import os
import stat

from .file_scope import filesystem_errors, is_link, require_normalized_handle


@cache
def _identity_query():
    import ctypes
    from ctypes import wintypes

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    query.restype = wintypes.BOOL
    return query


def _check_metadata(path, directory):
    """Check using the session token. Do not enumerate children or open file contents."""
    if os.name != "nt":
        info = path.stat(follow_symlinks=False)
        if is_link(info) or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
            raise ValueError("stale_target")
        if directory:
            with os.scandir(path):
                pass
        return str(info.st_ino)

    import ctypes
    import win32file

    # FILE_READ_ATTRIBUTES; for directories additionally require FILE_LIST_DIRECTORY.
    # OPEN_REPARSE_POINT ensures that a replaced leaf cannot redirect the check.
    with filesystem_errors():
        handle = win32file.CreateFile(str(path), 0x81 if directory else 0x80, 3, None,
                                      3, 0x02200000, None)
        try:
            require_normalized_handle(handle, path)
            attrs, *_, high, low = win32file.GetFileInformationByHandle(handle)
            if bool(attrs & 0x10) != directory or attrs & 0x400:
                raise ValueError("stale_target")
            # FILE_ID_INFO uses the same 128-bit identity as NTFS directory
            # enumeration. Older filesystems can report only the 64-bit file ID.
            info = ctypes.create_string_buffer(24)
            if _identity_query()(int(handle), 18, info, len(info)):
                return str(int.from_bytes(info.raw[8:], "little"))
            error = ctypes.get_last_error()
            if error not in (1, 50, 87):
                raise ctypes.WinError(error)
            return str(((high & 0xffffffff) << 32) | (low & 0xffffffff))
        finally:
            handle.Close()


def redact_unreadable_paths(grants, token, result):
    """Withhold cached names that are no longer visible under the selected scope."""
    root, _ = grants.current(token)
    checked = {}
    listable = {}

    def visibility(relative, directory):
        key = (relative, directory)
        if key not in checked:
            try:
                with grants.pinned(relative, token, directory=directory) as path:
                    # Windows can allow traversal through a folder whose listing is
                    # forbidden. Cover every directory inside the scope, including root.
                    parent = path if directory else path.parent
                    ancestors = [folder for folder in parent.parents if folder.is_relative_to(root)]
                    for folder in (*reversed(ancestors), parent):
                        if folder not in listable:
                            listable[folder] = _check_metadata(folder, True)
                    fid = listable[path] if directory else _check_metadata(path, False)
            except FileNotFoundError:
                checked[key] = ("missing", None)
            except (OSError, ValueError):
                checked[key] = ("restricted", None)
            else:
                checked[key] = ("visible", fid)
        return checked[key]

    withheld = 0
    hide_totals = False
    for field, directory in (("files", False), ("temporary_files", False),
                              ("folders", True), ("growth", True)):
        rows = result.get(field, [])
        if not rows:
            continue
        visible = []
        for row in rows:
            access, current_id = visibility(row["path"], directory)
            expected = row.get("_fid")
            if field == "growth" and row["path"] == ".":
                expected = str(grants.identity_for(token)[1])
            if access == "visible" and current_id == expected:
                visible.append({key: value for key, value in row.items() if key != "_fid"})
            else:
                withheld += 1
                # A vanished historical directory need not invalidate today's tree.
                # A newly restricted one can still contribute to its parents' totals.
                if field != "growth" or access != "missing":
                    hide_totals = True
        result[field] = visible

    result["withheld_paths"] = withheld
    if withheld:
        # A delta or an old sample can disclose a suppressed object's size even
        # after its name disappears. Do not release any part of that series.
        result.update(growth=[], history=[], latest=None)
    if hide_totals:
        # Parent totals, including the entire scope, can equal a single hidden
        # file's size. Only individually authorized file rows survive this read.
        result.update(state="partial", reason="ranking_changed", folders=[], categories=[],
                      physical=None, file_count=None, directory_count=None, logical_bytes=None,
                      processed=None, entries_per_second=None)
    return result
