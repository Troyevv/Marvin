"""Immutable, bounded snapshots. All inserts and pruning share a System transaction."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

from marvin.core.models import now
from marvin.core.observations import Observation, enqueue
from .collect import ROW
from .contracts import (
    Disk,
    Event,
    Evidence,
    EvidencePage,
    HistoryPage,
    Page,
    SnapshotInfo,
)

RETAIN_PER_CATEGORY = 32


def opaque(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def evidence(row):
    values = {metric.name: metric.value for metric in row.metrics}
    at, transition = row.observed_at, "measurement"
    if isinstance(row, Disk) and row.kind == "volume" and row.device_id:
        free, total = values.get("free"), values.get("capacity")
        if free is None or total is None or not 0 <= free <= total or total == 0:
            return None
        kind, subject = "system.volume_space", row.device_id
        facts = {"free_bytes": free, "capacity_bytes": total, "drive_letter": row.drive_letter, "volume_role": row.volume_role}
    elif row.kind == "cpu" and values.get("cpu_min_interval_load") is not None:
        minimum, duration = (
            values["cpu_min_interval_load"],
            values.get("cpu_sample_duration"),
        )
        if duration is None or not 30 <= duration <= 40:
            return None
        kind, subject = "system.cpu_load", "total"
        facts = {"minimum_percent": minimum, "interval_seconds": duration}
    elif isinstance(row, Event) and row.level in (1, 2):
        at, transition = row.event_time, "point"
        if row.observed_at < at or row.observed_at >= at + timedelta(minutes=15):
            return None
        kind, subject = "system.log_error", row.name
        facts = {"event_id": row.event_id, "level": row.level}
    elif (
        isinstance(row, Disk)
        and row.device_id
        and row.health in ("Healthy", "Warning", "Unhealthy")
    ):
        kind, subject = "system.disk_health", row.device_id
        facts = {"health": row.health}
    else:
        return None
    # Record IDs can restart when a Windows log is cleared. Point events identify
    # the individual header, so an unrelated new record cannot clear its episode.
    subject_id = (
        opaque(row.source, subject, at.isoformat(), row.record_id)
        if isinstance(row, Event)
        else opaque(row.source, subject)
    )
    position = (at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)
    return Evidence(
        kind=kind,
        subject_id=subject_id,
        observed_at=at,
        expires_at=at + timedelta(minutes=15),
        transition=transition,
        historical=False,
        position=position,
        facts=facts,
        source_event_id=opaque(
            kind, subject_id, at.isoformat(), getattr(row, "record_id", None)
        ),
    )


def inventory_label(row):
    labels = [row.name, getattr(row, "display_name", None)]
    if row.source in {"computer", "processor", "board", "bios", "dimm", "monitor", "pnp", "display", "physical", "adapter"}:
        labels.extend([f"[{row.source}]", getattr(row, "manufacturer", None), getattr(row, "version", None),
                       getattr(row, "socket", None)])
        for field in ("dimm", "pnp", "monitor", "adapter", "physical"):
            details = getattr(row, field, None)
            if details:
                labels.extend(v for v in details.model_dump().values() if isinstance(v, str))
    return " ".join(filter(None, labels)).casefold()


def inventory_row(row):
    # UniqueId can contain a serial. Keep disk_health event identity unchanged,
    # mask historical rows on read and persist only opaque keys for new disks.
    if isinstance(row, Disk) and row.kind == "disk" and row.device_id:
        value = row.device_id
        if not re.fullmatch(r"disk-[0-9a-f]{64}", value):
            return row.model_copy(update={"device_id": "disk-" + opaque(value)})
    return row


def save(db, identifier, category, reports, rows, authorize, changes=(), baselines=()):
    authorize()
    status = "complete"
    if any(r.issues for r in reports):
        status = (
            "partial" if any(r.rows or not r.issues for r in reports) else "unavailable"
        )
    info = SnapshotInfo(
        snapshot_id=identifier,
        category=category,
        completed_at=now(),
        rows=len(rows),
        status=status,
        sources=reports,
    )
    seq = db.execute(
        "INSERT INTO diagnostic_snapshots(id,category,info) VALUES(?,?,?)",
        (identifier, category, info.model_dump_json()),
    ).lastrowid
    db.executemany(
        "INSERT INTO diagnostic_rows VALUES(?,?,?,?)",
        (
            (identifier, i, inventory_label(row), inventory_row(row).model_dump_json())
            for i, row in enumerate(rows)
        ),
    )
    ordinal = 0
    for row in rows:
        item = evidence(row)
        if item is not None:
            if item.kind == "system.volume_space" and item.subject_id in baselines:
                item = item.model_copy(update={"historical": True})
            db.execute(
                "INSERT INTO diagnostic_evidence VALUES(?,?,?)",
                (identifier, ordinal, item.model_dump_json()),
            )
            enqueue(db, Observation.model_validate(item.model_dump(mode="json")))
            ordinal += 1
    for item in changes:
        enqueue(db, item)
    expired = db.execute(
        "SELECT id FROM diagnostic_snapshots WHERE category=? ORDER BY seq DESC LIMIT -1 OFFSET ?",
        (category, RETAIN_PER_CATEGORY),
    ).fetchall()
    for (old,) in expired:
        db.execute("DELETE FROM diagnostic_rows WHERE snapshot=?", (old,))
        db.execute("DELETE FROM diagnostic_evidence WHERE snapshot=?", (old,))
        db.execute("DELETE FROM diagnostic_snapshots WHERE id=?", (old,))
    authorize()
    return seq


def snapshot(db, identifier, category):
    row = db.execute(
        "SELECT info FROM diagnostic_snapshots WHERE id=? AND category=?",
        (identifier, category),
    ).fetchone()
    if not row:
        raise ValueError("source_unavailable")
    return SnapshotInfo.model_validate_json(row[0])


def page(db, identifier, category, offset, limit, name, level=None):
    info = snapshot(db, identifier, category)
    rows = db.execute(
        "SELECT payload FROM diagnostic_rows WHERE snapshot=? AND instr(label,?)>0 "
        "AND (? IS NULL OR json_extract(payload,'$.level')=?) ORDER BY ordinal LIMIT ? OFFSET ?",
        (identifier, name.casefold(), level, level, limit + 1, offset),
    )
    items, size, more = [], 0, False
    for (payload,) in rows:
        size += len(payload.encode())
        if len(items) == limit or (items and size > 48000):
            more = True
            break
        items.append(inventory_row(ROW.validate_json(payload)))
    return Page(
        snapshot=info, items=items, next_offset=offset + len(items) if more else None
    )


def history(db, category, before, limit):
    rows = db.execute(
        "SELECT seq,info FROM diagnostic_snapshots WHERE category=? AND (? IS NULL OR seq<?) "
        "ORDER BY seq DESC LIMIT ?",
        (category, before, before, limit + 1),
    ).fetchall()
    return HistoryPage(
        items=[SnapshotInfo.model_validate_json(r[1]) for r in rows[:limit]],
        before=rows[limit - 1][0] if len(rows) > limit else None,
    )


def observations(db, identifier, category, offset, limit):
    info = snapshot(db, identifier, category)
    rows = db.execute(
        "SELECT payload FROM diagnostic_evidence WHERE snapshot=? ORDER BY ordinal LIMIT ? OFFSET ?",
        (identifier, limit + 1, offset),
    ).fetchall()
    return EvidencePage(
        snapshot=info,
        items=[Evidence.model_validate_json(r[0]) for r in rows[:limit]],
        next_offset=offset + limit if len(rows) > limit else None,
    )
