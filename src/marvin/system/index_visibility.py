"""Check current metadata access for the bounded set of names in a ranked report."""

import os
import stat

from .file_scope import filesystem_errors, is_link, require_normalized_handle


def _check_metadata(path, directory):
    """Check using the session token. Do not enumerate children or open file contents."""
    if os.name != "nt":
        info = path.stat(follow_symlinks=False)
        if is_link(info) or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
            raise ValueError("stale_target")
        if directory:
            with os.scandir(path):
                pass
        return

    import win32file

    # FILE_READ_ATTRIBUTES; for directories additionally require FILE_LIST_DIRECTORY.
    # OPEN_REPARSE_POINT ensures that a replaced leaf cannot redirect the check.
    with filesystem_errors():
        handle = win32file.CreateFile(str(path), 0x81 if directory else 0x80, 3, None,
                                      3, 0x02200000, None)
        try:
            require_normalized_handle(handle, path)
            attrs = win32file.GetFileInformationByHandle(handle)[0]
            if bool(attrs & 0x10) != directory or attrs & 0x400:
                raise ValueError("stale_target")
        finally:
            handle.Close()


def redact_unreadable_paths(grants, token, result):
    """Withhold cached names that are no longer visible under the selected scope."""
    root, _ = grants.current(token)
    checked = {}
    listable = set()

    def can_read(relative, directory):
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
                            _check_metadata(folder, True)
                            listable.add(folder)
                    if not directory:
                        _check_metadata(path, False)
            except (OSError, ValueError):
                checked[key] = False
            else:
                checked[key] = True
        return checked[key]

    withheld = 0
    current_rows_changed = False
    for field, directory in (("files", False), ("temporary_files", False),
                              ("folders", True), ("growth", True)):
        rows = result.get(field, [])
        if rows:
            visible = [row for row in rows if can_read(row["path"], directory)]
            withheld += len(rows) - len(visible)
            if len(visible) != len(rows) and field != "growth":
                current_rows_changed = True
            result[field] = visible
    result["withheld_paths"] = withheld
    if current_rows_changed and result["state"] == "ready":
        result.update(state="partial", reason="ranking_changed")
    return result
