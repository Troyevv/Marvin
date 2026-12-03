"""One durable, correlated briefing generation per device; webhook delivery only."""

import asyncio
import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime
from http.client import HTTPException
from uuid import uuid4

import pysqlite3
from pydantic import Field
from typing import Annotated

from .contracts import Contract, Key
from .events import EventSubscription, Response
from .service import RETENTION, get, prefs

BRIEFING = "marvin.briefing.requested"
BRIEFING_EVENT = {
    "name": BRIEFING,
    "description": "Marvin requests a new Daily Briefing. Publish it with the supplied correlation.",
    "delivery": ["webhook"],
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "payloadSchema": {
        "type": "object",
        "properties": {
            k: {"type": "string"}
            for k in ("request_id", "device_id", "reply_token", "expires_at")
        },
        "required": ["request_id", "device_id", "reply_token", "expires_at"],
        "additionalProperties": False,
    },
}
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
    def __init__(self, service, check, sender=None):
        super().__init__(service, check, BRIEFING, sender)
        self.wake = asyncio.Event()
        self.boot_checked = False

    def request(self, manual=False):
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
                if db.execute("""SELECT 1 FROM (SELECT report FROM briefings ORDER BY generated DESC,id DESC LIMIT 1)
                                 WHERE julianday(json_extract(report,'$.valid_until'))>julianday('now')""").fetchone():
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
            row = db.execute("""SELECT id,created,expires,state,attempts,max_attempts,published_id FROM
                                briefing_requests ORDER BY created DESC LIMIT 1""").fetchone()
            return dict(row) if row else {}

        return self.service.store.run(read)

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

    def reset(self, *, forget=True):
        super().reset(forget=forget)
        if not forget:
            return

        def revoke(db):
            db.execute(
                "UPDATE briefing_requests SET state='cancelled' WHERE state IN (?,?,?,?,?)",
                ACTIVE,
            )
            db.execute(
                "UPDATE briefing_requests SET token_hash=NULL WHERE published_id IS NULL"
            )

        self.service.store.run(revoke)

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
                "UPDATE briefing_requests SET state='running' WHERE id=?", (row["id"],)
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
            token = hmac.new(
                sub.correlation_key or sub.key,
                ("briefing:" + key).encode(),
                hashlib.sha256,
            ).hexdigest()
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
            self.resume_briefing_consent()
            self.authorize(self.sub)
            sub = self.sub
        except ValueError:
            if self.candidate_epoch is not None:
                try:
                    self.check("dot_events", self.candidate_epoch)
                except ValueError:
                    self.reset()
            sub = None
        event = await asyncio.to_thread(self.prepare, sub)
        if not event:
            return
        rid = event["eventId"]

        def permitted():
            self.authorize(sub)
            if (
                time.time()
                >= datetime.fromisoformat(event["data"]["expires_at"]).timestamp()
            ):
                raise ValueError("timeout")

        try:
            status, _ = await asyncio.to_thread(self.sender, sub, event, rid, permitted)
            self.trace("delivery.http_status", str(status))
            self.phase = "registered" if 200 <= status < 300 else "external_error"
        except (OSError, HTTPException):
            self.trace("delivery.connection_error")
            self.phase = "delivery_error"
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
                if enabled():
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
