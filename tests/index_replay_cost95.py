"""Measure a completed reread of a synthetic, populated V1 index without touching user files.

Run this script with each revision's src/ on PYTHONPATH and the same Python and sqlite build.
It measures the SQLite stage, including stale-child checks, with committed pages per directory.
"""

from contextlib import closing
import inspect
import json
from pathlib import Path
import tempfile
from time import perf_counter

import psutil
import pysqlite3 as sql

from marvin.system import index_store as store
from marvin.system.descriptor import INDEX_DATABASE


SCOPE = "synthetic"
DIRECTORIES = 1390
FILES_PER_DIRECTORY = 200
LOGICAL = 17


def rows(directory):
    start = 1_000_000 + directory * FILES_PER_DIRECTORY
    return [
        (f"object-{number:03}.dll", str(start + number), False, LOGICAL, 4096, 11, 12, "lib", False)
        for number in range(FILES_PER_DIRECTORY)
    ]


def populate_v1(path):
    with closing(sql.connect(path)) as db, db:
        db.executescript(store.SCHEMA)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(f"PRAGMA application_id={INDEX_DATABASE[1]}")
        db.execute("PRAGMA user_version=1")
        db.execute("""INSERT INTO roots(scope,mechanism,state,journal,position,processed,skipped)
                      VALUES(?,'usn','ready','5001',200,4900000,1)""", (SCOPE,))
        db.execute("INSERT INTO nodes VALUES(?,'previously-empty','.','0',1,0,NULL,11,12,'',0,45)", (SCOPE,))
        for directory in range(DIRECTORIES):
            parent = f"d{directory:05}"
            db.execute(
                "INSERT INTO nodes VALUES(?,? ,'.',?,1,0,NULL,11,12,'',0,45)",
                (SCOPE, parent, str(directory + 1)),
            )
            db.executemany(
                "INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ((SCOPE, str(Path(parent) / row[0]), parent, *row[1:], 45) for row in rows(directory)),
            )
            db.execute("INSERT INTO folders VALUES(?,?,?)", (SCOPE, parent, FILES_PER_DIRECTORY * LOGICAL))
        db.execute("INSERT INTO folders VALUES(?,'.',?)", (SCOPE, FILES_PER_DIRECTORY * DIRECTORIES * LOGICAL))


def logical_write_counter():
    io = psutil.Process().io_counters()
    # POSIX write_chars counts logical write calls, including writes to tmpfs.
    return getattr(io, "write_chars", io.write_bytes)


def measure():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "file-index.sqlite"
        populate_v1(path)
        start = perf_counter()
        with closing(store.open_index(path)) as db:
            migration_seconds = perf_counter() - start
            queue = [tuple(r) for r in db.execute("SELECT path,deep FROM pending ORDER BY path")]
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            writes = logical_write_counter()
            initial_changes = db.total_changes
            start = perf_counter()
            fast = "complete_directory" in inspect.signature(store.update).parameters
            for directory in range(DIRECTORIES):
                with db:
                    parent = f"d{directory:05}"
                    batch = rows(directory)
                    generation = store.next_generation(db, SCOPE)
                    args = (db, SCOPE, parent, batch, generation, False, False)
                    if fast:
                        covered = store.update(*args, complete_directory=True)
                    else:
                        store.update(*args)
                        covered = False
                    if not covered:
                        store.sweep(db, SCOPE, parent, generation, False)
                        while store.drain(db, SCOPE):
                            pass
            elapsed = perf_counter() - start
            write_delta = logical_write_counter() - writes
            visited, journal, position = db.execute("SELECT processed,journal,position FROM roots").fetchone()
            names, logical = db.execute("SELECT count(*),sum(bytes) FROM nodes WHERE directory=0").fetchone()
            assert (names, logical, visited, journal, position) == (
                DIRECTORIES * FILES_PER_DIRECTORY, DIRECTORIES * FILES_PER_DIRECTORY * LOGICAL,
                4_900_000 + names, "5001", 200,
            )
            print(json.dumps(dict(sqlite=sql.sqlite_version, v1_files=names, migration_s=round(migration_seconds, 3),
                                  post_migration_queue=queue, replay_s=round(elapsed, 3),
                                  logical_write_bytes=write_delta, sqlite_row_changes=db.total_changes - initial_changes,
                                  visited_after=visited, logical_after=logical, journal_cursor_preserved=True)))


if __name__ == "__main__":
    measure()
