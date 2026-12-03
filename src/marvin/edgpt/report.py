"""Local acceptance reader. Opens an existing EDGPT archive in SQLite read-only mode."""

import argparse
import json
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from .game import SECTIONS, GameData


class Archive:
    def __init__(self, path):
        self.path = path

    def reader(self):
        return closing(sql.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "report",
        choices=[
            "sessions",
            "summary",
            "period",
            "history",
            "coverage",
            "significant",
            "changes",
            *SECTIONS,
        ],
    )
    parser.add_argument("--scope", help="Точное значение scope из списка sessions")
    parser.add_argument("--session")
    parser.add_argument("--start", help="Начало интервала UTC включительно")
    parser.add_argument("--end", help="Конец интервала UTC исключительно")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument(
        "--live-only",
        action="store_true",
        help="Только впервые опубликованные live-изменения",
    )
    args = parser.parse_args()
    game = GameData(Archive(args.archive))
    if args.report == "sessions":
        result = game.scopes()
    elif args.report == "coverage":
        result = game.coverage()
    elif args.report == "significant":
        result = game.significant_events(
            args.offset, args.limit, live_only=args.live_only
        )
    elif args.report == "changes":
        result = game.changes(
            args.offset, args.limit, scope=args.scope, live_only=args.live_only
        )
    else:
        scope = args.scope
        if not scope:
            scopes = {row["scope"] for row in game.scopes()["sessions"]}
            if len(scopes) != 1:
                parser.error("Укажите --scope из отчёта sessions.")
            scope = scopes.pop()
        if args.report == "summary":
            if not args.session:
                parser.error("Укажите --session из отчёта sessions.")
            result = game.session_summary(scope, args.session)
        elif args.report == "period":
            if not args.start or not args.end:
                parser.error("Укажите --start и --end с часовым поясом.")
            result = game.period_summary(scope, args.start, args.end)
        elif args.report == "history":
            result = game.history(
                scope,
                session=args.session,
                start=args.start,
                end=args.end,
                limit=args.limit,
                offset=args.offset,
            )
        else:
            result = game.state(scope, args.report)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
