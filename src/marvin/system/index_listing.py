"""Apply a bounded, complete ordinary-token listing to an existing USN work item."""

import json
import os
from pathlib import Path
import time

from . import index_store as store
from . import ntfs_journal as usn
from .file_scope import filesystem_errors, temp_provider_directory, volume_guid
from .index_visibility import _check_metadata


def _continuous(scope, token, root, journal, position, cut):
    """The entire interval from the durable cursor through the proof must still exist."""
    guid = scope.volumes.get(token)
    if not guid or volume_guid(root) != guid:
        return False
    with filesystem_errors(), usn.root_handle(root) as handle:
        active, floor, end = usn.bounds(handle)
    return str(active) == journal and floor <= position <= cut <= end and volume_guid(root) == guid


def _covered_rows(db, token, folder, rows, allow_existing):
    # A full EOF listing cannot erase or replace an old identity through this path.
    # The regular worker reconciles removals, replacements, hardlinks and subtrees.
    old = db.execute(
        """SELECT path,fid,directory,bytes,allocated,modified,created,category,temp
           FROM nodes INDEXED BY children WHERE scope=? AND parent=? LIMIT 65""",
        (token, folder),
    )
    expected = {os.path.join(folder, row[0]): row[1:] for row in rows}
    for previous in old:
        if not allow_existing or expected.get(previous[0]) != tuple(previous)[1:]:
            return False
    fids = json.dumps([row[1] for row in rows])
    return db.execute(
        """SELECT 1 FROM nodes INDEXED BY identity WHERE scope=?
           AND fid IN (SELECT value FROM json_each(?)) AND parent<>? LIMIT 1""",
        (token, fids, folder),
    ).fetchone() is None


def _conflicting_work(db, token, folder):
    if db.execute("SELECT 1 FROM sweeps WHERE scope=? LIMIT 1", (token,)).fetchone():
        return True
    # The range covers descendants at a component boundary and uses the scope/path key.
    start = folder + os.sep
    end = folder + chr(ord(os.sep) + 1)
    for table in ("pending", "inaccessible"):
        if db.execute(
            f"SELECT 1 FROM {table} WHERE scope=? AND path>=? AND path<? LIMIT 1",
            (token, start, end),
        ).fetchone():
            return True
    ancestors = [str(path) for path in (Path(folder), *Path(folder).parents)]
    return bool(db.execute(
        "SELECT 1 FROM inaccessible WHERE scope=? AND path IN (SELECT value FROM json_each(?)) LIMIT 1",
        (token, json.dumps(ancestors)),
    ).fetchone())


def _live_rows(scope, token, root, directory, fid, children):
    if _check_metadata(directory, True)[0] != fid or temp_provider_directory(directory):
        return None
    for ancestor in directory.parents:
        if ancestor.is_relative_to(root):
            _check_metadata(ancestor, True)
    rows = []
    names = set()
    identities = set()
    for name, child_id, size, allocated, modified, created in children:
        if (not name or name.casefold() in names or "/" in name or "\\" in name
                or child_id in identities or allocated is None):
            return None
        relative = str((directory / name).relative_to(root))
        path = scope.path(relative, token)
        if _check_metadata(path, False, simple_file=True) != (child_id, size):
            return None
        stem, dot, ext = name.rpartition(".")
        category = store.BY_EXT.get(ext.casefold(), "Прочее") if stem and dot else "Прочее"
        rows.append((name, child_id, False, size, allocated, modified, created, category, False))
        names.add(name.casefold())
        identities.add(child_id)
    return rows


def apply_listing_hint(index, db, token, epoch, folder, proof, historical=False):
    """Return false without writes on any unsupported, expired or ambiguous proof."""
    launch, baseline, fid, children, journal, before, _after = proof
    if (folder == "." or not journal or journal != launch or before is None
            or not 1 <= len(children) <= 64 or token in index.readers):
        return False
    row = db.execute(
        """SELECT n.fid,p.rowid,p.serial,p.deep,r.position FROM pending p
           JOIN roots r ON r.scope=p.scope JOIN nodes n ON n.scope=p.scope AND n.path=p.path
           WHERE p.scope=? AND p.path=? AND n.directory=1 AND r.paused=0
             AND r.mechanism='usn' AND r.journal=?""",
        (token, folder, journal),
    ).fetchone()
    if row is None or row[0] != fid or row[4] is None or row[4] > before:
        return False
    if baseline is not None:
        if tuple(row)[:4] != baseline:
            return False
    elif row[2] != 1:
        return False
    if _conflicting_work(db, token, folder):
        return False
    started = time.perf_counter_ns()
    root, _ = index.scope.current(token)
    # Pin the real directory/current grant. The supplied facts came from the
    # originating token's complete listing; recheck each leaf's current access.
    writing = False
    try:
        with index.scope.pinned_listing(folder, token) as (directory, _):
            if not _continuous(index.scope, token, root, journal, row[4], before):
                return False
            rows = _live_rows(index.scope, token, root, directory, fid, children)
            if rows is None or not _covered_rows(db, token, folder, rows, baseline is not None):
                return False
            with index.lock:
                index.permit(token, epoch)
                if any(command[0] == token for command in index.commands):
                    return False
                writing = True
                elapsed = time.perf_counter_ns() - started
                store.update(db, token, folder, rows, store.next_generation(db, token),
                             row[3], historical, complete_directory=True, enumerate_ns=elapsed)
                store.finish_directory(db, token, folder, row[2])
                db.execute("UPDATE roots SET state='indexing',stage='enumerate',error=NULL WHERE scope=?",
                           (token,))
    except (OSError, ValueError):
        if writing:
            raise  # service() rolls back even if releasing a pinned handle failed.
        # Revocation must reach service() so the outer transaction rolls back.
        index.permit(token, epoch)
        return False
    return True
