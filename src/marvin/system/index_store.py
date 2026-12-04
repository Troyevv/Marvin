"""Disposable, bounded index database. Actions never consume these rows as approvals."""

import json
from collections import Counter
from pathlib import Path
import time

import pysqlite3 as sql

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


def open_index(path):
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
        elif (ident, version) != INDEX_DATABASE[1:]:
            raise ValueError("incompatible_file_index")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA max_page_count=262144")
        db.execute("PRAGMA journal_size_limit=8388608")
        db.execute("PRAGMA cache_size=-4096")
        db.execute(
            "CREATE INDEX IF NOT EXISTS temporary_files ON nodes(scope,bytes DESC) WHERE temp=1"
        )
        # Connection-local windows are discarded on restart or any gap in observation.
        db.execute(
            "CREATE TABLE IF NOT EXISTS latest(scope TEXT PRIMARY KEY, observed REAL, used INTEGER, free INTEGER) WITHOUT ROWID"
        )
        db.execute(
            "CREATE TEMP TABLE live_growth(scope TEXT,path TEXT,bytes INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID"
        )
        # Existing profiles need one count from the directory index. Subsequent
        # reports read the counter in the same snapshot as the file totals.
        with db:
            if "directory_count" not in {
                r[1] for r in db.execute("PRAGMA table_info(roots)")
            }:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "ALTER TABLE roots ADD COLUMN directory_count INTEGER NOT NULL DEFAULT 0"
                )
                db.execute("""UPDATE roots SET directory_count=(
                    SELECT count(*) FROM nodes WHERE scope=roots.scope AND directory=1)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS count_directory AFTER INSERT ON nodes
                          WHEN new.directory=1 BEGIN
                          UPDATE roots SET directory_count=directory_count+1 WHERE scope=new.scope; END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS forget_directory AFTER DELETE ON nodes
                          WHEN old.directory=1 BEGIN
                          UPDATE roots SET directory_count=directory_count-1 WHERE scope=old.scope; END""")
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


def queue(db, scope, path, deep=False):
    db.execute(
        """INSERT INTO pending(scope,path,deep) VALUES(?,?,?)
                  ON CONFLICT(scope,path) DO UPDATE SET serial=serial+1,deep=max(deep,excluded.deep)""",
        (scope, path, deep),
    )


def folder_delta(db, scope, parent, change, history):
    if not change:
        return
    path = Path(parent)
    for folder in (path, *path.parents):
        args = (scope, str(folder), change)
        db.execute(
            """INSERT INTO folders VALUES(?,?,?) ON CONFLICT(scope,path)
                      DO UPDATE SET bytes=bytes+excluded.bytes""",
            args,
        )
        if history and folder.parts:
            db.execute(
                """INSERT INTO growth VALUES(?,?,?,?) ON CONFLICT(scope,hour,path)
                          DO UPDATE SET delta=delta+excluded.delta""",
                (scope, int(time.time() // 3600), str(folder), change),
            )

        if history == "live":
            db.execute(
                """INSERT INTO live_growth VALUES(?,?,?) ON CONFLICT(scope,path)
                       DO UPDATE SET bytes=bytes+excluded.bytes""",
                args,
            )


def discard(db, scope, path, history):
    # Directory contents are removed with their metadata aggregates, including nested hard links.
    stack = [(path, False)]
    while stack:
        current, finished = stack.pop()
        if finished:
            db.execute("DELETE FROM folders WHERE scope=? AND path=?", (scope, current))
            continue
        row = db.execute(
            "SELECT directory,bytes,parent FROM nodes WHERE scope=? AND path=?",
            (scope, current),
        ).fetchone()
        if not row:
            continue
        if row["directory"]:
            stack.append((current, True))
            stack.extend(
                (r[0], False)
                for r in db.execute(
                    "SELECT path FROM nodes INDEXED BY children WHERE scope=? AND parent=?",
                    (scope, current),
                )
            )
            db.execute("DELETE FROM pending WHERE scope=? AND path=?", (scope, current))
        else:
            folder_delta(db, scope, row["parent"], -row["bytes"], history)
        db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, current))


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
        path = str(Path(folder) / name)
        if directory or (
            counts[fid] < 2 and not locations.get(fid, set()).difference({path})
        ):
            continue
        if fid not in measured:
            try:
                size, allocated = measure(grants, token, path, fid)
            except (OSError, ValueError):
                continue
            measured[fid] = size, allocated
            for other, parent, previous, category in db.execute(
                "SELECT path,parent,bytes,category FROM nodes WHERE scope=? AND fid=? AND bytes!=?",
                (token, fid, size),
            ).fetchall():
                delta = size - previous
                db.execute(
                    "UPDATE totals SET bytes=bytes+? WHERE scope=? AND category=?",
                    (delta, token, category),
                )
                folder_delta(db, token, parent, delta, history)
            db.execute(
                "UPDATE nodes SET bytes=?,allocated=? WHERE scope=? AND fid=? AND (bytes!=? OR allocated IS NOT ?)",
                (size, allocated, token, fid, size, allocated),
            )
            db.execute(
                "UPDATE objects SET allocated=? WHERE scope=? AND fid=? AND allocated IS NOT ?",
                (allocated, token, fid, allocated),
            )
        batch[i] = (*row[:3], *measured[fid], *row[5:])


def update(db, scope, parent, rows, generation, deep, history):
    paths = [str(Path(parent) / r[0]) for r in rows]
    old = {
        r["path"]: r
        for r in db.execute(
            """SELECT path,fid,directory,bytes,allocated,modified,created,category,temp FROM nodes
           WHERE scope=? AND path IN (SELECT value FROM json_each(?))""",
            (scope, json.dumps(paths)),
        )
    }
    inserts, seen, pending = [], [], []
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
                db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, path))
        inserts.append((scope, path, parent, *facts, generation))
        if directory:
            pending.append((scope, path, deep))
        else:
            delta += size
    db.executemany("UPDATE nodes SET seen=? WHERE scope=? AND path=?", seen)
    db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", inserts)
    db.executemany(
        """INSERT INTO pending(scope,path,deep) VALUES(?,?,?)
                   ON CONFLICT(scope,path) DO UPDATE SET serial=serial+1,deep=max(deep,excluded.deep)""",
        pending,
    )
    folder_delta(db, scope, parent, delta, history)
    db.execute(
        "UPDATE roots SET processed=processed+? WHERE scope=?", (len(rows), scope)
    )


def revoke(db, scope):
    # Readers check the live permission even if the worker has not pruned the cache yet.
    for table in (
        "nodes",
        "pending",
        "live_growth",
        "objects",
        "totals",
        "folders",
        "growth",
        "trend",
        "latest",
        "space",
        "roots",
    ):
        db.execute("DELETE FROM " + table + " WHERE scope=?", (scope,))


def report(path, scope, hours):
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

        cutoff = int(time.time() // 3600) - hours + 1
        return dict(
            state=root["state"],
            mechanism=root["mechanism"],
            error=root["error"],
            paused=bool(root["paused"]),
            updated=root["updated"],
            processed=root["processed"],
            directory_count=root["directory_count"],
            skipped=root["skipped"],
            physical=next(
                iter(select("SELECT bytes,unknown FROM space WHERE scope=?")),
                {"bytes": 0, "unknown": 0},
            ),
            categories=select("SELECT * FROM totals WHERE scope=? ORDER BY bytes DESC"),
            folders=select(
                "SELECT path,bytes FROM folders WHERE scope=? AND path!='.' AND bytes>0 ORDER BY bytes DESC LIMIT 10"
            ),
            files=select(
                "SELECT path,bytes,allocated FROM nodes WHERE scope=? AND directory=0 ORDER BY bytes DESC LIMIT 10"
            ),
            latest=next(
                iter(select("SELECT observed,used,free FROM latest WHERE scope=?")),
                None,
            ),
            history=select(
                "SELECT hour,used,free FROM trend WHERE scope=? AND hour>=? ORDER BY hour",
                cutoff,
            ),
            temporary_files=select(
                "SELECT path,bytes,allocated FROM nodes WHERE scope=? AND temp=1 ORDER BY bytes DESC LIMIT 10"
            ),
            growth=select(
                "SELECT path,sum(delta) AS bytes FROM growth WHERE scope=? AND hour>=? GROUP BY path HAVING sum(delta)>0 ORDER BY bytes DESC,length(path) DESC,path LIMIT 10",
                cutoff,
            ),
        )
    finally:
        db.close()
