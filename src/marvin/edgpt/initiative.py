"""Live-only edges in the committed cockpit projections, independent of HUD visibility."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal

from pydantic import Field

from marvin.core.observations import EventKind, Facts, Observation, enqueue
from .session_events import stamp


class Risk(Facts):
    metric: Literal["fuel_tonnes", "hull_percent"]
    value: float = Field(ge=0)
    threshold: float = Field(gt=0)


class Attention(Facts):
    reason: Literal["redirected", "deadline"]
    deadline_utc: str | None = Field(default=None, max_length=48)


class Stale(Facts):
    age_seconds: int = Field(ge=180)


KINDS = tuple(EventKind("edgpt." + name, "games", "edgpt_read" if name == "source_degraded" else "edgpt_game", ("point",), facts, scoped=True)
              for name, facts in (("navigation_risk", Risk), ("mission_attention", Attention),
                                  ("source_degraded", Stale)))


class FlightEvents:
    def __init__(self):
        self.context = None
        self.after = 0
        self.previous = self.last_status = None
        self.stale = False

    def observe(self, module, db, now):
        from .live import current_session, warning

        try:
            grant = module.session_authority()
        except ValueError:
            self.context = None
            return False
        c = db.execute("SELECT * FROM projection_control").fetchone()
        _, session = current_session(module, db, c)
        if not session or module.game_running is not True or not module.game.game_started:
            self.context = None
            return False
        base = c["active"], session["scope"]
        context = module.game.scope_context(db, c, session["scope"], session["id"])
        stream = db.execute("""SELECT s.* FROM session_event_streams s JOIN observations o
            ON o.generation=s.generation WHERE o.seq=? AND s.closed=0 AND s.loaded=1""",
            (session["last_seq"],)).fetchone()
        if (not stream or not stream["subject"] or not module.game.session_live(context, {"game_running": True})
                or not module.game.envelope(db, c)["up_to_date"]):
            self.context = None
            return False
        key = (*base, session["id"], stream["subject"], grant, c["replay_revision"])
        previous, after = self.previous, self.after
        self.previous, self.after = now, c["revision"]
        try:
            module.probe.check("edgpt_read")
            status_at = stamp(module.telemetry()["source_time"])
        except ValueError:
            status_at = self.last_status = None
        if key != self.context or previous is None or not 0 < (now - previous).total_seconds() <= 30:
            self.context = key
            self.last_status = status_at if status_at and 0 <= (now-status_at).total_seconds() < 180 else None
            self.stale = False
            return False

        def emit(kind, identity, observed, facts, expires=None):
            subject = stream["subject"]
            source = sha256(f"{subject}:{kind}:{identity}".encode()).hexdigest()
            if db.execute("SELECT 1 FROM observation_outbox WHERE source_id=?", (source,)).fetchone():
                return
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            enqueue(db, Observation(schema_version=1, source_event_id=source, kind="edgpt." + kind,
                                    subject_id=subject, historical=False, transition="point",
                                    observed_at=observed, expires_at=expires or observed + timedelta(minutes=10),
                                    position=int(observed.timestamp() * 1_000_000), facts=facts.model_dump()))
            db.execute("INSERT INTO session_event_links VALUES(?,?,?,?,?,?,?)",
                       (source, subject, stream["source"], stream["generation"], "entered", grant, None))

        if status_at and 0 <= (now-status_at).total_seconds() < 180:
            self.last_status, self.stale = status_at, False
        if self.last_status and not self.stale and (now-self.last_status).total_seconds() >= 180:
            emit("source_degraded", self.last_status, now,
                 Stale(age_seconds=int((now-self.last_status).total_seconds())))
            self.stale = True
        if c["revision"] > after:
            rows = db.execute(module.game.change_select() + """ WHERE h.edition=? AND h.scope=?
                AND h.session=? AND h.seq>? AND h.seq<=? AND l.published=1
                AND (h.section='jumps' OR h.action IN ('HullDamage','MissionRedirected'))
                ORDER BY h.seq DESC LIMIT 32""", (*base, session["id"], after, c["revision"])).fetchall()
            for row in reversed(rows):
                change = module.game.change(db, row)
                change["ordering"] = row["ordering"]
                origin = change["journal"] or change["provenance"]
                observed = stamp(origin["source_time"])
                if not observed or not -2 <= (now-observed).total_seconds() <= 30:
                    continue
                if row["action"] == "MissionRedirected":
                    if db.execute("""SELECT 1 FROM entities WHERE edition=? AND scope=? AND section='missions'
                            AND object=? AND json_extract(data,'$.status')='active'""", (*base, row["object"])).fetchone():
                        emit("mission_attention", change["id"], observed, Attention(reason="redirected"))
                else:
                    fuel = row["section"] == "jumps"
                    threshold = 2 if fuel else 40
                    if warning(db, base, change, threshold):
                        data = change["details"]
                        emit("navigation_risk", change["id"], observed,
                             Risk(metric="fuel_tonnes" if fuel else "hull_percent",
                                  value=data["FuelLevel"] if fuel else data["Health"] * 100, threshold=threshold))
        for mission, deadline in db.execute("""SELECT object,json_extract(data,'$.Expiry') FROM entities
                WHERE edition=? AND scope=? AND section='missions' AND json_extract(data,'$.status')='active'
                AND json_extract(data,'$.Expiry') IS NOT NULL""", base):
            end = stamp(deadline)
            if end and previous < end - timedelta(minutes=15) <= now:
                emit("mission_attention", (mission, deadline), now,
                     Attention(reason="deadline", deadline_utc=end.isoformat()), end)
        return db.in_transaction
