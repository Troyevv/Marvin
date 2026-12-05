"""Bounded metadata-only traversal. Report logical bytes per directory entry."""

from collections import Counter
import json
import os
from pathlib import Path
import stat
import pysqlite3 as sqlite3
from contextlib import closing
import time

from marvin.core.models import now
from .file_scope import file_info, is_link, temp_provider


def scan(scope, selection, start, authorize, progress, *, flush=None, timings=None):
    """Use a disk-backed traversal queue; publish bounded batches through the store owner."""
    root, _ = scope.current(selection)
    volume_identity = scope.identity_for(selection)
    pending_rows = []
    skipped = Counter()
    errors = []
    total = visited = folders = count = 0

    def skip(reason, target):
        skipped[reason] += 1
        if len(errors) < 32:
            errors.append({"path": target, "reason": reason})

    # An empty SQLite filename is a private temporary database removed on close.
    with closing(sqlite3.connect("")) as queue:
        queue.executescript(
            "CREATE TABLE dirs(path TEXT); CREATE TABLE seen(id TEXT PRIMARY KEY); "
            "CREATE TABLE groups(name TEXT PRIMARY KEY,bytes INTEGER NOT NULL)"
        )
        queue.execute("INSERT INTO dirs VALUES(?)", (start,))
        while row := queue.execute(
            "SELECT rowid,path FROM dirs ORDER BY rowid DESC LIMIT 1"
        ).fetchone():
            authorize()
            rel = row[1]
            queue.execute("DELETE FROM dirs WHERE rowid=?", (row[0],))
            try:
                pin_start = time.perf_counter() if timings is not None else 0
                with scope.pinned(
                    rel, selection, directory=True, inventory=True
                ) as folder:
                    if timings is not None:
                        timings["directories"] += 1
                        timings["pin_seconds"] += time.perf_counter() - pin_start
                    st = folder.stat()
                    key = f"{st.st_dev}:{st.st_ino}"
                    if not queue.execute(
                        "INSERT OR IGNORE INTO seen VALUES(?)", (key,)
                    ).rowcount:
                        skip("directory_cycle", rel)
                        continue
                    folders += 1
                    folder_bytes = 0
                    with os.scandir(folder) as listing:
                        for entry in listing:
                            visited += 1
                            if visited % 128 == 0:
                                authorize()
                                progress(visited)
                            item = Path(entry.path)
                            name = str(item.relative_to(root))
                            try:
                                protected = scope.blocked(item)
                                if protected and not scope.aggregate_only(item):
                                    skip("protected", name.split(os.sep)[0])
                                    continue
                                if timings is not None and visited % 128 == 0:
                                    sampled_at = time.perf_counter()
                                    try:
                                        info = item.lstat()
                                    finally:
                                        timings["metadata_samples"] += 1
                                        timings["sampled_metadata_seconds"] += time.perf_counter()-sampled_at
                                else:
                                    info = item.lstat()
                                if (
                                    os.name == "nt"
                                    and info.st_dev == 0
                                    and volume_identity[0] != 0
                                ):
                                    # Windows can fall back to FindFirstFile metadata on access denial.
                                    # Its missing volume serial does not identify a different volume.
                                    skip(
                                        "entry_unavailable",
                                        name
                                        if not protected
                                        else name.split(os.sep)[0],
                                    )
                                elif is_link(info) or info.st_dev != volume_identity[0]:
                                    skip(
                                        "link_or_volume",
                                        name if not protected else rel.split(os.sep)[0],
                                    )
                                elif stat.S_ISDIR(info.st_mode):
                                    queue.execute("INSERT INTO dirs VALUES(?)", (name,))
                                elif stat.S_ISREG(info.st_mode):
                                    folder_bytes += info.st_size
                                    if protected:
                                        continue
                                    provider = (
                                        temp_provider(item, info.st_mtime, time.time())
                                        if info.st_nlink == 1
                                        else None
                                    )
                                    pending_rows.append(
                                        (
                                            name,
                                            info.st_size,
                                            provider,
                                            file_info(item).model_dump_json()
                                            if provider
                                            else "",
                                        )
                                    )
                                    count += 1
                                    if flush and len(pending_rows) >= 512:
                                        flush(pending_rows)
                                        pending_rows.clear()
                                else:
                                    skip(
                                        "special_file",
                                        name
                                        if not protected
                                        else name.split(os.sep)[0],
                                    )
                            except (OSError, ValueError):
                                skip(
                                    "entry_unavailable",
                                    name if not protected else rel.split(os.sep)[0],
                                )
                    group = folder.relative_to(root / start).parts
                    queue.execute(
                        "INSERT INTO groups VALUES(?,?) ON CONFLICT(name) DO UPDATE SET bytes=bytes+excluded.bytes",
                        (group[0] if group else ".", folder_bytes),
                    )
                    total += folder_bytes
            except (OSError, ValueError):
                authorize()
                skip(
                    "directory_unavailable",
                    rel.split(os.sep)[0] if scope.blocked(root / rel) else rel,
                )
        groups = dict(
            queue.execute(
                "SELECT name,bytes FROM groups ORDER BY bytes DESC,name LIMIT 32"
            )
        )
    authorize()
    if flush and pending_rows:
        flush(pending_rows)
        pending_rows.clear()
    return dict(
        directory=start,
        entries=count,
        directories=folders,
        logical_bytes=total,
        observed_entries=visited,
        size_model="logical_per_entry",
        skipped=dict(skipped),
        examples=errors,
        partial=bool(skipped),
        groups=groups,
    ), pending_rows


def save_scan(db, identifier, selection, summary, entries, authorize):
    authorize()
    db.execute(
        "INSERT INTO file_scans(id,selection,summary) VALUES(?,?,?)",
        (identifier, selection, json.dumps(dict(summary, published_at=now()))),
    )
    db.executemany(
        "INSERT INTO file_entries VALUES(?,?,?,?,?)",
        ((identifier, *entry) for entry in entries),
    )
    db.execute(
        "DELETE FROM file_entries WHERE scan IN (SELECT id FROM file_scans ORDER BY rowid DESC LIMIT -1 OFFSET 4)"
    )
    db.execute(
        "DELETE FROM file_scans WHERE rowid NOT IN (SELECT rowid FROM file_scans ORDER BY rowid DESC LIMIT 4)"
    )
    authorize()


def page(db, scan_id, selection, name, minimum, candidates, offset, limit):
    scan = db.execute(
        "SELECT summary FROM file_scans WHERE id=? AND selection=?",
        (scan_id, selection),
    ).fetchone()
    if not scan:
        raise ValueError("source_unavailable")
    db.create_function("file_casefold", 1, str.casefold, deterministic=True)
    rows = db.execute(
        """SELECT path,bytes,provider FROM file_entries WHERE scan=? AND bytes>=?
        AND instr(file_casefold(path),?)>0 AND (?=0 OR provider IS NOT NULL)
        ORDER BY bytes DESC,path LIMIT ? OFFSET ?""",
        (scan_id, minimum, name.casefold(), candidates, limit + 1, offset),
    ).fetchall()
    summary = json.loads(scan[0])
    summary.pop("published_at", None)  # Local publication metadata; the public scan contract is unchanged.
    return dict(
        summary=summary,
        items=[
            dict(
                path=r[0],
                bytes=r[1],
                provider=r[2],
                reason="temporary_file_older_than_7_days" if r[2] else None,
                method="delete" if r[2] else None,
            )
            for r in rows[:limit]
        ],
        next_offset=offset + limit if len(rows) > limit else None,
    )
