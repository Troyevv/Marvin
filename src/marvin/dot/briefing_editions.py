"""Read the current Daily Briefing and atomically revise it for a delivered event."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from .contracts import LatestBriefing, Published, Report
from .service import encode_report, observation_limits, prefs, prune, saved_observations

# Initiatives and Daily Briefing have distinct category vocabularies.
BRIEFING_CATEGORY = {
    "development": "projects", "system": "system", "news": "news",
    "everyday": "recommendations", "calendar": "calendar", "tasks": "tasks",
}


def head(db):
    return db.execute("SELECT * FROM briefings ORDER BY generated DESC, id DESC LIMIT 1").fetchone()


def revision(row):
    if row is None:
        return None
    return hashlib.sha256(f"{row['id']}:{row['received']}".encode()).hexdigest()


def allowed_categories(db):
    settings = prefs(db)
    if not settings.monitoring:
        raise ValueError("permission_denied")
    return set(settings.allowed)


def latest(service, check):
    def read(db):
        check()
        allowed = allowed_categories(db)
        if not allowed:
            return LatestBriefing(revision=None, report=None)
        prune(db)
        row = head(db)
        report = None
        if row:
            data = json.loads(row["report"])
            data["cards"] = [card for card in data["cards"] if card["category"] in allowed]
            if data["cards"]:
                report = Report.model_validate(data)
        check()
        return LatestBriefing(revision=revision(row), report=report)

    return service.store.run(read)


def update_for_event(engine, correlation, base_revision, cards, check):
    service = engine.service
    changes = {card.category: card for card in cards}
    if not changes or len(changes) != len(cards):
        raise ValueError("invalid_argument")
    payload = {key: card.model_dump(mode="json") for key, card in changes.items()}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def save(db):
        # Serialize CAS and the durable event receipt with all other publishers.
        db.execute("BEGIN IMMEDIATE")
        check()
        event = engine.correlated(db, correlation)
        allowed = allowed_categories(db)
        affected = {BRIEFING_CATEGORY.get(event["category"])}
        if event["category"] == "games" and event["provider"] == "edgpt":
            affected.add("edgpt")
        if event["kind"] == "codex.task_completed":
            affected.add("tasks")
        if changes.keys() - (affected & allowed):
            raise ValueError("permission_denied")
        if event["briefing_id"]:
            if event["briefing_digest"] != digest:
                raise ValueError("conflict")
            return Published(briefing_id=event["briefing_id"], received_at=event["briefing_received"])

        prune(db)
        row = head(db)
        if revision(row) != base_revision:
            raise ValueError("briefing_changed")
        previous = Report.model_validate_json(row["report"]) if row else None
        merged = {c.category: c for c in previous.cards} if previous else {}
        limits = saved_observations(db, row) if row else {}
        observed = datetime.fromtimestamp(event["observed"], UTC)
        source_lifetime = max(1, int(event["expires"] - event["observed"]))
        for category, card in changes.items():
            if card.observed_at != observed:
                raise ValueError("invalid_argument")
            old = merged.get(category)
            samples = limits.get(category)
            has_later_sample = isinstance(samples, list) and any(
                sample.get("observed") is not None and sample["observed"] > event["observed"] for sample in samples
            )
            if has_later_sample or (old and old.observed_at and old.observed_at >= observed):
                raise ValueError("stale_observation")
            merged[category] = card.model_copy(update={"fresh_for_seconds": min(card.fresh_for_seconds, source_lifetime)})

        stamp = datetime.now(UTC)
        if previous and stamp <= previous.generated_at:
            raise ValueError("briefing_changed")
        expires = min(datetime.fromtimestamp(event["expires"], UTC), stamp + timedelta(days=1))
        if expires <= stamp:
            raise ValueError("expired")
        report = Report(version=1, briefing_id=uuid4().hex, generated_at=stamp, valid_until=expires,
                        timezone=previous.timezone if previous else "UTC", cards=list(merged.values()))
        encoded = encode_report(report)
        cited = observation_limits(db, list(payload.values()), publishing=True)
        for category, card in changes.items():
            limits[category] = [*cited.get(category, []), {
                "event_id": event["id"], "source": event["provider"], "kind": event["kind"],
                "observed": event["observed"], "expires": event["expires"], "summary": card.title,
            }]
        check()
        engine.correlated(db, correlation)
        received = stamp.isoformat()
        db.execute("INSERT INTO briefings (id,generated,received,report,observation_limits) VALUES (?,?,?,?,?)",
                   (report.briefing_id, stamp.timestamp(), received, encoded, json.dumps(limits)))
        db.execute("UPDATE significant_events SET briefing_digest=?,briefing_id=?,briefing_received=? WHERE id=?",
                   (digest, report.briefing_id, received, event["id"]))
        prune(db)
        return Published(briefing_id=report.briefing_id, received_at=received)

    receipt = service.store.run(save)
    service.record("briefing.event", receipt.briefing_id)
    return receipt
