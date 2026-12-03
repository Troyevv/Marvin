"""Read-only Windows acceptance check against a stationary copy of the selected directory."""

import argparse
import os
from contextlib import closing
from pathlib import Path

import pysqlite3

from marvin.edgpt.collector import Collector
from marvin.edgpt.journal import MAX_RECORD


def verify(directory, database):
    uri = database.resolve().as_uri() + "?mode=ro"
    files = records = partial = 0
    with (
        closing(pysqlite3.connect(uri, uri=True)) as db,
        os.scandir(directory) as entries,
    ):
        db.execute("BEGIN")
        row = db.execute(
            "SELECT id FROM journal_sources WHERE directory=?",
            (os.path.normcase(str(directory.resolve())),),
        ).fetchone()
        if not row:
            raise ValueError("Каталог ещё не зарегистрирован в выбранном профиле")
        for entry in entries:
            if not Collector.journal_name(entry):
                continue
            files += 1
            stored = db.execute(
                "SELECT generation FROM journal_files WHERE source=? AND name=?",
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
                        partial += bool(raw)
                        break
                    if rows.fetchone() != (pos, raw):
                        raise ValueError(
                            f"Расхождение в файле № {files}, позиция {pos}"
                        )
                    records += 1
        if not files:
            raise ValueError("В каталоге нет распознанных журналов")
    return files, records, partial


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    try:
        files, records, partial = verify(args.directory, args.database)
    except (OSError, ValueError, pysqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")
    print(
        f"Побайтовая сверка пройдена. Файлы {files}, завершённые строки с учётом копий {records}, незавершённые хвосты {partial}."
    )
