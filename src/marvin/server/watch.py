"""One owner-controlled, server-local significant-event channel."""

import asyncio
from datetime import UTC, datetime
import hashlib
import hmac
from http.client import HTTPException
import json
import logging
import time
from uuid import UUID, uuid4

from marvin.core.event_schema import EnvelopeData, SIGNIFICANT_NAME
from marvin.core.receiver import EventSubscription
from marvin.core.server_watch import Facts, Incident, Reading, ServerWatch
from marvin.core.storage import audit
from marvin.core.subscription import SubscriptionFile
from . import measurements, editions, personal_findings
from .briefings import Briefings
from .watch_sources import ACTIVE, collect, observe, quiet, signals


class PrivateLease(SubscriptionFile):
    """Core's private Linux profile, atomic files with mode 0600, outside SQLite."""
    @staticmethod
    def encode(data):
        return json.dumps(data).encode()

    decode = staticmethod(json.loads)


def initial():
    return dict(policy=None, facts=None, events=[], episodes={}, budget=[], planned={})


def stamp(at):
    return datetime.fromtimestamp(at, UTC)


class Watch(EventSubscription):
    permission = "server_read"
    file_type = PrivateLease
    is_test_profile = staticmethod(lambda path: False)

    def __init__(self, devices):
        self.devices = devices
        self.store = devices.store
        self.registry = devices.app.core.registry
        self.state = self.store.run(self.read_setting, "state", initial())
        self.wake = asyncio.Event()
        super().__init__(self, self.require, SIGNIFICANT_NAME,
                         authority=self.authority_id, generation=self.registry.access.generation)
        self.permanent = lambda _: self.enabled()
        self.transport = "server:"
        self.briefings = Briefings(self)

    @property
    def policy(self):
        return self.state["policy"]

    def read_setting(self, db, name, default=None):
        if name == "device":
            return UUID(self.devices.server).hex
        row = db.execute("SELECT value FROM local_preferences WHERE name=?", ("server.dot." + name,)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def write_setting(db, name, value):
        if name != "device":
            db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)",
                       ("server.dot." + name, json.dumps(value, separators=(",", ":"))))

    def save(self):
        self.store.run(self.write_setting, "state", self.state)

    def record(self, action, key):
        self.store.run(audit, "dot." + action, key)

    def bind(self):
        self.registry.check(self.permission)
        access = self.registry.access
        if not access.permanent[self.permission].value:
            raise ValueError("permission_denied")
        return access.grant_identity(self.permission)

    def require(self, grant, epoch=None):
        self.registry.check(grant, epoch)
        if not self.policy or self.policy["grant"] != self.bind():
            raise ValueError("permission_denied")

    def enabled(self):
        try:
            self.require(self.permission)
            return True
        except (ValueError, OSError):
            return False

    def authority_id(self, grant):
        self.require(grant)
        return self.policy["generation"]

    def configure(self, selection=None):
        policy = dict(selection, generation=uuid4().hex, grant=self.bind(), paused=False) if selection else None
        self.briefings.reset()
        for profile in self.briefings.profiles:
            self.store.run(editions.withdraw, profile)
        self.reset()
        self.store.run(measurements.discard, self.devices.server)
        self.state = dict(initial(), policy=policy, budget=self.state["budget"])
        self.save()
        self.record("enabled" if policy else "disabled", self.device)
        self.wake.set()

    def cancel_pending(self, reason):
        super().cancel_pending(reason)
        for event in [*self.state["events"], *personal_findings.events(self)]:
            if event["phase"] in ACTIVE:
                event["phase"] = "cancelled"
        self.save()

    def pause(self, value):
        self.require(self.permission)
        self.policy["paused"] = value
        self.state.update(facts=None, episodes={})
        self.briefings.cancel_pending("maintenance")
        self.cancel_pending("maintenance")
        self.wake.set()

    def closed(self, device, revoked):
        if revoked:
            personal_findings.forget(self, device)
        if revoked and self.policy and device in self.policy["share"]:
            self.policy["share"].pop(device)
            self.save()
        if self.policy and device in self.policy["devices"]:
            if revoked:
                self.policy["devices"].pop(device)
            self.state["planned"][device] = True
            self.state["episodes"].pop(device, None)
            for ev in self.state["events"]:
                if ev["target"] == device and ev["phase"] in ACTIVE:
                    ev["phase"] = "resolved"
            self.save()
            self.wake.set()

    @staticmethod
    def incident(event):
        return Incident.model_validate({k: event[k] for k in Incident.model_fields if k in event})

    def summary(self):
        self.reconcile()
        now = time.time()
        return ServerWatch(generation=self.policy["generation"], paused=self.policy["paused"],
                           subscribed=self.sub is not None, facts=self.state["facts"],
                           remaining=8 - sum(now - at < 86400 for at in self.state["budget"]),
                           quiet=quiet(now, self.policy["zone"]),
                           findings=[dict(incident=self.incident(e), **e["report"], received=e["received"])
                                     for e in reversed(self.state["events"]) if e.get("report")][:8],
                           history=[self.incident(e) for e in self.state["events"][:-9:-1]])

    def share(self, row):
        if self.enabled() and self.policy["share"].get(row.device_id) == row.digest:
            return self.summary().model_dump(mode="json")
        return None

    def token(self, event_id):
        return hmac.new(self.sub.reply_key, (self.device + event_id).encode(), hashlib.sha256).hexdigest()

    def pending(self, now):
        if not self.sub or quiet(now, self.policy["zone"]):
            return None
        stamps = self.state["budget"]
        confirmed = {k for _, k, bad in signals(Facts.model_validate(self.state["facts"])) if bad}
        for ev in [*self.state["events"], *personal_findings.events(self)]:
            if ev["phase"] not in {"queued", "retry"} or not ev.get("due", 0) <= now < ev["deliver_by"]:
                continue
            if "profile" not in ev and ev["target"] not in confirmed:
                continue
            if not ev["attempts"]:
                if len(stamps) >= 8 or stamps and now - stamps[-1] < 300:
                    continue
                stamps.append(now)
                ev["first_attempt_at"] = now
            ev.update(phase="retry", attempts=ev["attempts"] + 1, due=now + min(600, 60 * 2 ** min(4, ev["attempts"])))
            self.save()
            return ev

    async def deliver(self, ev):
        sub = self.sub
        data = EnvelopeData(schema_version=1, device_id=self.device, provider="server",
                            event_id=ev["id"], reply_token=self.token(ev["id"]),
                            kind="server." + ev["group"], category="system", priority="important",
                            transition="entered", observed_at=stamp(ev["observed"]), expires_at=stamp(ev["expires"]),
                            deliver_by=stamp(ev["deliver_by"]), reply_by=stamp(ev["expires"]))
        body = dict(name=self.name, eventId=ev["id"], timestamp=data.observed_at.isoformat(),
                    cursor=None, data=data.model_dump(mode="json"))

        def check():
            self.authorize(sub)
            if "profile" in ev and not any(ev is current for current in personal_findings.events(self)):
                raise ValueError("permission_denied")
            if self.policy["paused"] or ev["phase"] != "retry" or time.time() >= ev["deliver_by"]:
                raise ValueError("permission_denied")

        try:
            status, _ = await asyncio.to_thread(self.sender, sub, body, ev["id"], check)
        except (OSError, ValueError, HTTPException):
            return
        if 200 <= status < 300 and ev["phase"] in {"retry", "investigating", "reported"}:
            ev["delivered_at"] = time.time()
            if ev["phase"] == "retry":
                ev["phase"] = "delivered"
            self.save()

    async def tick(self):
        if not self.enabled():
            return
        self.reconcile()
        policy = self.policy
        if policy["paused"]:
            return
        facts = await asyncio.to_thread(collect, self.devices.app.core, policy)
        if self.policy is not policy or policy["paused"] or not self.enabled():
            return
        if policy["devices"]:
            roster = {r["device_id"]: r for r in self.devices.roster()}
            for row in self.devices.clients() if roster else ():
                key = row.device_id
                if key not in roster or policy["devices"].get(key) != row.digest:
                    continue
                if roster[key]["online"]:
                    self.state["planned"].pop(key, None)
                    state = "online"
                else:
                    state = "planned" if key in self.state["planned"] else "offline"
                facts.readings.append(Reading(target=key, state=state))
        self.store.run(measurements.from_server, self.devices.server, policy, facts)
        observe(self.state, facts)
        personal_findings.observe(self, facts.observed)
        self.save()
        event = self.pending(time.time())
        if event:
            await self.deliver(event)

    async def run(self):
        while True:
            self.wake.clear()
            try:
                self.store.run(measurements.expire)
                personal_findings.expire(self, time.time())
                await self.tick()
            except Exception as exc:
                logging.getLogger(__name__).warning("Server observation unavailable (%s)", type(exc).__name__)
            try:
                await self.briefings.tick()
            except Exception as exc:
                logging.getLogger(__name__).warning("Family briefing unavailable (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), 45)
            except TimeoutError:
                pass
