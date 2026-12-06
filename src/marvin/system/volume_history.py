"""Compact OS volume measurements; no filesystem enumeration or file identities.

The System Store owns transactions. One latest observation per volume/hour is
retained for 90 days. Times describe the observation, never the time of a query.
Legacy scope-logical measurements live separately and cannot become disk usage.
"""

import math
import re
import shutil
import time


RETENTION_SECONDS = 90 * 86400
MAX_POINTS = 90 * 24 + 1
MAX_INTEGER = (1 << 63) - 1
SCHEMA = (
    """CREATE TABLE volume_space_history(
        volume_id TEXT NOT NULL, hour INTEGER NOT NULL, observed_at REAL NOT NULL,
        capacity INTEGER, used INTEGER, free INTEGER, quality TEXT NOT NULL,
        PRIMARY KEY(volume_id,hour)) WITHOUT ROWID""",
    "CREATE INDEX volume_space_age ON volume_space_history(observed_at)",
)
_FIELDS = ("volume_id", "observed_at", "capacity", "used", "free", "quality")


def _time(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= MAX_INTEGER:
        raise ValueError("invalid_volume_observation_time")
    return float(value)


def _volume(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 256 or any(ord(ch) < 32 for ch in value)
            or "/" in value):
        raise ValueError("invalid_volume_id")
    if "\\" in value:
        match = re.fullmatch(
            r"\\\\\?\\Volume\{([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\}\\",
            value, re.IGNORECASE)
        if match is None:
            raise ValueError("invalid_volume_id")
        # Windows producers vary the case of both the prefix and GUID. Use one
        # key for the same volume without accepting a path below its root.
        return "\\\\?\\Volume{" + match[1].lower() + "}\\"
    return value


def _row(row):
    return dict(zip(_FIELDS, row)) if row is not None else None


def add(db, volume_id, *, capacity, used, free, observed_at, quality="os"):
    """Record an authorized OS observation inside the caller's transaction."""
    volume_id, at = _volume(volume_id), _time(observed_at)
    if quality == "os":
        if any(type(value) is not int or not 0 <= value <= MAX_INTEGER for value in (capacity, used, free)) or used + free != capacity:
            raise ValueError("invalid_volume_space")
    elif quality != "unavailable" or any(value is not None for value in (capacity, used, free)):
        raise ValueError("invalid_volume_space_quality")
    db.execute("""INSERT INTO volume_space_history VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(volume_id,hour) DO UPDATE SET observed_at=excluded.observed_at,
          capacity=excluded.capacity,used=excluded.used,free=excluded.free,quality=excluded.quality
        WHERE excluded.observed_at>volume_space_history.observed_at""",
               (volume_id, int(at // 3600), at, capacity, used, free, quality))
    # A delayed result cannot roll the retention clock back. No synthetic sample
    # is written to fill missing hours or to make an offline disk look current.
    newest = db.execute("SELECT max(observed_at) FROM volume_space_history").fetchone()[0]
    db.execute("DELETE FROM volume_space_history WHERE observed_at<?", (newest - RETENTION_SECONDS,))
    return _row(db.execute("""SELECT volume_id,observed_at,capacity,used,free,quality
        FROM volume_space_history WHERE volume_id=? AND hour=?""", (volume_id, int(at // 3600))).fetchone())


def measure(db, volume_id, path, *, observed_at=None):
    """GetDiskFreeSpaceEx/statvfs via shutil.disk_usage; never walk directories."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        values = dict(capacity=None, used=None, free=None, quality="unavailable")
    else:
        values = dict(capacity=usage.total, used=usage.used, free=usage.free, quality="os")
    return add(db, volume_id, observed_at=time.time() if observed_at is None else observed_at, **values)


def samples(db, volume_id, *, since=None, until=None, limit=MAX_POINTS):
    """Return an ordered, bounded history of actual observations for one volume."""
    volume_id = _volume(volume_id)
    if type(limit) is not int or not 1 <= limit <= MAX_POINTS:
        raise ValueError("invalid_history_limit")
    end = _time(time.time() if until is None else until)
    start = max(0, end - RETENTION_SECONDS) if since is None else max(_time(since), end - RETENTION_SECONDS)
    if start > end:
        raise ValueError("invalid_history_interval")
    rows = db.execute("""SELECT volume_id,observed_at,capacity,used,free,quality
        FROM volume_space_history WHERE volume_id=? AND observed_at>=? AND observed_at<=?
        ORDER BY observed_at DESC LIMIT ?""", (volume_id, start, end, limit)).fetchall()
    return [_row(row) for row in reversed(rows)]


def change24h(db, volume_id, *, now=None):
    """Compare real samples about a day apart; unknown history yields null deltas.

    The anchor must be at most an hour old. The baseline is at/before 24 hours
    before it, with at most one additional hour of tolerance for hourly storage.
    The returned interval is the actual elapsed time, not an invented exact day.
    """
    volume_id, at = _volume(volume_id), _time(time.time() if now is None else now)
    current = _row(db.execute("""SELECT volume_id,observed_at,capacity,used,free,quality
        FROM volume_space_history WHERE volume_id=? AND observed_at<=?
        ORDER BY observed_at DESC LIMIT 1""", (volume_id, at)).fetchone())
    result = dict(volume_id=volume_id, quality="insufficient_history", current=current, baseline=None,
                  interval_seconds=None, capacity_delta=None, used_delta=None, free_delta=None)
    if current is None:
        return result
    if current["quality"] != "os":
        result["quality"] = "unavailable"
        return result
    if at - current["observed_at"] > 3600:
        result["quality"] = "stale"
        return result
    target = current["observed_at"] - 86400
    baseline = _row(db.execute("""SELECT volume_id,observed_at,capacity,used,free,quality
        FROM volume_space_history WHERE volume_id=? AND observed_at BETWEEN ? AND ?
          AND quality='os' ORDER BY observed_at DESC LIMIT 1""", (volume_id, target - 3600, target)).fetchone())
    if baseline is None:
        return result
    result.update(quality="observed" if current["capacity"] == baseline["capacity"] else "capacity_changed",
                  baseline=baseline, interval_seconds=current["observed_at"] - baseline["observed_at"])
    for metric in ("capacity", "used", "free"):
        result[metric + "_delta"] = current[metric] - baseline[metric]
    return result
