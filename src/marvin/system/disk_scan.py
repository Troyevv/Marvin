"""Bounded metadata-only traversal. Report logical bytes per directory entry."""

from collections import Counter
import json
import os
from pathlib import Path
import stat
import time

from .file_scope import file_info, is_link, stamp, temp_provider


def scan(
    scope, selection, start, authorize, progress, *, max_entries=50000, seconds=120
):
    dirs = [start]
    entries = []
    skipped = Counter()
    groups = Counter()
    errors = []
    seen = set()
    total = visited = folders = 0
    deadline = time.monotonic() + seconds

    def skip(reason, target):
        skipped[reason] += 1
        if len(errors) < 32:
            errors.append({"path": target, "reason": reason})

    while dirs:
        authorize()
        rel = dirs.pop()
        try:
            with scope.pinned(rel, selection, directory=True) as folder:
                st = folder.stat()
                key = (st.st_dev, st.st_ino)
                if key in seen:
                    skip("directory_cycle", rel)
                    continue
                seen.add(key)
                folders += 1
                with os.scandir(folder) as listing:
                    for entry in listing:
                        visited += 1
                        if visited % 128 == 0:
                            authorize()
                            progress(visited)
                        if visited > max_entries or time.monotonic() >= deadline:
                            skip("scan_limit", rel)
                            dirs.clear()
                            break
                        item = Path(entry.path)
                        name = str(item.relative_to(scope.root))
                        try:
                            if scope.blocked(item):
                                skip("protected", name)
                                continue
                            info = item.lstat()
                            if is_link(info) or info.st_dev != scope.identity[0]:
                                skip("link_or_volume", name)
                            elif stat.S_ISDIR(info.st_mode):
                                dirs.append(name)
                            elif stat.S_ISREG(info.st_mode):
                                candidate = (
                                    temp_provider(item, info.st_mtime, time.time())
                                    if info.st_nlink == 1
                                    else None
                                )
                                group = item.relative_to(scope.root / start).parts
                                groups[group[0] if len(group) > 1 else "."] += (
                                    info.st_size
                                )
                                total += info.st_size
                                entries.append(
                                    (
                                        name,
                                        info.st_size,
                                        candidate,
                                        (
                                            file_info(item)
                                            if candidate
                                            else stamp(info)
                                        ).model_dump_json(),
                                    )
                                )
                            else:
                                skip("special_file", name)
                        except OSError:
                            skip("entry_unavailable", name)
        except (OSError, ValueError):
            skip("directory_unavailable", rel)
    authorize()
    return dict(
        directory=start,
        entries=len(entries),
        directories=folders,
        logical_bytes=total,
        observed_entries=visited,
        size_model="logical_per_entry",
        skipped=dict(skipped),
        examples=errors,
        partial=bool(skipped),
        groups=dict(groups.most_common(32)),
    ), entries


def save_scan(db, identifier, selection, summary, entries, authorize):
    authorize()
    db.execute(
        "INSERT INTO file_scans(id,selection,summary) VALUES(?,?,?)",
        (identifier, selection, json.dumps(summary)),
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
    return dict(
        summary=json.loads(scan[0]),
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
