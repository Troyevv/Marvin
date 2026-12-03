"""Adapters for the four audited EDGPT 7def706 wire signatures."""

import json
import os

from .game import wire
from .queries import latest_scope

# Associate raw observations, including events without a reducer, with their projected
# session boundaries. Epoch changes can split a raw session at NewCommander.
EVENTS = """ FROM raw_events o JOIN journal_order j ON j.seq=o.seq
    WHERE EXISTS (SELECT 1 FROM sessions s JOIN observations f ON f.seq=s.first_seq
      JOIN journal_order first ON first.seq=s.first_seq JOIN journal_order last ON last.seq=s.last_seq
      WHERE s.edition=? AND s.scope=? AND f.source=o.source AND f.session=o.session
      AND f.commander=o.commander AND f.environment=o.environment AND j.ordering BETWEEN first.ordering AND last.ordering) AND o.seq<=?"""


class Legacy:
    def __init__(self, module):
        self.module = module

    def read(self, mode, count=250):
        with self.module.game.read() as (db, c):
            scope = latest_scope(db, c)
            args = (c["active"], scope, c["revision"])

            def check_size(size):
                if size and size > 512 * 1024:
                    raise ValueError("edgpt_response_too_large")

            def events(n):
                check_size(
                    db.execute(
                        "SELECT sum(bytes) FROM (SELECT length(o.raw) AS bytes"
                        + EVENTS
                        + " ORDER BY j.ordering DESC LIMIT ?)",
                        (*args, n),
                    ).fetchone()[0]
                )
                rows = db.execute(
                    "SELECT o.raw" + EVENTS + " ORDER BY j.ordering DESC LIMIT ?",
                    (*args, n),
                ).fetchall()
                return [wire(json.loads(r[0])) for r in reversed(rows)]

            def latest(*names):
                placeholders = ",".join("?" for _ in names)
                r = db.execute(
                    "SELECT o.raw"
                    + EVENTS
                    + f" AND o.event IN ({placeholders}) ORDER BY j.ordering DESC LIMIT 1",
                    (*args, *names),
                ).fetchone()
                if r:
                    check_size(len(r[0]))
                    return wire(json.loads(r[0]))

            def sidecar(name):
                r = db.execute(
                    """SELECT o.raw FROM sidecars s JOIN journal_sources src ON src.id=s.source
                   JOIN observations o ON o.seq=s.latest WHERE src.directory=? AND s.name=? AND s.status='ok'""",
                    (os.path.normcase(str(self.module.source.parent.resolve())), name),
                ).fetchone()
                if r:
                    check_size(len(r[0]))
                    return wire(json.loads(r[0]))

            if mode == "get_recent_events":
                return events(max(1, min(count, 5000)))
            if mode in {"get_status", "get_navroute"}:
                return (
                    sidecar("Status.json" if mode == "get_status" else "NavRoute.json")
                    or {}
                )
            counts = dict(
                db.execute(
                    "SELECT o.event,count(*)"
                    + EVENTS
                    + " GROUP BY o.event ORDER BY count(*) DESC,o.event",
                    args,
                )
            )
            stats = db.execute(
                """SELECT count(DISTINCT o.generation),min(o.source_time),max(o.source_time),
                 count(DISTINCT nullif(d.system,'')),count(DISTINCT nullif(d.ship,''))"""
                + EVENTS.replace(
                    "WHERE EXISTS",
                    "LEFT JOIN legacy_dimensions d ON d.seq=o.seq WHERE EXISTS",
                ),
                args,
            ).fetchone()
            files = [
                r[0]
                for r in db.execute(
                    """SELECT s.name FROM sidecars s JOIN journal_sources j ON j.id=s.source
                    WHERE j.directory=? AND s.status='ok' ORDER BY s.name""",
                    (os.path.normcase(str(self.module.source.parent.resolve())),),
                )
            ]

            # Only combine sidecars positively attributed to this scope; the standalone adapters
            # retain the source-file meaning of the old no-argument methods.
            def linked(name):
                r = db.execute(
                    """SELECT o.raw FROM snapshot_links l JOIN sidecars s ON s.latest=l.snapshot
                     JOIN observations o ON o.seq=l.snapshot JOIN journal_sources j ON j.id=s.source
                     WHERE l.edition=? AND l.scope=? AND l.marker<=? AND s.status='ok' AND s.name=? AND j.directory=?""",
                    (
                        *args,
                        name,
                        os.path.normcase(str(self.module.source.parent.resolve())),
                    ),
                ).fetchone()
                if r:
                    check_size(len(r[0]))
                    return wire(json.loads(r[0]))

            return {
                "location_event": latest("Location", "FSDJump", "CarrierJump"),
                "loadout": latest("Loadout"),
                "status": linked("Status.json"),
                "navroute": linked("NavRoute.json"),
                "history_summary": {
                    "database": "edgpt.sqlite",
                    "journal_files_indexed": stats[0],
                    "events_indexed": sum(counts.values()),
                    "first_event_time": stats[1],
                    "last_event_time": stats[2],
                    "distinct_systems_seen_in_events": stats[3],
                    "distinct_ship_types_seen_in_events": stats[4],
                    "event_counts": dict(list(counts.items())[:100]),
                },
                "recent_events": events(250),
                "live_json_files": files,
            }
