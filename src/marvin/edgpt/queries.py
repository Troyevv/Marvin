"""Bounded public reads of one committed EDGPT edition per call."""

import json
from itertools import islice

from .coverage import registry
from .game import HISTORY, SECTIONS, wire
from .page_views import FrozenRows, PageView, PageViews
from .paging import continuation, position, signature
from .values import dump

SECTION_TOOLS = {
    s: "edgpt_get_" + {"ships": "ship", "commander": "state"}.get(s, s)
    for s in SECTIONS
}
ROW_BYTES = 6000
PAGE_BYTES = 46000


def row(
    kind, key, value, provenance=None, *, quality="known", owner=None, freshness=None
):
    return {
        "kind": kind,
        "key": str(key),
        "owner": owner,
        "value": wire(value),
        "quality": quality,
        "provenance": provenance,
        "freshness": freshness,
    }


def item_row(item):
    value = {
        k: v
        for k, v in item.items()
        if k
        not in {
            "kind",
            "key",
            "item",
            "owner",
            "container",
            "provenance",
            "freshness",
            "quality",
        }
    }
    return row(
        item["kind"],
        item.get("key", item.get("item", "")),
        value,
        item["provenance"],
        owner=item.get("owner", item.get("container")),
        quality=item["quality"],
        freshness=item["freshness"],
    )


def fragments(value, path=""):
    """Lossless JSON Pointer pieces. Never elide the tail of a route or loadout."""
    if len(dump(value)) <= ROW_BYTES:
        yield path, None, value
    elif isinstance(value, (list, dict)):
        children = enumerate(value) if isinstance(value, list) else value.items()
        for key, child in children:
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            yield from fragments(child, path + "/" + escaped)
    elif isinstance(value, str):
        for i in range(0, len(value), 400):
            yield path, i, value[i : i + 400]
    else:
        yield path, None, value


def bounded(records, key, offset, part, limit):
    rows, size = [], 0
    for i, record in enumerate(records, offset):
        pieces = fragments(record["value"])
        start = part if i == offset else 0
        for j, (path, text_offset, value) in enumerate(
            islice(pieces, start, None), start
        ):
            entry = {
                **record,
                "value": value,
                "path": path or None,
                "text_offset": text_offset,
            }
            cost = len(dump(entry))
            if len(rows) == limit or (rows and size + cost > PAGE_BYTES):
                return rows, continuation(key, i, j)
            rows.append(entry)
            size += cost
    return rows, None


def latest_scope(db, c):
    found = db.execute(
        """SELECT scope FROM sessions s JOIN journal_order j ON j.seq=s.last_seq
                          WHERE edition=? ORDER BY j.ordering DESC LIMIT 1""",
        (c["active"],),
    ).fetchone()
    return found[0] if found else None


class Queries:
    def __init__(self, game):
        self.game = game
        self.views = PageViews()

    def page(self, mode, scope, cursor, limit, *, grant_epoch=None, **opts):
        binding = signature([mode, scope, opts, grant_epoch])
        immutable_report = mode in {"report", "compare"}
        if cursor and not immutable_report:
            view, offset, part = self.views.resume(cursor, binding)
            if view.rows is not None:
                rows, following = bounded(
                    view.rows.read(offset, limit + 1), view.key, offset, part, limit
                )
                return self.response(mode, view, rows, following)
            # Append-only rows can be paged directly with a fixed upper sequence.
            # A rebuilt edition can reattribute history or change its links to sidecars.
            with self.game.read() as (db, current):
                if (mode != "observations" or view.scope) and any(
                    current[key] != view.control[key]
                    for key in ("active", "version", "replay_revision")
                ):
                    raise ValueError("stale_cursor")
                records = self.records(
                    db, view.control, mode, view.scope, offset, limit + 1, opts
                )
                rows, following = bounded(records, view.key, offset, part, limit)
                return self.response(mode, view, rows, following)

        with self.game.read() as (db, c):
            env = self.game.envelope(db, c)
            scope = scope or (
                latest_scope(db, c)
                if mode not in {"sessions", "coverage", "archive", "observations"}
                else None
            )
            ctx = (
                self.game.scope_context(db, c, scope, opts.get("session"))
                if scope and not immutable_report
                else {}
            )
            if mode == "fleet" and scope:
                ctx["fleet_known"] = bool(db.execute("""SELECT 1 FROM entities WHERE edition=? AND scope=?
                    AND section='fleet_snapshot' AND quality='known'""", (c["active"], scope)).fetchone())
            view = PageView(binding, scope, dict(c), env, ctx)
            if immutable_report:
                from .reports import get_report

                report = get_report(db, scope, opts.get("report_id") or opts["after"])
                frozen = json.loads(report["metadata"])
                view.envelope.update(
                    {
                        k: frozen[k]
                        for k in (
                            "revision",
                            "archive_revision",
                            "collector",
                            "up_to_date",
                        )
                    }
                )
                view.context = dict(
                    frozen["last"], session_status=frozen["session_status"]
                )
                view.key = binding
            offset, part = position(cursor, view.key)
            records = self.records(db, c, mode, scope, offset, limit + 1, opts, env)
            rows, following = bounded(records, view.key, offset, part, limit)
            if following and not immutable_report:
                if (
                    mode not in {"history", "ledger", "observations"}
                    and opts.get("view") != "activity"
                ):

                    def frozen_rows():
                        start = 0
                        while True:
                            batch = list(
                                self.records(db, c, mode, scope, start, 250, opts, env)
                            )
                            yield from batch
                            if len(batch) < 250:
                                break
                            start += len(batch)

                    view.rows = FrozenRows(frozen_rows())
                self.views.remember(view)
            return self.response(mode, view, rows, following)

    @staticmethod
    def response(mode, view, rows, following):
        env, ctx, scope = view.envelope, view.context, view.scope
        limitations = []
        if mode == "fleet" and not ctx.get("fleet_known"):
            limitations.append("open_shipyard_for_stored_ships")
        if not rows:
            limitations.append("no_matching_observations")
        if not env["up_to_date"]:
            limitations.append("projection_pending")
        if any(r["quality"] == "partial" for r in rows):
            limitations.append("partial_observations")
        if any(r["quality"] == "unknown" for r in rows):
            limitations.append("unknown_quality")
        if mode in {"session_summary", "ledger"}:
            limitations.append("observed_operations_only")
        if any(
            r["freshness"] == "last_known" or r["quality"] == "last_known" for r in rows
        ):
            limitations.append("last_known")
        anchor = next((r["provenance"] for r in rows if r["provenance"]), {}) or {}
        return {
            "scope": scope,
            "revision": env["revision"],
            "archive_revision": env["archive_revision"],
            "up_to_date": env["up_to_date"],
            "collector": {
                k: v
                for k, v in env["collector"].items()
                if k in {"state", "game_running", "source_available"}
            },
            "session_status": ctx.get("session_status"),
            "source_time": anchor.get("source_time", ctx.get("source_time")),
            "observed_at": anchor.get("observed_at", ctx.get("observed_at")),
            "limitations": limitations,
            "rows": rows,
            "next_cursor": following,
        }

    def records(self, db, c, mode, scope, offset, limit, opts, envelope=None):
        if mode == "sessions":
            for s in db.execute(
                """SELECT s.* FROM sessions s JOIN journal_order j ON j.seq=s.last_seq
                    WHERE edition=? AND (? IS NULL OR scope=?) ORDER BY j.ordering DESC,s.id LIMIT ? OFFSET ?""",
                (c["active"], scope, scope, limit, offset),
            ):
                yield row(
                    "session",
                    s["id"],
                    {
                        "scope": s["scope"],
                        "first": self.game.provenance(db, s["first_seq"]),
                        "session_status": "interrupted"
                        if s["closed"] == 2
                        else self.game.scope_context(db, c, s["scope"], s["id"])[
                            "session_status"
                        ],
                        "ship": s["ship"],
                        "observed_events": s["event_count"],
                    },
                    self.game.provenance(db, s["last_seq"]),
                )
            return
        if mode == "coverage" and opts.get("dataset", "registry") != "registry":
            dataset = opts["dataset"]
            if dataset == "unattributed_snapshots":
                sql = """SELECT o.filename,count(*) FROM raw_snapshots o LEFT JOIN snapshot_links l
                        ON l.snapshot=o.seq AND l.edition=? WHERE o.seq<=? AND l.snapshot IS NULL
                        GROUP BY o.filename ORDER BY o.filename"""
                args = (c["active"], c["revision"])
            elif dataset == "source_errors":
                sql = """SELECT action,count(*) FROM game_history WHERE edition=? AND section='source_errors'
                         GROUP BY action ORDER BY action"""
                args = (c["active"],)
            else:
                supported = sorted(
                    {event for r in registry() for event in r["events"]}
                    | {"Fileheader"}
                )
                sql = (
                    "SELECT event,count(*) FROM raw_events WHERE seq<=? AND event NOT IN ("
                    + ",".join("?" for _ in supported)
                    + ") GROUP BY event ORDER BY event"
                )
                args = (c["revision"], *supported)
            for name, count in db.execute(
                sql + " LIMIT ? OFFSET ?", (*args, limit, offset)
            ):
                yield row(dataset, name, {"observations": count}, quality="partial")
            return
        if mode == "coverage":
            for r in registry()[offset : offset + limit]:
                yield row("coverage", r["section"], r)
            return
        if mode == "archive":
            for r in db.execute(
                """SELECT f.source,f.name,f.generation,f.pending,f.error,g.offset,g.events,g.damaged,
                    hex(g.header_hash) AS header_hash FROM journal_files f LEFT JOIN generations g ON g.id=f.generation
                    ORDER BY f.source,f.name LIMIT ? OFFSET ?""",
                (limit, offset),
            ):
                yield row(
                    "journal_file",
                    r["name"],
                    dict(r),
                    quality="partial"
                    if r["damaged"] or r["error"] or r["pending"]
                    else "known",
                )
            return
        if mode == "observations":
            where, args = ["o.seq<=?"], [c["revision"]]
            for k, column in (("seq", "o.seq"), ("generation", "o.generation")):
                if opts.get(k) is not None:
                    where.append(column + "=?")
                    args.append(opts[k])
            if scope:
                session = opts.get("session")
                where.append("""(EXISTS (SELECT 1 FROM sessions s JOIN observations f ON f.seq=s.first_seq
                    JOIN journal_order first ON first.seq=s.first_seq JOIN journal_order last ON last.seq=s.last_seq
                    JOIN journal_order j ON j.seq=o.seq WHERE s.edition=? AND s.scope=? AND (? IS NULL OR s.id=?)
                    AND f.source=o.source AND f.session=o.session AND f.commander=o.commander
                    AND f.environment=o.environment AND j.ordering BETWEEN first.ordering AND last.ordering)
                    OR EXISTS (SELECT 1 FROM snapshot_links l WHERE l.edition=? AND l.scope=?
                    AND (? IS NULL OR l.session=?) AND l.marker<=? AND l.snapshot=o.seq))""")
                args.extend(
                    (
                        c["active"],
                        scope,
                        session,
                        session,
                        c["active"],
                        scope,
                        session,
                        session,
                        c["revision"],
                    )
                )
            for r in db.execute(
                "SELECT o.* FROM observations o WHERE "
                + " AND ".join(where)
                + " ORDER BY o.seq LIMIT ? OFFSET ?",
                (*args, limit, offset),
            ):
                values = {
                    "generation": r["generation"],
                    "end_offset": r["end_offset"],
                    "record_kind": r["kind"],
                    "error": r["error"],
                }
                if opts["fields"] and r["kind"] != "damaged":
                    values["fields"] = json.loads(r["raw"])
                yield row(
                    "observation",
                    r["seq"],
                    values,
                    self.game.provenance(db, r["seq"]),
                    quality="partial" if r["error"] else "known",
                )
            return
        if not scope:
            return
        if mode == "exploration" and opts.get("view") == "expedition":
            from . import expedition

            rows = opts.get("_expedition")
            if rows is None:
                rows = list(expedition.records(self.game.expedition(db, c, scope)))
                opts["_expedition"] = rows
            for kind, key, item in rows[offset:offset+limit]:
                seq = item.get("seq") or (item["id"] if kind == "expedition_stop" else None)
                yield row(kind, key, item, self.game.provenance(db, int(seq)) if seq else None,
                          quality="partial")
            return
        if mode == "exploration" and opts.get("view") == "science":
            session = self.game.scope_context(db, c, scope)["id"]
            summary, bodies, sources = self.game.science(db, c, scope, session)
            for item in [summary, *bodies][offset:offset+limit]:
                key = item.get("body_id", "system")
                yield row("science_summary" if key == "system" else "science_body", key, item,
                          self.game.provenance(db, sources.get(key)), quality="partial")
        elif mode in SECTIONS and opts.get("view") == "activity":
            sections = HISTORY.get(mode, (mode,))
            for change in self.game._history(
                db, c, scope, sections, offset=offset, limit=limit
            ):
                yield row(
                    change["section"],
                    change["id"],
                    {
                        k: v
                        for k, v in change.items()
                        if k not in {"id", "provenance", "scope", "section"}
                    },
                    change["provenance"],
                )
        elif mode in SECTIONS:
            page = self.game.read_state(
                db,
                c,
                scope,
                mode,
                recent=False,
                limit=limit,
                offset=offset,
                envelope=envelope,
            )
            yield from (item_row(i) for i in page["items"])
        elif mode == "history":
            changes = self.game._history(
                db,
                c,
                scope,
                (opts["section"],) if opts.get("section") else (),
                **{
                    k: opts.get(k)
                    for k in ("session", "action", "object_id", "start", "end")
                },
                limit=limit,
                offset=offset,
            )
            for change in changes:
                yield row(
                    change["section"],
                    change["id"],
                    {
                        k: v
                        for k, v in change.items()
                        if k not in {"id", "provenance", "scope", "section"}
                    },
                    change["provenance"],
                )
        elif mode == "ledger":
            where, args = self.interval(opts)
            for r in db.execute(
                """SELECT h.* FROM ledger h JOIN observations o ON o.seq=h.seq
                WHERE h.edition=? AND h.scope=? AND h.seq<=?"""
                + where
                + " ORDER BY h.seq LIMIT ? OFFSET ?",
                (c["active"], scope, c["revision"], *args, limit, offset),
            ):
                yield row(
                    "ledger",
                    r["seq"],
                    {
                        "event": r["kind"],
                        "session": r["session"],
                        "amount_cr": r["amount"],
                        "balance_cr": r["balance"],
                    },
                    self.game.provenance(db, r["seq"]),
                    quality="partial" if r["balance"] is None else "known",
                )
        elif mode == "session_summary" and offset == 0:
            s = self.game.read_session_summary(db, c, scope, opts["session"])
            keys = (
                "session",
                "first",
                "last",
                "observed_events",
                "changes",
                "duration_seconds",
                "duration_reason",
                "known_net_credits",
                "known_transactions",
                "source_gaps",
                "reason",
            )
            yield row(
                mode,
                opts["session"],
                {k: s[k] for k in keys},
                s["last"],
                quality="partial",
            )
        elif mode == "report":
            from .reports import report_rows

            yield from report_rows(db, scope, opts["report_id"], offset, limit)
        elif mode == "compare":
            from .reports import compare_rows

            yield from compare_rows(
                db, scope, opts["before"], opts["after"], offset, limit
            )

    @staticmethod
    def interval(opts):
        where, args = "", []
        for column, op, key in [
            ("h.session", "=", "session"),
            ("julianday(o.source_time)", ">=", "start"),
            ("julianday(o.source_time)", "<", "end"),
        ]:
            if opts.get(key) is not None:
                where += f" AND {column}{op}" + (
                    "?" if key == "session" else "julianday(?)"
                )
                args.append(opts[key])
        return where, args
