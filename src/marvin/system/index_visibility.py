"""Check current metadata access for the bounded set of names in a ranked report."""

from collections import Counter
from contextlib import contextmanager
from itertools import islice, zip_longest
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


def _verify_leaf_folder(grants, token, root, relative, expected, prior, deadline, timing):
    """One bounded direct LIST. A partial or mixed directory never has a total."""
    with grants.pinned_listing(relative, token) as (folder, _):
        for ancestor in reversed(folder.parents):
            if ancestor.is_relative_to(root):
                _check_metadata(ancestor, True)
        if not expected or expected == "0" or _check_metadata(folder, True)[0] != expected:
            raise ValueError("stale_target")
        before = folder.stat(follow_symlinks=False)
        remaining = dict(prior)
        # Prove the name list fits before opening up to 64 attribute handles.
        # This makes an obsolete suggestion for an enormous folder a cheap miss.
        paths = []
        with os.scandir(folder) as listing:
            for entry in listing:
                if time.monotonic() >= deadline:
                    return None
                if len(paths) >= 64:
                    raise ValueError("stale_target")
                path = grants.path(str(Path(relative) / entry.name), token)
                if entry.is_dir(follow_symlinks=False) or entry.is_symlink():
                    raise ValueError("stale_target")
                paths.append(path)
        lengths = []
        identities = set()
        for path in paths:
            if time.monotonic() >= deadline:
                return None
            fid, logical = _check_metadata(path, False, simple_file=True)
            if remaining.pop(path.name, fid) != fid:
                raise ValueError("stale_target")
            if not fid or fid == "0" or fid in identities:
                raise ValueError("stale_target")
            identities.add(fid)
            lengths.append(logical)
        if remaining:
            raise ValueError("stale_target")
        after = folder.stat(follow_symlinks=False)
        # Discard a measurement whose directory membership may have changed.
        if ((before.st_dev, before.st_ino, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_ctime_ns)
                or time.monotonic() >= deadline):
            return None
        started = time.perf_counter()
        verified = dict(path=relative, bytes=sum(lengths), file_count=len(paths))
        timing["aggregate_seconds"] += time.perf_counter() - started
        return verified


def _verified_directories(grants, token, root, indexed, accelerated, deadline, timing, verified_hints):
    # Interleave sources so a stale leading cluster cannot use every attempt.
    hints = {row["path"].replace("/", os.sep).replace("\\", os.sep): row["_fid"]
             for row in islice(accelerated, 16)}
    cached = {row["path"]: row for row in indexed}
    suggestions = {}
    for pair in zip_longest(cached, hints):
        for path in pair:
            if path and path != ".":
                suggestions[path] = cached[path]["_fid"] if path in cached else hints[path]
    verified = []
    changed = False
    for path, expected in islice(suggestions.items(), 3):
        if time.monotonic() >= deadline:
            break
        try:
            value = _verify_leaf_folder(grants, token, root, path, expected,
                                        cached.get(path, {}).get("_members", {}), deadline, timing)
        except (OSError, ValueError):
            changed |= path in cached
            continue
        if value is not None:
            verified.append(value)
            if hints.get(path) == expected and verified_hints is not None:
                verified_hints.add(path)
            indexed_size = cached.get(path, {}).get("bytes")
            changed |= indexed_size is not None and indexed_size != value["bytes"]
    started = time.perf_counter()
    verified.sort(key=lambda x: (-x["bytes"], x["path"]))
    timing["aggregate_seconds"] += time.perf_counter() - started
    return verified, changed


@contextmanager
def _live_directory(grants, token, root, relative, expected):
    with grants.pinned_listing(relative, token) as (path, _):
        for ancestor in reversed(path.parents):
            if ancestor.is_relative_to(root):
                _check_metadata(ancestor, True)
        identity = _check_metadata(path, True)[0]
        if not expected or identity != expected or identity == "0":
            raise ValueError("stale_target")
        yield path


def _directory_stamp(path):
    info = path.stat(follow_symlinks=False)
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _observed_folder(grants, token, root, folder, deadline):
    # Use a single pinned parent for a batch of ordinary metadata opens.
    # Source sizes select candidate branches only; every numeric contribution
    # comes from a currently accessible file of the expected identity.
    members = {name: (fid, directory, size) for name, fid, directory, size in folder.members}
    complete = folder.complete
    changed = False
    with _live_directory(grants, token, root, folder.path, folder.fid) as path:
        stamp = _directory_stamp(path)
        if complete:
            observed = set()
            with os.scandir(path) as listing:
                for entry in listing:
                    if time.monotonic() >= deadline:
                        complete = False
                        break
                    row = members.get(entry.name)
                    if (row is None or entry.name in observed or entry.is_symlink()
                            or entry.is_dir(follow_symlinks=False) != row[1]):
                        complete = False
                        changed = True
                        break
                    observed.add(entry.name)
            if complete and len(observed) != len(members):
                changed = True
                complete = False
    return stamp, complete, changed


def _live_branches(grants, token, root, evidence, deadline, timing):
    results = []
    changed = False
    for n, branch in enumerate(evidence):
        now = time.monotonic()
        if now >= deadline:
            break
        # Leave time for another independent tree and for its final access
        # checks. A large first folder cannot consume the whole report budget.
        stop = now + (deadline - now) / (len(evidence) - n)
        read_until = now + (stop - now) * 0.35
        observed = []
        for folder in branch.folders[:16]:
            if time.monotonic() >= read_until:
                break
            try:
                stamp, complete, stale = _observed_folder(
                    grants, token, root, folder, read_until)
            except (OSError, ValueError):
                changed = True
                continue
            changed |= stale
            observed.append((folder, stamp, complete))
        verified = {}
        required = {}
        total = count = 0
        complete = True
        for folder, stamp, whole in observed:
            if time.monotonic() >= stop:
                complete = False
                break
            try:
                # An earlier open handle can survive changed ACLs. Recheck the
                # ordinary LIST chain at publication before counting this folder.
                with _live_directory(grants, token, root, folder.path, folder.fid) as path:
                    sizes = []
                    children = {}
                    for name, expected, directory, previous in folder.members:
                        if time.monotonic() >= stop:
                            whole = False
                            break
                        relative = os.path.join(folder.path, name)
                        try:
                            child = grants.path(relative, token)
                            if directory:
                                children[relative] = expected
                                continue
                            fid, size = _check_metadata(child, False)
                            if not fid or fid == "0" or fid != expected:
                                raise ValueError("stale_target")
                        except (OSError, ValueError):
                            changed = True
                            whole = False
                            continue
                        changed |= size != previous
                        sizes.append(size)
                    if _directory_stamp(path) != stamp:
                        changed = True
                        continue
            except (OSError, ValueError):
                changed = True
                continue
            start = time.perf_counter()
            total += sum(sizes)
            count += len(sizes)
            verified[folder.path] = folder.fid
            required.update(children)
            complete &= whole
            timing["aggregate_seconds"] += time.perf_counter() - start
        # Every directory in the actual namespace must have had its membership
        # enumerated to EOF, and the exact child identity must form one tree.
        complete &= (branch.path in verified and len(verified) == len(required) + 1
                     and all(verified.get(path) == fid for path, fid in required.items()))
        if count or complete:
            results.append(dict(path=branch.path, logical_bytes=total, file_count=count,
                                coverage="complete" if complete else "verified_subtotal"))
    start = time.perf_counter()
    results.sort(key=lambda row: (-row["logical_bytes"], row["path"]))
    timing["aggregate_seconds"] += time.perf_counter() - start
    return results, changed


def redact_unreadable_paths(grants, token, result, accelerated=(), *, verified_hints=None,
                            folder_hints=(), verified_folder_hints=None, timing=None, deadline=None, live_evidence=()):
    """Withhold cached names that are no longer visible under the selected scope."""
    root, _ = grants.current(token)
    checked = {}
    if deadline is None:
        deadline = time.monotonic() + 0.2
    if timing is None:
        timing = {}
    timing["aggregate_seconds"] = 0.0
    candidates = result.pop("_candidates", [])
    indexed_folders = result.pop("_folder_candidates", [])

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
        sample_deadline = deadline - (0.14 if live_evidence else 0.08) if (
            indexed_folders or folder_hints or live_evidence) else deadline
        observations = []
        for relative, group, cached, hint in _sample_page(candidates, accelerated):
            if time.monotonic() >= sample_deadline and (relative, False) not in checked:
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
            observations.append((relative, group, size))
        if observations:
            started = time.perf_counter()
            groups = Counter()
            files = []
            for relative, group, size in observations:
                groups[group] += size
                files.append(dict(path=relative, bytes=size))
            result["preliminary"] = dict(
                coverage="verified_sample", verified_files=len(files), logical_bytes=sum(groups.values()),
                files=sorted(files, key=lambda item: (-item["bytes"], item["path"]))[:10],
                folders=[dict(path=path, bytes=size) for path, size in sorted(groups.items(), key=lambda item: (-item[1], item[0]))],
            )
            timing["aggregate_seconds"] += time.perf_counter() - started

        if live_evidence:
            until = deadline - 0.025 if indexed_folders or folder_hints else deadline
            branches, changed = _live_branches(grants, token, root, live_evidence, until, timing)
            if branches:
                result["live_folders"] = branches
            hide_totals |= changed

        folders, changed = _verified_directories(grants, token, root, indexed_folders, folder_hints,
                                                deadline, timing, verified_folder_hints)
        if folders:
            result["verified_folders"] = folders
        hide_totals |= changed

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
