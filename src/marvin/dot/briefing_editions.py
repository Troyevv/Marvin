"""Read the current Daily Briefing and atomically revise it for a delivered event."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pysqlite3 import Error as StorageError

from marvin.core.link import Edition, ReaderCard
from .contracts import Card, LatestBriefing, Published, Report
from .service import allowed_categories, encode_report, observation_limits, prune, saved_observations, visible_briefing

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


def latest(service, check, *, include_steam=True):
    def read(db):
        check()
        allowed = allowed_categories(db)
        prune(db)
        scope = service.steam_revision(db) if include_steam else None
        server = service.server_revision(db)
        row = visible_briefing(db, allowed, scope, server)
        report = None
        if row:
            data = json.loads(row["report"])
            data["cards"] = [
                card for card in data["cards"] if card["category"] in allowed
                or (card["category"] == "server" and server and card.get("source_revision") == server)
                or (card["category"] == "steam" and scope and card.get("source_revision") == scope)
            ]
            report = Report.model_validate(data)
        check()
        return LatestBriefing(revision=revision(row), report=report)

    return service.store.run(read)


def for_profile(service, check):
    """Project only cards from the current local head. Never fall back to another edition."""
    from .service import prefs, PRIORITY

    def read(db):
        check()
        settings = prefs(db)
        row = head(db)
        if not row or not settings.monitoring or not settings.briefing:
            return None
        report = Report.model_validate_json(row["report"])
        allowed = set(settings.allowed) & set(settings.categories)
        limits = saved_observations(db, row)
        cards = list(report.cards)
        if limits.get("_server") and not any(c.category == "server" for c in cards):
            cards.append(Card.model_validate(limits["_server"]))
        result = []
        for card in sorted(cards, key=lambda c: PRIORITY[c.severity]):
            if card.category == "steam":
                if service.steam_revision(db) != card.source_revision:
                    continue
            elif card.category == "server":
                if service.server_revision(db) != card.source_revision:
                    continue
            elif card.category not in allowed:
                continue
            observed = card.observed_at.timestamp() if card.observed_at else None
            expires = observed + card.fresh_for_seconds if observed is not None else None
            bound = limits.get(card.category)
            deadlines = ([item.get("expires") for item in bound] if isinstance(bound, list) else [bound])
            for deadline in deadlines:
                if isinstance(deadline, (float, int)):
                    expires = min(deadline, expires) if expires is not None else deadline
            result.append(ReaderCard(category=card.category, title=card.title, text=card.text,
                                     severity=card.severity, provenance=card.provenance, availability=card.availability,
                                     observed=observed, expires=expires, rich_response=card.rich_response))
        check()
        if result:
            return Edition(briefing_id=report.briefing_id, generated=report.generated_at.timestamp(),
                           valid_until=report.valid_until.timestamp(), cards=result)

    try:
        return service.store.run(read)
    except (OSError, StorageError):
        return None


def update_for_event(engine, correlation, base_revision, cards, check, *, include_steam=True):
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
        scope = service.steam_revision(db) if include_steam else None
        visible = visible_briefing(db, allowed, scope, service.server_revision(db))
        if revision(visible) != base_revision:
            raise ValueError("briefing_changed")
        # A newer entirely hidden publication cannot supply the reader's revision.
        # Preserve its hidden cards while applying changes to the edition actually read.
        row = head(db)
        previous = Report.model_validate_json(row["report"]) if row else None
        merged = {c.category: c for c in previous.cards} if previous else {}
        limits = saved_observations(db, row) if row else {}
        timezone = previous.timezone if visible is not None else "UTC"
        if visible is not None and visible["id"] != row["id"]:
            baseline = Report.model_validate_json(visible["report"])
            timezone = baseline.timezone
            evidence = saved_observations(db, visible)
            for card in baseline.cards:
                if card.category in allowed or (card.category == "steam" and scope and card.source_revision == scope):
                    merged[card.category] = card
                    if card.category in evidence:
                        limits[card.category] = evidence[card.category]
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
                        timezone=timezone, cards=list(merged.values()))
        encoded = encode_report(report)
        cited = observation_limits(db, list(payload.values()), publishing=True)
        for category, card in changes.items():
            limits[category] = [*cited.get(category, []), {
                "event_id": event["id"], "source": event["provider"], "kind": event["kind"],
                "observed": event["observed"], "expires": event["expires"], "summary": card.title,
            }]
        check()
        engine.correlated(db, correlation)
        service.freeze_server(db, limits)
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


def steam_limits(status):
    """Only public labels, never counts, timestamps or raw error details from restricted sources."""
    state = status["state"]
    message = {
        "stopped": "Модуль Steam выключен.",
        "disconnected": "Подключите профиль Steam для начала наблюдений.",
        "permission_denied": "Нет прав чтения. Выберите разделы Steam в настройках брифинга.",
    }.get(state)
    if message:
        return message
    names = {
        "library": "библиотека", "wishlist": "желаемое", "activity": "активность",
        "store": "витрина", "achievements": "достижения", "news": "новости",
    }
    reasons = {
        "permission_denied": "Нет доступа", "stale": "Устарели данные",
        "not_observed": "Ожидаем данные", "partial": "Неполные данные",
        "privacy_limited": "Ограничения профиля Steam", "invalid_credentials": "Проверьте ключ Steam",
        "offline": "Нет связи", "rate_limited": "Лимит запросов",
    }
    groups = {}
    for row in status.get("rows", ()):
        if row["state"] != "fresh":
            reason = reasons.get(row["state"], "Нет подтверждения")
            groups.setdefault(reason, []).append(names[row["name"]])
    return "  ".join(f"{reason} · {', '.join(parts)}." for reason, parts in groups.items())


def include_steam(service, steam, snapshot):
    """Fallback only when no authorized Dot card exists. Never persist local facts."""
    from .service import prefs

    report = snapshot["report"]
    end = datetime.fromisoformat(report["generated_at"]).timestamp()
    now = datetime.now(UTC).timestamp()
    until = datetime.fromisoformat(report["valid_until"]).timestamp()
    status = snapshot["steam"]
    archive = report["briefing_id"] != snapshot["history"][0]["id"] or until <= now
    limits = "Текущие данные Steam доступны в свежем выпуске." if archive else steam_limits(status)
    card = None
    if not archive and status["state"] in ("fresh", "partial"):
        try:
            card = steam_content(service, steam, report, end, now)
        except ValueError:
            # Profile or permission changed during projection.
            snapshot["steam"] = {"state": "unavailable"}
            limits = ""

    def current(db):
        settings = prefs(db)
        latest = head(db)
        return (
            settings.steam_briefing
            and settings.monitoring
            and latest
            and latest["id"] == report["briefing_id"]
        )

    if card:
        if not service.store.run(current):
            return
        card["source_deadline"] = min(card["source_deadline"], until)
        if limits:
            card["text"] += "\n" + limits
    else:
        card = {
            "category": "steam",
            "title": "Сводка Steam",
            "severity": "info",
            "availability": "last_known" if not archive and status["state"] == "stale" else "unavailable",
            "text": limits or "Нет подтверждённых данных. Проверьте источники в Steam.",
            "observed_at": None,
            "source_deadline": None,
            "links": [],
            "offers": [],
        }
    card["provenance"] = "Marvin · локальный резерв Steam"
    report["cards"].append(card)


def steam_content(service, steam, report, end, now):
    def inputs(db):
        previous = db.execute(
            """SELECT max(generated) FROM briefings WHERE displayed_at IS NOT NULL
               AND (generated,id)<(?,?)""",
            (end, report["briefing_id"]),
        ).fetchone()[0]
        start = max(end - 86400, previous or 0)
        rows = db.execute(
            """SELECT e.observed,e.source_id,e.grant_id,e.source_grant,e.message_id,e.briefing_id,e.expires,
                      d.kind,d.state,json_extract(d.body,'$.title') AS title
               FROM significant_events e LEFT JOIN discovery_queue d ON d.id=e.id AND d.source='steam'
               WHERE e.provider='steam' AND e.observed>?
               AND (e.message_id IS NOT NULL OR e.briefing_id IS NOT NULL)""",
            (start,),
        ).fetchall()
        return start, rows

    start, rows = service.store.run(inputs)
    # No nested Store locks. Closing replaces "displayed" with "dismissed" or
    # "expired". Only a paint receipt distinguishes timeout from unseen expiry.
    messages = [row["message_id"] for row in rows if row["message_id"]]
    shown = service.core.run(
        lambda db: {
            r[0]
            for r in db.execute(
                """WITH reports AS (SELECT value FROM json_each(?))
               SELECT id FROM messages WHERE delivery='displayed' AND
                 (id GLOB 'local:steam:*' OR id IN reports)
               UNION SELECT id FROM expired_messages WHERE delivery='displayed' AND
                 (id GLOB 'local:steam:*' OR id IN reports)
               UNION SELECT object_id FROM audit WHERE event='dot.displayed' AND
                 (object_id GLOB 'local:steam:*' OR object_id IN reports)""",
                (json.dumps(messages),),
            )
        }
    )
    excluded = {mid.removeprefix("local:steam:") for mid in shown if mid.startswith("local:steam:")}
    findings = {}
    for row in rows:
        if (
            row["briefing_id"]
            or row["message_id"] in shown
            or row["state"] in ("deferred", "archived", "rejected")
        ):
            excluded.add(row["source_id"])
        elif row["state"] == "new" and row["observed"] <= end and row["expires"] > now:
            findings[row["source_id"]] = row

    return steam.briefing(start, end, now, findings, excluded)
