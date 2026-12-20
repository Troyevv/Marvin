"""Read-only EDGPT application API. Each response uses a single SQLite read snapshot."""

import hashlib
import json
from threading import Lock
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pysqlite3 as sql

from .projections import VERSION
from .tracking import observation_id

SECTIONS = {
    "commander": ("commander", "statistics", "navigation"),
    "ships": ("ships", "instruments", "modules", "damage_observations", "power_panel"),
    "fleet": ("fleet", "stored_modules", "fleet_snapshot", "storage_snapshot"),
    "inventory": (
        "stock_snapshot",
        "material_categories",
        "suits",
        "weapons",
        "suit_loadouts",
    ),
    "engineers": ("engineers",),
    "missions": ("missions", "passengers"),
    "navigation": ("navigation", "telemetry"),
    "economy": ("stations", "services"),
    "combat": ("damage_observations",),
    "exploration": ("surveys", "biology", "codex"),
    "carrier": ("carrier",),
    "powerplay": ("powerplay",),
    "colonisation": ("colony_claims", "construction"),
}
HISTORY = {
    "ships": ("configuration", "ships"),
    "engineers": ("engineering",),
    "combat": ("combat",),
    "economy": ("station_activity", "finance"),
    "exploration": ("exploration",),
    "missions": ("missions",),
    "navigation": ("visits", "routes", "jumps"),
    "colonisation": ("colonisation",),
    "powerplay": ("powerplay",),
    "carrier": ("carrier",),
    "inventory": ("inventory", "suit_loadouts", "suits", "weapons"),
}


def wire(value, key=""):
    if isinstance(value, dict):
        return {k: wire(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [wire(i, key) for i in value]
    if type(value) is int and (
        key.casefold().endswith(("id", "address")) or abs(value) > 2**53 - 1
    ):
        return str(value)
    return value


def limit_value(limit):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    return limit


class GameData:
    def __init__(self, store, collector_health=None, *, live_status=None):
        self.store, self.collector_health = store, collector_health
        self.live_status = live_status
        self.game_started = None
        self._science = None
        self._plan_focus = None
        self._expedition = None
        self._expedition_lock = Lock()

    def expedition(self, db, control, scope):
        from . import expedition

        # A single snapshot for Command and MCP, local to this store. Notebook
        # writes bypass Journal revisions, so bind the actual interval parameters.
        intervals = expedition.intervals(db, scope)
        journal = tuple(db.execute(
            "SELECT max(seq) FROM observations WHERE kind=? AND seq<=?",
            (kind, control["revision"]),
        ).fetchone()[0] for kind in ("event", "damaged"))
        key = (scope, control["active"], control["version"], control["replay_revision"], journal, intervals)
        with self._expedition_lock:
            if not self._expedition or self._expedition[0] != key:
                self._expedition = key, expedition.read(db, control, scope, intervals)
            book = self._expedition[1]
        return expedition.with_clock(book)

    def system_facts(self, db, control, scope, session):
        from .science import read_system


        # One immutable-by-convention snapshot per GameData. Read and replace the pair
        # together so concurrent MCP and cockpit readers never mix key and payload.
        # Status-only revisions move the commander, not the planets. Use
        # observation_kind for the last committed Journal record, not archive tip.
        revision = control["revision"]
        last = db.execute("SELECT max(seq) FROM observations WHERE kind='event' AND seq<=?",
                          (revision,)).fetchone()[0]
        key = (control["active"], scope, session, last, control["replay_revision"])
        previous = self._science
        if previous and previous[0] == key:
            result = previous[1]
        else:
            result = read_system(db, key[:2], session)
            self._science = key, result
        return result

    def science(self, db, control, scope, session, now=None, *, terminal=False, field_context=None):
        from .surface import measure, separation

        revision = control["revision"]
        summary, bodies, sources, active = self.system_facts(db, control, scope, session)
        if not terminal:
            bodies = [b for b in bodies if b["signals"] or b["genera"] or b["observations"]]
        if not bodies:
            return summary, bodies, sources
        if active and not terminal:
            def with_position(body):
                if body["body_id"] != active[0]:
                    return body
                seq = self.live_status(db, self.scope_context(db, control, scope, session)) if self.live_status else None
                observation = measure(db, body, active[1], revision, now or datetime.now(UTC),
                                      continuous_seq=seq)
                row = dict(body, separation=separation(observation))
                if field_context:
                    from .terminal import instrument
                    row["field"] = instrument(body, active[1], revision, field_context, observation)
                return row
            bodies = [with_position(b) for b in bodies]
        # Private notebook writes are independent of the projection revision.
        marks = {}
        for bid, genus in db.execute("""SELECT body,genus FROM knowledge_surface
                WHERE scope=? AND address=?""", (scope, summary["system_address"])):
            marks.setdefault(bid, []).append(genus)
        return summary, [dict(b, skipped="" in marks.get(b["body_id"], ()),
                              skipped_genera=[g for g in marks.get(b["body_id"], ()) if g])
                         for b in bodies], sources

    def session_live(self, ctx, collector):
        if ctx["session_status"] != "open_observed" or collector.get("game_running") is not True:
            return False
        if self.game_started is None:
            return True
        try:
            return datetime.fromisoformat(ctx["source_time"]).timestamp() + 1 >= self.game_started
        except (TypeError, ValueError, OverflowError, OSError):
            return False

    @contextmanager
    def read(self):
        with self.store.reader() as db:
            db.row_factory = sql.Row
            db.execute("BEGIN")
            c = db.execute("SELECT * FROM projection_control").fetchone()
            yield db, c

    def envelope(self, db, c):
        archived = db.execute(
            "SELECT coalesce(max(seq),0) FROM observations"
        ).fetchone()[0]
        return {
            "schema_version": 1,
            "handler_version": c["version"],
            "required_version": VERSION,
            "revision": c["revision"],
            "archive_revision": archived,
            "last_replay_revision": c["replay_revision"],
            "up_to_date": c["version"] == VERSION and c["revision"] == archived,
            "collector": self.collector_health()
            if self.collector_health
            else {"state": "unknown"},
        }

    def scopes(self):
        with self.read() as (db, c):
            rows = db.execute(
                """SELECT scope,id AS session,first_seq,last_seq,closed,event_count
                                FROM sessions s JOIN journal_order j ON j.seq=s.last_seq WHERE edition=? ORDER BY j.ordering DESC""",
                (c["active"],),
            )
            return {**self.envelope(db, c), "sessions": [dict(r) for r in rows]}

    @staticmethod
    def scope_context(db, c, scope, session=None):
        args = (c["active"], scope)
        cond = " AND s.id=?" if session is not None else ""
        row = db.execute(
            """SELECT s.*,o.source,o.source_time,o.observed_at,j.ordering
                 FROM sessions s JOIN observations o ON o.seq=s.last_seq JOIN journal_order j ON j.seq=o.seq
                 WHERE s.edition=? AND s.scope=?"""
            + cond
            + " ORDER BY j.ordering DESC LIMIT 1",
            (*args, session) if session is not None else args,
        ).fetchone()
        if not row:
            raise ValueError("not_found")
        pilot = db.execute(
            """SELECT p.* FROM pilots p JOIN journal_order j ON j.seq=p.seq
            JOIN observations o ON o.seq=p.seq WHERE p.edition=? AND o.source=? ORDER BY j.ordering DESC LIMIT 1""",
            (c["active"], row["source"]),
        ).fetchone()
        latest = bool(pilot and pilot["session"] == row["id"])
        current = latest and not row["closed"]
        context = dict(row)
        context.update(
            ship=row["ship"],
            market=pilot["market"] if current else None,
            vehicle=pilot["vehicle"] if latest else None,
            session_status="closed"
            if row["closed"] == 1
            else "open_observed"
            if current
            else "last_known",
            epoch_confirmed=not json.loads(scope)[2].startswith("unconfirmed/"),
        )
        return context

    @staticmethod
    def provenance(db, seq):
        if seq is None:
            return None
        row = db.execute(
            """SELECT seq,source,filename,position,kind,event,source_time,observed_at,hex(prefix_hash) AS prefix_hash
                            FROM observations WHERE seq=?""",
            (seq,),
        ).fetchone()
        return dict(row) if row else None

    def state(self, scope, section):
        if section not in SECTIONS:
            raise ValueError("unknown game section")
        with self.read() as (db, c):
            return self.read_state(db, c, scope, section)

    def read_state(
        self, db, c, scope, section, *, recent=True, limit=-1, offset=0, envelope=None
    ):
        ctx = self.scope_context(db, c, scope)
        args = c["active"], scope
        groups = SECTIONS[section]
        items = []
        envelope = envelope or self.envelope(db, c)
        collector = envelope["collector"]
        old = (
            ctx["session_status"] != "open_observed"
            or collector.get("game_running") is False
            or collector.get("source_available") is False
            or collector["state"] in ("stopped", "degraded")
        )
        cargo = "cargo/" + str(ctx["ship"]) + "/" + str(ctx["vehicle"])
        # Page visible entities, the credit balance and container quantities together.
        sql = (
            """SELECT section,owner,object,data,seq,quality,field_sources,NULL AS delta
                 FROM entities WHERE edition=? AND scope=? AND section IN ("""
            + ",".join("?" for _ in groups)
            + """)
                 AND (section NOT IN ('navigation','telemetry') OR owner=?)
                 AND (section NOT IN ('modules','damage_observations','power_panel','passengers') OR owner=?)
                 AND (section NOT IN ('ships','instruments') OR object=?)
                 AND (section!='stock_snapshot' OR object NOT LIKE 'cargo/%' OR object=?)"""
        )
        if section == "commander":
            sql += " AND (section != 'navigation' OR object='location')"
        params = [*args, *groups, ctx["id"], ctx["ship"], ctx["ship"], cargo]
        if section in {"commander", "economy"}:
            sql += " UNION ALL SELECT 'balance','','',credits,seq,NULL,NULL,NULL FROM balances WHERE edition=? AND scope=?"
            params.extend(args)
        if section == "inventory":
            sql += """ UNION ALL SELECT 'stock',container,item,count,seq,NULL,NULL,delta FROM stock
                       WHERE edition=? AND scope=? AND (container NOT LIKE 'cargo/%' OR container=?)"""
            params.extend((*args, cargo))
        for r in db.execute(
            sql + " ORDER BY section,owner,object LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ):
            kind, owner = r["section"], r["owner"]
            if kind in {"balance", "stock"}:
                balance = kind == "balance"
                item = {
                    "kind": kind,
                    "value": r["data"],
                    "quality": "partial" if r["data"] is None else "known",
                    "unit": "CR"
                    if balance
                    else "t"
                    if owner.startswith("cargo/")
                    else "count",
                    "provenance": self.provenance(db, r["seq"]),
                    "reason": None,
                }
                if r["data"] is None:
                    item["reason"] = (
                        "missing_balance_or_transaction_amount"
                        if balance
                        else "unknown_baseline"
                    )
                if not balance:
                    item.update(
                        container=owner, item=r["object"], observed_delta=r["delta"]
                    )
                items.append(item)
                continue
            quality = r["quality"]
            if kind == "services" and (
                ctx["market"] != owner
                or not db.execute(
                    """SELECT 1 FROM entities WHERE edition=? AND scope=? AND section='open_service'
                   AND owner=? AND object=?""",
                    (*args, ctx["id"], r["object"]),
                ).fetchone()
            ):
                quality = "last_known"
            p = self.provenance(db, r["seq"])
            availability = None
            if p["kind"] == "snapshot":
                s = db.execute(
                    "SELECT status,latest FROM sidecars WHERE source=? AND name=?",
                    (p["source"], p["filename"]),
                ).fetchone()
                availability = s["status"] if s else "unknown"
                if not s or s["status"] != "ok" or s["latest"] != p["seq"]:
                    quality = "last_known"
            items.append(
                {
                    "kind": kind,
                    "owner": owner,
                    "key": r["object"],
                    "value": wire(json.loads(r["data"])),
                    "quality": quality,
                    "freshness": "last_known"
                    if old or quality == "last_known"
                    else "observed",
                    "source_status": availability,
                    "field_observations": json.loads(r["field_sources"]),
                    "provenance": p,
                }
            )
        for item in items:
            source = item["provenance"]
            if "source_status" not in item and source["kind"] == "snapshot":
                sidecar = db.execute(
                    "SELECT status,latest FROM sidecars WHERE source=? AND name=?",
                    (source["source"], source["filename"]),
                ).fetchone()
                item["source_status"] = sidecar["status"] if sidecar else "unknown"
                if (
                    not sidecar
                    or sidecar["status"] != "ok"
                    or sidecar["latest"] != source["seq"]
                ):
                    item["quality"] = (
                        "last_known" if item["quality"] == "known" else item["quality"]
                    )
            item.setdefault(
                "freshness",
                "last_known" if old or item["quality"] == "last_known" else "observed",
            )
        recent = (
            self._history(db, c, scope, HISTORY.get(section, ()), limit=20)
            if recent and section in HISTORY
            else []
        )
        quality = (
            "unknown"
            if not items and not recent
            else (
                "partial"
                if any(i["quality"] == "partial" for i in items)
                else "last_known"
                if old or (items and all(i["quality"] == "last_known" for i in items))
                else "known"
            )
        )
        return {
            **envelope,
            "scope": scope,
            "section": section,
            "session": ctx["id"],
            "session_status": ctx["session_status"],
            "epoch_confirmed": ctx["epoch_confirmed"],
            "ship_id": ctx["ship"],
            "vehicle": ctx["vehicle"],
            "quality": quality,
            "reason": "no_observations" if quality == "unknown" else None,
            "items": items,
            "recent_history": recent,
        }

    def _history(
        self,
        db,
        c,
        scope,
        sections=(),
        *,
        session=None,
        action=None,
        object_id=None,
        start=None,
        end=None,
        limit=100,
        offset=0,
    ):
        if type(offset) is not int or offset < 0:
            raise ValueError("negative offset")
        query = self.change_select() + " WHERE h.edition=? AND h.scope=? AND h.seq<=?"
        args = [c["active"], scope, c["revision"]]
        if sections:
            query += " AND h.section IN (" + ",".join("?" for _ in sections) + ")"
            args.extend(sections)
        for condition, value in (
            ("h.session=?", session),
            ("h.action=?", action),
            ("h.object=?", object_id),
            ("julianday(o.source_time)>=julianday(?)", start),
            ("julianday(o.source_time)<julianday(?)", end),
        ):
            if value is not None:
                query += " AND " + condition
                args.append(value)
        rows = db.execute(
            query + " ORDER BY h.ordering DESC,h.section,h.object LIMIT ? OFFSET ?",
            (*args, limit_value(limit), offset),
        )
        return [self.change(db, r) for r in rows]

    @staticmethod
    def change_select():
        return """SELECT h.*,o.generation,o.position,o.prefix_hash,l.published FROM game_history h
                  JOIN observations o ON o.seq=h.seq LEFT JOIN live_observations l ON l.seq=h.seq"""

    def change(self, db, row):
        obs = observation_id(row)
        return {
            "id": obs
            + "/"
            + json.dumps([row["section"], row["object"]], separators=(",", ":")),
            "revision": row["seq"],
            "scope": row["scope"],
            "session": row["session"],
            "section": row["section"],
            "action": row["action"],
            "object": row["object"],
            "details": wire(json.loads(row["details"])),
            "provenance": self.provenance(db, row["data_seq"]),
            "journal": self.provenance(db, row["seq"])
            if row["data_seq"] != row["seq"]
            else None,
            "origin": "live_append" if row["published"] is not None else "archive",
            "live_eligible": bool(row["published"]),
        }

    def history(
        self,
        scope,
        *,
        section=None,
        session=None,
        start=None,
        end=None,
        limit=100,
        offset=0,
    ):
        with self.read() as (db, c):
            ctx = self.scope_context(db, c, scope, session)
            rows = self._history(
                db,
                c,
                scope,
                (section,) if section else (),
                session=session,
                start=start,
                end=end,
                limit=limit,
                offset=offset,
            )
            return {
                **self.envelope(db, c),
                "session_status": ctx["session_status"],
                "history": rows,
            }

    def session_summary(self, scope, session):
        with self.read() as (db, c):
            return self.read_session_summary(db, c, scope, session)

    def read_session_summary(self, db, c, scope, session):
        ctx = self.scope_context(db, c, scope, session)
        args = (c["active"], scope, session)
        sums = db.execute(
            """SELECT sum(amount),count(amount) FROM ledger
                           WHERE edition=? AND scope=? AND session=?""",
            args,
        ).fetchone()
        counts = db.execute(
            """SELECT section,count(*) FROM game_history WHERE edition=? AND scope=?
                             AND session=? GROUP BY section ORDER BY section""",
            args,
        )
        first = self.provenance(db, ctx["first_seq"])
        last = self.provenance(db, ctx["last_seq"])
        env = self.envelope(db, c)
        active = self.session_live(ctx, env["collector"])
        duration = None
        if (ctx["closed"] == 1 or active) and first["event"] in {
            "NewCommander",
            "LoadGame",
            "Commander",
        }:
            try:
                seconds = (
                    (datetime.now(UTC) if active else datetime.fromisoformat(last["source_time"]))
                    - datetime.fromisoformat(first["source_time"])
                ).total_seconds()
                duration = seconds if seconds >= 0 else None
            except (ValueError, TypeError, OverflowError):
                pass
        gaps = [
            dict(r)
            for r in db.execute(
                """SELECT last_poll,resumed FROM observation_gaps
            WHERE source=? AND julianday(last_poll)<=julianday(?) AND julianday(resumed)>=julianday(?)""",
                (ctx["source"], last["source_time"], first["source_time"]),
            )
        ]
        anchors = db.execute(
            """SELECT l.balance FROM ledger l JOIN journal_order j ON j.seq=l.seq
               WHERE l.edition=? AND l.scope=? AND l.session=? AND l.kind IN ('LoadGame','CarrierBankTransfer')
               AND l.balance IS NOT NULL ORDER BY j.ordering""", args
        ).fetchall()
        return {
            **env,
            "observed_balance_change": anchors[-1][0] - anchors[0][0] if len(anchors) >= 2 else None,
            "scope": scope,
            "session": session,
            "session_status": ctx["session_status"],
            "first": first,
            "last": last,
            "observed_events": ctx["event_count"],
            "changes": dict(counts.fetchall()),
            "duration_seconds": duration,
            "duration_reason": "missing_or_inconsistent_boundary"
            if duration is None
            else None,
            "known_net_credits": sums[0],
            "known_transactions": sums[1],
            "source_gaps": gaps,
            "quality": "partial",
            "reason": "observed_operations_only",
        }

    def period_summary(self, scope, start, end):
        first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if not first.tzinfo or not last.tzinfo or first >= last:
            raise ValueError("expected a non-empty timezone-aware interval")
        with self.read() as (db, c):
            return self.read_period_summary(db, c, scope, start, end)

    def read_period_summary(self, db, c, scope, start, end):
        self.scope_context(db, c, scope)
        args = (c["active"], scope, start, end)
        within = """ WHERE h.edition=? AND h.scope=? AND julianday(o.source_time)>=julianday(?)
                   AND julianday(o.source_time)<julianday(?)"""
        records = db.execute(
            "SELECT h.section,count(*) FROM game_history h JOIN observations o ON o.seq=h.seq"
            + within
            + " GROUP BY h.section",
            args,
        )
        changes = dict(records.fetchall())
        amounts = [
            r[0]
            for r in db.execute(
                "SELECT h.amount FROM ledger h JOIN observations o ON o.seq=h.seq"
                + within
                + " AND h.amount IS NOT NULL",
                args,
            )
        ]
        sessions = [
            r[0]
            for r in db.execute(
                "SELECT DISTINCT h.session FROM game_history h JOIN observations o "
                "ON o.seq=h.seq" + within + " ORDER BY h.session",
                args,
            )
        ]
        return {
            **self.envelope(db, c),
            "scope": scope,
            "start": start,
            "end": end,
            "sessions_with_changes": sessions,
            "changes": changes,
            "known_net_credits": sum(amounts) if amounts else None,
            "known_transactions": len(amounts),
            "quality": "partial",
            "reason": "observed_operations_only",
        }

    def coverage(self):
        from .coverage import registry

        entries = registry()
        supported = {name for row in entries for name in row["events"]}
        with self.read() as (db, c):
            unknown = [
                dict(r)
                for r in db.execute(
                    "SELECT event,count(*) AS count FROM raw_events GROUP BY event"
                )
                if r["event"] not in supported and r["event"] != "Fileheader"
            ]
            versions = [
                dict(r)
                for r in db.execute("""SELECT json_extract(CAST(raw AS TEXT),'$.gameversion') AS version,
                      json_extract(CAST(raw AS TEXT),'$.build') AS build,count(*) AS streams FROM raw_events
                      WHERE event='Fileheader' AND json_valid(CAST(raw AS TEXT)) GROUP BY version,build""")
            ]
            return {
                **self.envelope(db, c),
                "registry": entries,
                "source_versions": versions,
                "unhandled_events": unknown,
                "attribution_gaps": [
                    dict(r)
                    for r in db.execute(
                        """SELECT s.filename, count(*) AS observations
                     FROM raw_snapshots s LEFT JOIN snapshot_links l ON l.snapshot=s.seq AND l.edition=?
                     WHERE s.seq<=? AND l.snapshot IS NULL GROUP BY s.filename ORDER BY s.filename""",
                        (c["active"], c["revision"]),
                    )
                ],
                "unassigned_journal_events": db.execute(
                    """SELECT count(*) FROM raw_events WHERE seq<=?
                        AND (commander IS NULL OR environment IS NULL OR session IS NULL)""",
                    (c["revision"],),
                ).fetchone()[0],
                "incompatible_fields": [
                    dict(r)
                    for r in db.execute(
                        """SELECT action,count(*) AS observations
                       FROM game_history WHERE edition=? AND section='source_errors' GROUP BY action""",
                        (c["active"],),
                    )
                ],
            }

    def changes(
        self,
        after_revision=0,
        limit=100,
        *,
        scope=None,
        live_only=False,
        significant_only=False,
    ):
        """Page whole observations. A single observation can update several projections."""
        if type(after_revision) is not int or after_revision < 0:
            raise ValueError("invalid revision")
        with self.read() as (db, c):
            where = " WHERE h.edition=? AND h.seq>? AND h.seq<=?"
            params = [c["active"], after_revision, c["revision"]]
            if scope is not None:
                where += " AND h.scope=?"
                params.append(scope)
            if live_only:
                where += " AND l.published=1"
            if significant_only:
                where += " AND h.significant=1"
            seqs = [
                r[0]
                for r in db.execute(
                    "SELECT DISTINCT h.seq FROM game_history h LEFT JOIN live_observations l "
                    "ON l.seq=h.seq" + where + " ORDER BY h.seq LIMIT ?",
                    (*params, limit_value(limit)),
                )
            ]
            rows = []
            if seqs:
                params[2] = seqs[-1]
                rows = [
                    self.change(db, r)
                    for r in db.execute(
                        self.change_select()
                        + where
                        + " ORDER BY h.seq,h.section,h.object",
                        params,
                    )
                ]
            return {
                **self.envelope(db, c),
                "changes": rows,
                "reconcile_state": after_revision < c["replay_revision"]
                or after_revision > c["revision"],
                "next_revision": seqs[-1] if len(seqs) == limit else c["revision"],
            }

    def significant_events(self, after_revision=0, limit=100, *, live_only=False):
        page = self.changes(
            after_revision, limit, live_only=live_only, significant_only=True
        )
        page["events"] = [
            {
                "id": r["id"],
                "event": r["action"],
                "revision": r["revision"],
                "scope": r["scope"],
                "session": r["session"],
                "source": r["provenance"],
                "origin": r["origin"],
                "live_eligible": r["live_eligible"],
            }
            for r in page.pop("changes")
        ]
        return page

    def session_observations(self, after_revision=0, limit=100):
        """Session boundary payloads; runtime admission lives in session_events."""
        page = self.changes(after_revision, limit, significant_only=True)
        observations = []
        for change in page.pop("changes"):
            action = change["action"]
            if change["section"] != "sessions" or action not in {
                "LoadGame",
                "Shutdown",
            }:
                continue
            source = change["provenance"]
            try:
                stamp = datetime.fromisoformat(source["source_time"])
                if not stamp.tzinfo:
                    continue
                observed = stamp.astimezone(UTC)
                expires = observed + timedelta(minutes=15)
            except (ValueError, TypeError, OverflowError):
                continue
            # The immutable session anchor is unique across save boundaries, including a
            # previously unconfirmed epoch that was resolved during late backfill.
            world, fid, _ = json.loads(change["scope"])
            subject = json.dumps([world, fid, change["session"]], separators=(",", ":"))
            observations.append(
                {
                    "schema_version": 1,
                    "kind": "edgpt.session",
                    "source_event_id": "journal." + source["prefix_hash"].lower(),
                    "subject_id": hashlib.sha256(subject.encode()).hexdigest(),
                    # A session has one start and one close. Byte offsets reset
                    # at Continued and must not be used as its watermark.
                    "position": 0 if action == "LoadGame" else 1,
                    "historical": not change["live_eligible"],
                    "transition": "entered" if action == "LoadGame" else "cleared",
                    "observed_at": observed.isoformat(),
                    "expires_at": expires.isoformat(),
                    "facts": {},
                    "parent_event_id": None,
                }
            )
        return {**page, "observations": observations}
