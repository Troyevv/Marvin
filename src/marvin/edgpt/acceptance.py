"""Локальная приёмка R2.3. Оригиналы открываются для чтения, все записи идут во временную копию."""

import argparse
import hashlib
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.journal import MAX_RECORD
from marvin.edgpt.projection_schema import TABLES
from marvin.edgpt.projections import advance, rebuild


def verify(directory, database, recorded_source=None):
    uri = database.resolve().as_uri() + "?mode=ro"
    files = records = partial = 0
    seen = set()
    with (
        closing(sql.connect(uri, uri=True)) as db,
        os.scandir(directory) as entries,
    ):
        db.execute("BEGIN")
        row = db.execute(
            "SELECT id FROM journal_sources WHERE directory=?",
            (os.path.normcase(recorded_source or str(directory.resolve())),),
        ).fetchone()
        if not row:
            raise ValueError("Каталог ещё не зарегистрирован в выбранном профиле")
        for entry in entries:
            if not Collector.journal_name(entry):
                continue
            files += 1
            seen.add(entry.name)
            stored = db.execute(
                "SELECT generation,pending,error FROM journal_files WHERE source=? AND name=?",
                (row[0], entry.name),
            ).fetchone()
            if stored is None:
                raise ValueError(f"Файл № {files} ещё не импортирован")
            rows = db.execute(
                "SELECT position,raw FROM observations WHERE generation=? ORDER BY end_offset",
                (stored[0],),
            )
            with open(entry.path, "rb") as source:
                while True:
                    pos = source.tell()
                    raw = source.readline(MAX_RECORD + 1)
                    if len(raw) > MAX_RECORD:
                        raise ValueError(
                            f"Файл № {files}, позиция {pos} превышает предел записи"
                        )
                    if not raw.endswith(b"\n"):
                        if (
                            stored[2]
                            or len(raw) != stored[1]
                            or rows.fetchone() is not None
                        ):
                            raise ValueError(
                                f"Расхождение на конце файла № {files}, позиция {pos}"
                            )
                        partial += bool(raw)
                        break
                    if rows.fetchone() != (pos, raw):
                        raise ValueError(
                            f"Расхождение в файле № {files}, позиция {pos}"
                        )
                    records += 1
        registered = {
            r[0]
            for r in db.execute(
                "SELECT name FROM journal_files WHERE source=?", (row[0],)
            )
        }
        if registered - seen:
            raise ValueError(
                f"В копии каталога отсутствуют зарегистрированные файлы: {len(registered - seen)}"
            )
        if not files:
            raise ValueError("В каталоге нет распознанных журналов")
    return files, records, partial


def digest(db, table, edition=None):
    columns = [
        r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[1] != "edition"
    ]
    where, args = ("", ()) if edition is None else (" WHERE edition=?", (edition,))
    order = [
        r[1]
        for r in sorted(db.execute(f"PRAGMA table_info({table})"), key=lambda r: r[5])
        if r[5] and r[1] != "edition"
    ]
    h, count = hashlib.sha256(), 0
    for row in db.execute(
        "SELECT "
        + ",".join(columns)
        + " FROM "
        + table
        + where
        + " ORDER BY "
        + ",".join(order),
        args,
    ):
        for value in row:
            data = (
                value
                if isinstance(value, bytes)
                else json.dumps(value, ensure_ascii=True).encode()
            )
            h.update(len(data).to_bytes(8, "big"))
            h.update(data)
        count += 1
    return count, h.hexdigest()


def verify_copy(database, directory=None, recorded_source=None):
    with tempfile.TemporaryDirectory(prefix="marvin-r23-") as temp:
        dest = Path(temp) / "edgpt.sqlite"
        with (
            closing(
                sql.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
            ) as src,
            closing(sql.connect(dest)) as copy,
        ):
            src.backup(copy)
            version = copy.execute("PRAGMA user_version").fetchone()[0]
            raw_before = {
                t: digest(copy, t)
                for t in ("observations", "generations", "journal_files")
            }
        store = Store(Path(temp), "edgpt")
        try:
            db = store.db
            store.verify()
            if raw_before != {t: digest(db, t) for t in raw_before}:
                raise ValueError("Исходные записи или позиции изменились при миграции")
            if version < db.execute("PRAGMA user_version").fetchone()[0]:
                backup = Path(temp) / "backups" / f"before-v{version}" / "edgpt.sqlite"
                with closing(
                    sql.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)
                ) as old:
                    if raw_before != {t: digest(old, t) for t in raw_before}:
                        raise ValueError("Предмиграционная резервная копия отличается")
            counts = verify(directory, dest, recorded_source) if directory else None
            duplicates = db.execute("""SELECT count(*) FROM (SELECT generation,end_offset FROM observations
                WHERE generation IS NOT NULL GROUP BY generation,end_offset HAVING count(*)>1)""").fetchone()[
                0
            ]
            if duplicates:
                raise ValueError("Повторные журнальные позиции в SQLite")
            while store.run(advance):
                pass

            def projections():
                active = db.execute("SELECT active FROM projection_control").fetchone()[
                    0
                ]
                return {t: digest(db, t, active) for t in TABLES}

            initial = projections()
            rebuild(store)
            if initial != projections() or raw_before != {
                t: digest(db, t) for t in raw_before
            }:
                raise ValueError(
                    "Проекции, история, проводки или исходные документы изменились после replay"
                )
            return {
                "original_schema": version,
                "copy_schema": db.execute("pragma user_version").fetchone()[0],
                "journal_files_records_partial_tails": counts,
                "duplicate_positions": duplicates,
                "replay_equal": True,
                "projection_rows": {k: v[0] for k, v in initial.items()},
                "observations": raw_before["observations"][0],
            }
        finally:
            store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument(
        "--journals", type=Path, help="Неподвижная копия журналов для побайтовой сверки"
    )
    parser.add_argument(
        "--recorded-source",
        type=str,
        help="Исходный каталог из профиля при сверке перемещённой копии",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            verify_copy(args.database, args.journals, args.recorded_source), indent=2
        )
    )
