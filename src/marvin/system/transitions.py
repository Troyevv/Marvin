"""Semantic changes from completed inventory passes. No extra collection."""

from datetime import timedelta
from typing import Literal

from pydantic import Field

from marvin.core.observations import Facts, Observation
from .history import opaque


class NetworkLoss(Facts):
    reason: Literal["gateway", "route"]
    consecutive: int = Field(ge=2)


class Cluster(Facts):
    provider: str = Field(max_length=512)
    event_id: int
    count: int = Field(ge=3)
    interval_seconds: int = Field(ge=0, le=600)


def signal(kind, subject, at, facts, transition="point"):
    return Observation(schema_version=1, kind=kind, subject_id=subject, historical=False,
                       source_event_id=opaque(kind, subject, at.isoformat(), transition),
                       observed_at=at, expires_at=at + timedelta(minutes=15),
                       position=int(at.timestamp() * 1_000_000), transition=transition, facts=facts)


class Changes:
    def __init__(self):
        self.last = {}
        self.disks = {}
        self.clusters = set()
        self.network = None

    def observe(self, category, reports, rows, epoch):
        if category not in ("storage", "events", "reachability") or not reports:
            return []
        at = max(report.observed_at for report in reports)
        old_epoch, previous = self.last.get(category, (None, at))
        gap = (at - previous).total_seconds()
        reset = epoch != old_epoch or not 0 < gap <= (300 if category == "reachability" else 180)
        self.last[category] = epoch, at
        if category == "storage":
            return self.health(rows, reset)
        issues = {issue for report in reports for issue in report.issues}
        if category == "events":
            if issues - {"size_limit"}:
                self.last.pop(category)
                return []
            return self.logs(rows, at, previous, reset)
        return self.connection(rows, issues, at, reset)

    def health(self, rows, reset):
        previous, self.disks = ({} if reset else self.disks), {}
        events = []
        for row in rows:
            if row.kind != "disk" or not row.device_id or row.health not in ("Healthy", "Warning", "Unhealthy"):
                continue
            key = opaque(row.source, row.device_id)
            active, streak = previous.get(key, (row.health != "Healthy", 0))
            streak = streak + 1 if row.health != "Healthy" else 0
            if (not active and streak == 2) or (active and not streak):
                active = not active
                events.append(signal("system.disk_health_degraded", key, row.observed_at,
                                     {"health": row.health}, "entered" if active else "cleared"))
            self.disks[key] = active, streak
        return events

    def logs(self, rows, at, previous, reset):
        buckets = {}
        for row in rows:
            if row.level in (1, 2) and 0 <= (at - row.event_time).total_seconds() <= 600 and len(row.name) <= 512:
                buckets.setdefault((row.name, row.event_id), set()).add((row.event_time, row.record_id))
        active = {key for key, entries in buckets.items() if len(entries) >= 3}
        events = []
        for provider, code in sorted(active - self.clusters):
            entries = buckets[provider, code]
            last = max(entries)[0]
            if not reset and last > previous:
                events.append(signal("system.log_error_cluster", opaque(provider, code), last, dict(
                    provider=provider, event_id=code, count=len(entries),
                    interval_seconds=int((last - min(entries)[0]).total_seconds()))))
        self.clusters = active
        return events

    def connection(self, rows, issues, at, reset):
        old = None if reset else self.network
        self.network = None
        if not rows or rows[0].name != "127.0.0.1" or rows[0].state != "Success":
            return []
        missing = len(rows) == 1 and issues == {"not_reported"}
        # A failed ICMP echo has a known result but no latency. The Windows
        # reader correctly reports that metric as not_reported.
        if not missing:
            if len(rows) != 2 or not rows[1].state or rows[1].interface_index is None:
                return []
            if issues and not (issues == {"not_reported"} and rows[1].state != "Success"):
                return []
        target = None if missing else (rows[1].interface_index, rows[1].name)
        healthy = not missing and rows[1].state == "Success"
        if not old or (target and target != old[0]):
            if healthy:
                self.network = (target, False, 0)
            return []
        adapter, active, count = old
        count = count + 1 if active == healthy else 0
        if count < (2 if active else 3):
            self.network = adapter, active, count
            return []
        self.network = adapter, not active, 0
        return [signal("system.network_degraded", opaque(*adapter), at,
                       dict(reason="route" if missing else "gateway", consecutive=count),
                       "cleared" if active else "entered")]
