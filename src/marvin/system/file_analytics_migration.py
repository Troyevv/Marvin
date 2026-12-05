"""Retire the published file index without replacing a staged database inode.

Only numeric legacy observations move to System. Import commits before the old
tree is dropped, so a crash between databases safely replays the same import.
The updater keeps its donor/rollback profile and existing backups untouched.
"""

from contextlib import closing
import math
from pathlib import Path
import stat
import time

import pysqlite3 as sql

from . import volume_history


INDEX_DATABASE = ("file-index", 1297500473, 3)
_RETIRED = "retired_file_analytics"
_TABLES = frozenset({"roots", "nodes", "pending", "objects", "totals", "folders", "growth", "trend",
                     "space", "latest", "sweeps", "inaccessible", "index_sample_proofs"})
_REQUIRED = frozenset({"roots", "nodes", "pending", "objects", "totals", "folders", "growth", "trend", "space"})
_COLUMNS = {
    "roots": {"scope", "mechanism", "state", "journal", "position"},
    "nodes": {"scope", "path", "parent", "fid", "directory", "bytes", "allocated", "modified", "created", "category", "temp", "seen"},
    "pending": {"scope", "path", "serial", "deep"},
    "objects": {"scope", "fid", "links", "allocated"},
    "totals": {"scope", "category", "bytes", "count"},
    "folders": {"scope", "path", "bytes"},
    "growth": {"scope", "hour", "path", "delta"},
    "trend": {"scope", "hour", "used", "free"},
    "space": {"scope", "bytes", "unknown"},
    "latest": {"scope", "observed", "used", "free"},
}
_FIELDS = ("scope", "kind", "period", "observed_at", "interval_start", "interval_end", "capacity", "used",
           "free", "logical_bytes", "logical_delta", "quality")
FILE_ANALYTICS_MIGRATION = (*volume_history.SCHEMA,
    """CREATE TABLE legacy_file_space_history(
        scope TEXT NOT NULL, kind TEXT NOT NULL, period REAL NOT NULL,
        observed_at REAL, interval_start REAL, interval_end REAL,
        capacity INTEGER, used INTEGER, free INTEGER, logical_bytes INTEGER,
        logical_delta INTEGER, quality TEXT NOT NULL,
        PRIMARY KEY(scope,kind,period)) WITHOUT ROWID""",
    "DROP TABLE IF EXISTS file_entries",
    "DROP TABLE IF EXISTS file_scans",
    "DROP TABLE IF EXISTS file_scan_progress",
)


def _ordinary(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
        raise ValueError("file_index_is_not_an_independent_regular_file")
    return info.st_dev, info.st_ino


def inspect_index_database(db):
    """Read-only validation, also used before the updater copies an auxiliary DB."""
    identity = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = {row[0] for row in db.execute("""SELECT name FROM sqlite_master
        WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'""")}
    if identity != INDEX_DATABASE[1] or version not in (1, 2, 3):
        raise ValueError("incompatible_file_index")
    if version == 3:
        if tables != {_RETIRED}:
            raise ValueError("incompatible_file_index_retirement")
        rows = db.execute("SELECT id,source_version,aggregate_rows FROM retired_file_analytics").fetchall()
        if len(rows) != 1 or rows[0][0] != 1 or rows[0][1] not in (1, 2) or rows[0][2] < 0:
            raise ValueError("incompatible_file_index_retirement")
    elif not _REQUIRED <= tables <= _TABLES:
        raise ValueError("incompatible_file_index_layout")
    else:
        for table, columns in _COLUMNS.items():
            if table in tables and not columns <= {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}:
                raise ValueError("incompatible_file_index_layout")
    return version


def preflight_legacy_index(profile):
    """Call before opening/migrating stores, under the existing profile lock."""
    path = Path(profile) / "file-index.sqlite"
    if not path.exists() and not path.is_symlink():
        return None
    _ordinary(path)
    with closing(sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        return inspect_index_database(db)


def _number(value, *, signed=False, optional=False):
    if value is None and optional:
        return None
    if type(value) is not int or not (-volume_history.MAX_INTEGER - 1 if signed else 0) <= value <= volume_history.MAX_INTEGER:
        raise ValueError("invalid_legacy_numeric_history")
    return value


def _scope(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or any(ord(ch) < 32 or ch in "/\\" for ch in value):
        raise ValueError("invalid_legacy_history_scope")
    return value


def _observed(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value < 1 << 53:
        raise ValueError("invalid_legacy_history_time")
    return value


def _legacy_rows(source):
    # used was SUM(logical bytes on names), not OS used space. Neither it nor free
    # supplies a volume capacity. Hour buckets do not contain an observation time.
    for scope, hour, logical, free in source.execute("SELECT scope,hour,used,free FROM trend"):
        _number(hour)
        if hour > ((1 << 53) - 3600) // 3600:
            raise ValueError("invalid_legacy_history_time")
        yield (_scope(scope), "trend", hour, None, hour * 3600, (hour + 1) * 3600, None, None,
               _number(free, optional=True), _number(logical), None, "legacy_scope_logical_unverified")
    if source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='latest'").fetchone():
        for scope, observed, logical, free in source.execute("SELECT scope,observed,used,free FROM latest"):
            yield (_scope(scope), "latest", _observed(observed), observed, None, None, None, None,
                   _number(free, optional=True), _number(logical), None, "legacy_scope_logical_unverified")
    # Each legacy change was written for every ancestor. Only top-level branches
    # are disjoint. Direct-root files never had a growth row; do not invent them.
    for scope, hour, delta in source.execute("""SELECT scope,hour,sum(delta) FROM growth
        WHERE path<>'.' AND instr(path,'/')=0 AND instr(path,char(92))=0 GROUP BY scope,hour"""):
        _number(hour)
        if hour > ((1 << 53) - 3600) // 3600:
            raise ValueError("invalid_legacy_history_time")
        yield (_scope(scope), "growth", hour, None, hour * 3600, (hour + 1) * 3600, None, None,
               None, None, _number(delta, signed=True), "legacy_top_level_delta_excludes_root_files_unverified")


def _import_history(db, source):
    # The System schema migration must already have installed the compact table.
    db.execute("BEGIN IMMEDIATE")
    count = 0
    for row in _legacy_rows(source):
        db.execute("INSERT OR IGNORE INTO legacy_file_space_history VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", row)
        saved = db.execute("SELECT * FROM legacy_file_space_history WHERE scope=? AND kind=? AND period=?", row[:3]).fetchone()
        if tuple(saved) != row:
            raise ValueError("conflicting_legacy_numeric_history")
        count += 1
    return count


def _retire_connection(db, version, count):
    for table in sorted(_TABLES):
        db.execute(f'DROP TABLE IF EXISTS "{table}"')
    db.execute("""CREATE TABLE retired_file_analytics(
        id INTEGER PRIMARY KEY CHECK(id=1),source_version INTEGER NOT NULL,
        aggregate_rows INTEGER NOT NULL,retired_at REAL NOT NULL)""")
    db.execute("INSERT INTO retired_file_analytics VALUES(1,?,?,?)", (version, count, time.time()))
    db.execute(f"PRAGMA user_version={INDEX_DATABASE[2]}")


def retire_legacy_index(system_store, profile):
    """Stop old workers first. Import then retire in place; never create a backup.

    The caller holds the profile lifetime/update lock and runs this outside the UI
    thread. An exception preserves the source transaction for an idempotent retry.
    """
    profile = Path(profile)
    path = profile / "file-index.sqlite"
    if system_store.path.resolve() != (profile / "system.sqlite").resolve():
        raise ValueError("file_index_history_destination_mismatch")
    if not path.exists() and not path.is_symlink():
        return None
    identity = _ordinary(path)
    with closing(sql.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)) as source:
        version = inspect_index_database(source)
        if version == 3:
            return dict(state="retired", imported=0)
        source.execute("PRAGMA synchronous=FULL")
        with source:
            source.execute("BEGIN IMMEDIATE")
            count = system_store.run(_import_history, source)
            _retire_connection(source, version, count)
    if _ordinary(path) != identity:
        raise ValueError("file_index_identity_changed")
    return dict(state="retired", imported=count)


def cleanup_retired_index(profile):
    """Only after updater commit (or ordinary startup), with the profile lock held.

    Staging and the update probe must retain this inode for the previous updater.
    This deletes only the recognized tombstone at the active profile's root; it
    never visits donor profiles, backups or unknown/newer database versions.
    """
    path = Path(profile) / "file-index.sqlite"
    if not path.exists() and not path.is_symlink():
        return False
    identity = _ordinary(path)
    with closing(sql.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)) as db:
        if inspect_index_database(db) != 3:
            return False
        try:
            if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                return False
            # SQLite removes its own known sidecars after obtaining the lock.
            # Do not unlink guessed suffixes while another connection lives.
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                return False
        except sql.OperationalError:
            # A busy/locked tombstone can wait for the next committed startup.
            return False
    if _ordinary(path) != identity:
        raise ValueError("file_index_identity_changed")
    try:
        path.unlink()
    except PermissionError:
        return False
    return True


def legacy_samples(db, scope, *, limit=volume_history.MAX_POINTS):
    """Private historical values, without current visibility proof or disk totals."""
    scope = _scope(scope)
    if type(limit) is not int or not 1 <= limit <= volume_history.MAX_POINTS:
        raise ValueError("invalid_history_limit")
    rows = db.execute("""SELECT * FROM legacy_file_space_history WHERE scope=?
        ORDER BY coalesce(observed_at,interval_start) DESC,kind LIMIT ?""", (scope, limit))
    return [dict(zip(_FIELDS, row)) for row in rows]
