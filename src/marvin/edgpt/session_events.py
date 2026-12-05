"""Durable, bounded session-boundary producer for the existing Dot event channel.

The cursor and immutable outbox are outside replaceable projection editions. A
rebuild may change knowledge of a session, but cannot turn recovery into a new
notification or change a payload already accepted by the event engine.
"""

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta

from marvin.core.observations import OUTBOX_SCHEMA, Observation, drain_outbox, enqueue


MIGRATION = (
    OUTBOX_SCHEMA,
    "CREATE INDEX edgpt_pending_observations ON observation_outbox(status) WHERE status='pending'",
    """CREATE TABLE session_event_streams (
        generation INTEGER PRIMARY KEY, source INTEGER NOT NULL, world TEXT,
        part INTEGER, header_at REAL, fid TEXT, subject TEXT, inherited INTEGER NOT NULL DEFAULT 0,
        loaded INTEGER NOT NULL DEFAULT 0, closed INTEGER NOT NULL DEFAULT 0,
        continued_part INTEGER, continued_at REAL)""",
    "CREATE INDEX session_event_continuation ON session_event_streams(source,world,continued_part)",
    """CREATE TABLE session_event_links (
        source_id TEXT PRIMARY KEY, subject TEXT NOT NULL, source INTEGER NOT NULL,
        generation INTEGER NOT NULL, transition TEXT NOT NULL, source_grant TEXT, process_after REAL)""",
    "CREATE INDEX session_event_subject ON session_event_links(subject,transition)",
)

BOUNDARIES = ("Fileheader", "Commander", "NewCommander", "LoadGame", "Continued", "Shutdown", "ClearSavedGame")
CONSUMER = "session_events"


def stamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(UTC) if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def payload(source_id, subject, transition, observed, historical):
    """Two ordered boundaries per subject, independent of byte offsets in parts."""
    return Observation(
        schema_version=1, kind="edgpt.session", source_event_id=source_id,
        subject_id=subject, position=0 if transition == "entered" else 1,
        historical=historical, transition=transition, observed_at=observed,
        expires_at=observed + timedelta(minutes=15), facts={}, parent_event_id=None,
    )


def subject_id(world, fid, anchor):
    value = json.dumps([world, fid, anchor], separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


class SessionEvents:
    def __init__(self, store, authority=None):
        self.store, self.authority = store, authority
        # Existing committed live rows belong to recovery, even if the collector
        # crashed before this producer saved its cursor.
        self.started = datetime.now(UTC)
        self.last_error = None
        self.next_attempt = 0.0
        self._counts = None

    def _grant(self):
        if self.authority is None:
            raise ValueError("permission_denied")
        return self.authority()

    def stage(self, limit=128, *, watch_since=None):
        """Atomically advance a bounded raw cursor and enqueue projected boundaries."""
        if not 1 <= limit <= 256:
            raise ValueError("invalid_limit")

        def save(db):
            control = db.execute("SELECT revision FROM projection_control").fetchone()[0]
            cursor = db.execute(
                "SELECT seq FROM replay_cursors WHERE consumer=? AND version=1", (CONSUMER,)
            ).fetchone()
            after = cursor[0] if cursor else 0
            if control <= after:
                return {"queued": 0, "more": False, "fresh_login": False}
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                """SELECT o.*,coalesce(l.published,0) AS live FROM observations o
                LEFT JOIN live_observations l ON l.seq=o.seq
                WHERE o.seq>? AND o.seq<=? AND o.kind='event'
                AND o.event IN (?,?,?,?,?,?,?) ORDER BY o.seq LIMIT ?""",
                (after, control, *BOUNDARIES, limit),
            ).fetchall()
            queued = 0
            fresh_login = False
            for row in rows:
                admitted, fresh = self._boundary(db, row, watch_since)
                queued += admitted
                fresh_login |= fresh
            if rows:
                self._counts = None
            end = rows[-1]["seq"] if len(rows) == limit else control
            db.execute("INSERT OR REPLACE INTO replay_cursors VALUES(?,1,?)", (CONSUMER, end))
            return {"queued": queued, "more": len(rows) == limit, "fresh_login": fresh_login}

        return self.store.run(save)

    def _header(self, db, row, body):
        part = body.get("part")
        part = part if type(part) is int and part > 0 else None
        observed = stamp(row["source_time"])
        inherited = None
        if part and part > 1 and observed:
            # Only the explicit Continued.Part -> Fileheader.part pair links
            # streams. Similar filenames, FID, or a running process do not.
            matches = db.execute(
                """SELECT generation,fid,subject FROM session_event_streams
                WHERE source=? AND world=? AND continued_part=? AND closed=0
                AND continued_at<=? AND subject IS NOT NULL LIMIT 2""",
                (row["source"], row["environment"], part, observed.timestamp()),
            ).fetchall()
            if len(matches) == 1:
                inherited = matches[0]
                db.execute("UPDATE session_event_streams SET continued_part=NULL WHERE generation=?",
                           (inherited["generation"],))
        db.execute(
            """INSERT OR IGNORE INTO session_event_streams
            (generation,source,world,part,header_at,fid,subject,inherited) VALUES(?,?,?,?,?,?,?,?)""",
            (row["generation"], row["source"], row["environment"], part,
             observed.timestamp() if observed else None,
             inherited["fid"] if inherited else None, inherited["subject"] if inherited else None,
             int(inherited is not None)),
        )

    def _boundary(self, db, row, watch_since):
        """Return external admission count and an independent fresh local login."""
        try:
            body = json.loads(row["raw"])
        except (ValueError, TypeError, RecursionError):
            return 0, False
        if row["event"] == "Fileheader":
            self._header(db, row, body)
            return 0, False
        stream = db.execute("SELECT * FROM session_event_streams WHERE generation=?",
                            (row["generation"],)).fetchone()
        if not stream or not stream["world"]:
            return 0, False
        if stream["source"] != row["source"]:
            # A verified append can follow an explicit source-folder change;
            # the raw generation remains the same while its active input moves.
            db.execute("UPDATE session_event_streams SET source=? WHERE generation=?",
                       (row["source"], row["generation"]))
        kind = row["event"]
        observed = stamp(row["source_time"])
        if kind == "Continued":
            part = body.get("Part")
            if type(part) is int and stream["part"] and part == stream["part"] + 1 and observed:
                db.execute("UPDATE session_event_streams SET continued_part=?,continued_at=? WHERE generation=?",
                           (part, observed.timestamp(), row["generation"]))
            return 0, False
        fid = body.get("FID")
        if kind in {"Commander", "NewCommander"}:
            if isinstance(fid, str) and fid and stream["fid"] not in (None, fid):
                db.execute("UPDATE session_event_streams SET subject=NULL,inherited=0,loaded=0 WHERE generation=?",
                           (row["generation"],))
            return 0, False
        if not observed or kind not in {"LoadGame", "Shutdown", "ClearSavedGame"}:
            return 0, False
        received = stamp(row["observed_at"])
        since = max(self.started.timestamp(), watch_since or self.started.timestamp())
        # The generic archive correctly quarantines first reads of new files.
        # A new journal created during this runtime needs stronger evidence:
        # fresh header + LoadGame and, at dispatch, a process born since watch.
        new_stream = bool(
            received and received >= self.started and stream["header_at"] is not None
            and stream["header_at"] >= int(since) and observed.timestamp() >= int(since)
            and received.timestamp() - 30 <= observed.timestamp() <= received.timestamp() + 2
        )
        historical = not (row["live"] or new_stream) or not received or received < self.started
        if kind == "LoadGame":
            if not isinstance(fid, str) or not fid or fid != row["commander"]:
                return 0, False
            if stream["inherited"] and stream["fid"] == fid and not stream["closed"]:
                db.execute("UPDATE session_event_streams SET inherited=0,loaded=1 WHERE generation=?",
                           (row["generation"],))
                return 0, False
            # An orphaned continued part is recovery, not proof of a new login.
            historical |= bool(stream["part"] and stream["part"] > 1 and not stream["loaded"])
            if not row["session"]:
                return 0, False
            _, offset = row["session"].split(":")
            anchor = db.execute(
                "SELECT prefix_hash FROM observations WHERE generation=? AND end_offset>? ORDER BY end_offset LIMIT 1",
                (row["generation"], int(offset)),
            ).fetchone()
            if not anchor:
                return 0, False
            subject = subject_id(stream["world"], fid, anchor[0].hex())
            # A new confirmed login supersedes unsent starts from the prior
            # subject in this input. Do not invent a Journal.Shutdown.
            db.execute("UPDATE session_event_streams SET closed=1 WHERE source=? AND subject IS NOT NULL AND subject!=?",
                       (row["source"], subject))
            db.execute("""UPDATE session_event_streams SET fid=?,subject=?,inherited=0,loaded=1,closed=0
                       WHERE generation=?""", (fid, subject, row["generation"]))
            transition = "entered"
        else:
            subject = stream["subject"]
            if not subject:
                return 0, False
            transition = "cleared"
            db.execute("UPDATE session_event_streams SET closed=1,continued_part=NULL WHERE subject=?", (subject,))
        source_id = "journal." + row["prefix_hash"].hex()
        if db.execute("SELECT 1 FROM observation_outbox WHERE source_id=?", (source_id,)).fetchone():
            return 0, False
        try:
            item = payload(source_id, subject, transition, observed, historical)
        except (ValueError, OverflowError):
            return 0, False
        grant, status = None, "historical" if historical else None
        if not historical:
            try:
                grant = self._grant()
            except ValueError:
                status = "permission_denied"
        enqueue(db, item)
        db.execute("INSERT INTO session_event_links VALUES(?,?,?,?,?,?,?)",
                   (source_id, subject, row["source"], row["generation"], transition, grant,
                    since if transition == "entered" and not row["live"] else None))
        if status:
            db.execute("UPDATE observation_outbox SET observation=NULL,status=? WHERE source_id=?", (status, source_id))
        return int(status is None), transition == "entered" and not historical

    def drain(self, publish, *, source, game_running, game_started, force=False):
        """The collector's existing worker retries; no timer or subscription added."""
        if publish is None or (not force and time.monotonic() < self.next_attempt):
            return 0
        if not self.store.run(lambda db: db.execute(
                "SELECT 1 FROM observation_outbox WHERE status='pending' LIMIT 1").fetchone()):
            self.last_error = None
            return 0

        def retire(db):
            # A confirmed close or source replacement invalidates a pending
            # start before any call to the receiver. Keep its digest forever.
            db.execute("""UPDATE observation_outbox SET observation=NULL,status='superseded'
                WHERE status='pending' AND source_id IN (
                  SELECT l.source_id FROM session_event_links l WHERE l.source!=? OR
                    (l.transition='entered' AND NOT EXISTS (
                       SELECT 1 FROM session_event_streams s WHERE s.subject=l.subject AND s.closed=0)))""", (source,))
        self.store.run(retire)
        self._counts = None

        def send(item):
            if datetime.now(UTC) >= item.expires_at:
                raise ValueError("expired")
            row = self.store.run(lambda db: db.execute(
                "SELECT source_grant,process_after FROM session_event_links WHERE source_id=?", (item.source_event_id,)
            ).fetchone())
            try:
                if not row or not row[0] or self._grant() != row[0]:
                    raise ValueError("permission_denied")
            except ValueError:
                # A fresh consent may never revive an observation admitted
                # under another grant. The terminal outbox receipt is local.
                self.store.run(lambda db: db.execute(
                    "UPDATE observation_outbox SET observation=NULL,status='revoked' WHERE source_id=?",
                    (item.source_event_id,)))
                raise ValueError("expired") from None
            if item.transition == "entered":
                if game_running is not True or game_started is None:
                    raise ValueError("source_unavailable")
                if row["process_after"] is not None and game_started < row["process_after"]:
                    raise ValueError("expired")
                if game_started > item.observed_at.timestamp() + 2:
                    raise ValueError("expired")
            return publish(item)

        try:
            count = drain_outbox(self.store, send)
            self.last_error, self.next_attempt = None, 0.0
            return count
        except Exception as exc:  # noqa: BLE001 - receiver failure cannot fail collection
            code = str(exc)
            self.last_error = code if code in {
                "unavailable", "queue_full", "permission_denied", "source_unavailable",
                "expired", "invalid_event", "conflict",
            } else type(exc).__name__
            self.next_attempt = time.monotonic() + 5
            return 0

    def health(self):
        if self._counts is None:
            self._counts = self.store.run(lambda db: dict(db.execute(
                "SELECT status,count(*) FROM observation_outbox GROUP BY status")))
        return {"counts": dict(self._counts), "error": self.last_error}
