"""Local acceptance reader. Opens an existing EDGPT archive in SQLite read-only mode."""

from marvin.core import language
from marvin.core.language import tr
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


@language.entrypoint
def main():
    language.activate(language.system_language())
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
    parser.add_argument("--scope", help=tr("edgpt.report", "Exact scope from the sessions list"))
    parser.add_argument("--session")
    parser.add_argument("--start", help=tr("edgpt.report", "UTC start time (inclusive)"))
    parser.add_argument("--end", help=tr("edgpt.report", "UTC end time (exclusive)"))
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument(
        "--live-only",
        action="store_true",
        help=tr("edgpt.report", "Only newly published live changes"),
    )
    args = parser.parse_args()
    language.activate(language.resolve(args.archive.parent))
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
                parser.error(tr("edgpt.report", "Specify --scope from the sessions report."))
            scope = scopes.pop()
        if args.report == "summary":
            if not args.session:
                parser.error(tr("edgpt.report", "Specify --session from the sessions report."))
            result = game.session_summary(scope, args.session)
        elif args.report == "period":
            if not args.start or not args.end:
                parser.error(tr("edgpt.report", "Specify --start and --end with time zones."))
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
