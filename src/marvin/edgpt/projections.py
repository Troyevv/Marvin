"""Chronological projection writer. Run on EDGPT's serialized store outside the event loop."""

import hashlib
import json
from datetime import UTC, datetime

from .collector import SIDECARS
from .journal import BATCH_BYTES, BATCH_ROWS
from .projection_schema import TABLES
from .reducers import GameEvent, reduce_event

VERSION = 1
MARKERS = {name[:-5]: name for name in SIDECARS}
MARKERS["Location"] = "Status.json"
MARKERS["ModuleInfo"] = "ModulesInfo.json"


def utc_stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return (
            stamp.astimezone(UTC).isoformat(timespec="microseconds")
            if stamp.tzinfo
            else ""
        )
    except (TypeError, ValueError, OverflowError):
        return ""


def marker_key(db, row, target):
    return db.execute(
        """SELECT min(j.ordering) FROM observations o JOIN journal_order j ON j.seq=o.seq
           WHERE o.source=? AND o.event=? AND o.source_time=? AND o.kind='event' AND o.seq<=?""",
        (
            row["source"],
            "Location" if row["event"] == "Status" else row["event"],
            row["source_time"],
            target,
        ),
    ).fetchone()[0]


def index_page(db, first, last, control):
    rewind = False
    size = 0
    for row in db.execute(
        """SELECT o.seq,o.source,o.kind,o.event,o.source_time,o.generation,o.position,
                  o.filename,length(o.raw) AS bytes,o.prefix_hash,g.header_hash
           FROM observations o LEFT JOIN generations g ON g.id=o.generation
           WHERE o.seq>? AND o.seq<=? ORDER BY o.seq LIMIT ?""",
        (first, last, BATCH_ROWS),
    ):
        first = row["seq"]
        if row["event"] in MARKERS and row["source_time"]:
            old_marker = marker_key(db, row, control["revision"])
            rewind |= bool(old_marker and old_marker <= control["last_key"])
        if row["generation"] is not None:
            previous = db.execute(
                "SELECT ordering FROM journal_order WHERE generation=? ORDER BY seq DESC LIMIT 1",
                (row["generation"],),
            ).fetchone()
            # A clock regression cannot reverse physical records in one stream.
            time = max(
                utc_stamp(row["source_time"]),
                previous[0].split("|")[0] if previous else "",
            )
            stream = row["header_hash"].hex()
            name = hashlib.sha256(row["filename"].encode()).hexdigest()
            key = f"{time}|{stream}|{name}|{row['position']:018d}|{row['prefix_hash'].hex()}"
            # Divergent generations can share their prefix byte for byte.
            key += f"|{row['generation']:018d}"
            db.execute(
                "INSERT INTO journal_order VALUES(?,?,?)",
                (first, row["generation"], key),
            )
            rewind |= key <= control["last_key"]
        size += row["bytes"]
        if size >= BATCH_BYTES:
            break
    return first, rewind


def correlated(db, row, data, target):
    name = MARKERS.get(row["event"])
    if not name or not utc_stamp(row["source_time"]):
        return None
    args = (row["source"], row["event"], row["source_time"], target)
    markers = db.execute(
        """SELECT count(*) FROM observations WHERE source=? AND event=? AND source_time=?
           AND seq<=? AND kind='event'""",
        args,
    ).fetchone()[0]
    if markers != 1:
        return None
    snapshot_event = "Status" if name == "Status.json" else row["event"]
    snapshots = db.execute(
        """SELECT * FROM observations WHERE source=? AND event=? AND source_time=?
           AND seq<=? AND kind='snapshot' AND filename=? ORDER BY seq LIMIT 2""",
        (row["source"], snapshot_event, row["source_time"], target, name),
    ).fetchall()
    if len(snapshots) != 1:
        return None
    snap = snapshots[0]
    payload = json.loads(snap["raw"])
    if row["event"] == "Location" and not (
        data.get("Body") and data["Body"] == payload.get("BodyName")
    ):
        return None
    for field in ("MarketID", "Vessel", "FID", "ShipID", "StarSystem", "StationName"):
        expected = row["commander"] if field == "FID" else data.get(field)
        if expected is not None and field in payload and expected != payload[field]:
            return None
    return snap, payload


def apply(db, edition, row, target):
    if not row["environment"] or not row["commander"] or not row["session"]:
        return
    event = GameEvent(db, edition, row)
    event.open_session()
    if row["kind"] == "damaged":
        event.record("sessions", {"reason": "damaged_record"})
        event.end_session(False)
        return
    data = json.loads(row["raw"])
    supplement = correlated(db, row, data, target)
    if supplement and row["event"] == "Location":
        snap, status = supplement
        event.seq = snap["seq"]
        from .values import select

        event.put(
            "telemetry",
            select(
                status,
                "Flags Flags2 BodyName Latitude Longitude Heading Altitude "
                "Fuel Cargo Pips GuiFocus LegalState Temperature Gravity",
            ),
            event.session,
        )
        event.seq = event.marker
    elif supplement:
        event.seq = supplement[0]["seq"]
        data.update(supplement[1])
    reduce_event(event, data)


def advance(db, force=False):
    """One bounded import or replay page; readers keep the previous edition during rewind."""
    db.execute("BEGIN IMMEDIATE")
    c = db.execute("SELECT * FROM projection_control").fetchone()
    if force:
        db.execute("UPDATE projection_control SET version=0,target=NULL")
        c = db.execute("SELECT * FROM projection_control").fetchone()
    target, edition, cursor = c["target"], c["building"], c["cursor"]
    if target is None:
        target = db.execute("SELECT coalesce(max(seq),0) FROM observations").fetchone()[
            0
        ]
        if target == c["revision"] and c["version"] == VERSION:
            return False
        progress = db.execute(
            "SELECT seq FROM replay_cursors WHERE consumer='game_order' AND version=1"
        ).fetchone()
        indexed = progress[0] if progress else 0
        if indexed < target:
            indexed, rewind = index_page(db, indexed, target, c)
            db.execute(
                "INSERT OR REPLACE INTO replay_cursors VALUES('game_order',1,?)",
                (indexed,),
            )
            if rewind:
                db.execute("UPDATE projection_control SET building=1-active")
                edition = 1 - c["active"]
            if indexed < target:
                return True
        rebuild = c["version"] != VERSION or edition is not None
        edition = 1 - c["active"] if rebuild else c["active"]
        cursor = "" if rebuild else c["last_key"]
        if rebuild:
            for name in TABLES:
                db.execute(f"DELETE FROM {name} WHERE edition=?", (edition,))
        db.execute(
            "UPDATE projection_control SET target=?,building=?,cursor=?",
            (target, edition, cursor),
        )
    size = count = 0
    for row in db.execute(
        """SELECT o.*,j.ordering FROM journal_order j JOIN observations o ON o.seq=j.seq
           WHERE j.ordering>? AND j.seq<=? ORDER BY j.ordering LIMIT ?""",
        (cursor, target, BATCH_ROWS),
    ):
        apply(db, edition, row, target)
        cursor = row["ordering"]
        size += len(row["raw"])
        count += 1
        if size >= BATCH_BYTES:
            break
    if count == BATCH_ROWS or size >= BATCH_BYTES:
        db.execute("UPDATE projection_control SET cursor=?", (cursor,))
        return True
    db.execute(
        """UPDATE projection_control SET version=?,active=?,revision=?,last_key=?,
                  target=NULL,building=NULL,cursor=''""",
        (VERSION, edition, target, cursor),
    )
    return (
        target
        < db.execute("SELECT coalesce(max(seq),0) FROM observations").fetchone()[0]
    )


def rebuild(store):
    more = store.run(advance, True)
    while more:
        more = store.run(advance)
