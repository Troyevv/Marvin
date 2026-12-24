"""Local owner of dot.sqlite. Only typed, allowlisted aggregates leave the runtime."""

import hashlib
import json
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

import pysqlite3

from marvin.core.models import now
from marvin.core.storage import Outbox, audit

from .contracts import (
    BriefingStatus,
    Context,
    Event,
    Page,
    Preferences,
    Published,
    RemoteSettings,
    Report,
    SourceLink,
)

RETENTION = 30 * 86400
MAX_EVENTS = 4096
PRIORITY = {"critical": 0, "warning": 1, "info": 2}


def get(db, name, default=None):
    row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, name, value):
    db.execute(
        "INSERT OR REPLACE INTO settings VALUES (?,?)", (name, json.dumps(value))
    )


def prefs(db):
    return Preferences.model_validate(get(db, "preferences", {}))


def allowed_categories(db):
    settings = prefs(db)
    if not settings.monitoring:
        raise ValueError("permission_denied")
    return set(settings.allowed)


def visible_briefing(db, allowed, steam_revision=None, server_revision=None):
    """Newest edition containing at least one card visible to this MCP reader."""
    if not allowed and not steam_revision and not server_revision:
        return None
    return db.execute(
        """SELECT * FROM briefings b WHERE EXISTS (
            SELECT 1 FROM json_each(b.report,'$.cards') card
            WHERE json_extract(card.value,'$.category') IN (SELECT value FROM json_each(?))
               OR (json_extract(card.value,'$.category')='steam'
                   AND json_extract(card.value,'$.source_revision')=?)
               OR (json_extract(card.value,'$.category')='server'
                   AND json_extract(card.value,'$.source_revision')=?))
            ORDER BY generated DESC,id DESC LIMIT 1""",
        (json.dumps(sorted(allowed)), steam_revision, server_revision),
    ).fetchone()


def as_event(row):
    observed = row["observed"]
    return Event(
        event_id=row["event_id"],
        source=row["source"],
        category=row["category"],
        kind=row["kind"],
        severity=row["severity"],
        received_at=row["received"],
        observed_at=observed,
        valid_until=None if observed is None else observed + row["ttl"],
        freshness=(
            "unknown"
            if observed is None
            else "stale"
            if time.time() >= observed + row["ttl"]
            else "fresh"
        ),
        revision=row["revision"],
        completeness=row["completeness"],
        summary=row["summary"],
        value=row["value"],
    )


def append(
    db,
    *,
    event_id,
    category,
    kind,
    source,
    severity,
    observed,
    summary,
    value=None,
    revision=1,
    ttl=120,
):
    if len(summary) > 250:
        raise ValueError("invalid_argument")
    same_revision = db.execute(
        """SELECT category,kind,source,severity,observed,summary,value,ttl FROM events
                                 WHERE event_id=? AND revision=?""",
        (event_id, revision),
    ).fetchone()
    if same_revision:
        if tuple(same_revision) != (
            category,
            kind,
            source,
            severity,
            observed,
            summary,
            value,
            ttl,
        ):
            raise ValueError("conflict")
        return
    latest = db.execute(
        "SELECT revision,category,kind,source FROM events WHERE event_id=? ORDER BY revision DESC LIMIT 1",
        (event_id,),
    ).fetchone()
    if latest and (
        revision <= latest[0] or tuple(latest)[1:] != (category, kind, source)
    ):
        raise ValueError("conflict")
    db.execute(
        """INSERT INTO events(event_id,category,kind,source,severity,observed,received,
                  summary,value,revision,completeness,ttl) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            event_id,
            category,
            kind,
            source,
            severity,
            observed,
            time.time(),
            summary,
            value,
            revision,
            "partial" if observed is None else "complete",
            ttl,
        ),
    )


def prune(db):
    # Keep a contiguous suffix. AUTOINCREMENT survives an empty journal.
    cutoff = db.execute(
        """SELECT max(seq) FROM events WHERE received < ? OR seq <=
                         (SELECT max(seq)-? FROM events)""",
        (time.time() - RETENTION, MAX_EVENTS),
    ).fetchone()[0]
    if cutoff is not None:
        db.execute("DELETE FROM events WHERE seq<=?", (cutoff,))
        put(db, "floor", cutoff)
    db.execute(
        """DELETE FROM briefings WHERE generated<? OR id IN
               (SELECT id FROM briefings ORDER BY generated DESC, id DESC LIMIT -1 OFFSET 60)""",
        (time.time() - RETENTION,),
    )
    db.execute(
        "UPDATE requests SET state='expired',notice='popup' WHERE state IN ('pending','sent','running') AND expires<=?",
        (time.time(),),
    )
    db.execute(
        "DELETE FROM requests WHERE notice IS NULL AND created<?",
        (time.time() - 86400,),
    )
    db.execute("DELETE FROM alerts WHERE expires<=?", (time.time(),))


def display_links(card):
    """Keep legacy plain text verbatim and expose its web references on user action."""
    links = list(card.get("links", []))
    known = {link["url"] for link in links}
    candidates = [(card["provenance"], "Открыть источник")]
    for match in re.finditer(r"""https?://[^\s<>"']+""", card["text"], re.IGNORECASE):
        url = match.group().rstrip(".,;:!?»]")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        candidates.append((url, url[:96]))
    for url, label in candidates:
        if len(links) >= 8:
            break
        if url in known or not url.lower().startswith(("http://", "https://")):
            continue
        try:
            link = SourceLink(url=url, label=label)
        except ValueError:
            continue
        links.append(link.model_dump())
        known.add(url)
    return links


def observation_limits(db, cards, *, publishing=False, received_by=None):
    """Freeze the cited samples and their measurement series at publication, before journal retention."""
    limits = {}
    for card in cards:
        ids = card.get("event_ids", [])
        if not ids:
            continue
        sources = []
        for eid in ids:
            row = db.execute(
                """SELECT event_id, source, kind, observed, observed + ttl AS expires, summary FROM events WHERE category=? AND event_id=?
                   AND (? IS NULL OR received<=?) ORDER BY revision DESC LIMIT 1""",
                (card["category"], eid, received_by, received_by),
            ).fetchone()
            if row is None and publishing:
                raise ValueError("invalid_argument")
            sources.append(
                dict(row)
                if row is not None
                else {"observed": None, "expires": None, "summary": eid}
            )
        limits[card["category"]] = sources
    return limits


def saved_observations(db, row):
    if row["observation_limits"] is not None:
        return json.loads(row["observation_limits"])
    # Old editions predate frozen evidence. A later journal revision cannot be
    # evidence for a report that was already published when it arrived.
    cutoff = datetime.fromisoformat(row["received"]).timestamp()
    return observation_limits(db, json.loads(row["report"])["cards"], received_by=cutoff)


def encode_report(report):
    # Optional display fields must not consume legacy text reports' byte budget.
    unused = {
        index: {name for name in ("rich_response", "links") if not getattr(card, name)}
        for index, card in enumerate(report.cards)
    }
    encoded = report.model_dump_json(exclude={"cards": unused})
    if len(encoded.encode()) > 16384 or report.generated_at.timestamp() < time.time() - RETENTION:
        raise ValueError("invalid_argument")
    return encoded


class Service:
    def __init__(self, store, core, source_state=None, *, steam_source=None):
        self.store, self.core = store, core
        self.source_state = source_state
        self.steam_source = steam_source
        self.server_source = lambda: None

    def server_snapshot(self, settings):
        if settings.monitoring and settings.server_briefing:
            return self.server_source()

    def server_revision(self, db):
        snapshot = self.server_snapshot(prefs(db))
        return snapshot.revision if snapshot else None

    def check_server(self, revision):
        if self.store.run(self.server_revision) != revision:
            raise ValueError("permission_denied")

    def freeze_server(self, db, limits):
        from .server_briefing import measured_card

        snapshot = self.server_snapshot(prefs(db))
        if snapshot:
            limits["_server"] = measured_card(snapshot)

    def steam_context(self, settings, *, details=False):
        if self.steam_source and settings.monitoring and settings.steam_briefing:
            steam = self.steam_source()
            if steam is not None and steam.state == "running":
                try:
                    return steam.briefing_access(details=details)
                except (OSError, pysqlite3.Error):
                    # An unreadable optional source cannot authorize stored content
                    # and must not hide unrelated categories.
                    return None

    def steam_revision(self, db):
        context = self.steam_context(prefs(db))
        return context["revision"] if context else None

    def check_steam(self, revision):
        if self.store.run(self.steam_revision) != revision:
            raise ValueError("permission_denied")

    def event(self, row):
        event = as_event(row)
        if self.source_state and event.source in ("local_monitor", "edgpt"):
            state = self.source_state(event.category)
            event.source_state = state
            if state != "available" and event.freshness == "fresh":
                event.freshness = "stale"
        return event

    def record(self, action, key):
        self.core.run(lambda db: audit(db, "dot." + action, key))

    def configure(self, changes, *, on_restrict=None):
        def save(db):
            old = prefs(db)
            updated = Preferences.model_validate(old.model_dump() | changes)
            if updated.rule != old.rule or old.monitoring != updated.monitoring:
                put(db, "rule_state", {})
                db.execute("DELETE FROM alerts")
            if (not updated.briefing or updated.frequency == "new") and (
                old.briefing != updated.briefing or old.frequency != updated.frequency
            ):
                db.execute("""UPDATE briefing_requests SET state='cancelled' WHERE trigger='startup'
                              AND state IN ('waiting','retry')""")
            put(db, "preferences", updated.model_dump())
            restricted = bool(set(old.allowed) - set(updated.allowed)) or (
                (old.server_briefing and not updated.server_briefing) or
                (old.monitoring and not updated.monitoring) or (old.steam_briefing and not updated.steam_briefing)
            )
            if restricted and on_restrict:
                # Readers take the same store lock. Their next view of the new
                # visibility policy must not precede revocation of the old tickets.
                on_restrict("dot_read", "dot_briefing_read", "dot_publish", "dot_notify")
            return restricted

        restricted = self.store.run(save)
        self.record("settings", "local")
        return restricted

    def event_page(
        self, cursor, limit, category=None, severity=None, check=lambda: None
    ):
        def read(db):
            check()
            policy = prefs(db)
            if not policy.monitoring:
                raise ValueError("permission_denied")
            allowed = policy.allowed
            if category and category not in allowed:
                raise ValueError("permission_denied")
            prune(db)
            floor = get(db, "floor", 0)
            latest = db.execute(
                "SELECT coalesce(max(seq),?) FROM events", (floor,)
            ).fetchone()[0]
            reset = cursor > latest
            after = floor if reset else max(floor, cursor)
            categories = [category] if category else allowed
            rows = db.execute(
                """SELECT * FROM events WHERE seq>? AND category IN (SELECT value FROM json_each(?))
                               AND (? IS NULL OR severity=?) ORDER BY seq LIMIT ?""",
                (after, json.dumps(categories), severity, severity, limit + 1),
            ).fetchall()
            visible = rows[:limit]
            return Page(
                events=[self.event(r) for r in visible],
                cursor=visible[-1]["seq"] if visible else after,
                history_gap=cursor < floor or reset,
                retained_after=floor,
                has_more=len(rows) > limit,
            )

        return self.store.run(read)

    def context(self, check, *, include_steam=True):
        def read(db):
            check()
            policy = prefs(db)
            if not policy.monitoring:
                raise ValueError("permission_denied")
            prune(db)
            result = {}
            for category in policy.allowed:
                row = db.execute(
                    "SELECT * FROM events WHERE category=? ORDER BY seq DESC LIMIT 1",
                    (category,),
                ).fetchone()
                result[category] = self.event(row) if row else None
            return policy, result

        policy, result = self.store.run(read)
        context = self.steam_context(policy, details=True) if include_steam else None
        check()
        snapshot = self.server_snapshot(policy)
        return Context(categories=result, steam=context, server=snapshot)

    def settings(self, *, include_steam=True):
        policy = self.store.run(prefs)
        return RemoteSettings(
            allowed=policy.allowed, monitoring=policy.monitoring,
            server_briefing=True if policy.server_briefing and policy.monitoring else None,
            steam_briefing=(policy.monitoring and policy.steam_briefing) if include_steam else None,
        )

    def publish(self, report, check, correlate=None):
        encoded = encode_report(report)

        def save(db):
            db.execute("BEGIN IMMEDIATE")
            check()
            allowed = prefs(db).allowed
            steam = next((card for card in report.cards if card.category == "steam"), None)
            # Older tasks never consult Steam. Only an authored card depends on those grants.
            revision = self.steam_revision(db) if steam else None
            if steam and steam.source_revision != revision:
                raise ValueError("permission_denied")
            server = next((card for card in report.cards if card.category == "server"), None)
            if server and server.source_revision != self.server_revision(db):
                raise ValueError("permission_denied")
            for card in report.cards:
                if card.category not in {"steam", "server"} and card.category not in allowed:
                    raise ValueError("permission_denied")
            old = db.execute(
                "SELECT received,report FROM briefings WHERE id=?",
                (report.briefing_id,),
            ).fetchone()
            if old:
                if Report.model_validate_json(old["report"]) != report:
                    raise ValueError("conflict")
                received = old["received"]
            else:
                # A concurrent full edition may be archived, but a new head must
                # not replace a more recent observation with an older one.
                current = db.execute("SELECT id,generated,report FROM briefings ORDER BY generated DESC,id DESC LIMIT 1").fetchone()
                if current and (report.generated_at.timestamp(), report.briefing_id) > (current["generated"], current["id"]):
                    timestamps = {
                        card.category: card.observed_at for card in Report.model_validate_json(current["report"]).cards
                        if (card.category != "steam" or card.source_revision == revision)
                        and (card.category != "server" or server and card.source_revision == server.source_revision)
                    }
                    if any(timestamps.get(card.category) and
                           (card.observed_at is None or card.observed_at < timestamps[card.category])
                           for card in report.cards):
                        raise ValueError("stale_observation")
                limits = observation_limits(
                    db, json.loads(encoded)["cards"], publishing=True
                )
                self.freeze_server(db, limits)
                received = now()
                db.execute(
                    "INSERT INTO briefings (id,generated,received,report,observation_limits) VALUES (?,?,?,?,?)",
                    (
                        report.briefing_id,
                        report.generated_at.timestamp(),
                        received,
                        encoded,
                        json.dumps(limits),
                    ),
                )
                prune(db)
            if steam and self.steam_revision(db) != revision:
                raise ValueError("permission_denied")
            if server and server.source_revision != self.server_revision(db):
                raise ValueError("permission_denied")
            if correlate:
                correlate(db, report.briefing_id, bool(old))
            return Published(briefing_id=report.briefing_id, received_at=received)

        receipt = self.store.run(save)
        self.record("briefing.accept", receipt.briefing_id)
        return receipt

    def status(self, check=lambda: None, *, include_steam=True):
        def read(db):
            check()
            prune(db)
            scope = self.steam_revision(db) if include_steam else None
            row = visible_briefing(db, allowed_categories(db), scope, self.server_revision(db))
            if row:
                report = Report.model_validate_json(row["report"])
                return BriefingStatus(
                    latest=Published(
                        briefing_id=row["id"], received_at=row["received"]
                    ),
                    freshness="fresh"
                    if report.valid_until > datetime.now(UTC)
                    else "stale",
                )
            return BriefingStatus(latest=None, freshness="unknown")

        return self.store.run(read)

    def local_snapshot(self, briefing_id=None, *, steam=None):
        def read(db):
            prune(db)
            settings = prefs(db)
            history = [
                dict(r)
                for r in db.execute(
                    "SELECT id,received FROM briefings ORDER BY generated DESC,id DESC LIMIT 60"
                )
            ]
            selected = briefing_id or (history[0]["id"] if history else "")
            row = db.execute(
                "SELECT report, observation_limits, received, displayed_at FROM briefings WHERE id=?",
                (selected,),
            ).fetchone()
            report = json.loads(row[0]) if row else None
            if report:
                report["displayed_at"] = row["displayed_at"]
                limits = saved_observations(db, row)
                saved_server = limits.get("_server")
                server_scope = self.server_revision(db)
                if (saved_server and server_scope and saved_server.get("source_revision") == server_scope
                        and not any(c["category"] == "server" for c in report["cards"])):
                    report["cards"].append(saved_server)
                for card in report["cards"]:
                    card["links"] = display_links(card)
                    if card["category"] in limits:
                        saved = limits[card["category"]]
                        if isinstance(saved, list):
                            # Upgrade a historical edition only where retained evidence
                            # still matches its frozen sample, including its lifetime.
                            if any("event_id" not in sample for sample in saved):
                                resolved = observation_limits(db, [card])[card["category"]]
                                changed = False
                                for old, new in zip(saved, resolved):
                                    if ("event_id" not in old and "event_id" in new and
                                            all(old.get(k) == new[k] for k in ("observed", "expires", "summary"))):
                                        old.update(new)
                                        changed = True
                                if changed:
                                    db.execute("UPDATE briefings SET observation_limits=? WHERE id=?",
                                               (json.dumps(limits), selected))
                            card["observations"] = saved
                            # Historical samples of one metric only bound its latest point.
                            # Legacy rows without a series key retain individual deadlines.
                            latest = {}
                            for index, sample in enumerate(saved):
                                series = (sample.get("source"), sample.get("kind"))
                                if None in series or sample["observed"] is None:
                                    series = index
                                if series not in latest or sample["observed"] >= latest[series]["observed"]:
                                    latest[series] = sample
                            deadlines = [point["expires"] for point in latest.values()]
                            card["source_deadline"] = (
                                None if None in deadlines else min(deadlines)
                            )
                        else:
                            # Early R1.6 previews stored the deadline alone.
                            card["source_deadline"] = saved
                revision = None
                if steam is not None and any(c["category"] == "steam" for c in report["cards"]):
                    revision = self.steam_revision(db)
                report["cards"] = sorted(
                    (
                        c
                        for c in report["cards"]
                        if c["category"] in settings.categories
                        or (c["category"] == "server" and server_scope and c.get("source_revision") == server_scope)
                        or (c["category"] == "steam" and revision and c.get("source_revision") == revision)
                    ),
                    key=lambda c: PRIORITY[c["severity"]],
                )
            events = [
                self.event(r).model_dump(mode="json")
                for r in db.execute("SELECT * FROM events ORDER BY seq DESC LIMIT 8")
            ]
            return {
                "preferences": settings.model_dump(),
                "history": history,
                "report": report,
                "events": events,
                "shown": get(db, "shown", {}),
            }

        result = self.store.run(read)
        settings = result["preferences"]
        # Never replace an authorized authored card, including a historical one.
        if not settings["monitoring"] or not settings["steam_briefing"]:
            result["steam"] = {"state": "disabled"}
        else:
            from .briefing_editions import include_steam

            try:
                result["steam"] = steam.briefing_status() if steam is not None else {"state": "stopped"}
            except (ValueError, OSError, pysqlite3.Error):
                result["steam"] = {"state": "unavailable"}
            if result["report"]:
                cards = result["report"]["cards"]
                authored = next((c for c in cards if c["category"] == "steam"), None)
                if authored:
                    try:
                        self.check_steam(authored["source_revision"])
                    except ValueError:
                        cards.remove(authored)
                        result["steam"] = {"state": "unavailable"}
                        include_steam(self, None, result)
                else:
                    include_steam(self, steam, result)
        page = self.request_history()
        result.update(requests=page["items"], requests_next=page["next"])
        result["last_displayed"] = self.core.run(
            lambda db: db.execute(
                "SELECT max(at) FROM audit WHERE event='dot.displayed' AND object_id LIKE 'notify:%'"
            ).fetchone()[0]
        )
        return result

    def request_history(self, before=""):
        rows = self.store.run(
            lambda db: [
                dict(r)
                for r in db.execute(
                    """SELECT id,state,question,substr(answer,1,200) AS answer,expires,created,
                          first_attempt_at,delivered_at,started_at,answered_at,rich IS NOT NULL AS has_rich,
                          CASE WHEN answered_at>=started_at THEN answered_at-started_at END AS processing_seconds,
                          CASE WHEN answered_at>=created THEN answered_at-created END AS elapsed_seconds
                   FROM requests WHERE ?='' OR (created,id)<(SELECT created,id FROM requests WHERE id=?)
                   ORDER BY created DESC,id DESC LIMIT 9""",
                    (before, before),
                )
            ]
        )
        items = rows[:8]
        if items:
            ids = json.dumps(["dot:" + row["id"] for row in items])
            saved = self.core.run(
                lambda db: dict(db.execute(
                    "SELECT id,delivery FROM messages WHERE id IN (SELECT value FROM json_each(?))", (ids,)
                ))
            )
            for row in items:
                mid = "dot:" + row["id"]
                row["in_history"] = mid in saved
                row["presentation_receipt"] = saved.get(mid) if row["state"] == "answered" else None
        return {"items": items, "next": items[-1]["id"] if len(rows) > 8 else ""}

    def flush_request_results(self):
        """Bridge two committed stores. The reserved message ID survives a crash or retry."""

        def read(db):
            db.execute(
                """UPDATE requests SET state='expired', notice='popup'
                   WHERE state IN ('pending','sent','running') AND expires<=?""",
                (time.time(),),
            )
            return db.execute(
                """SELECT id,question,answer,rich,state,created,started_at,answered_at,notice,presentation
                   FROM requests WHERE notice IS NOT NULL ORDER BY created LIMIT 16"""
            ).fetchall()

        titles = {
            "answered": "Ответ Dot",
            "expired": "Dot · время ожидания истекло",
            "failed": "Dot · ошибка доставки",
            "interrupted": "Dot · запрос прерван",
            "lease_expired": "Dot · подписка истекла",
            "revoked": "Dot · доступ отозван",
            "module_disabled": "Dot · запрос остановлен",
            "recipient_changed": "Dot · получатель изменился",
        }
        details = {
            "expired": "Ответ не поступил до окончания срока ожидания.",
            "failed": "Получатель не подтвердил доставку запроса.",
            "interrupted": "Сеанс Marvin завершился до получения ответа.",
            "lease_expired": "Срок регистрации получателя истёк до получения ответа.",
            "revoked": "Разрешение или согласие на доставку отозвано. Исходный запрос отменён.",
            "module_disabled": "Dot остановлен до получения ответа. Запрос не будет отправлен повторно.",
            "recipient_changed": "Согласие получателя изменилось. Для нового подключения нужен новый запрос.",
        }
        for row in self.store.run(read):
            state = row["state"]
            payload = {
                "origin": "dot_reply",
                "source": "Dot",
                "title": titles[state],
                "content_markdown": row["answer"] or details.get(state, ""),
                "priority": "info" if state == "answered" else "warning",
                "dot_request": {
                    "id": row["id"],
                    "question": row["question"],
                    "state": state,
                    "created": row["created"],
                    "started_at": row["started_at"],
                    "answered_at": row["answered_at"],
                },
            }
            if row["presentation"]:
                display = json.loads(row["presentation"])
                payload.update(title=display["title"], executor_source=display["source"])
            if row["rich"]:
                payload["rich_response"] = json.loads(row["rich"])
            Outbox(self.core).accept(
                "dot:" + row["id"],
                json.dumps(payload, sort_keys=True),
                lambda: None,
                history_only=row["notice"] == "history",
            )
            self.store.run(
                lambda db, key: db.execute(
                    "UPDATE requests SET notice=NULL WHERE id=?", (key,)
                ),
                row["id"],
            )

    def notification_categories(self):
        policy = self.store.run(prefs)
        return policy.allowed if policy.monitoring and not self.quiet(policy) else []

    @staticmethod
    def quiet(policy):
        return (datetime.now().hour - policy.quiet_start) % 24 < (
            policy.quiet_end - policy.quiet_start
        ) % 24

    def check_notification(self, db, notification):
        policy = self.store.run(prefs)
        if not policy.monitoring or notification.category not in policy.allowed:
            raise ValueError("permission_denied")
        remaining = notification.expires_at.timestamp() - time.time()
        if not 0 < remaining <= 3600:
            raise ValueError("invalid_argument")
        if self.quiet(policy):
            raise ValueError("quiet_hours")
        since = datetime.fromtimestamp(time.time() - 60, UTC).isoformat()
        if (
            db.execute(
                "SELECT count(*) FROM audit WHERE at>=? AND event='message.accept' AND object_id LIKE 'notify:%'",
                (since,),
            ).fetchone()[0]
            >= 3
        ):
            raise ValueError("busy")

    def briefing_displayed(self, edition):
        """A trusted panel painted this edition. Opening history or dismissing a toast is separate."""
        self.store.run(lambda db: db.execute(
            "UPDATE briefings SET displayed_at=? WHERE id=? AND displayed_at IS NULL",
            (time.time(), edition),
        ))

    def seen(self, key):
        self.store.run(
            lambda db: put(
                db, "shown", {"day": datetime.now().date().isoformat(), "id": key}
            )
        )

    def test_event(self):
        key = "test-" + uuid4().hex

        def save(db):
            if not prefs(db).monitoring:
                raise ValueError("permission_denied")
            append(
                db,
                event_id=key,
                category="system",
                kind="test",
                source="local_test",
                severity="info",
                observed=time.time(),
                summary="Локальная проверка " + key[-8:],
            )
            prune(db)

        self.store.run(save)
        return key

    def sample(self, percent, ed, timestamp):
        def save(db):
            config = prefs(db)
            prune(db)
            if not config.monitoring:
                return
            if ed and get(db, "ed_health") != list(ed):
                revision, available, observed = ed
                append(
                    db,
                    event_id="ed-" + hashlib.sha256(repr(ed).encode()).hexdigest()[:32],
                    category="edgpt",
                    kind="source_health",
                    source="edgpt",
                    severity="info" if available else "warning",
                    observed=observed,
                    summary="Status.json доступен"
                    if available
                    else "Источник недоступен",
                    revision=revision,
                    ttl=60,
                )
                put(db, "ed_health", ed)
            if percent is None:
                put(db, "rule_state", {})
                return
            # One aggregate per minute, independent of window visibility.
            bucket = int(timestamp // 60)
            if get(db, "ram_bucket") != bucket:
                append(
                    db,
                    event_id=f"ram-{bucket}",
                    category="system",
                    kind="memory",
                    source="local_monitor",
                    severity="info",
                    observed=timestamp,
                    summary=f"Оперативная память занята на {percent:g}%",
                    value=percent,
                )
                put(db, "ram_bucket", bucket)
            rule, state = config.rule, get(db, "rule_state", {})
            if timestamp - state.get(
                "last_sample", timestamp
            ) > 25 or timestamp < state.get("last_sample", timestamp):
                state.pop("since", None)
            state["last_sample"] = timestamp
            if percent <= rule.threshold - rule.hysteresis:
                state["active"] = False
            if percent < rule.threshold:
                state.pop("since", None)
            else:
                since = state.setdefault("since", timestamp)
                if (
                    not state.get("active")
                    and timestamp - since >= rule.duration
                    and timestamp >= state.get("next", 0)
                ):
                    key = "alert-" + uuid4().hex
                    body = f"Оперативная память занята на {percent:g}% при пороге {rule.threshold}%."
                    append(
                        db,
                        event_id=key,
                        category="system",
                        kind="rule",
                        source="local_monitor",
                        severity="critical",
                        observed=timestamp,
                        summary=body,
                        value=percent,
                    )
                    db.execute(
                        "INSERT INTO alerts VALUES (?,?,?)",
                        (key, timestamp + 300, body),
                    )
                    state.update(active=True, next=timestamp + rule.cooldown)
            put(db, "rule_state", state)

        self.store.run(save)
        # Stable ID bridges the two databases across a crash between accept and dequeue.
        for key, expires, body in self.store.run(
            lambda db: db.execute(
                "SELECT * FROM alerts ORDER BY expires LIMIT 4"
            ).fetchall()
        ):
            payload = {
                "title": "Критическое предупреждение",
                "source": "Локальный мониторинг",
                "content_markdown": body,
                "origin": "local_rule",
                "priority": "critical",
                "expires_at": expires,
            }
            Outbox(self.core).accept(
                "local:" + key, json.dumps(payload, sort_keys=True), lambda: None
            )
            self.store.run(
                lambda db, alert_id: db.execute(
                    "DELETE FROM alerts WHERE id=?", (alert_id,)
                ),
                key,
            )
