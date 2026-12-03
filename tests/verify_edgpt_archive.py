"""Команда побайтовой сверки R2.1, сохранена для существующих протоколов."""
import argparse
from pathlib import Path

import pysqlite3

from marvin.edgpt.acceptance import verify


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
