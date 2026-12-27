"""One durable, correlated briefing generation per device; webhook delivery only."""

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime
from http.client import HTTPException
from uuid import uuid4

import pysqlite3
from pydantic import Field
from typing import Annotated

from marvin.core.event_schema import BRIEFING, BRIEFING_EVENT
from .contracts import Contract, Key
from .events import EventSubscription, Response
from .service import RETENTION, get, prefs, visible_briefing


ACTIVE = ("waiting", "sending", "retry", "delivered", "running")


class Correlation(Contract):
    request_id: Key
    device_id: Key
    reply_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def timestamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def expire_requests(db, now):
    db.execute(
        "UPDATE briefing_requests SET state='expired' WHERE expires<=? AND state IN (?,?,?,?,?)",
        (now, *ACTIVE),
    )


class BriefingRequests(EventSubscription):
    event_table = "briefing_requests"

    def __init__(self, service, check, sender=None, *, authority, generation):
        super().__init__(service, check, BRIEFING, sender, authority=authority, generation=generation)
        self.wake = asyncio.Event()
        self.boot_checked = False
        self.family_active = False
        self.clear_family()

    def clear_family(self):
        self.family_profile = self.family_revision = self.family_edition = self.family_request = None
        self.family_status = {}

    def family_mode(self, enabled):
        if enabled and not self.family_active and not self.isolated:
            self.cancel_pending("server_briefing")
            self.boot_checked = True
        self.family_active = enabled
        if not enabled:
            self.clear_family()

    def project_family(self, data, selected):
        if not self.family_active:
            return
        data["generation"] = {k:v for k,v in self.family_status.items() if k != "findings"}
        if self.family_request:
            data["generation"]["state"] = "waiting"
        edition = self.family_edition
        prefs = data["preferences"]
        if (not data["enabled"] or not prefs["monitoring"] or not prefs["briefing"]):
            return
        try:
            self.check("dot_read")
            self.check("dot_briefing_read")
        except ValueError:
            return
        if "initiative" in data:
            try:
                self.check("dot_proactive")
                self.check("dot_notify")
                cfg = data["initiative"]["policy"]
                if cfg["level"] != "off" and "server" in cfg["sources"] and "system" in cfg["categories"]:
                    data["initiative"]["personal"] = self.family_status.get("findings", [])
            except ValueError:
                pass
        if not edition:
            return
        permitted = set(prefs["categories"]) & set(prefs["allowed"])
        permitted.add("devices")
        if prefs["server_briefing"]:
            permitted.add("server")
        if prefs["steam_briefing"]:
            permitted.add("steam")
        cards = []
        for card in edition.cards:
            if card.category in permitted:
                item = card.model_dump(mode="json", exclude_none=True)
                item.update(observed_at=timestamp(card.observed) if card.observed else None,
                            source_deadline=card.expires, links=[], event_ids=[])
                cards.append(item)
        if not cards:
            return
        key = edition.briefing_id
        data["history"] = [dict(id=key, received=timestamp(edition.generated))] + [
            row for row in data["history"] if row["id"] != key]
        if not selected or selected == key:
            data["report"] = dict(briefing_id=key, generated_at=timestamp(edition.generated),
                                  valid_until=timestamp(edition.valid_until), timezone="Europe/Moscow",
                                  cards=cards, family=True)

    def request(self, manual=False):
        if self.family_active:
            if manual:
                if not self.family_profile or not self.family_status.get("subscribed"):
                    raise ValueError("source_unavailable")
                self.family_request = self.family_request or str(uuid4())
            return self.family_request
        if self.isolated:
            return None
        now = time.time()
        day = datetime.now().date().isoformat()

        def create(db):
            expire_requests(db, now)
            db.execute(
                "DELETE FROM briefing_requests WHERE created<?",
                (now - RETENTION,),
            )
            active = db.execute(
                "SELECT id FROM briefing_requests WHERE state IN (?,?,?,?,?)", ACTIVE
            ).fetchone()
            if active:
                return active["id"]
            settings = prefs(db)
            if not manual:
                if not settings.briefing or settings.frequency == "new":
                    return None
                if settings.frequency == "daily" and (
                    get(db, "shown", {}).get("day") == day
                    or db.execute(
                        "SELECT 1 FROM briefing_requests WHERE day=? AND trigger='startup'",
                        (day,),
                    ).fetchone()
                ):
                    return None
                # A fresh edition visible only to other categories cannot satisfy this request.
                current = visible_briefing(db, settings.allowed, self.service.steam_revision(db), self.service.server_revision(db))
                if current and datetime.fromisoformat(json.loads(current["report"])["valid_until"]).timestamp() > now:
                    return None
            rid = uuid4().hex
            db.execute(
                """INSERT INTO briefing_requests
                (id,created,expires,state,day,trigger,max_attempts,retry_at) VALUES (?,?,?,'waiting',?,?,?,?)""",
                (
                    rid,
                    now,
                    now + settings.generation_timeout,
                    day,
                    "manual" if manual else "startup",
                    1 + settings.generation_retries,
                    now,
                ),
            )
            return rid

        return self.service.store.run(create)

    def snapshot(self):
        def read(db):
            row = db.execute("""SELECT r.id,r.created,r.expires,r.state,r.attempts,r.max_attempts,
                                       r.first_attempt_at,r.delivered_at,r.started_at,
                                       r.published_id,b.received AS published_at,b.displayed_at
                                FROM briefing_requests r LEFT JOIN briefings b ON b.id=r.published_id
                                ORDER BY r.created DESC LIMIT 1""").fetchone()
            return dict(row) if row else {}

        row = self.service.store.run(read)
        if row and row["state"] in ACTIVE and row["expires"] <= time.time():
            row["state"] = "expired"
        if row.get("state") == "waiting":
            try:
                self.check(self.permission)
            except ValueError:
                row["state"] = "waiting_permission"
            else:
                try:
                    self.authorize(self.sub)
                except ValueError:
                    row["state"] = "waiting_registration"
        return row

    async def rpc(self, method, params, *, check_transport=None):
        result = await super().rpc(method, params, check_transport=check_transport)
        if method == "events/subscribe":
            # Deliver an existing, still-current request as soon as registration commits.
            self.wake.set()
        return result

    def notice(self):
        row = self.service.store.run(
            lambda db: db.execute(
                "SELECT id,published_id FROM briefing_requests WHERE notify=1 ORDER BY created LIMIT 1"
            ).fetchone()
        )
        return dict(row) if row else {}

    def noticed(self, key):
        self.service.store.run(
            lambda db: db.execute(
                "UPDATE briefing_requests SET notify=0 WHERE id=?", (key,)
            )
        )

    def cancel_pending(self, reason):
        super().cancel_pending(reason)

        def revoke(db):
            db.execute(
                "UPDATE briefing_requests SET state=? WHERE state IN (?,?,?,?,?)",
                ("recipient_changed" if reason == "recipient_changed" else "cancelled", *ACTIVE),
            )
            db.execute(
                "UPDATE briefing_requests SET token_hash=NULL WHERE published_id IS NULL"
            )

        self.service.store.run(revoke)

    @staticmethod
    def token(sub, request_id):
        return hmac.new(sub.reply_key, ("briefing:" + request_id).encode(), hashlib.sha256).hexdigest()

    def credentials(self, db, correlation):
        sub = self.sub
        self.authorize(sub)
        row = db.execute(
            "SELECT * FROM briefing_requests WHERE id=?", (correlation.request_id,)
        ).fetchone()
        digest = hashlib.sha256(correlation.reply_token.encode()).hexdigest()
        if (
            correlation.device_id != self.device
            or not row
            or row["receiver"] != sub.id
            or not row["token_hash"]
            or not hmac.compare_digest(row["token_hash"], digest)
            or not hmac.compare_digest(self.token(sub, correlation.request_id), correlation.reply_token)
        ):
            raise ValueError("permission_denied")
        return row

    def acknowledge(self, correlation):
        def update(db):
            row = self.credentials(db, correlation)
            if row["expires"] <= time.time() or row["state"] not in (
                "sending",
                "retry",
                "delivered",
                "running",
            ):
                raise ValueError("cancelled")
            db.execute(
                "UPDATE briefing_requests SET state='running',started_at=coalesce(started_at,?) WHERE id=?",
                (time.time(), row["id"]),
            )

        self.service.store.run(update)
        return Response(request_id=correlation.request_id, state="running")

    def complete(self, db, correlation, published_id, already_published):
        row = self.credentials(db, correlation)
        if row["published_id"] == published_id:
            return
        if (
            already_published
            or row["published_id"]
            or row["state"]
            in (
                "cancelled",
                "recipient_changed",
            )
        ):
            raise ValueError("conflict")
        state = "late" if row["expires"] <= time.time() else "published"
        db.execute(
            "UPDATE briefing_requests SET state=?,published_id=?,notify=1 WHERE id=?",
            (state, published_id, row["id"]),
        )

    def prepare(self, sub):
        now = time.time()

        def claim(db):
            expire_requests(db, now)
            row = db.execute(
                """SELECT * FROM briefing_requests WHERE state IN ('waiting','sending','retry')
                                AND retry_at<=?""",
                (now,),
            ).fetchone()
            if not row or not sub:
                return
            self.authorize(sub)
            key = row["id"]
            token = self.token(sub, key)
            digest = hashlib.sha256(token.encode()).hexdigest()
            if row["receiver"] and (
                sub.id != row["receiver"] or digest != row["token_hash"]
            ):
                db.execute(
                    "UPDATE briefing_requests SET state='recipient_changed' WHERE id=?",
                    (key,),
                )
                return
            if row["attempts"] >= row["max_attempts"]:
                db.execute(
                    "UPDATE briefing_requests SET state='failed' WHERE id=?", (key,)
                )
                return
            db.execute(
                """UPDATE briefing_requests SET state='sending',attempts=attempts+1,
                       receiver=?,token_hash=?,retry_at=? WHERE id=?""",
                (sub.id, digest, now + 5, key),
            )
            return {
                "eventId": key,
                "name": BRIEFING,
                "timestamp": timestamp(row["created"]),
                "cursor": None,
                "data": {
                    "request_id": key,
                    "device_id": self.device,
                    "reply_token": token,
                    "expires_at": timestamp(row["expires"]),
                },
            }

        return self.service.store.run(claim)

    async def tick(self):
        try:
            self.reconcile()
            self.authorize(self.sub)
            sub = self.sub
        except ValueError:
            sub = None
        event = await asyncio.to_thread(self.prepare, sub)
        if not event:
            return
        rid = event["eventId"]

        def permitted():
            if self.family_active:
                raise ValueError("cancelled")
            self.authorize(sub)
            # An ACK or publication can arrive during the retry's TLS handshake.
            if not self.service.store.run(lambda db: db.execute(
                "SELECT 1 FROM briefing_requests WHERE id=? AND state='sending'", (rid,)
            ).fetchone()):
                raise ValueError("cancelled")
            if (
                time.time()
                >= datetime.fromisoformat(event["data"]["expires_at"]).timestamp()
            ):
                raise ValueError("timeout")

        try:
            status, _ = await asyncio.to_thread(self.send_event, sub, event, rid, permitted)
            self.trace("delivery.http_status", str(status))
            self.delivery_phase(sub, "registered" if 200 <= status < 300 else "external_error")
        except (OSError, HTTPException):
            self.trace("delivery.connection_error")
            self.delivery_phase(sub, "delivery_error")
            status = 503
        except ValueError:
            status = 403

        def finish(db):
            if 200 <= status < 300:
                state = "delivered"
            elif status in (408, 429) or status >= 500:
                state = "retry"
            else:
                state = "failed"
            db.execute(
                """UPDATE briefing_requests SET state=CASE WHEN ?='retry' AND attempts>=max_attempts
                        THEN 'failed' ELSE ? END, retry_at=? WHERE id=? AND state='sending'""",
                (state, state, time.time() + 3, rid),
            )

        await asyncio.to_thread(self.service.store.run, finish)

    async def run(self, enabled, stopping=None):
        while stopping is None or not stopping.is_set():
            self.wake.clear()
            try:
                if enabled() and not self.family_active and not self.transport_paused:
                    if not self.boot_checked:
                        await asyncio.to_thread(self.request)
                        self.boot_checked = True
                    await self.tick()
            except (ValueError, OSError, pysqlite3.Error) as exc:
                logging.getLogger(__name__).warning(
                    "Briefing generation unavailable (%s)", type(exc).__name__
                )
            if stopping is not None and stopping.is_set():
                break
            try:
                await asyncio.wait_for(self.wake.wait(), 2)
            except TimeoutError:
                pass
