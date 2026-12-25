"""Durable local selection and push-only delivery of significant events."""

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime
from http.client import HTTPException
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from marvin.core.discoveries import RepositoryName
from marvin.core.event_schema import Category, EnvelopeData, SIGNIFICANT as DEFINITION, SIGNIFICANT_NAME as NAME
from marvin.core.notification import InitiativeCorrelation as Correlation
from marvin.core.observations import Observation, Receipt, advance, fields
from marvin.system.analysis_events import requested_completion
from .activity import dot_reports, initiative_messages
from .contracts import Contract
from .events import EventSubscription
from .service import get, put
from .sources import LEGACY, PERMISSIONS, SOURCE, Source, companion


CONNECTION_PROMPT = (
    "Проверь задачу Dot для marvin.context.significant_event. Запроси events/subscribe в ней без дубля "
    "и расписания. Изменение текста не подтверждает подписку. Сообщи, если регистрация недоступна. "
    "При подключении не запускай Codex или операции. По событию начни с dot_investigate_event, "
    "используй профильные чтения этого устройства, при их отсутствии — checks. Верни факты со временем, "
    "пробелы и рекомендацию через marvin_show_message с initiative и Rich Response."
)

Effort = Literal["low", "medium", "high", "xhigh"]
PRIORITIES = ("normal", "important", "critical")


class Policy(Contract):
    sources: list[Source] = Field(default_factory=lambda: list(LEGACY), max_length=9)
    discovery: bool = False
    repositories: list[RepositoryName] = Field(default_factory=list, max_length=30)
    research_per_day: int = Field(2, ge=1, le=24)
    research_interval: int = Field(3600, ge=60, le=86400)
    level: Literal["off", "important", "active", "companion"] = "off"
    categories: list[Category] = Field(default_factory=list, max_length=7)
    priority_categories: list[Category] = Field(default_factory=list, max_length=7)
    quiet_start: int = Field(22, ge=0, le=23)
    quiet_end: int = Field(7, ge=0, le=23)
    important_in_quiet: bool = False
    paused_until: float = Field(0, ge=0)
    interval: int = Field(300, ge=1, le=86400)
    per_day: int = Field(8, ge=1, le=100)
    cooldown: int = Field(900, ge=1, le=86400)
    debounce: int = Field(5, ge=0, le=300)
    low_bytes: int = Field(10 * 1024**3, ge=1)
    recovered_bytes: int = Field(12 * 1024**3, ge=1)
    delegate: bool = False
    delegate_categories: list[Category] = Field(default_factory=list, max_length=7)
    max_effort: Effort = "medium"
    model: str | None = Field(None, max_length=128)
    reserve_percent: int = Field(25, ge=1, le=99)
    tasks_per_day: int = Field(2, ge=1, le=20)
    task_interval: int = Field(900, ge=1, le=86400)
    # The current Codex module supports exactly one active turn.
    concurrency: Literal[1] = 1
    task_timeout: int = Field(180, ge=10, le=900)

    @model_validator(mode="after")
    def thresholds(self):
        if self.recovered_bytes <= self.low_bytes:
            raise ValueError("invalid_argument")
        return self


def policy(db):
    return Policy.model_validate(get(db, "initiative", {}))


def as_time(value):
    return datetime.fromtimestamp(value, UTC)


def permitted(settings, category, priority, now):
    hour = datetime.fromtimestamp(now).hour
    quiet = (hour - settings.quiet_start) % 24 < (
        settings.quiet_end - settings.quiet_start
    ) % 24
    return (
        category in settings.categories
        and settings.level != "off"
        and now >= settings.paused_until
        and (settings.level != "important" or priority >= 1)
        and (not quiet or (settings.important_in_quiet and priority >= 1))
    )


class SignificantEvents(EventSubscription):
    event_table = "significant_events"
    permission = "dot_proactive"

    def __init__(self, service, check, sender=None, *, authority, generation):
        super().__init__(service, check, NAME, sender, authority=authority, generation=generation)
        self.wake = asyncio.Event()
        self.loop = None
        self.registry = None
        self.source_access = None
        self.server_source = lambda: None
        self.flight_scope = None
        self.operations = None
        self.codex = None
        self.file_analysis = None
        from .delegation import Delegations

        self.delegation = Delegations(self)
        from .discoveries import Discoveries

        self.discoveries = Discoveries(self)

    def signal(self):
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.wake.set)

    async def rpc(self, method, params, *, check_transport=None):
        result = await super().rpc(method, params, check_transport=check_transport)
        self.signal()
        return result

    def cancel_pending(self, reason):
        super().cancel_pending(reason)
        self.service.store.run(lambda db: db.execute(
            """UPDATE significant_events SET grant_id=NULL,
               state=CASE WHEN state='answered' THEN state ELSE 'revoked' END
               WHERE state IN ('pending_work','waiting','sending','delivered','answered')"""
        ))
        self.signal()

    def configure(self, changes, *, add_repositories=()):
        def save(db):
            previous = policy(db)
            values = previous.model_dump() | changes
            if add_repositories:
                projects = list(previous.repositories)
                seen = {name.casefold() for name in projects}
                for name in add_repositories:
                    if name.casefold() not in seen:
                        projects.append(name)
                        seen.add(name.casefold())
                values["repositories"] = projects
            updated = Policy.model_validate(values)
            if previous.delegate and (
                not updated.delegate
                or set(previous.delegate_categories) - set(updated.delegate_categories)
            ):
                db.execute(
                    "UPDATE delegations SET state='revoked' WHERE finished IS NULL"
                )
            if previous.discovery and (
                not updated.discovery
                or set(previous.repositories) - set(updated.repositories)
                or set(previous.categories) - set(updated.categories)
                or updated.level not in {"active", "companion"}
            ):
                db.execute(
                    "UPDATE discovery_research SET grant_id='' WHERE state='open'"
                )
                db.execute("UPDATE discovery_queue SET notify=0 WHERE notify=1 AND source='github'")
            if "server" not in updated.sources or updated.level == "off" or "system" not in updated.categories:
                db.execute("UPDATE discovery_queue SET notify=0 WHERE source='server'")
            removed = [kind for kind, group in SOURCE.items() if group not in updated.sources]
            if not updated.discovery or updated.level not in {"active", "companion"}:
                removed.append("steam.research_requested")
            db.execute("""UPDATE significant_events SET grant_id=NULL,
                state=CASE WHEN state='answered' THEN state ELSE 'revoked' END
                WHERE work_request_id IS NULL AND kind IN (SELECT value FROM json_each(?))
                AND state IN ('waiting','sending','delivered','answered')""", (json.dumps(removed),))
            put(db, "initiative", updated.model_dump())
            db.execute(
                """UPDATE significant_events SET grant_id=NULL,state=CASE WHEN state='answered' THEN state ELSE 'revoked' END WHERE
                state IN ('pending_work','waiting','sending','delivered','answered') AND
                (?='off' OR category NOT IN (SELECT value FROM json_each(?)))""",
                (updated.level, json.dumps(updated.categories)),
            )

        self.service.store.run(save)
        self.signal()

    def receive(self, owner, kind, obs):
        now = time.time()

        def save(db):
            db.execute("BEGIN IMMEDIATE")
            digest = hashlib.sha256(obs.canonical().encode()).hexdigest()
            old = db.execute(
                "SELECT id,digest FROM significant_events WHERE provider=? AND source_id=?",
                (owner, obs.source_event_id),
            ).fetchone()
            if old:
                if old["digest"] != digest:
                    raise ValueError("conflict")
                return Receipt(status="duplicate", event_id=old["id"])
            live = advance(db, owner, obs) and obs.kind != "system.log_error"
            if obs.observed_at.timestamp() > now + 5:
                raise ValueError("invalid_event")
            cfg = policy(db)
            key = (owner, obs.kind, obs.subject_id)
            transition = obs.transition
            reason = None
            if live and transition == "measurement":
                # Other measurement types need an explicit policy with declared units.
                if obs.kind != "system.volume_space" or obs.facts.get("volume_role") not in {"user", "system"}:
                    live = False
                else:
                    previous = db.execute(
                        "SELECT active FROM episodes WHERE provider=? AND kind=? AND subject=?",
                        key,
                    ).fetchone()
                    active = bool(previous and previous[0])
                    value = obs.facts.get("free_bytes")
                    if type(value) is not int:
                        live = False
                    else:
                        active_now = (
                            value < cfg.recovered_bytes
                            if active
                            else value <= cfg.low_bytes
                        )
                        transition = (
                            "entered"
                            if active_now and not active
                            else "cleared"
                            if active and not active_now
                            else "updated"
                        )
                        live = active_now != active
                        db.execute(
                            "INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?)",
                            (*key, active_now, now),
                        )
            if live and transition == "cleared":
                db.execute(
                    """UPDATE significant_events SET state='superseded' WHERE provider=? AND kind=? AND subject=?
                    AND (state='waiting' OR (kind='core.update_check_failed' AND state IN ('sending','delivered')))""",
                    key,
                )
            priority = (
                2
                if obs.kind == "system.volume_space" and transition == "entered"
                else int(kind.category in cfg.priority_categories)
            )
            expires = obs.expires_at.timestamp()
            allowed = (
                live and expires > now and permitted(cfg, kind.category, priority, now)
            )
            if live and transition != "measurement":
                if expires <= now:
                    reason = "expired"
                elif cfg.level == "off" or kind.category not in cfg.categories:
                    reason = "category"
                elif SOURCE.get(obs.kind, owner) not in cfg.sources and obs.kind in SOURCE:
                    reason = "source"
                elif now < cfg.paused_until:
                    reason = "paused"
                elif cfg.level == "important" and not priority:
                    reason = "priority"
                elif not allowed:
                    reason = "quiet"
            allowed = allowed and (obs.kind not in SOURCE or SOURCE[obs.kind] in cfg.sources)
            # This transition closes the pending start above; ending a flight
            # does not itself ask Dot to send a farewell or start new work.
            if transition == "cleared" and obs.kind != "system.volume_space":
                reason = None
                allowed = False
            grant = source_grant = receiver = None
            if allowed:
                try:
                    grant = self.authority(self.permission)
                    source_grant = self.authority(kind.read_permission)
                    receiver = (
                        self.sub.id if self.sub else (self.parked or {}).get("id")
                    )
                    allowed = bool(receiver)
                    if not allowed:
                        reason = "receiver"
                except ValueError:
                    reason = "permission"
                    allowed = False
            if transition == "updated" and cfg.level != "companion":
                allowed = False
            if (
                allowed
                and db.execute(
                    """SELECT 1 FROM significant_events WHERE provider=? AND kind=? AND subject=?
                    AND transition=? AND (first_sent>? OR state='waiting' AND deliver_by>?) LIMIT 1""",
                    (*key, transition, now - cfg.cooldown, now),
                ).fetchone()
            ):
                allowed = False
                reason = "cooldown"
            linked = companion(db, obs, transition, now, grant, receiver) if allowed else None
            if linked:
                allowed = False
                db.execute("UPDATE significant_events SET priority=max(priority,?) WHERE id=? AND state='waiting'",
                           (priority, linked["id"]))
            if (
                allowed
                and db.execute(
                    "SELECT count(*) FROM significant_events WHERE state IN ('waiting','sending') AND deliver_by>?",
                    (now,),
                ).fetchone()[0]
                >= 128
            ):
                raise ValueError("queue_full")
            event = uuid4().hex
            first_due = now + cfg.debounce
            # A sale or a batch of patches can arrive inside one notification
            # interval. Keep the original expiry and receiver while waiting.
            deliver_by = expires if owner == "steam" else min(expires, first_due + 300)
            db.execute(
                """INSERT INTO significant_events
                (id,provider,source_id,digest,kind,category,subject,observed,expires,body,created,transition,
                 priority,state,due,deliver_by,grant_id,source_grant,receiver) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    event,
                    owner,
                    obs.source_event_id,
                    digest,
                    obs.kind,
                    kind.category,
                    obs.subject_id,
                    obs.observed_at.timestamp(),
                    expires,
                    obs.model_copy(update={"parent_event_id": linked["id"]}).canonical() if linked
                    else obs.canonical() if allowed else json.dumps({"skip": reason}) if reason else "{}",
                    now,
                    transition,
                    priority,
                    "waiting" if allowed else "suppressed",
                    first_due,
                    deliver_by,
                    grant,
                    source_grant,
                    receiver,
                ),
            )
            db.execute(
                "DELETE FROM significant_events WHERE created<? AND state!='pending_work'", (now - 30 * 86400,)
            )
            return Receipt(status="accepted", event_id=event)

        receipt = self.service.store.run(save)
        self.signal()
        return receipt

    def check_scope(self, row, kind):
        if kind.scoped:
            if self.source_access is None:
                raise ValueError("permission_denied")
            self.source_access(row["provider"], kind, row["subject"])

    @staticmethod
    def permitted_row(cfg, row, now):
        if row["kind"] == "steam.research_requested" and (
            not cfg.discovery or cfg.level not in {"active", "companion"}
        ):
            return False
        if requested_completion(row):
            # An accepted request's answer is not a new unsolicited initiative.
            # Explicit category/initiative withdrawal still revokes its receipt.
            return cfg.level != "off" and row["category"] in cfg.categories
        return (row["kind"] not in SOURCE or SOURCE[row["kind"]] in cfg.sources) and permitted(cfg, row["category"], row["priority"], now)

    def authorize_row(self, row, sub, now, *, fresh=True):
        self.authorize(sub)
        if not row or row["grant_id"] != sub.grant_id or row["receiver"] != sub.id:
            raise ValueError("permission_denied")
        if not self.registry:
            raise ValueError("source_unavailable")
        registered = self.registry.kinds.get(row["kind"])
        if registered is None:
            raise ValueError("source_unavailable")
        _, kind = registered
        self.check_scope(row, kind)
        if self.authority(kind.read_permission) != row["source_grant"]:
            raise ValueError("permission_denied")
        if fresh and row["expires"] <= now:
            raise ValueError("expired")

    def token(self, sub, event_id):
        return hmac.new(
            sub.correlation_key, (self.device + event_id).encode(), hashlib.sha256
        ).hexdigest()

    def correlated(self, db, correlation, *, task_status=False):
        now, sub = time.time(), self.sub
        row = db.execute(
            "SELECT * FROM significant_events WHERE id=?", (correlation.event_id,)
        ).fetchone()
        self.authorize_row(row, sub, now, fresh=not task_status)
        if task_status:
            task = db.execute(
                "SELECT deadline FROM delegations WHERE event_id=?",
                (correlation.event_id,),
            ).fetchone()
            if (
                not task
                or now > task[0] + 300
                or row["state"] in {"revoked", "suppressed"}
            ):
                raise ValueError("permission_denied")
        if (
            correlation.device_id != self.device
            or not hmac.compare_digest(
                self.token(sub, row["id"]), correlation.reply_token
            )
            or (
                not task_status
                and (
                    row["state"] not in {"sending", "delivered", "answered"}
                    or row["reply_by"] <= now
                )
            )
            or not self.permitted_row(policy(db), row, now)
        ):
            raise ValueError("permission_denied")
        result = dict(row)
        if row["state"] == "sending":
            # A verified echo of the event token proves the peer received it.
            # Only the HTTP sender records delivered_at when it actually sees 2xx.
            db.execute("UPDATE significant_events SET state='delivered' WHERE id=?", (row["id"],))
            result["state"] = "delivered"
        return result

    @staticmethod
    def notification_due(db, cfg):
        rows = db.execute(
            """SELECT at FROM audit WHERE event='message.accept' AND object_id LIKE 'notify:%'
               AND julianday(at)>=julianday('now','-1 day') ORDER BY at DESC LIMIT ?""",
            (cfg.per_day,),
        ).fetchall()
        if not rows:
            return 0
        due = datetime.fromisoformat(rows[0][0]).timestamp() + cfg.interval
        if len(rows) == cfg.per_day:
            # SQLite julianday rounds to milliseconds and includes the boundary.
            due = max(due, datetime.fromisoformat(rows[-1][0]).timestamp() + 86400.001)
        return due

    def notification_budget(self, db):
        cfg = self.service.store.run(policy)
        if self.notification_due(db, cfg) > time.time():
            raise ValueError("busy")

    def commit_report(self, event_id, mid, finding=None):
        def apply(db):
            row = db.execute("SELECT * FROM significant_events WHERE id=?", (event_id,)).fetchone()
            if not row or row["state"] not in ("sending", "delivered", "answered"):
                return
            if finding and row["provider"] == "steam" and row["investigated_at"]:
                self.discoveries.from_report(db, row, mid, finding)
                if row["kind"] == "steam.research_requested":
                    db.execute("UPDATE discovery_research SET state='saved',discovery_id=? WHERE id=?",
                               (event_id, event_id))
            db.execute("UPDATE significant_events SET message_id=?,state='answered' WHERE id=?",
                       (mid, event_id))
        self.service.store.run(apply)

    def reconcile_messages(self):
        # The Core outbox may have committed just before a process stop.
        rows = self.service.store.run(
            lambda db: db.execute("""SELECT id FROM significant_events
                       WHERE first_sent IS NOT NULL AND message_id IS NULL AND state IN ('sending','delivered')""").fetchall()
        )
        from marvin.core.storage import Outbox

        outbox = Outbox(self.service.core)
        for row in rows:
            mid = (
                "notify:" + hashlib.sha256(("event." + row["id"]).encode()).hexdigest()
            )
            try:
                outbox.status(mid)
            except ValueError:
                continue
            record = self.service.core.run(lambda db: db.execute(
                "SELECT payload FROM messages WHERE id=?", (mid,)).fetchone())
            payload = json.loads(record[0]) if record else {}
            self.commit_report(row["id"], mid, payload.get("finding"))

    def visible_categories(self):
        try:
            self.authorize(self.sub)
        except ValueError:
            return []

        def read(db):
            cfg = policy(db)
            result = []
            for row in db.execute(
                "SELECT * FROM significant_events WHERE state IN ('sending','delivered','answered') AND reply_by>?",
                (time.time(),),
            ):
                try:
                    self.authorize_row(row, self.sub, time.time())
                except ValueError:
                    continue
                if self.permitted_row(cfg, row, time.time()):
                    result.append("initiative." + row["id"])
            return result

        return self.service.store.run(read)

    def investigate(self, correlation):
        self.check("dot_read")
        def begin(db):
            row = self.correlated(db, correlation)
            db.execute("UPDATE significant_events SET investigated_at=? WHERE id=? AND investigated_at IS NULL",
                       (time.time(),row["id"]))
            related = []
            for child in db.execute("""SELECT * FROM significant_events WHERE state='suppressed'
                    AND provider=? AND (provider='steam' OR created>=?)
                    AND json_extract(body,'$.parent_event_id')=?
                    ORDER BY CASE WHEN json_extract(body,'$.facts.news_type') IN ('patch','update','dlc')
                                  THEN 1 ELSE 0 END DESC,
                             coalesce(json_extract(body,'$.facts.price.discount_pct'),0) DESC,
                             observed DESC LIMIT 4""",
                    (row["provider"], row["created"], row["id"])):
                try:
                    self.authorize_row(child, self.sub, time.time())
                    related.append(Observation.model_validate_json(child["body"]))
                except ValueError:
                    continue
            return row, related
        row, related = self.service.store.run(begin)
        obs = Observation.model_validate_json(row["body"])
        # Facts are restricted by the registered provider schema and consent.
        return {
            "provider": row["provider"],
            "kind": obs.kind,
            "observed_at": obs.observed_at,
            "expires_at": obs.expires_at,
            "facts": list(fields(obs.facts, "")) + [
                field for i, item in enumerate(related)
                for field in fields({"kind": item.kind, **item.facts}, f"related[{i}]")
            ] if row["provider"] == "steam" else [
                {"name": f"{item.kind}.{key}", "value": value}
                for item in related
                for key, value in (item.facts | {"observed_at": item.observed_at.isoformat()}).items()
                if value is None or type(value) in (str, int, float, bool)
            ] + [
                {"name": k, "value": v}
                for k, v in obs.facts.items()
                if v is None or type(v) in (str, int, float, bool)
            ],
        }

    def check_proposal(self, event_id):
        def read(db):
            row = db.execute(
                "SELECT * FROM significant_events WHERE id=?", (event_id,)
            ).fetchone()
            if (
                not row
                or row["category"] not in policy(db).categories
                or not row["grant_id"]
            ):
                raise ValueError("permission_denied")
            kind = self.registry.kinds.get(row["kind"])
            if (
                kind is None
                or self.authority(kind[1].read_permission) != row["source_grant"]
                or self.authority(self.permission) != row["grant_id"]
            ):
                raise ValueError("permission_denied")
            self.check_scope(row, kind[1])
            observation = Observation.model_validate_json(row["body"])
            watermark = db.execute(
                "SELECT position FROM observation_watermark WHERE provider=? AND kind=? AND subject_id=?",
                (row["provider"], observation.kind, observation.subject_id),
            ).fetchone()
            if (
                row["expires"] <= time.time()
                or not watermark
                or watermark[0] != observation.position
            ):
                raise ValueError("stale_target")

        self.service.store.run(read)

    def propose_probe(self, correlation, reason, scope, slots, value):
        epoch = self.check("operations")
        row = self.service.store.run(self.correlated, correlation)
        if self.operations is None:
            raise ValueError("unsupported")
        row["reason"] = reason

        def verify():
            self.check("operations", epoch)
            self.service.store.run(self.correlated, correlation)
            self.check_proposal(row["id"])

        op = self.operations.prepare(
            "initiative-" + row["id"],
            scope,
            slots,
            value,
            epoch,
            proposal=row,
            authorize=verify,
        )
        self.service.store.run(
            lambda db: db.execute(
                "UPDATE significant_events SET operation_id=?,plan_digest=? WHERE id=?",
                (op.plan.operation_id, op.digest, row["id"]),
            )
        )
        return op

    def snapshot(self):
        def read(db):
            setup = db.execute(
                "SELECT id, state, created, expires FROM requests WHERE id=?",
                (get(db, "initiative_setup_request", None),),
            ).fetchone()
            return dict(
                policy=policy(db).model_dump(),
                used=db.execute("SELECT count(*) FROM significant_events WHERE first_sent>? AND work_request_id IS NULL", (since,)).fetchone()[0],
                setup_request=dict(setup) if setup else None,
                history=[
                    self.delivery_status(row, now)
                    for row in db.execute(
                        """SELECT id,provider,kind,category,observed,expires,priority,state,first_sent,first_attempt_at,delivered_at,reply_by,message_id,operation_id,plan_digest,investigated_at,executor_source,briefing_id,briefing_received,due,deliver_by,attempts,
                json_extract(body,'$.skip') AS skip,
                CASE WHEN kind='core.update_check_failed' THEN json_extract(body,'$.facts.reason') END AS check_reason
                FROM significant_events WHERE state!='suppressed' OR json_extract(body,'$.skip') IS NOT NULL ORDER BY created DESC LIMIT 100"""
                    )
                ],
                research=[
                    dict(row) for row in db.execute(
                        """SELECT id,repo,category,created,expires,state,discovery_id FROM discovery_research
                           ORDER BY created DESC LIMIT 100"""
                    )
                ],
                stats=dict(db.execute(
                    """WITH investigations(key,started) AS (
                        SELECT 'research.'||id,created FROM discovery_research WHERE repo!='Steam'
                        UNION ALL SELECT 'event.'||id,coalesce(investigated_at,first_sent)
                            FROM significant_events WHERE investigated_at IS NOT NULL OR message_id IS NOT NULL OR briefing_id IS NOT NULL
                        UNION ALL SELECT 'event.'||event_id,created FROM delegations
                        UNION ALL SELECT coalesce('event.'||parent_event_id,'request.'||id),coalesce(started_at,answered_at)
                            FROM requests WHERE (started_at IS NOT NULL OR answered_at IS NOT NULL)
                            AND id!=coalesce((SELECT json_extract(value,'$') FROM settings WHERE name='initiative_setup_request'),'')
                       ) SELECT (SELECT count(DISTINCT key) FROM investigations WHERE started>=?) AS research,
                              (SELECT count(*) FROM delegations WHERE created>=?) AS delegations,
                              (SELECT count(*) FROM discovery_queue WHERE state='new') AS new_findings,
                              (SELECT count(*) FROM discovery_queue WHERE state='deferred') AS deferred_findings""",
                    (since, since),
                ).fetchone()),
                delegations=[
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM delegations ORDER BY created DESC LIMIT 50"
                    )
                ],
            )

        now = time.time()
        since = now - 86400
        result = self.service.store.run(read)
        result["blocked"] = {}
        for group, grants in PERMISSIONS.items():
            missing = []
            for name in grants:
                try:
                    self.check(name)
                except (KeyError, ValueError):
                    missing.append(name)
            result["blocked"][group] = missing
        result["stats"]["messages"], result["messages"] = initiative_messages(self.service.core)
        result["reports"] = dot_reports(self.service.core)
        from .server_findings import project
        project(self, result, now)
        return result

    @staticmethod
    def delivery_status(row, now):
        data = dict(row)
        # A disconnected worker may not have claimed the row yet. Never show
        # an expired source as queued just because a receiver is absent.
        if (row["state"] in {"waiting", "sending"} and row["deliver_by"] <= now
                or row["state"] == "delivered" and row["reply_by"] is not None and row["reply_by"] <= now):
            data["state"] = "expired"
        if data["state"] == "expired" and row["first_sent"] is None:
            if row["expires"] <= row["due"]:
                data["expiry_reason"] = "source_expired_during_dwell"
            elif row["expires"] <= row["deliver_by"]:
                data["expiry_reason"] = "source_expired_before_delivery"
            else:
                data["expiry_reason"] = "delivery_window_closed"
        return data

    @staticmethod
    def group_steam(db, row, now):
        # One investigation per burst and consent scope. No new queue.
        kinds = ("steam.discount_started", "steam.price_dropped")
        if row["kind"] not in kinds:
            if row["kind"] != "steam.official_news_published":
                return
            kinds = (row["kind"], row["kind"])
        db.execute(
            """UPDATE significant_events SET state='suppressed',
                   body=json_set(body,'$.parent_event_id',?)
               WHERE provider='steam' AND id!=? AND kind IN (?,?) AND state='waiting'
                 AND first_sent IS NULL AND expires>? AND receiver=? AND grant_id=? AND source_grant=?
                 AND substr(subject,1,instr(subject,'.'))=?""",
            (row["id"], row["id"], *kinds, now, row["receiver"], row["grant_id"], row["source_grant"],
             row["subject"].partition(".")[0] + "."),
        )

    def claim(self, db, sub):
        now = time.time()
        db.execute(
            "UPDATE significant_events SET state='expired' WHERE state IN ('waiting','sending') AND deliver_by<=?",
            (now,),
        )
        db.execute(
            "UPDATE significant_events SET state='expired' WHERE state='delivered' AND reply_by<=?",
            (now,),
        )
        db.execute("""UPDATE discovery_research SET state='no_finding'
                      WHERE repo='Steam' AND state='open' AND expires<=?""", (now,))
        cfg = policy(db)
        notification_due = None
        for row in db.execute(
            """SELECT * FROM significant_events WHERE state IN ('waiting','sending') AND due<=?
                                  ORDER BY priority DESC,created LIMIT 128""",
            (now,),
        ).fetchall():

            def terminal(reason):
                db.execute(
                    "UPDATE significant_events SET state=? WHERE id=?",
                    (reason, row["id"]),
                )

            if not self.permitted_row(cfg, row, now):
                db.execute("UPDATE significant_events SET body=? WHERE id=?",
                           (json.dumps({"skip": "paused" if now < cfg.paused_until else "quiet"}), row["id"]))
                terminal("suppressed")
                continue
            if row["first_sent"] is None and not requested_completion(row):
                count, latest = db.execute(
                    "SELECT count(*),max(first_sent) FROM significant_events WHERE first_sent>? AND work_request_id IS NULL",
                    (now - 86400,),
                ).fetchone()
                limited = count >= cfg.per_day or (latest is not None and latest + cfg.interval > now)
                if row["provider"] == "steam":
                    # Sending an event and accepting the previous answer run on
                    # different clocks. Check Core through a separate WAL reader
                    # to avoid reversing the Core -> Dot writer lock order.
                    if notification_due is None:
                        with self.service.core.reader() as core:
                            notification_due = self.notification_due(core, cfg)
                    due = max(notification_due, latest + cfg.interval if latest is not None else 0)
                    if count >= cfg.per_day:
                        due = max(due, db.execute(
                            """SELECT first_sent FROM significant_events WHERE first_sent>?
                               AND work_request_id IS NULL ORDER BY first_sent DESC LIMIT 1 OFFSET ?""",
                            (now - 86400, cfg.per_day - 1),
                        ).fetchone()[0] + 86400)
                    if now < due < row["deliver_by"]:
                        db.execute("UPDATE significant_events SET due=? WHERE id=?", (due, row["id"]))
                        continue
                    limited = limited or due > now
                if limited:
                    db.execute("UPDATE significant_events SET body=? WHERE id=?",
                               (json.dumps({"skip": "budget" if count >= cfg.per_day else "interval"}), row["id"]))
                    terminal("rate_limited")
                    continue
            if row["receiver"] and (row["receiver"], row["grant_id"]) != (
                sub.id,
                sub.grant_id,
            ):
                terminal("revoked")
                continue
            if row["provider"] == "steam" and row["first_sent"] is None:
                try:
                    self.authorize_row(row, sub, now)
                except ValueError:
                    terminal("revoked")
                    continue
                if row["kind"] == "steam.research_requested":
                    if not self.discoveries.reserve_steam(db, row, cfg, now):
                        terminal("rate_limited")
                        continue
                else:
                    self.group_steam(db, row, now)
            reply_by = row["reply_by"] or min(row["expires"], now + 600)
            if row["attempts"] >= 3 or reply_by <= now:
                terminal("failed")
                continue
            db.execute(
                """UPDATE significant_events SET state='sending',first_sent=coalesce(first_sent,?),
                reply_by=?,due=?,attempts=attempts+1,receiver=?,grant_id=? WHERE id=?""",
                (now, reply_by, now + 5, sub.id, sub.grant_id, row["id"]),
            )
            data = EnvelopeData(
                schema_version=1,
                event_id=row["id"],
                device_id=self.device,
                reply_token=self.token(sub, row["id"]),
                provider=row["provider"],
                kind=row["kind"],
                category=row["category"],
                priority=PRIORITIES[row["priority"]],
                transition=row["transition"],
                observed_at=as_time(row["observed"]),
                expires_at=as_time(row["expires"]),
                deliver_by=as_time(row["deliver_by"]),
                reply_by=as_time(reply_by),
            )
            return {
                "name": NAME,
                "eventId": row["id"],
                "timestamp": as_time(row["created"]).isoformat(),
                "cursor": None,
                "data": data.model_dump(mode="json"),
            }

    async def run(self, stopping, drain):
        self.loop = asyncio.get_running_loop()
        await asyncio.to_thread(self.reconcile_messages)
        next_research = 0
        while not stopping.is_set():
            self.wake.clear()
            delay = None
            try:
                from .server_findings import receive
                await asyncio.to_thread(receive, self)
                await asyncio.to_thread(self.discoveries.notify)
                self.check(self.permission)
                if drain:
                    try:
                        await asyncio.to_thread(drain)
                    except ValueError as exc:
                        if str(exc) not in {"queue_full", "unavailable"}:
                            raise
                self.reconcile()
                if self.file_analysis:
                    await self.file_analysis.reconcile()
                sub = self.sub
                self.authorize(sub)
                if self.service.steam_source and time.monotonic() >= next_research:
                    next_research = time.monotonic() + 300
                    await asyncio.to_thread(self.discoveries.request_steam)
                event = await asyncio.to_thread(self.service.store.run, self.claim, sub)
                if event:
                    eid = event["eventId"]

                    def verify():
                        def check(db):
                            row = db.execute(
                                "SELECT * FROM significant_events WHERE id=?", (eid,)
                            ).fetchone()
                            self.authorize_row(row, sub, time.time())
                            if time.time() >= row["deliver_by"]:
                                raise ValueError("expired")
                            if (
                                row["state"] != "sending"
                                or not self.permitted_row(policy(db), row, time.time())
                            ):
                                raise ValueError("permission_denied")

                        self.service.store.run(check)

                    try:
                        status, _ = await asyncio.to_thread(
                            self.send_event, sub, event, eid, verify
                        )
                        self.trace("delivery.http_status", str(status))
                        self.delivery_phase(sub, "registered" if 200 <= status < 300 else "external_error")
                        state = (
                            "delivered"
                            if 200 <= status < 300
                            else "sending"
                            if status in (408, 429) or status >= 500
                            else "failed"
                        )
                    except (OSError, HTTPException):
                        self.trace("delivery.connection_error")
                        self.delivery_phase(sub, "delivery_error")
                        state = "sending"
                    except ValueError as exc:
                        state = "expired" if str(exc) == "expired" else "revoked"
                    self.service.store.run(
                        lambda db: db.execute(
                            "UPDATE significant_events SET state=? WHERE id=? AND state='sending'",
                            (state, eid),
                        )
                    )
                    continue
                due = self.service.store.run(
                    lambda db: db.execute(
                        "SELECT min(next_at) FROM (SELECT min(due,deliver_by) AS next_at FROM significant_events WHERE state IN ('waiting','sending') UNION ALL SELECT reply_by FROM significant_events WHERE state='delivered')"
                    ).fetchone()[0]
                )
                if due is not None:
                    delay = max(0.01, due - time.time())
                if next_research:
                    delay = min(delay if delay is not None else 300, max(0.01, next_research - time.monotonic()))
            except ValueError:
                pass
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Significant event delivery: %s", type(exc).__name__
                )
                delay = 5
            try:
                await asyncio.wait_for(self.wake.wait(), delay)
            except TimeoutError:
                pass
        self.loop = None
