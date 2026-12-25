"""Bounded minute history in the server Core store. Identity comes from the signed link."""
import json
import time

from marvin.core.link import Measurement

MINUTES = 7 * 24 * 60
PAGE = 120
UNITS = dict(battery="%", cpu="%", gpu="%", ram="%", disk="%", battery_c="°C", cpu_c="°C",
             gpu_c="°C", disk_read_bps="B/s", disk_write_bps="B/s", rx_bps="B/s", tx_bps="B/s",
             observed="unix_s", received="unix_s", cpu_c_observed="unix_s")


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS server_measurements_v1(
        device TEXT NOT NULL, minute INTEGER NOT NULL, binding TEXT NOT NULL,
        received REAL NOT NULL, sample TEXT NOT NULL, PRIMARY KEY(device, minute)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS server_minute_v1 ON server_measurements_v1(minute)")
    expire(db)


def expire(db):
    minute = int(time.time() // 60)
    db.execute("DELETE FROM server_measurements_v1 WHERE minute<=? OR minute>?", (minute - MINUTES, minute))


def discard(db, device=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='server_measurements_v1'").fetchone():
        return
    if device is None:
        db.execute("DELETE FROM server_measurements_v1")
    else:
        db.execute("DELETE FROM server_measurements_v1 WHERE device=?", (device,))


def save(db, device, binding, sample):
    received = time.time()
    if not -10 <= received - sample.observed <= 90:
        return
    data = sample.model_dump(exclude_none=True)
    if not data.keys() - {"observed", "cpu_c_observed"}:
        return
    db.execute("INSERT OR IGNORE INTO server_measurements_v1 VALUES (?,?,?,?,?)",
               (device, int(received // 60), binding, received, json.dumps(data, allow_nan=False)))


def binding(family, row):
    group = family.group(row)
    owner = "shared" if group["shared"] else group["profile_id"]
    return row.digest + "/" + owner if owner else None


def accept(db, family, row, frame, tools):
    key = binding(family, row)
    if frame.withdraw_measurements:
        discard(db, row.device_id)
    elif key and frame.measurement_generation == family.generation and frame.measurement:
        required = ("system_get_current_load" if getattr(row, "kind", "windows") == "windows"
                    else "android_get_system_load")
        if required in tools and tools[required]["read"]:
            save(db, row.device_id, key, frame.measurement)


def from_server(db, server, policy, facts):
    if policy["resources"]:
        save(db, server, policy["generation"], Measurement(observed=facts.observed, cpu=facts.cpu,
             ram=facts.ram, disk=facts.disk, cpu_c=facts.temperature))


def read(db, device, key, start, end, limit):
    rows = db.execute("""SELECT received,sample FROM server_measurements_v1
        WHERE device=? AND minute BETWEEN ? AND ? AND binding=? AND received>=? AND received<?
        ORDER BY minute DESC LIMIT ?""",
        (device, int(start // 60), int(end // 60), key, start, end, limit))
    return [dict(json.loads(sample), received=received) for received, sample in rows]


def first_minute(at):
    return (int(at // 60) - MINUTES + 1) * 60


def status(db, device, key, online, at):
    latest = read(db, device, key, first_minute(at), at + 0.001, 1)
    if not latest:
        return dict(latest=None, fresh=False, reason="no_measurements")
    sample = latest[0]
    fresh = online and -10 <= at - sample["observed"] <= 90
    return dict(latest=sample, fresh=fresh, reason=None if fresh else "stale" if online else "offline")


def history(db, device, key, start, end, at):
    if not 0 < end - start <= MINUTES * 60:
        raise ValueError("invalid_argument")
    lower = max(first_minute(at), start)
    upper = min(end, at + 0.001)
    rows = read(db, device, key, lower, upper, PAGE + 1) if lower < upper else []
    return dict(samples=rows[:PAGE], next_end=rows[PAGE - 1]["received"] if len(rows) > PAGE else None,
                retained_from=first_minute(at), interval_seconds=60, reason=None if rows else "no_measurements")


def version(db, sources, at):
    # Poll replies are strictly sequenced. Never reuse a previous audience's view.
    return (int(at // 60), tuple((device, key, online, view["fresh"], (view["latest"] or {}).get("received"))
                               for device, key, online in sources
                               for view in [status(db, device, key, online, at)]))


def dashboard(db, sources, at):
    # At most 28 additional indexed seeks per visible device, independent of history size.
    result = {}
    for device, key, online in sources:
        current = status(db, device, key, online, at)
        if not current["latest"]:
            continue
        trend = []
        lower = first_minute(at)
        for i in range(28):
            start = lower + i * 21600
            rows = read(db, device, key, start, min(start + 21600, at + 0.001), 1)
            trend.append(rows[0] if rows else None)
        result[device] = dict(current, trend=trend)
    return result


def shared_sources(family, viewer, rows, online):
    profile = family.group(viewer)["profile_id"]
    for row in rows:
        group = family.group(row)
        if row.device_id in online and (group["shared"] or profile and group["profile_id"] == profile):
            yield row.device_id, binding(family, row), online[row.device_id]


def authorize(family, row, profile):
    group = family.group(row)
    if profile is not None and profile not in family.profiles:
        raise ValueError("invalid_argument")
    if not group["shared"] and (not profile or profile != group["profile_id"]):
        raise ValueError("permission_denied")
    return binding(family, row)
