"""Count ordinary reader calls and SQLite consumption for a disposable QA scope."""
from contextlib import closing, contextmanager, ExitStack
from importlib.util import find_spec
import os
from unittest.mock import patch


def stored(path, token):
    import pysqlite3
    with closing(pysqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        state, processed, journal, position = db.execute(
            "SELECT state,processed,journal,position FROM roots WHERE scope=?", (token,)
        ).fetchone()
        files, size = db.execute(
            "SELECT coalesce(sum(count),0),coalesce(sum(bytes),0) FROM totals WHERE scope=?", (token,)
        ).fetchone()
        pending = db.execute("SELECT count(*) FROM pending WHERE scope=?", (token,)).fetchone()[0]
        sweeps = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='sweeps'").fetchone():
            sweeps = db.execute("SELECT count(*) FROM sweeps WHERE scope=?", (token,)).fetchone()[0]
    return dict(state=state, processed=processed, journal=journal, position=position,
                files=files, bytes=size, pending=pending, sweeps=sweeps)


@contextmanager
def observe(token, *, count_directories=False):
    from marvin.system import file_index, index_store
    counts = dict(native_submits=0, directory_calls=0, apply_calls=0, visited=0, caught_usn_polls=0)
    directories = set()
    if count_directories:
        counts.update(accepted_reads=0, distinct_directories=0)

    def accepted(folder):
        if count_directories:
            directories.add(folder)
            counts["accepted_reads"] += 1
            counts["distinct_directories"] = len(directories)
    original_hints = file_index.FileIndex.hints
    def hints(index, db, selected, root, row):
        caught = original_hints(index, db, selected, root, row)
        if selected == token and row["mechanism"] == "usn" and caught:
            counts["caught_usn_polls"] += 1
        return caught

    original_update = index_store.update
    def update(db, selected, folder, rows, *args, **kwargs):
        if selected == token:
            counts["apply_calls"] += 1
            counts["visited"] += len(rows)
        return original_update(db, selected, folder, rows, *args, **kwargs)

    original_records = file_index.records
    def records(scope, selected, *args, **kwargs):
        if selected == token:
            counts["directory_calls"] += 1
            accepted(args[0])
        return original_records(scope, selected, *args, **kwargs)

    with ExitStack() as hooks:
        hooks.enter_context(patch.object(file_index.FileIndex, "hints", hints))
        hooks.enter_context(patch.object(index_store, "update", update))
        hooks.enter_context(patch.object(file_index, "records", records))
        if os.name == "nt" and find_spec("marvin.system.native_directory_scan"):
            from marvin.system.native_directory_scan import NativeDirectoryScan
            original_submit = NativeDirectoryScan.submit
            def submit(reader, *args, **kwargs):
                admitted = original_submit(reader, *args, **kwargs)
                if reader._token == token:
                    counts["native_submits"] += 1
                    if admitted:
                        accepted(args[1])
                return admitted
            hooks.enter_context(patch.object(NativeDirectoryScan, "submit", submit))
        yield counts
