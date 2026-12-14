"""Desktop lifecycle transitions. Reuse Core's task outbox and the existing runtime tick."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .observations import EventKind, Facts, Id, Observation, enqueue


class Component(Facts):
    module: Literal["system", "desktop", "edgpt", "codex", "dot"]


class Review(Facts):
    operation_id: Id


class Release(Facts):
    version: str = Field(min_length=1, max_length=64)
    channel: Literal["Stable", "Preview"]


class UpdateCheck(Facts):
    channel: Literal["Stable", "Preview"]
    phase: Literal["checking"] = "checking"
    reason: Literal["api_quota", "rate_limited", "forbidden", "http", "connection", "metadata", "recovered"]
    http_status: int | None = Field(default=None, ge=100, le=599)


KINDS = (
    EventKind("core.update_check_failed", "system", "read", ("entered", "cleared"), UpdateCheck),
    EventKind("core.component_failed", "system", "read", ("point",), Component),
    EventKind("core.operation_needs_review", "system", "operations", ("point",), Review),
    EventKind("core.update_available", "system", "read", ("point",), Release),
    EventKind("core.update_rollback", "system", "read", ("point",), Release),
    EventKind("core.readiness_degraded", "system", "read", ("point",), Release),
)


def stage(db, kind, key, subject, facts, at=None, *, transition="point"):
    observed = datetime.now(UTC) if at is None else datetime.fromtimestamp(at, UTC)
    source = sha256(f"{kind}:{key}".encode()).hexdigest()
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM observation_outbox WHERE source_id=?", (source,)).fetchone():
        return False
    enqueue(db, Observation(schema_version=1, source_event_id=source, kind=kind,
                            subject_id=subject, position=int(observed.timestamp() * 1_000_000),
                            observed_at=observed, expires_at=observed + timedelta(minutes=15),
                            transition=transition, facts=facts.model_dump(), historical=False))
    return True


def update_check(db, channel, reason, status):
    """Commit one edge and its per-channel latch atomically, including after restart."""
    key = "updates.check_failed." + channel
    db.execute("BEGIN IMMEDIATE")
    if reason == "recovered":
        changed = db.execute("DELETE FROM local_preferences WHERE name=?", (key,))
        transition = "cleared"
    else:
        changed = db.execute("INSERT OR IGNORE INTO local_preferences VALUES (?,?)", (key, reason))
        transition = "entered"
    if not changed.rowcount:
        return False
    return stage(db, "core.update_check_failed", uuid4().hex, channel,
                 UpdateCheck(channel=channel, reason=reason, http_status=status), transition=transition)


def review(db, oid):
    stage(db, "core.operation_needs_review", oid, oid, Review(operation_id=oid))


class Lifecycle:
    def __init__(self, host):
        self.host = host
        self.running = set()
        self.partial = self.last_update = None

    def sample(self):
        host = self.host
        if host.maintenance or host.closing or host.updates.view["phase"] in {"install", "waiting", "prepare"}:
            self.running.clear()
            self.partial = None
            return False
        modules = [host.module_status(m) for m in host.registry.modules.values()]
        changed = False
        for item in modules:
            name = item["name"]
            if item["state"] == "running" and not item.get("error") and not item.get("paused"):
                self.running.add(name)
                continue
            if (name in self.running and not item.get("paused") and
                    (item["state"] == "degraded" or item["state"] == "running" and item.get("error"))):
                changed |= host.jobs.core.run(stage, "core.component_failed", uuid4().hex,
                                              name, Component(module=name))
            self.running.discard(name)
        updates = host.updates
        op = updates.operation
        # Older receipts may omit the release channel or timestamp.
        if op and op.get("channel") in {"Stable", "Preview"}:
            view = updates.snapshot(host.server.started, host.windows.is_alive(), modules,
                                    host.tunnel.describe(host.observed) if host.observed else {})
            result = view["result"]
            if result["status"] == "partial":
                now = datetime.now(UTC).timestamp()
                if not self.partial or self.partial[0] != op["id"]:
                    self.partial = op["id"], now
                elif now - self.partial[1] >= 60 and self.last_update != op["id"]:
                    changed |= host.jobs.core.run(stage, "core.readiness_degraded", op["id"], op["id"],
                                                  Release(version=view["current"], channel=op["channel"]))
                    self.last_update = op["id"]
            else:
                self.partial = None
            if (op["outcome"] == "restored" and view["current"] == op.get("previous")
                    and isinstance(op.get("time"), (float, int)) and 0 < op["time"] <= datetime.now(UTC).timestamp()
                    and self.last_update != op["id"]):
                changed |= host.jobs.core.run(stage, "core.update_rollback", op["id"], op["id"],
                                              Release(version=view["current"], channel=op["channel"]), op["time"])
                self.last_update = op["id"]
        return changed
