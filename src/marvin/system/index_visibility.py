"""Check current metadata access for the bounded set of names in a ranked report."""

from collections import Counter
from itertools import islice
import os
import shutil
from pathlib import Path
import stat
import time

from .file_scope import filesystem_errors, handle_identity, is_link, require_normalized_handle, volume_guid


def volume_reading(grants, token, root, access):
    """Called under the scope's pinned root; bind the Windows query to the same volume."""
    if root != root.parent or not root.drive.endswith(":"):
        return None
    try:
        ticket = access.generation("system_inventory")
        guid = volume_guid(root)
        if not guid or guid != grants.volumes.get(token, guid):
            return None
        # A drive letter can change independently of the handle held by the caller.
        usage = shutil.disk_usage(guid)
        if volume_guid(root) != guid:
            return None
        return ticket, guid, dict(used=usage.used, free=usage.free, total=usage.total)
    except (OSError, ValueError):
        return None


def volume_still_authorized(grants, token, ticket, guid, access):
    try:
        with grants.pinned_listing(".", token) as (root, _):
            if root != root.parent or volume_guid(root) != guid:
                return False
            access.require("system_inventory", ticket)
            return True
    except (ValueError, OSError):
        return False


def _check_metadata(path, directory, *, simple_file=False):
    """Check using the session token. Do not enumerate children or open file contents."""
    if os.name != "nt":
        info = path.stat(follow_symlinks=False)
        if is_link(info) or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
            raise ValueError("stale_target")
        if simple_file and info.st_nlink != 1:
            raise ValueError("stale_target")
        if directory:
            with os.scandir(path):
                pass
        return str(info.st_ino), info.st_size

    import win32file

    # FILE_READ_ATTRIBUTES; for directories additionally require FILE_LIST_DIRECTORY.
    # OPEN_REPARSE_POINT ensures that a replaced leaf cannot redirect the check.
    with filesystem_errors():
        handle = win32file.CreateFile(str(path), 0x81 if directory else 0x80, 3, None,
                                      3, 0x02200000, None)
        try:
            require_normalized_handle(handle, path)
            attrs, _, _, _, _, size_hi, size_lo, links, high, low = win32file.GetFileInformationByHandle(handle)
            if simple_file and (links != 1 or attrs & (0x200 | 0x800)):
                raise ValueError("stale_target")
            if bool(attrs & 0x10) != directory or attrs & 0x400:
                raise ValueError("stale_target")
            # FILE_ID_INFO uses the same 128-bit identity as NTFS directory
            # enumeration. Older filesystems can report only the 64-bit file ID.
            identity = handle_identity(handle)
            fid = identity[1] if identity is not None else ((high & 0xffffffff) << 32) | (low & 0xffffffff)
            return str(fid), ((size_hi & 0xffffffff) << 32) | (size_lo & 0xffffffff)
        finally:
            handle.Close()


def _sample_page(indexed, accelerated):
    """Give each top-level folder a turn before taking a second file from one folder."""
    indexed = {row["path"]: row for row in indexed}
    accelerated = {
        row["path"].replace("/", os.sep).replace("\\", os.sep): row for row in islice(accelerated, 32)
    }
    paths = indexed.keys() | accelerated.keys()

    def order(path):
        sizes = [source[path].get("bytes") or 0 for source in (indexed, accelerated) if path in source]
        return -max(sizes), path

    counts = Counter()
    page = []
    for path in sorted(paths, key=order):
        parts = Path(path).parts
        group = parts[0] if len(parts) > 1 else "."
        page.append((counts[group], path, group))
        counts[group] += 1
    # Stable sort retains the candidate order within each round.
    for _, path, group in sorted(page, key=lambda item: item[0])[:32]:
        yield path, group, indexed.get(path), accelerated.get(path)


def redact_unreadable_paths(grants, token, result, accelerated=(), *, verified_hints=None):
    """Withhold cached names that are no longer visible under the selected scope."""
    root, _ = grants.current(token)
    checked = {}
    candidates = result.pop("_candidates", [])

    def visibility(relative, directory):
        key = (relative, directory)
        if key not in checked:
            try:
                with grants.pinned(relative, token, directory=directory) as path:
                    # Windows can allow traversal through a folder whose listing is
                    # forbidden. Cover every directory inside the scope, including root.
                    ancestors = [folder for folder in path.parents if folder.is_relative_to(root)]
                    for folder in reversed(ancestors):
                        _check_metadata(folder, True)
                    fid, size = _check_metadata(path, directory)
            except FileNotFoundError:
                checked[key] = ("missing", None, None)
            except (OSError, ValueError):
                checked[key] = ("restricted", None, None)
            else:
                checked[key] = ("visible", fid, size)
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
            access, current_id, size = visibility(row["path"], directory)
            expected = row.get("_fid")
            if field == "growth" and row["path"] == ".":
                expected = str(grants.identity_for(token)[1])
            if access == "visible" and current_id == expected and (directory or size == row["bytes"]):
                visible.append({key: value for key, value in row.items() if key != "_fid"})
            else:
                withheld += 1
                # A vanished historical directory need not invalidate today's tree.
                # A newly restricted one can still contribute to its parents' totals.
                if field != "growth" or access != "missing":
                    hide_totals = True
        result[field] = visible

    if result["state"] in ("waiting", "indexing", "partial") or hide_totals:
        # No persisted sizes, allocation or folder aggregates enter the sample.
        # The bounded SQL page and time budget keep a report independent of disk size.
        deadline = time.monotonic() + 0.2
        files = []
        groups = Counter()
        for relative, group, cached, hint in _sample_page(candidates, accelerated):
            if time.monotonic() >= deadline and (relative, False) not in checked:
                continue
            access, current_id, size = visibility(relative, False)
            matches_cache = cached is not None and current_id == cached["_fid"] and access == "visible"
            matches_hint = hint is not None and current_id == hint["_fid"] and access == "visible"
            if cached is not None and (not matches_cache or cached["bytes"] != size):
                hide_totals = True
            if not (matches_cache or matches_hint):
                continue
            if matches_hint and verified_hints is not None:
                verified_hints.add(relative)
            groups[group] += size
            files.append(dict(path=relative, bytes=size))
        if files:
            result["preliminary"] = dict(
                coverage="verified_sample", verified_files=len(files), logical_bytes=sum(groups.values()),
                files=sorted(files, key=lambda item: (-item["bytes"], item["path"]))[:10],
                folders=[dict(path=path, bytes=size) for path, size in sorted(groups.items(), key=lambda item: (-item[1], item[0]))],
            )

    result["withheld_paths"] = withheld
    if withheld or hide_totals:
        # A delta or an old sample can disclose a suppressed object's size even
        # after its name disappears. Do not release any part of that series.
        result.update(growth=[], history=[], latest=None)
    if hide_totals:
        # Parent totals, including the entire scope, can equal a single hidden
        # file's size. Only individually authorized file rows survive this read.
        state = "indexing" if result["state"] == "indexing" else "partial"
        result.update(state=state, reason="ranking_changed", folders=[], categories=[],
                      physical=None, file_count=None, directory_count=None, logical_bytes=None,
                      processed=None, entries_per_second=None, work=None)
    return result
