"""One ordered stream per binding. File offsets never identify worlds."""

from datetime import datetime, UTC, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.core.models import now
from marvin.core.observations import Observation, enqueue
from .models import Key, Number

Position = Annotated[int, Field(ge=0, le=2**53-1)]
Action = Literal["priority", "pause"]
WINDOW = 4096


class Fact(Model, frozen=True):
    version: Literal[1]
    position: Position
    subject: Key
    kind: Literal["measurement", "transition"]
    value: Number
    unit: Key
    occurred_ms: Annotated[int, Field(ge=0, le=253402300799999)] | None


class World(Model, frozen=True):
    campaign: Key | None
    branch: Key | None
    session: Key | None

    @model_validator(mode="after")
    def consistent(self):
        if self.branch and not self.campaign:
            raise ValueError("invalid_world")
        return self

    def world(self):
        return self.campaign, self.branch, self.session


class Batch(World, frozen=True):
    version: Literal[1]
    game: str = Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")
    producer: Key
    stream: Key
    stream_epoch: Position
    revision: Position
    through: Position
    snapshot: bool
    complete: bool
    records: list[Fact] = Field(max_length=128)

    @model_validator(mode="after")
    def ordered(self):
        if any(f.position != n for n, f in enumerate(self.records, self.through-len(self.records)+1)):
            raise ValueError("gap")
        if self.snapshot and len({f.subject for f in self.records}) != len(self.records):
            raise ValueError("conflict")
        return self


class Point(World, frozen=True):
    stream_epoch: Position
    position: Position
    revision: Position
    segment: Key
    view_revision: Key
    observed: str
    committed: str
    earliest: Position
    gap: bool
    complete: bool
    actions: list[Action]
    # Private file continuation, excluded from all public projections.
    offset: int = 0
    file_id: str = ""
    prefix: str = ""


def checkpoint(db, item):
    row = db.execute("SELECT checkpoint FROM connections WHERE id=? AND epoch=?",
                     (item.id, item.epoch)).fetchone()
    if not row:
        raise ValueError("permission_denied")
    return Point.model_validate_json(row[0]) if row[0] else None


def current(registry, item):
    return registry.store.run(checkpoint, item)


def replay(db, sid):
    state = dict(db.execute("SELECT subject,body FROM live_anchor WHERE source=?", (sid,)))
    state.update(db.execute("SELECT subject,body FROM live_facts WHERE source=? AND segment=(SELECT json_extract(checkpoint,'$.segment') FROM connections WHERE id=?) ORDER BY rowid", (sid,sid)))
    return state


def compact(db, sid, segment):
    cutoff = db.execute("SELECT rowid FROM live_facts WHERE source=? ORDER BY rowid DESC LIMIT 1 OFFSET ?",
                        (sid, WINDOW)).fetchone()
    if cutoff:
        db.execute("""INSERT OR REPLACE INTO live_anchor SELECT source,subject,body FROM live_facts
                      WHERE source=? AND rowid<=? AND segment=? ORDER BY rowid""", (sid, cutoff[0], segment))
        db.execute("DELETE FROM live_facts WHERE source=? AND rowid<=?", (sid, cutoff[0]))
    return db.execute("SELECT position FROM live_facts WHERE source=? ORDER BY rowid LIMIT 1", (sid,)).fetchone()


def ingest(registry, item, generation, batch, *, actions=(), continuation=None, expected=None):
    """The returned checkpoint may be acknowledged only after Store.run commits."""
    sid = item.id
    if (batch.game, batch.producer, batch.stream) != (item.game, item.target.producer, item.target.stream):
        raise ValueError("stale_target")
    observed = now()
    allowed = sorted(set(item.driver.actions).intersection(actions))
    lease = registry.lease() if item.permit.notify else ""
    encoded = [(f, f.model_dump_json()) for f in batch.records]

    def commit(db):
        registry.authorize(item, "collect", generation)
        old = checkpoint(db, item)
        if expected is not None and old != expected:
            raise ValueError("conflict")
        same = old and old.stream_epoch == batch.stream_epoch
        if old and batch.stream_epoch < old.stream_epoch:
            raise ValueError("stale_target")
        start = batch.through - len(encoded) + 1
        gap = bool(old and old.gap)
        if same:
            for fact, body in encoded:
                if fact.position > old.position:
                    break
                row = db.execute("""SELECT body FROM live_facts
                                    WHERE source=? AND stream_epoch=? AND position=?""",
                                 (sid, str(batch.stream_epoch), fact.position)).fetchone()
                if row and row[0] != body:
                    raise ValueError("conflict")
            if batch.through <= old.position:
                if batch.through == old.position and (batch.world() != old.world() or batch.revision != old.revision):
                    raise ValueError("conflict")
                if continuation:
                    old = old.model_copy(update=continuation)
                    db.execute("UPDATE connections SET checkpoint=? WHERE id=?", (old.model_dump_json(), sid))
                return old
            if old.world() == batch.world() and batch.revision < old.revision:
                raise ValueError("stale_target")
        if not batch.snapshot:
            if (not encoded or (old and (not same or batch.world() != old.world()))
                    or start > (old.position if old else 0) + 1 or not old and start != 1):
                raise ValueError("gap")
        else:
            if old:
                gap |= not same or start > old.position + 1
            if same and start <= old.position:
                raise ValueError("conflict")
            for table in ("live_state", "live_anchor"):
                db.execute(f"DELETE FROM {table} WHERE source=?", (sid,))
        segment = uuid4().hex if batch.snapshot or not old else old.segment
        for fact, body in encoded:
            if not batch.snapshot and old and fact.position <= old.position:
                continue
            db.execute("INSERT INTO live_facts VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (sid, str(batch.stream_epoch), fact.position, batch.branch,
                        fact.subject, batch.campaign, batch.session, segment, fact.kind, fact.occurred_ms, body))
            db.execute("INSERT OR REPLACE INTO live_state VALUES(?,?,?)", (sid, fact.subject, body))
            if (not batch.snapshot and fact.kind == "transition" and item.permit.notify
                    and item.permit.external and registry.publisher):
                timestamp = datetime.fromisoformat(observed)
                enqueue(db, Observation(schema_version=1, kind="gaming.transition",
                    source_event_id=f"{sid}.{batch.stream_epoch}.{fact.position}",
                    subject_id=f"{sid}.{item.epoch}.{batch.stream_epoch}.{lease}",
                    position=fact.position, observed_at=timestamp, expires_at=timestamp+timedelta(minutes=5),
                    historical=False, transition="point",
                    facts=dict(subject=fact.subject, value=fact.value, unit=fact.unit)))
        if db.execute("SELECT count(*) FROM live_state WHERE source=?", (sid,)).fetchone()[0] > 1024:
            raise ValueError("resource_limit")
        if db.execute("SELECT count(*) FROM observation_outbox WHERE source_id GLOB ? AND status='pending'",
                      (sid + ".*",)).fetchone()[0] > WINDOW:
            raise ValueError("resource_limit")
        db.execute("DELETE FROM observation_outbox WHERE source_id GLOB ? AND status!='pending'", (sid+".*",))
        first = compact(db, sid, segment)
        point = Point(segment=segment, campaign=batch.campaign, branch=batch.branch, session=batch.session,
                      position=batch.through, stream_epoch=batch.stream_epoch, revision=batch.revision,
                      view_revision=uuid4().hex, observed=observed, committed=now(),
                      earliest=first[0] if first else batch.through, gap=gap,
                      complete=batch.complete and (batch.snapshot or bool(old and old.complete)),
                      actions=allowed, **(continuation or {}))
        db.execute("UPDATE connections SET checkpoint=? WHERE id=? AND epoch=?",
                   (point.model_dump_json(), sid, item.epoch))
        registry.authorize(item, "collect", generation)
        return point

    with registry.lock:
        return registry.store.run(commit)
