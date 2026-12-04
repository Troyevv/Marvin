"""Disposable, bounded index database. Actions never consume these rows as approvals."""

import os
from pathlib import Path
import time

import pysqlite3 as sql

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
                + "PRAGMA application_id=1297500473; PRAGMA user_version=1; COMMIT;"
            )
        elif (ident, version) != (1297500473, 1):
            raise ValueError("incompatible_file_index")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA max_page_count=262144")
        db.execute("PRAGMA journal_size_limit=8388608")
        db.execute("PRAGMA cache_size=-4096")
        db.row_factory = sql.Row
        return db
    except BaseException:
        db.close()
        raise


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
        if history and len(folder.parts) == 1:
            db.execute(
                """INSERT INTO growth VALUES(?,?,?,?) ON CONFLICT(scope,hour,path)
                          DO UPDATE SET delta=delta+excluded.delta""",
                (scope, int(time.time() // 3600), str(folder), change),
            )


def discard(db, scope, path, history):
    # Directory contents are removed with their metadata aggregates, including nested hard links.
    stack = [path]
    while stack:
        current = stack.pop()
        row = db.execute(
            "SELECT directory,bytes,parent FROM nodes WHERE scope=? AND path=?",
            (scope, current),
        ).fetchone()
        if not row:
            continue
        if row["directory"]:
            stack.extend(
                r[0]
                for r in db.execute(
                    "SELECT path FROM nodes WHERE scope=? AND parent=?",
                    (scope, current),
                )
            )
            db.execute("DELETE FROM pending WHERE scope=? AND path=?", (scope, current))
        else:
            folder_delta(db, scope, row["parent"], -row["bytes"], history)
        db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, current))
    db.execute("DELETE FROM folders WHERE scope=? AND bytes<=0", (scope,))


def update(db, scope, parent, rows, generation, deep, history):
    delta = 0
    for (
        name,
        fid,
        directory,
        size,
        allocated,
        modified,
        created,
        category,
        temp,
    ) in rows:
        path = str(Path(parent) / name)
        old = db.execute(
            "SELECT fid,directory,bytes,allocated,modified,created,category,temp FROM nodes WHERE scope=? AND path=?",
            (scope, path),
        ).fetchone()
        facts = (fid, directory, size, allocated, modified, created, category, temp)
        if old is not None and tuple(old) == facts:
            db.execute(
                "UPDATE nodes SET seen=? WHERE scope=? AND path=?",
                (generation, scope, path),
            )
            if directory and deep:
                queue(db, scope, path, True)
            continue
        if old is not None:
            if old["directory"]:
                if not directory or old["fid"] != fid:
                    discard(db, scope, path, history)
                else:
                    db.execute(
                        "DELETE FROM nodes WHERE scope=? AND path=?", (scope, path)
                    )
            else:
                delta -= old["bytes"]
                db.execute("DELETE FROM nodes WHERE scope=? AND path=?", (scope, path))
        db.execute(
            "INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (scope, path, parent, *facts, generation),
        )
        if directory:
            queue(db, scope, path)
        else:
            delta += size
    folder_delta(db, scope, parent, delta, history)
    db.execute(
        "UPDATE roots SET processed=processed+? WHERE scope=?", (len(rows), scope)
    )


def revoke(db, scope):
    # Readers check the live permission even if the worker has not pruned the cache yet.
    for table in (
        "nodes",
        "pending",
        "objects",
        "totals",
        "folders",
        "growth",
        "trend",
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
            history=select(
                "SELECT hour,used,free FROM trend WHERE scope=? AND hour>=? ORDER BY hour",
                cutoff,
            ),
            growth=select(
                "SELECT path,sum(delta) AS bytes FROM growth WHERE scope=? AND hour>=? GROUP BY path HAVING sum(delta)>0 ORDER BY bytes DESC LIMIT 10",
                cutoff,
            ),
        )
    finally:
        db.close()
