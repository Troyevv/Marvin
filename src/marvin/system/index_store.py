"""Disposable, bounded index database. Actions never consume these rows as approvals."""

import json
import os
from collections import Counter
from pathlib import Path
import shutil
import time

import pysqlite3 as sql

from . import index_work
from .descriptor import INDEX_DATABASE

SCHEMA = """
CREATE TABLE roots(scope TEXT PRIMARY KEY, mechanism TEXT NOT NULL, state TEXT NOT NULL,
    journal TEXT, position INTEGER, updated REAL, processed INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
    paused INTEGER DEFAULT 0, error TEXT);
CREATE TABLE nodes(scope TEXT,path TEXT,parent TEXT,fid TEXT,directory INTEGER,bytes INTEGER,allocated INTEGER,
    modified INTEGER,created INTEGER,category TEXT,temp INTEGER,seen INTEGER,
    PRIMARY KEY(scope,path)) WITHOUT ROWID;
CREATE INDEX children ON nodes(scope,parent);
CREATE INDEX identity ON nodes(scope,fid);
CREATE INDEX largest ON nodes(scope,directory,bytes DESC);
CREATE TABLE pending(scope TEXT,path TEXT,serial INTEGER NOT NULL DEFAULT 1,deep INTEGER DEFAULT 0,PRIMARY KEY(scope,path));
CREATE TABLE objects(scope TEXT,fid TEXT,links INTEGER,allocated INTEGER,PRIMARY KEY(scope,fid)) WITHOUT ROWID;
CREATE TABLE totals(scope TEXT,category TEXT,bytes INTEGER,count INTEGER,PRIMARY KEY(scope,category)) WITHOUT ROWID;
CREATE TABLE folders(scope TEXT,path TEXT,bytes INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID;
CREATE INDEX largest_folder ON folders(scope,bytes DESC);
CREATE TABLE growth(scope TEXT,hour INTEGER,path TEXT,delta INTEGER,PRIMARY KEY(scope,hour,path)) WITHOUT ROWID;
CREATE TABLE trend(scope TEXT,hour INTEGER,used INTEGER,free INTEGER,PRIMARY KEY(scope,hour)) WITHOUT ROWID;
CREATE TABLE space(scope TEXT PRIMARY KEY,bytes INTEGER,unknown INTEGER);
CREATE TRIGGER first_link AFTER INSERT ON objects BEGIN
 INSERT INTO space VALUES(new.scope,coalesce(new.allocated,0),new.allocated IS NULL)
 ON CONFLICT(scope) DO UPDATE SET bytes=bytes+excluded.bytes,unknown=unknown+excluded.unknown;
END;
CREATE TRIGGER resize AFTER UPDATE OF allocated ON objects BEGIN
 UPDATE space SET bytes=bytes+coalesce(new.allocated,0)-coalesce(old.allocated,0),
 unknown=unknown+(new.allocated IS NULL)-(old.allocated IS NULL) WHERE scope=new.scope;
END;
CREATE TRIGGER last_link AFTER DELETE ON objects BEGIN
 UPDATE space SET bytes=bytes-coalesce(old.allocated,0),unknown=unknown-(old.allocated IS NULL) WHERE scope=old.scope;
END;
CREATE TRIGGER add_file AFTER INSERT ON nodes WHEN new.directory=0 BEGIN
 INSERT INTO objects VALUES(new.scope,new.fid,1,new.allocated)
 ON CONFLICT(scope,fid) DO UPDATE SET links=links+1,allocated=excluded.allocated;
 INSERT INTO totals VALUES(new.scope,new.category,new.bytes,1)
 ON CONFLICT(scope,category) DO UPDATE SET bytes=bytes+new.bytes,count=count+1;
END;
CREATE TRIGGER remove_file AFTER DELETE ON nodes WHEN old.directory=0 BEGIN
 UPDATE objects SET links=links-1 WHERE scope=old.scope AND fid=old.fid;
 DELETE FROM objects WHERE scope=old.scope AND fid=old.fid AND links=0;
 UPDATE totals SET bytes=bytes-old.bytes,count=count-1 WHERE scope=old.scope AND category=old.category;
 DELETE FROM totals WHERE scope=old.scope AND category=old.category AND count=0;
END;
"""
CATEGORIES = {
    "Изображения": "jpg jpeg png gif webp tif bmp heic svg raw",
    "Видео": "mp4 mov mkv avi webm m4v",
    "Аудио": "mp3 wav flac ogg aac m4a",
    "Архивы": "zip 7z rar gz tar bz2 iso",
    "Документы": "doc docx odt pdf txt md xls xlsx ods csv ppt pptx",
    "Приложения": "exe msi dll sys appx msix",
}
BY_EXT = {ext: group for group, values in CATEGORIES.items() for ext in values.split()}


# All granted scopes share one writer on the profile volume.
MAX_INDEX_BYTES = 8 * 1024**3
PROFILE_RESERVE_BYTES = 2 * 1024**3


def refresh_budget(db, path):
    """Limit growth of the main DB. Existing pages and committed data are never truncated."""
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    try:
        free = shutil.disk_usage(Path(path).parent).free
    except OSError:
        free = 0
    # Leave room above the reserve for WAL, concurrent writes and the other profile DBs.
    extra_pages = max(0, free - PROFILE_RESERVE_BYTES) // (2 * page_size)
    limit = max(pages, min(MAX_INDEX_BYTES // page_size, pages + extra_pages))
    db.execute(f"PRAGMA max_page_count={max(1, limit)}")


def open_index(path, *, migration_backup=True):
    db = sql.connect(path, timeout=1)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        ident = db.execute("PRAGMA application_id").fetchone()[0]
        if (ident, version) == (0, 0) and not db.execute(
            "SELECT 1 FROM sqlite_master LIMIT 1"
        ).fetchone():
            db.executescript(
                "BEGIN;"
                + SCHEMA
                + f"PRAGMA application_id={INDEX_DATABASE[1]}; PRAGMA user_version={INDEX_DATABASE[2]}; COMMIT;"
            )
        elif ident == INDEX_DATABASE[1] and version == 1:
            if migration_backup:
                from marvin.core.storage import snapshot

                location = Path(path)
                snapshot(db, location.parent / "backups" / "before-v1" / location.name)
        elif (ident, version) != INDEX_DATABASE[1:]:
            raise ValueError("incompatible_file_index")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        refresh_budget(db, path)
        db.execute("PRAGMA journal_size_limit=8388608")
        # One writer shares this budget across all granted volumes. Large identity and
        # hard-link trees otherwise reread cold index pages in every metadata batch.
        db.execute("PRAGMA cache_size=-16384")
        # Connection-local windows are discarded on restart or any gap in observation.
        db.execute(
            "CREATE TEMP TABLE live_growth(scope TEXT,path TEXT,bytes INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID"
        )
        db.execute("CREATE TEMP TABLE live_witnesses(scope TEXT PRIMARY KEY,items TEXT) WITHOUT ROWID")
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE INDEX IF NOT EXISTS temporary_files ON nodes(scope,bytes DESC) WHERE temp=1"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS latest(scope TEXT PRIMARY KEY, observed REAL, used INTEGER, free INTEGER) WITHOUT ROWID"
            )
            # A rowid FIFO prevents frequently changed early names from starving a
            # restored queue. A scope-only index also orders its entries by rowid.
            db.execute("CREATE INDEX IF NOT EXISTS pending_fifo ON pending(scope)")
            if "deep_serial" not in {r[1] for r in db.execute("PRAGMA table_info(pending)")}:
                db.execute("ALTER TABLE pending ADD COLUMN deep_serial INTEGER NOT NULL DEFAULT 0")
            columns = {row[1] for row in db.execute("PRAGMA table_info(roots)")}
            if "directory_count" not in columns:
                db.execute(
                    "ALTER TABLE roots ADD COLUMN directory_count INTEGER NOT NULL DEFAULT 0"
                )
                db.execute("""UPDATE roots SET directory_count=(
                    SELECT count(*) FROM nodes WHERE scope=roots.scope AND directory=1)""")
            for name, definition in (
                ("stage", "TEXT"),
                ("reason", "TEXT"),
                ("system_code", "INTEGER"),
                ("entries_per_second", "REAL"),
                ("generation", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE roots ADD COLUMN {name} {definition}")
            # The cursor and the aggregate deltas advance in the same transaction.
            # Filesystem names are opaque here, never LIKE patterns or subtree prefixes.
            db.execute("""CREATE TABLE IF NOT EXISTS sweeps(
                scope TEXT, path TEXT, generation INTEGER, history TEXT, cursor TEXT NOT NULL,
                PRIMARY KEY(scope,path)) WITHOUT ROWID""")
            db.execute("""CREATE TABLE IF NOT EXISTS inaccessible(
                scope TEXT, path TEXT, PRIMARY KEY(scope,path)) WITHOUT ROWID""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS count_directory AFTER INSERT ON nodes
                          WHEN new.directory=1 BEGIN
                          UPDATE roots SET directory_count=directory_count+1 WHERE scope=new.scope; END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS forget_directory AFTER DELETE ON nodes
                          WHEN old.directory=1 BEGIN
                          UPDATE roots SET directory_count=directory_count-1 WHERE scope=old.scope; END""")
            if version == 1:
                # V1 atomically removed the indexed children of every directory it
                # could not list. With a retained journal, verify those candidates
                # and the root. Keep the existing queue and any explicit deep walk.
                db.execute("""INSERT INTO pending(scope,path,deep)
                    SELECT scope,'.',CASE WHEN mechanism='usn' AND journal IS NOT NULL
                        AND position>=0 THEN 0 ELSE 1 END FROM roots WHERE skipped>0
                    ON CONFLICT(scope,path) DO UPDATE SET deep=excluded.deep
                    WHERE excluded.deep>pending.deep""")
                db.execute("""INSERT OR IGNORE INTO pending(scope,path,deep)
                    SELECT r.scope,n.path,0 FROM roots r CROSS JOIN nodes n INDEXED BY largest
                    WHERE r.skipped>0 AND r.mechanism='usn' AND r.journal IS NOT NULL
                      AND r.position>=0 AND n.scope=r.scope AND n.directory=1
                      AND NOT EXISTS(SELECT 1 FROM nodes child INDEXED BY children
                        WHERE child.scope=n.scope AND child.parent=n.path)""")
                db.execute("""UPDATE roots SET state='indexing',stage='enumerate'
                    WHERE state IN ('building','checking','reconciling')""")
                db.execute("""UPDATE roots SET state=CASE WHEN paused=1 THEN state ELSE 'indexing' END,
                    stage='reconcile',updated=NULL WHERE skipped>0""")
                db.execute("""UPDATE roots SET state='paused',stage='idle',
                    reason=CASE WHEN state='cancel' THEN 'manual_cancel' ELSE 'manual_pause' END,
                    error=NULL WHERE paused=1""")
                db.execute(f"PRAGMA user_version={INDEX_DATABASE[2]}")
            db.execute("""CREATE TABLE IF NOT EXISTS index_sample_proofs(
                scope TEXT, kind TEXT, hour INTEGER, items TEXT, PRIMARY KEY(scope,kind,hour)) WITHOUT ROWID""")
            # Certificates survive a downgrade only if the old writer preserves
            # their source members and sample. Pure insertions are detected by
            # the saved count and writer checkpoint, without a per-insert trigger.
            for suffix, action in (("delete", "DELETE"), ("identity", "UPDATE OF scope,path,fid,created,directory")):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS invalidate_sample_{suffix} AFTER {action} ON nodes
                    BEGIN DELETE FROM index_sample_proofs WHERE scope=old.scope AND kind='members' AND hour=0; END""")
            for kind in ("latest", "trend"):
                hour = "new.hour" if kind == "trend" else "0"
                for action in ("INSERT", "UPDATE"):
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS invalidate_{kind}_{action} AFTER {action} ON {kind}
                        BEGIN DELETE FROM index_sample_proofs
                        WHERE scope=new.scope AND kind='{kind}' AND hour={hour}; END""")
            if "work_since" not in columns:
                index_work.install(db)
        db.row_factory = sql.Row
        return db
    except BaseException:
        db.close()
        raise


def changed_nodes(db, scope, file_ids):
    # A path is unique within a scope. DISTINCT can make SQLite scan the entire
    # primary key to avoid a sort even when a journal page names a single file.
    return db.execute(
        """SELECT parent,path,directory FROM nodes INDEXED BY identity
           WHERE scope=? AND fid IN (SELECT value FROM json_each(?))""",
        (scope, json.dumps(list(file_ids))),
    )


# serial identifies notifications after enumeration started. deep_serial records
# only deep requests, so a shallow journal event never repeats a finished deep pass.
_QUEUE = """INSERT INTO pending(scope,path,deep) VALUES(?,?,?)
            ON CONFLICT(scope,path) DO UPDATE SET serial=serial+1,
              deep_serial=CASE WHEN excluded.deep THEN serial+1 ELSE deep_serial END,
              deep=max(deep,excluded.deep)"""


def queue(db, scope, path, deep=False):
    db.execute(_QUEUE, (scope, path, deep))


def pending_batch(db, scope, limit):
    """Snapshot a bounded FIFO dispatch page and each directory's current identity."""
    return db.execute(
        """SELECT p.rowid,p.path,p.serial,p.deep,n.fid
           FROM pending p INDEXED BY pending_fifo
           LEFT JOIN nodes n ON n.scope=p.scope AND n.path=p.path AND n.directory=1
           WHERE p.scope=? ORDER BY p.rowid LIMIT ?""", (scope, limit)
    ).fetchall()


def finish_directory(db, scope, path, serial):
    # Keep the original row as the crash checkpoint throughout enumeration.
    # Replace it at the TAIL if notifications arrived while the handle was open.
    ticket = db.execute(
        "DELETE FROM pending WHERE scope=? AND path=? RETURNING serial,deep_serial",
        (scope, path),
    ).fetchone()
    if ticket and ticket[0] != serial:
        queue(db, scope, path, ticket[1] > serial)


# Include provenance only for small contributor sets. NULL explicitly records an
# unproven window; neither a later event nor a reopening can upgrade old history.
PROOF_NAMES = 128
PROOF_BYTES = 16 * 1024


def file_witness(path, fid, created, modified, size):
    # NTFS records contain a birth timestamp. Where birth time is unavailable,
    # require unchanged observed metadata as well as the (recyclable) inode.
    stamp = f"b{created}" if created is not None else f"m{modified}/{size}"
    return path, fid, stamp


def _proof_json(items):
    if len(items) > PROOF_NAMES:
        return None
    value = json.dumps(sorted(items), ensure_ascii=True, separators=(",", ":"))
    return value if len(value) <= PROOF_BYTES else None


def record_sample(db, scope, kind, hour):
    if kind not in ("latest", "trend"):
        raise ValueError("invalid_sample_kind")
    rows = db.execute("SELECT path,fid,created,modified,bytes FROM nodes WHERE scope=? AND directory=0 LIMIT ?",
                      (scope, PROOF_NAMES + 1)).fetchall()
    sample = (db.execute("SELECT used FROM latest WHERE scope=?", (scope,)) if kind == "latest" else
              db.execute("SELECT used FROM trend WHERE scope=? AND hour=?", (scope, hour))).fetchone()
    items = None
    if sample and len(rows) <= PROOF_NAMES and sum(row[4] for row in rows) == sample[0]:
        items = _proof_json([file_witness(*row) for row in rows])
    elif sample and len(rows) > PROOF_NAMES:
        count, used = db.execute("SELECT sum(count),sum(bytes) FROM totals WHERE scope=?", (scope,)).fetchone()
        if (count or 0) >= len(rows) and used == sample[0]:
            db.execute("""INSERT OR IGNORE INTO index_sample_proofs VALUES(?,'members',0,hex(randomblob(16)))""",
                       (scope,))
            nonce, generation, processed = db.execute("""SELECT p.items,r.generation,r.processed
                FROM roots r JOIN index_sample_proofs p ON p.scope=r.scope AND p.kind='members' AND p.hour=0
                WHERE r.scope=?""", (scope,)).fetchone()
            items = json.dumps(dict(scope=scope, members=nonce, generation=generation, processed=processed,
                                    count=count, used=used), separators=(",", ":"))
    db.execute("INSERT OR REPLACE INTO index_sample_proofs VALUES(?,?,?,?)",
               (scope, kind, hour, items))


def expire_sample_proofs(db, scope, cutoff):
    db.execute("DELETE FROM index_sample_proofs WHERE scope=? AND kind IN ('trend','growth') AND hour<?",
               (scope, cutoff))


def _record_growth(db, scope, hour, witnesses):
    row = db.execute("SELECT items FROM index_sample_proofs WHERE scope=? AND kind='growth' AND hour=?",
                     (scope, hour)).fetchone()
    if row is not None and row[0] is None:
        return
    items = None
    if witnesses is not None:
        if row is not None:
            items = set(map(tuple, json.loads(row[0])))
        elif not db.execute("SELECT 1 FROM growth WHERE scope=? AND hour=? LIMIT 1", (scope, hour)).fetchone():
            items = set()
        if items is not None:
            items.update(witnesses)
            items = _proof_json(items)
    db.execute("INSERT OR REPLACE INTO index_sample_proofs VALUES(?,'growth',?,?)",
               (scope, hour, items))


def folder_delta(db, scope, parent, change, history, witnesses=None):
    if not change:
        return
    path = Path(parent)
    hour = int(time.time() // 3600)
    if history == "live":
        # One original-token time window, including direct children of the root.
        # Unknown or overflowing contributors keep the window unpublishable.
        if witnesses is not None:
            witnesses = tuple(witnesses)
        previous = db.execute("SELECT items FROM live_witnesses WHERE scope=?", (scope,)).fetchone()
        if previous is None or previous[0] is not None:
            items = set(map(tuple, json.loads(previous[0]))) if previous else set()
            value = _proof_json(items.union(witnesses)) if witnesses is not None else None
            db.execute("INSERT OR REPLACE INTO live_witnesses VALUES(?,?)", (scope, value))
    if history and path.parts:
        _record_growth(db, scope, hour, witnesses)
    for folder in (path, *path.parents):
        args = (scope, str(folder), change)
        db.execute(
            """INSERT INTO folders VALUES(?,?,?) ON CONFLICT(scope,path)
                      DO UPDATE SET bytes=bytes+excluded.bytes""",
            args,
        )
        if change < 0:
            db.execute(
                "DELETE FROM folders WHERE scope=? AND path=? AND bytes=0", args[:2]
            )
        if history and folder.parts:
            db.execute(
                """INSERT INTO growth VALUES(?,?,?,?) ON CONFLICT(scope,hour,path)
                          DO UPDATE SET delta=delta+excluded.delta""",
                (scope, hour, str(folder), change),
            )

        if history == "live":
            db.execute(
                """INSERT INTO live_growth VALUES(?,?,?) ON CONFLICT(scope,path)
                       DO UPDATE SET bytes=bytes+excluded.bytes""",
                args,
            )


def next_generation(db, scope):
    # Persist the marker with the first directory page. Negative values cannot
    # collide with timestamps written by previous releases or after a clock jump.
    return db.execute(
        "UPDATE roots SET generation=generation-1 WHERE scope=? RETURNING generation",
        (scope,),
    ).fetchone()[0]


def sweep(db, scope, folder, generation, history):
    """Queue a child comparison. NULL generation withdraws every former child."""
    db.execute(
        """INSERT INTO sweeps(scope,path,generation,history,cursor) VALUES(?,?,?,?,'')
           ON CONFLICT(scope,path) DO UPDATE SET generation=excluded.generation,
               history=excluded.history,cursor='' """,
        (scope, folder, generation, history or ""),
    )


def _forget_directory(db, scope, path, history):
    # The old name can be replaced immediately. Its old children must be withdrawn
    # before enumeration at that path resumes, including after a worker restart.
    db.execute("DELETE FROM pending WHERE scope=? AND path=?", (scope, path))
    db.execute("DELETE FROM inaccessible WHERE scope=? AND path=?", (scope, path))
    sweep(db, scope, path, None, history)


def discard(db, scope, path, history):
    row = db.execute(
        "SELECT directory,bytes,parent,fid,created,modified FROM nodes WHERE scope=? AND path=?", (scope, path)
    ).fetchone()
    if row is None:
        return
    if row["directory"]:
        _forget_directory(db, scope, path, history)
    else:
        folder_delta(db, scope, row["parent"], -row["bytes"], history,
                     [file_witness(path, row["fid"], row["created"], row["modified"], row["bytes"])])
    db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, path))


def drain(db, scope, limit=128):
    """Compare one indexed keyset page. A caller must give sweeps priority over enumeration."""
    task = db.execute(
        "SELECT path,generation,history,cursor FROM sweeps WHERE scope=? ORDER BY path LIMIT 1",
        (scope,),
    ).fetchone()
    if task is None:
        return False
    parent, generation, history, cursor = task
    children = db.execute(
        """SELECT path,seen,directory,bytes,fid,created,modified FROM nodes INDEXED BY children
           WHERE scope=? AND parent=? AND path>? ORDER BY path LIMIT ?""",
        (scope, parent, cursor, limit),
    ).fetchall()
    stale = [row for row in children if generation is None or row["seen"] != generation]
    for row in stale:
        if row["directory"]:
            _forget_directory(db, scope, row["path"], history)
    db.executemany(
        "DELETE FROM nodes WHERE scope=? AND path=?",
        ((scope, row["path"]) for row in stale),
    )
    # One subtree adjustment per ancestor of this page, including live growth.
    folder_delta(db, scope, parent, -sum(row["bytes"] for row in stale), history,
                 (file_witness(row["path"], row["fid"], row["created"], row["modified"], row["bytes"])
                  for row in stale if row["bytes"]))
    if len(children) == limit:
        db.execute(
            "UPDATE sweeps SET cursor=? WHERE scope=? AND path=?",
            (children[-1]["path"], scope, parent),
        )
    else:
        db.execute("DELETE FROM sweeps WHERE scope=? AND path=?", (scope, parent))
    return True


def refresh_link_sizes(db, grants, token, folder, batch, history, measure):
    # One indexed lookup per batch finds only identities shared by different names.
    counts = Counter(r[1] for r in batch if not r[2])
    if not counts:
        return
    locations = {}
    for fid, path in db.execute(
        "SELECT fid,path FROM nodes WHERE scope=? AND fid IN (SELECT value FROM json_each(?))",
        (token, json.dumps(list(counts))),
    ):
        locations.setdefault(fid, set()).add(path)
    measured = {}
    for i, row in enumerate(batch):
        name, fid, directory = row[:3]
        if directory or (counts[fid] < 2 and fid not in locations):
            continue
        path = name if folder == "." else os.path.join(folder, name)
        if counts[fid] < 2 and locations[fid] == {path}:
            continue
        if fid not in measured:
            try:
                size, allocated = measure(grants, token, path, fid)
            except (OSError, ValueError):
                continue
            measured[fid] = size, allocated
            for other, parent, previous, category, created, modified in db.execute(
                "SELECT path,parent,bytes,category,created,modified FROM nodes WHERE scope=? AND fid=? AND bytes!=?",
                (token, fid, size),
            ).fetchall():
                delta = size - previous
                db.execute(
                    "UPDATE totals SET bytes=bytes+? WHERE scope=? AND category=?",
                    (delta, token, category),
                )
                folder_delta(db, token, parent, delta, history,
                             [file_witness(other, fid, created, modified, previous), file_witness(other, fid, created, modified, size)])
            db.execute(
                "UPDATE nodes SET bytes=?,allocated=? WHERE scope=? AND fid=? AND (bytes!=? OR allocated IS NOT ?)",
                (size, allocated, token, fid, size, allocated),
            )
            db.execute(
                "UPDATE objects SET allocated=? WHERE scope=? AND fid=? AND allocated IS NOT ?",
                (allocated, token, fid, allocated),
            )
        batch[i] = (*row[:3], *measured[fid], *row[5:])


class DirectoryComparison:
    """Exact, RAM-only membership for one in-flight multi-page directory ticket."""
    max_names = 1024
    max_characters = 128 * 1024

    def __init__(self):
        self.paths = set()
        self.characters = 0

    def materialize(self, db, scope, generation):
        # Once the budget or proof fails, restore the ordinary sweep invariant:
        # every already observed live row has this ticket's generation marker.
        if self.paths is not None:
            db.executemany(
                "UPDATE nodes SET seen=? WHERE scope=? AND path=? AND seen IS NOT ?",
                ((generation, scope, path, generation) for path in self.paths),
            )
            self.paths = None

    def observe(self, db, scope, paths, generation):
        if self.paths is None:
            return False
        length = sum(map(len, paths))
        if (len(self.paths) + len(paths) > self.max_names
                or self.characters + length > self.max_characters
                or not self.paths.isdisjoint(paths)):
            self.materialize(db, scope, generation)
            return False
        self.paths.update(paths)
        self.characters += length
        return True

    def finish(self, db, scope, parent, generation):
        # Compare exact namespace membership after this final page's inserts.
        # LIMIT bounds the keyset even if a previously huge directory shrank.
        actual = {row[0] for row in db.execute(
            "SELECT path FROM nodes INDEXED BY children WHERE scope=? AND parent=? LIMIT ?",
            (scope, parent, len(self.paths) + 1),
        )}
        if actual == self.paths:
            return True
        self.materialize(db, scope, generation)
        return False


def update(db, scope, parent, rows, generation, deep, history, complete_directory=False,
           enumerate_ns=0, apply_started=None, comparison=None):
    """Return true only when this page accounts for every previously indexed child."""
    if apply_started is None:
        apply_started = time.perf_counter_ns()
    paths = [r[0] if parent == "." else os.path.join(parent, r[0]) for r in rows]
    if len(set(paths)) < len(paths):
        # A changing directory may repeat a name in one native page. Preserve
        # ordered visit/growth semantics and never infer coverage from duplicates.
        if comparison is not None:
            comparison.materialize(db, scope, generation)
        for index, row in enumerate(rows):
            update(db, scope, parent, [row], generation, deep, history, False,
                   enumerate_ns if index == 0 else 0, apply_started if index == 0 else None)
        return False
    deferred = comparison is not None and comparison.observe(db, scope, paths, generation)
    old = {
        r["path"]: r
        for r in db.execute(
            """SELECT path,fid,directory,bytes,allocated,modified,created,category,temp FROM nodes
           WHERE scope=? AND path IN (SELECT value FROM json_each(?))""",
            (scope, json.dumps(paths)),
        )
    }
    # Each matching path is a unique child of this parent. One bounded probe of
    # the covering children index proves there are no other children. This avoids
    # rewriting every unchanged node and rescanning the directory to retire none.
    covered = comparison is None and complete_directory and db.execute(
        """SELECT 1 FROM nodes INDEXED BY children WHERE scope=? AND parent=?
           LIMIT 1 OFFSET ?""",
        (scope, parent, len(old)),
    ).fetchone() is None
    inserts, seen, pending = [], [], []
    new_names = 0
    witnesses = []
    delta = 0
    for path, row in zip(paths, rows):
        _, fid, directory, size, *_ = row
        facts = row[1:]
        previous = old.get(path)
        if previous is not None and tuple(previous)[1:] == facts:
            seen.append((generation, scope, path))
            if directory and deep:
                pending.append((scope, path, True))
            continue
        if previous is not None:
            if previous["directory"] and (not directory or previous["fid"] != fid):
                discard(db, scope, path, history)
            else:
                delta -= previous["bytes"]
                if history and previous["bytes"]:
                    witnesses.append(file_witness(path, previous["fid"], previous["created"], previous["modified"], previous["bytes"]))
                db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, path))
        else:
            new_names += 1
        inserts.append((scope, path, parent, *facts, generation))
        if directory:
            # A shallow parent refresh may discover an entirely new branch
            # (or a replacement at an old name). Verify that child's subtree
            # even when part of a simultaneous change has already reached SQL.
            new_branch = previous is None or not previous["directory"] or previous["fid"] != fid
            pending.append((scope, path, deep or new_branch))
        else:
            delta += size
            if history and size:
                witnesses.append(file_witness(path, fid, row[6], row[5], size))
    if not covered and not deferred:
        db.executemany("UPDATE nodes SET seen=? WHERE scope=? AND path=?", seen)
    db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", inserts)
    db.executemany(_QUEUE, pending)
    folder_delta(db, scope, parent, delta, history, witnesses)
    if deferred and complete_directory:
        covered = comparison.finish(db, scope, parent, generation)
    db.execute(
        """UPDATE roots SET processed=processed+?, work_new_names=work_new_names+?,
           work_changed_names=work_changed_names+?, work_unchanged_names=work_unchanged_names+?,
           work_enumerate_ns=work_enumerate_ns+?, work_apply_ns=work_apply_ns+? WHERE scope=?""",
        (len(rows), new_names, len(inserts) - new_names, len(seen),
         enumerate_ns, time.perf_counter_ns() - apply_started, scope),
    )
    return covered


# Keep roots last: its presence is the durable cleanup ticket. Every key below
# uses the table's scope-prefixed primary index, including WITHOUT ROWID tables.
_REVOKE_KEYS = (
    ("nodes", "path"), ("pending", "path"), ("sweeps", "path"), ("inaccessible", "path"),
    ("live_growth", "path"), ("objects", "fid"), ("totals", "category"),
    ("folders", "path"), ("growth", "hour,path"), ("trend", "hour"),
    ("index_sample_proofs", "kind,hour"),
)


def revoke(db, scope, limit=256):
    """Erase one page of a revoked scope. Live permission checks deny reads immediately."""
    for table, columns in _REVOKE_KEYS:
        keys = db.execute(
            f"SELECT {columns} FROM {table} WHERE scope=? LIMIT ?", (scope, limit)
        ).fetchall()
        if keys:
            predicates = " AND ".join(f"{key}=?" for key in columns.split(","))
            db.executemany(f"DELETE FROM {table} WHERE scope=? AND {predicates}",
                           ((scope, *key) for key in keys))
            limit -= len(keys)
            if not limit:
                return
    for table in ("latest", "space", "live_witnesses", "roots"):
        db.execute(f"DELETE FROM {table} WHERE scope=?", (scope,))


def status(path, scope):
    return _read_snapshot(path, scope, hours=None)


def report(path, scope, hours, *, volume_root=False):
    return _read_snapshot(path, scope, hours, volume_root=volume_root)


def _ranked_candidates(db, scope):
    columns = """SELECT path,bytes,allocated,fid AS _fid FROM nodes INDEXED BY largest
                 WHERE scope=? AND directory=0"""
    leading = [dict(row) for row in db.execute(columns + " ORDER BY bytes DESC LIMIT 32", (scope,))]
    if len(leading) < 32:
        return leading
    # A whole leading page can belong to one now-unreadable tree. Seek into
    # smaller size ranges without scanning through all its names or doing OFFSET.
    ceiling = leading[-1]["bytes"]
    for _ in range(8):
        if ceiling <= 0:
            break
        page = list(db.execute(columns + " AND bytes<? ORDER BY bytes DESC LIMIT 2", (scope, ceiling)))
        if not page:
            break
        leading.extend(dict(row) for row in page)
        if page[-1]["bytes"] == 0:
            break
        ceiling = min(ceiling - 1, max(1, page[-1]["bytes"] // 256))
    return leading


def _folder_candidates(db, scope, files):
    # Take a fixed page BEFORE checking eligibility. A filter on the entire
    # size ranking can otherwise walk millions of ineligible ancestor rows.
    ranked = db.execute(
        "SELECT path FROM folders INDEXED BY largest_folder WHERE scope=? ORDER BY bytes DESC LIMIT 16",
        (scope,),
    )
    paths = dict.fromkeys([r[0] for r in ranked] + [str(Path(row["path"]).parent) for row in files])
    result = []
    for path in paths:
        if path == ".":
            continue
        identity = db.execute(
            """SELECT n.fid,f.bytes FROM nodes n LEFT JOIN folders f ON f.scope=n.scope AND f.path=n.path
               WHERE n.scope=? AND n.path=? AND n.directory=1""", (scope, path)
        ).fetchone()
        if identity is None:
            continue
        members = db.execute(
            "SELECT path,fid,directory FROM nodes INDEXED BY children WHERE scope=? AND parent=? LIMIT 65",
            (scope, path),
        ).fetchall()
        if len(members) <= 64 and not any(row[2] for row in members):
            known = {Path(row[0]).name: row[1] for row in members}
            result.append(dict(path=path, _fid=identity[0], bytes=identity[1], _members=known))
            if len(result) == 12:
                break
    return result


def _history_proofs(db, scope, cutoff):
    # Bound both the number and the serialized size of rows consumed by a report.
    # Older samples with no proof retain their data on disk.
    proofs = {"latest": None, "trend": {}, "growth": None}
    marker = db.execute("SELECT items FROM index_sample_proofs WHERE scope=? AND kind='members' AND hour=0",
                        (scope,)).fetchone()
    proofs["members"] = marker[0] if marker else None
    budget = 64 * 1024
    def unpack(payload):
        nonlocal budget
        if payload is None or len(payload) > min(budget, PROOF_BYTES):
            return None
        budget -= len(payload)
        return json.loads(payload)

    latest = db.execute("SELECT items FROM index_sample_proofs WHERE scope=? AND kind='latest' AND hour=0",
                        (scope,)).fetchone()
    if latest:
        proofs["latest"] = unpack(latest[0])
    # Seek across active hours only, including those created by earlier versions.
    # A missing/oversized proof disables this cumulative growth window.
    cursor = cutoff - 1
    growth = set()
    for _ in range(65):
        row = db.execute("SELECT hour FROM growth WHERE scope=? AND hour>? ORDER BY hour LIMIT 1",
                         (scope, cursor)).fetchone()
        if not row:
            proofs["growth"] = sorted(growth)
            break
        cursor = row[0]
        row = db.execute("SELECT items FROM index_sample_proofs WHERE scope=? AND kind='growth' AND hour=?",
                         (scope, cursor)).fetchone()
        members = unpack(row[0]) if row else None
        if members is None:
            break
        growth.update(map(tuple, members))
        if len(growth) > PROOF_NAMES:
            break
    for hour, payload in db.execute("""SELECT hour,items FROM index_sample_proofs
        WHERE scope=? AND kind='trend' AND hour>=? ORDER BY hour DESC LIMIT 64""", (scope, cutoff)):
        if budget <= 0:
            break
        members = unpack(payload)
        if members is not None:
            proofs["trend"][hour] = members
    return proofs


def _read_snapshot(path, scope, hours, *, volume_root=False):
    if not path.exists():
        return {"state": "waiting"}
    db = sql.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)
    db.row_factory = sql.Row
    try:
        db.execute("BEGIN")
        root = db.execute("SELECT * FROM roots WHERE scope=?", (scope,)).fetchone()
        if not root:
            return {"state": "waiting"}

        def select(query, *args):
            return [dict(r) for r in db.execute(query, (scope, *args))]

        result = dict(
            state=root["state"],
            work=index_work.read(root),
            mechanism=root["mechanism"],
            error=root["error"],
            paused=bool(root["paused"]),
            updated=root["updated"],
            processed=root["processed"],
            directory_count=root["directory_count"],
            skipped=root["skipped"],
            stage=root["stage"],
            reason=root["reason"],
            system_code=root["system_code"],
        )
        if volume_root and root["mechanism"] == "usn":
            at_tail = root["work_journal_at_tail"]
            result["work"].update(journal_advances=root["work_journal_advances"],
                                  journal_at_tail=None if at_tail is None else bool(at_tail),
                                  journal_sample_at=root["work_journal_sample_at"])
        # Candidate rows never leave the authorized report path. SQL supplies identities
        # and order; the preliminary report measures each selected file independently.
        candidates = []
        if hours is not None and root["state"] in ("indexing", "ready", "partial"):
            manifest = select("""SELECT path,parent,fid,directory,bytes,allocated,modified,created,category,temp
                               FROM nodes WHERE scope=? LIMIT 129""")
            result["_aggregate_manifest"] = manifest if len(manifest) <= 128 else None
            result["_aggregate_fence"] = dict(journal=root["journal"], position=root["position"],
                                              root_generation=root["generation"], processed=root["processed"],
                                              updated=root["updated"])
            if (root["state"] == "partial" and root["reason"] == "inaccessible_directories" and
                    result["_aggregate_manifest"] is not None and 0 < root["skipped"] <= 128):
                work = result["work"]
                if (work["inaccessible_directories"] == root["skipped"] and
                        not any(work[key] for key in ("pending_deep", "pending_shallow", "sweeps_pending"))):
                    skipped = [r[0] for r in db.execute(
                        "SELECT path FROM inaccessible WHERE scope=? LIMIT 129", (scope,))]
                    if len(skipped) == root["skipped"]:
                        result["_aggregate_fence"]["inaccessible"] = skipped
            candidates = _ranked_candidates(db, scope)
            result["_candidates"] = candidates
            result["_folder_candidates"] = _folder_candidates(db, scope, candidates)
        # Decide whether names and final aggregates are publishable in the same
        # read transaction that will supply them; the writer may advance meanwhile.
        if hours is None or root["state"] not in ("ready", "partial"):
            counts = db.execute(
                "SELECT coalesce(sum(count),0),coalesce(sum(bytes),0) FROM totals WHERE scope=?",
                (scope,),
            ).fetchone()
            result.update(file_count=counts[0], logical_bytes=counts[1])
            return result
        cutoff = int(time.time() // 3600) - hours + 1
        result["_history_proofs"] = _history_proofs(db, scope, cutoff)
        result.update(
            physical=next(
                iter(select("SELECT bytes,unknown FROM space WHERE scope=?")),
                {"bytes": 0, "unknown": 0},
            ),
            categories=select("SELECT category,bytes,count FROM totals WHERE scope=? ORDER BY bytes DESC"),
            folders=select(
                """SELECT f.path,f.bytes,n.fid AS _fid
                   FROM folders f LEFT JOIN nodes n ON n.scope=f.scope AND n.path=f.path AND n.directory=1
                   WHERE f.scope=? AND f.path!='.' AND f.bytes>0 ORDER BY f.bytes DESC LIMIT 10"""
            ),
            files=candidates[:10],
            latest=next(
                iter(select("SELECT observed,used,free FROM latest WHERE scope=?")),
                None,
            ),
            history=select(
                "SELECT hour,used,free FROM trend WHERE scope=? AND hour>=? ORDER BY hour",
                cutoff,
            ),
            temporary_files=select(
                "SELECT path,bytes,allocated,fid AS _fid FROM nodes WHERE scope=? AND temp=1 ORDER BY bytes DESC LIMIT 10"
            ),
            growth=select(
                """WITH ranked AS (
                    SELECT scope,path,sum(delta) AS bytes FROM growth WHERE scope=? AND hour>=?
                    GROUP BY path HAVING sum(delta)>0 ORDER BY bytes DESC,length(path) DESC,path LIMIT 10)
                   SELECT r.path,r.bytes,n.fid AS _fid FROM ranked r
                   LEFT JOIN nodes n ON n.scope=r.scope AND n.path=r.path AND n.directory=1
                   ORDER BY r.bytes DESC,length(r.path) DESC,r.path""",
                cutoff,
            ) if result["_history_proofs"]["growth"] is not None else [],
        )
        if result["_history_proofs"]["growth"] is None:
            result["_history_proofs"]["unverified_growth"] = True
        return result
    finally:
        db.close()
