"""MCP Events prototype for one explicitly approved receiver on this profile."""

import asyncio
import hmac
import http.client
import json
import logging
import secrets
import socket
import ssl
import time
from datetime import UTC, datetime
from uuid import uuid4

from marvin.core.event_schema import REQUEST as DEFINITION, REQUEST_NAME as NAME
from marvin.pr_testing.isolation import is_test_profile

from marvin.core.receiver import EventSubscription as Receiver, Subscription, post
from .contracts import Contract, Key
from .service import get, prefs, put
from .subscription import SubscriptionFile


class Response(Contract):
    request_id: Key
    state: str


class EventSubscription(Receiver):
    logger = logging.getLogger(__name__)
    file_type = SubscriptionFile
    is_test_profile = staticmethod(is_test_profile)
    read_setting = staticmethod(get)
    write_setting = staticmethod(put)


class Requests(EventSubscription):
    event_table = "requests"

    def __init__(self, service, check, sender=None, *, authority, generation):
        super().__init__(service, check, NAME, sender, authority=authority, generation=generation)
        from .generation import BriefingRequests
        self.briefings = BriefingRequests(service, check, sender, authority=authority, generation=generation)
        from .proactive import SignificantEvents
        self.proactive = SignificantEvents(service, check, sender, authority=authority, generation=generation)
        self.game = None
        self.game_times = []
        # In-flight questions are never resent on a new runtime session.
        def startup(db):
            db.execute(
                """UPDATE requests SET notice='popup',state=CASE WHEN expires<=? THEN 'expired' ELSE 'interrupted' END
                       WHERE state IN ('pending','sent','running')""",
                (time.time(),),
            )

        service.store.run(startup)

    async def rpc(self, method, params, *, check_transport=None):
        from .generation import BRIEFING, BRIEFING_EVENT
        if method == "events/list":
            result = {"events": []}
            if self.isolated:
                return result
            try:
                self.check("dot_events")
            except ValueError:
                pass
            else:
                result["events"].extend([DEFINITION, BRIEFING_EVENT])
            try:
                self.check("dot_proactive")
            except ValueError:
                if not result["events"]:
                    raise
            else:
                from .proactive import DEFINITION as significant
                result["events"].append(significant)
            names = {definition["name"] for definition in result["events"]}
            for channel in (self, self.briefings, self.proactive):
                if channel.name in names:
                    channel.trace("catalog.returned")
            return result
        if params.get("name") == self.proactive.name:
            return await self.proactive.rpc(method, params, check_transport=check_transport)
        if params.get("name") == BRIEFING:
            return await self.briefings.rpc(method, params, check_transport=check_transport)
        return await super().rpc(method, params, check_transport=check_transport)

    async def submit(self, question, *, parent_event_id=None, initiative_setup=False, game=None):
        if self.isolated:
            raise ValueError("source_unavailable")
        if not isinstance(question,str) or not 0 < len(question.strip()) <= 500:
            raise ValueError("invalid_argument")
        self.reconcile()
        sub = self.sub
        if not sub:
            raise ValueError("source_unavailable")
        self.authorize(sub)
        key, token = uuid4().hex, secrets.token_urlsafe(32)
        created = time.time()

        self.game_times = [t for t in self.game_times if t > created - 60]

        def insert(db):
            self.authorize(sub)
            if initiative_setup:
                self.check("dot_proactive")
                self.check("dot_notify")
                existing = db.execute(
                    "SELECT id FROM requests WHERE id=? AND state IN ('pending','sent','running') AND expires>?",
                    (get(db, "initiative_setup_request", None), created),
                ).fetchone()
                if existing:
                    return existing["id"]
            if parent_event_id and not db.execute("SELECT 1 FROM significant_events WHERE id=? AND message_id IS NOT NULL",(parent_event_id,)).fetchone():
                raise ValueError("source_unavailable")
            db.execute(
                "DELETE FROM requests WHERE notice IS NULL AND created<?",
                (created - 86400,),
            )
            if (
                db.execute(
                    "SELECT count(*) FROM requests WHERE created>?", (created - 60,)
                ).fetchone()[0]
                + len(self.game_times) >= 3
            ):
                raise ValueError("busy")
            if game:
                # Assistant conversations and their request bodies are memory-only.
                game.require_available()
                self.game_times.append(created)
                return key
            db.execute(
                "INSERT INTO requests (id,device,created,expires,state,question,parent_event_id) VALUES (?,?,?,?,?,?,?)",
                (key, self.device, created, created + 120, "pending", question,parent_event_id),
            )

            if initiative_setup:
                put(db, "initiative_setup_request", key)
            return key

        saved = await asyncio.to_thread(self.service.store.run, insert)
        self.authorize(sub)
        if saved != key:
            return saved
        self.tokens = {k: v for k, v in self.tokens.items() if v[1] > created}
        if game:
            game.require_available()
            game.key = key
            self.game = game
        self.tokens[key] = (token, created + 120, sub)
        await asyncio.to_thread(self.service.record, "request.created", key)
        if game:
            game.require_available()
        task = asyncio.create_task(self.deliver(sub, key, question, token, created, parent_event_id, game))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)
        return key

    def state(self, key, value):
        def update(db):
            if value == "sent":
                db.execute(
                    "UPDATE requests SET state='sent' WHERE id=? AND state='pending'", (key,),
                )
            else:
                db.execute(
                    """UPDATE requests SET state=?, notice=CASE WHEN ?='failed' THEN 'popup' END
                       WHERE id=? AND (state='pending' OR (?='cancelled' AND state IN ('sent','running')))""",
                    (value, value, key, value),
                )

        self.service.store.run(update)
        if value == "failed":
            self.service.flush_request_results()

    async def deliver(self, sub, key, question, token, created, parent_event_id=None, game=None):
        def check():
            self.authorize(sub)
            if game:
                game.require_available()
            if key not in self.tokens or time.time() >= created + 120:
                raise ValueError("cancelled")

        def check_retry():
            check()
            # The reply token stays valid for idempotent receipts. A correlated
            # ACK or answer already proves receipt even when the HTTP response was lost.
            pending = self.service.store.run(lambda db: db.execute(
                "SELECT 1 FROM requests WHERE id=? AND state='pending'", (key,)
            ).fetchone())
            if not pending:
                raise ValueError("cancelled")

        event = {
            "eventId": key,
            "name": NAME,
            "timestamp": datetime.fromtimestamp(created, UTC).isoformat(),
            "cursor": None,
            "data": {
                "request_id": key,
                "device_id": self.device,
                "text": question,
                "reply_token": token,
            },
        }
        if parent_event_id is not None:
            event["data"]["parent_event_id"] = parent_event_id
        if game:
            event["data"].update(game_assistant=True, target=game.target.model_dump())
        for delay in ((0,) if game else (0, 1, 4)):
            await asyncio.sleep(delay)
            try:
                status, _ = await asyncio.to_thread(self.send_event, sub, event, key, check_retry if delay else check)
                self.trace("delivery.http_status", str(status))
                self.delivery_phase(sub, "registered" if 200 <= status < 300 else "external_error")
                if 200 <= status < 300:
                    if game:
                        game.webhook(True)
                    else:
                        await asyncio.to_thread(self.state, key, "sent")
                    await asyncio.to_thread(
                        self.service.record, "webhook.accepted", key
                    )
                    return
                if status not in (408, 429) and status < 500:
                    break
            except (OSError, http.client.HTTPException):
                self.delivery_phase(sub, "delivery_error")
                self.trace("delivery.connection_error")
                continue
            except ValueError:
                break
        if game:
            game.webhook(False)
        else:
            await asyncio.to_thread(self.state, key, "failed")

    def cancel(self, key):
        self.tokens.pop(key, None)
        if self.game and self.game.key == key:
            self.game = None
        else:
            self.state(key, "cancelled")
        self.service.record("request.cancel", key)

    def started(self, key, device, token):
        return self._receipt(key, device, token, None, None, starting=True)

    def complete(self, key, device, token, answer=None, rich=None, *, presentation=None):
        if not answer and not (rich and rich.blocks):
            raise ValueError("invalid_argument")
        return self._receipt(
            key, device, token, answer, rich.model_dump_json() if rich else None, presentation=presentation
        )

    def credential(self, key, device, token):
        sub = self.sub
        self.authorize(sub)
        credential = self.tokens.get(key)
        if (
            not credential
            or device != self.device
            or credential[1] <= time.time()
            or credential[2] is not sub
            or not hmac.compare_digest(credential[0], token)
        ):
            raise ValueError("permission_denied")

        return credential

    def _receipt(self, key, device, token, answer, rich, *, starting=False, presentation=None):
        credential = self.credential(key, device, token)
        sub = credential[2]
        game = self.game
        if game and game.key == key:
            game.require_available()
            if not starting:
                game.answer(answer, rich)
            return Response(request_id=key, state="running" if starting else "answered")

        def save(db):
            self.authorize(sub)
            if self.tokens.get(key) != credential:
                raise ValueError("cancelled")
            row = db.execute(
                "SELECT state,expires,answer,rich,presentation FROM requests WHERE id=? AND device=?",
                (key, device),
            ).fetchone()
            if (
                not row
                or row["expires"] <= time.time()
                or row["state"] not in ("pending", "sent", "running", "answered")
            ):
                raise ValueError("cancelled")
            if row["state"] == "answered":
                if not starting and (row["answer"] != answer or row["rich"] != rich):
                    raise ValueError("conflict")
                if presentation and row["presentation"] and json.loads(row["presentation"]) != presentation:
                    raise ValueError("conflict")
                return "answered", False
            state = "running" if starting else "answered"
            if row["state"] == state:
                return state, False
            if starting:
                db.execute(
                    "UPDATE requests SET state=?,started_at=? WHERE id=?",
                    (state, time.time(), key),
                )
            else:
                notice = "popup" if prefs(db).auto_show_answers else "history"
                db.execute(
                    """UPDATE requests SET state=?,answer=?,rich=?,answered_at=?,notice=?,presentation=? WHERE id=?""",
                    (state, answer, rich, time.time(), notice, json.dumps(presentation) if presentation else None, key),
                )
            return state, True

        state, changed = self.service.store.run(save)
        if state == "answered":
            self.service.flush_request_results()
        if changed:
            self.service.record("request." + state, key)
        return Response(request_id=key, state=state)

    def cancel_pending(self, reason):
        super().cancel_pending(reason)
        terminal = "lease_expired" if reason == "expired" else reason
        self.service.store.run(lambda db: db.execute(
            """UPDATE requests SET state=?,notice='history'
               WHERE state IN ('pending','sent','running')""", (terminal,)))

    def server_mode(self, connected, binding=""):
        """Park the direct consent and lease. Only the exact pairing may resume its own."""
        if self.isolated:
            return
        paused = connected and not binding
        if not connected or paused:
            self.briefings.family_mode(False)
        if paused:
            # Even offline, revocation must never select the parked direct lease.
            binding = self.transport or "offline"
        for channel in (self, self.briefings, self.proactive):
            if channel.transport == binding and channel.transport_paused == paused:
                continue
            channel.transport_paused = True
            channel.cancel_pending("module_disabled")
            channel.reset(forget=False)
            channel.transport = binding
            path = channel.direct_file
            channel.file.path = path.with_name(path.name + ".server-" + binding) if binding else path
            channel.load_consent()
            channel.parked = channel.saved_lease()
            channel.transport_paused = paused

    def suspend(self):
        for channel in (self, self.briefings, self.proactive):
            channel.cancel_pending("module_disabled")
            channel.reset(forget=False)

    async def close(self):
        self.proactive.reset(forget=False)
        self.briefings.reset(forget=False)
        self.reset(forget=False)
        if self.jobs:
            await asyncio.gather(*self.jobs, return_exceptions=True)
