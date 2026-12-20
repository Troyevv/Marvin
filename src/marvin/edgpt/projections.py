"""Chronological projection writer. Run on EDGPT's serialized store outside the event loop."""

import hashlib
import json
from datetime import UTC, datetime

from .collector import SIDECARS
from .journal import BATCH_BYTES, BATCH_ROWS
from .projection_schema import TABLES
from .reducers import GameEvent, reduce_event
from .values import select

VERSION = 10
MARKERS = {name[:-5]: name for name in SIDECARS}
MARKERS["Location"] = "Status.json"
MARKERS["ModuleInfo"] = "ModulesInfo.json"


def payload(raw):
    return json.loads(
        raw, parse_int=lambda token: int(token) if len(token) < 1000 else token
    )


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
        """SELECT min(j.ordering) FROM observations o INDEXED BY correlate_snapshot CROSS JOIN journal_order j ON j.seq=o.seq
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
    clocks = {}
    stream_names = {}
    for row in db.execute(
        """SELECT o.seq,o.source,o.kind,o.event,o.source_time,o.generation,o.position,
                  g.filename AS stream_name,o.commander,o.environment,o.session,length(o.raw) AS bytes,o.prefix_hash,g.header_hash
           FROM observations o LEFT JOIN generations g ON g.id=o.generation
           WHERE o.seq>? AND o.seq<=? ORDER BY o.seq LIMIT ?""",
        (first, last, BATCH_ROWS),
    ):
        first = row["seq"]
        if row["event"] in MARKERS and row["source_time"]:
            old_marker = marker_key(db, row, control["revision"])
            rewind |= bool(old_marker and old_marker <= control["last_key"])
        if row["generation"] is not None:
            gen = row["generation"]
            if gen not in clocks:
                previous = db.execute(
                    "SELECT stamp FROM stream_clocks WHERE generation=?", (gen,)
                ).fetchone()
                clocks[gen] = previous[0] if previous else "0000"
                stream_names[gen] = hashlib.sha256(
                    row["stream_name"].encode()
                ).hexdigest()
            time = clocks[gen] = max(utc_stamp(row["source_time"]), clocks[gen])
            if not (row["commander"] and row["environment"] and row["session"]):
                size += row["bytes"]
                if size >= BATCH_BYTES:
                    break
                continue
            stream = row["header_hash"].hex()
            name = stream_names[gen]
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
    db.executemany("INSERT OR REPLACE INTO stream_clocks VALUES(?,?)", clocks.items())
    return first, rewind


def correlated(db, row, data, target):
    name = MARKERS.get(row["event"])
    if row["event"] == "Status" or not name or not utc_stamp(row["source_time"]):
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
    body = payload(snap["raw"])
    if row["event"] == "Location" and not (
        data.get("Body") and data["Body"] == body.get("BodyName")
    ):
        return None
    for field in ("MarketID", "Vessel", "FID", "ShipID", "StarSystem", "StationName"):
        expected = row["commander"] if field == "FID" else data.get(field)
        if expected is not None and field in body and expected != body[field]:
            return None
    return snap, body


def apply(db, edition, row, target):
    if not row["environment"] or not row["commander"] or not row["session"]:
        return
    event = GameEvent(db, edition, row)
    data = {} if row["kind"] == "damaged" else payload(row["raw"])
    event.open_session(data)
    if row["kind"] == "damaged":
        event.record("sessions", {"reason": "damaged_record"})
        event.end_session(False)
        return
    supplement = correlated(db, row, data, target)
    if supplement:
        db.execute(
            "INSERT INTO snapshot_links VALUES(?,?,?,?,?)",
            (edition, supplement[0]["seq"], event.marker, event.scope, event.session),
        )
    if supplement and row["event"] == "Location":
        snap, status = supplement
        event.seq = snap["seq"]

        event.put(
            "telemetry",
            select(
                status,
                "Flags Flags2 BodyName Latitude Longitude Heading Altitude "
                "Fuel Cargo Pips GuiFocus LegalState Temperature Gravity",
            ),
            event.session,
        )
        flags = status.get("Flags")
        if event.ship and event.vehicle == "Ship" and type(flags) is int and flags & (1 << 24):
            instruments = {"ShieldsUp": bool(flags & 8)}
            fuel = status.get("Fuel")
            if isinstance(fuel, dict) and isinstance(fuel.get("FuelMain"), (float, int)):
                instruments["FuelLevel"] = fuel["FuelMain"]
            if type(status.get("Cargo")) is int:
                instruments["Cargo"] = status["Cargo"]
            event.put("instruments", instruments, key=event.ship, merge=True)
        event.seq = event.marker
    elif supplement:
        event.seq = supplement[0]["seq"]
        data.update(supplement[1])
    reduce_event(event, data)
    if "modules" in event.changed_sections or "engineers" in event.changed_sections:
        return event.scope


def advance(db, force=False):
    """One bounded import or replay page; readers keep the previous edition during rewind."""
    db.execute("BEGIN IMMEDIATE")
    return advance_page(db, force)


def advance_page(db, force=False):
    """Advance inside the caller's write transaction (also used by live Status)."""
    if not db.in_transaction:
        raise RuntimeError("projection requires a write transaction")
    c = db.execute("SELECT * FROM projection_control").fetchone()
    if force or (c["target"] is not None and c["processing_version"] != VERSION):
        db.execute("UPDATE projection_control SET building=1-active,target=NULL")
        c = db.execute("SELECT * FROM projection_control").fetchone()
    target, edition, cursor = c["target"], c["building"], c["cursor"]
    if target is None:
        target = db.execute("SELECT coalesce(max(seq),0) FROM observations").fetchone()[
            0
        ]
        if target == c["revision"] and c["version"] == VERSION and edition is None:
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
                if edition is not None or c["version"] != VERSION:
                    return True
                # Publish the complete indexed page atomically, including its public revision.
                target = indexed
        rebuild = c["version"] != VERSION or edition is not None
        edition = 1 - c["active"] if rebuild else c["active"]
        cursor = "" if rebuild else c["last_key"]
        if rebuild:
            for name in TABLES:
                db.execute(f"DELETE FROM {name} WHERE edition=?", (edition,))
        db.execute(
            "UPDATE projection_control SET target=?,building=?,cursor=?,processing_version=?",
            (target, edition, cursor, VERSION),
        )
    equipment_scopes = set()
    size = count = 0
    for row in db.execute(
        """SELECT o.*,j.ordering FROM journal_order j JOIN observations o ON o.seq=j.seq
           WHERE j.ordering>? AND j.seq<=? ORDER BY j.ordering LIMIT ?""",
        (cursor, target, BATCH_ROWS),
    ):
        db.execute("SAVEPOINT game_observation")
        try:
            scope = apply(db, edition, row, target)
            if scope:
                equipment_scopes.add(scope)
        except (ValueError, TypeError, OverflowError, RecursionError):
            # A recognized event with an incompatible field type cannot stall the archive.
            db.execute("ROLLBACK TO game_observation")
            if row["commander"] and row["environment"] and row["session"]:
                event = GameEvent(db, edition, row)
                event.open_session()
                event.record("source_errors", {"reason": "incompatible_event_fields"})
        db.execute("RELEASE game_observation")
        if edition == c["active"] and row["seq"] > c["revision"]:
            db.execute(
                "UPDATE live_observations SET published=1 WHERE seq=?", (row["seq"],)
            )
        cursor = row["ordering"]
        size += len(row["raw"])
        count += 1
        if edition != c["active"] and size >= BATCH_BYTES:
            break
    if edition != c["active"] and (count == BATCH_ROWS or size >= BATCH_BYTES):
        db.execute("UPDATE projection_control SET cursor=?", (cursor,))
        return True
    db.execute(
        """UPDATE projection_control SET replay_revision=CASE WHEN active!=? THEN ? ELSE replay_revision END,
                  version=?,active=?,revision=?,last_key=?,
                  target=NULL,building=NULL,cursor=''""",
        (edition, target, VERSION, edition, target, cursor),
    )
    if equipment_scopes or edition != c["active"]:
        from .engineering.plans import reconcile_reserves
        # A rebuild can have processed equipment on an earlier page.
        reconcile_reserves(db, None if edition != c["active"] else equipment_scopes)
    return (
        target
        < db.execute("SELECT coalesce(max(seq),0) FROM observations").fetchone()[0]
    )


def rebuild(store):
    more = store.run(advance, True)
    while more:
        more = store.run(advance)
