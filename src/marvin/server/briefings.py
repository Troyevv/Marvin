"""Server-owned family channel. Never forwards, copies or replaces a Desktop lease."""
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from http.client import HTTPException
import re
import time
from uuid import uuid4

from marvin.core.event_schema import BRIEFING
from marvin.core.link import encode
from marvin.core.receiver import EventSubscription

from . import editions, household
from .profile_context import context

MOSCOW = timezone(timedelta(hours=3))
ACTIVE = {"waiting", "retry", "delivered", "running"}


def local(at):
    return datetime.fromtimestamp(at, MOSCOW)


class Briefings(EventSubscription):
    permission = "server_read"
    is_test_profile = staticmethod(lambda path: False)

    def __init__(self, watch):
        self.watch = watch
        self.devices = watch.devices
        self.store = watch.store
        self.file_type = watch.file_type
        self.read_setting = watch.read_setting
        self.write_setting = watch.write_setting
        super().__init__(watch, watch.require, BRIEFING, authority=watch.authority_id,
                         generation=watch.registry.access.generation)
        self.permanent = lambda _: watch.enabled()
        self.transport = "server:"

    @property
    def profiles(self):
        return self.watch.state.setdefault("briefings", {})

    def configure(self, profile, hour):
        self.watch.require(self.permission)
        if profile not in self.store.run(household.read).profiles:
            raise ValueError("invalid_argument")
        if hour is None:
            self.profiles.pop(profile, None)
            self.store.run(editions.withdraw, profile)
        else:
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", hour, flags=re.ASCII):
                raise ValueError("invalid_argument")
            item = self.profiles.setdefault(profile, dict(key=uuid4().hex, seen={}, day="", manual=False))
            item["hour"] = hour
        self.watch.save()
        self.watch.wake.set()

    def cancel_pending(self, reason):
        super().cancel_pending(reason)
        for item in self.profiles.values():
            task = item.get("task")
            if task and task["state"] in ACTIVE:
                task["state"] = "cancelled"
        self.watch.save()

    def selected(self, profile):
        return self.watch.enabled() and profile in self.profiles

    def taken(self, profile):
        return self.selected(profile) and self.profiles[profile].get("active", False)

    def policy(self, profile):
        if self.watch.enabled() and profile in self.profiles and not self.watch.policy["paused"]:
            return self.profiles[profile]["key"]

    def state(self, profile):
        if not self.policy(profile):
            return None
        self.reconcile()
        item = self.profiles[profile]
        if self.sub and not item.get("active"):
            item["active"] = True
            self.watch.save()
        task = item.get("task")
        if task and task["state"] in ACTIVE and task["expires"] <= time.time():
            task["state"] = "expired"
            self.watch.save()
        return dict(state=task["state"] if task else "idle", subscribed=bool(self.sub),
                    **({k: task[k] for k in ("id", "created", "expires", "attempts")} if task else {}),
                    hour=item["hour"], manual=item["manual"])

    def request(self, profile, *, device=None, nonce=None, automatic=False):
        status = self.state(profile)
        if not status or not status["subscribed"]:
            return
        now = time.time()
        item = self.profiles[profile]
        day = local(now).date().isoformat()
        if automatic and (item["day"] >= day or item["manual"] or not self.sub
                          or local(now).strftime("%H:%M") < item["hour"]):
            return
        if device:
            if item["seen"].get(device) == nonce:
                return
            item["seen"][device] = nonce
        if status["state"] in ACTIVE:
            if device:
                self.watch.save()
            return
        family = self.store.run(household.read)
        if profile not in family.profiles:
            return
        saved = self.store.run(editions.cached, profile)
        if automatic and saved and local(saved["edition"]["generated"]).date().isoformat() >= day:
            item["day"] = day
            self.watch.save()
            return
        item["day"] = day
        item["task"] = dict(id=uuid4().hex, generation=family.generation, state="waiting",
                            created=now, expires=now + 900, due=now, attempts=0)
        self.watch.save()
        if not automatic:
            self.watch.wake.set()

    def token(self, profile, task):
        return hmac.new(self.sub.reply_key, encode([BRIEFING, self.device, profile, task["id"],
                                                  self.profiles[profile]["key"]]), sha256).hexdigest()

    def lookup(self, corr):
        profile = corr.profile_id
        status = self.state(profile)
        self.authorize(self.sub)
        task = self.profiles.get(profile, {}).get("task")
        if (not status or not task or not task["attempts"] or corr.device_id != self.device
                or task["id"] != corr.request_id or not hmac.compare_digest(self.token(profile, task), corr.reply_token)):
            raise ValueError("permission_denied")
        family = self.store.run(household.read)
        if (task["generation"] != family.generation or time.time() >= task["expires"]
                or task["state"] not in ACTIVE | {"published"}):
            raise ValueError("stale_target")
        return family, task

    def handle(self, query):
        corr = query.correlation
        profile = corr.profile_id
        family, task = self.lookup(corr)
        now = time.time()
        cards = getattr(query, "cards", None)
        if cards:
            payload = [c.model_dump(mode="json", exclude_none=True) for c in cards]
            digest = sha256(encode(payload)).hexdigest()
            current = self.store.run(editions.cached, profile)
            # Receipt is stored with the edition, even across a crash before watch.save().
            if current and current.get("receipt", {}).get("id") == task["id"]:
                if current["receipt"]["digest"] != digest:
                    raise ValueError("conflict")
                if task["state"] != "published":
                    task.update(state="published", received=current["edition"]["generated"])
                    self.watch.save()
                return dict(status="accepted", briefing_id=task["id"], profile_id=profile)
        if task["state"] == "published":
            raise ValueError("stale_target")
        info, sources, scope = context(self.devices, family, profile, now)
        if not cards:
            task.update(state="running", scope=scope)
            self.watch.save()
            return dict(context=info)
        if task.get("scope") != scope:
            raise ValueError("stale_target")
        names = {c.category for c in cards}
        if (len(names) != len(cards) or not names <= set(info["allowed"])
                or not ({"devices", "server"} & set(info["allowed"])) <= names
                or any(c.observed is not None and c.observed > now + 10 for c in cards)):
            raise ValueError("invalid_argument")
        data = dict(briefing_id=task["id"], generated=now, valid_until=now+86400, cards=payload)
        self.store.run(editions.publish, profile, data, sources, self.profiles[profile]["key"],
                       dict(id=task["id"], digest=digest))
        task.update(state="published", received=now)
        self.watch.save()
        return dict(status="accepted", briefing_id=task["id"], profile_id=profile)

    async def tick(self):
        if not self.watch.enabled() or self.watch.policy["paused"]:
            return
        family = self.store.run(household.read)
        for profile in list(self.profiles):
            if profile not in family.profiles:
                self.profiles.pop(profile)
                self.store.run(editions.withdraw, profile)
                self.watch.save()
                continue
            self.request(profile, automatic=True)
        now = time.time()
        ready = [(task["due"], profile, task) for profile, item in self.profiles.items()
                 if (task := item.get("task")) and task["state"] in {"waiting", "retry"}
                 and task["due"] <= now < task["expires"]]
        if not self.sub or not ready:
            return
        _, profile, task = min(ready, key=lambda entry: entry[0])
        if task["generation"] != family.generation:
            task["state"] = "cancelled"
            self.watch.save()
            return
        if len(ready) > 1:
            self.watch.wake.set()
        sub = self.sub
        event = task["id"]
        task.update(attempts=task["attempts"] + 1, state="retry", due=now+min(300, 60 * 2**min(3,task["attempts"])))
        self.watch.save()
        data = dict(request_id=event, device_id=self.device, profile_id=profile,
                    profile_name=family.profiles[profile], reply_token=self.token(profile, task),
                    expires_at=local(task["expires"]).isoformat())
        body = dict(name=self.name, eventId=event, timestamp=local(task["created"]).isoformat(),
                    cursor=None, data=data)

        def check():
            self.authorize(sub)
            if (self.watch.policy["paused"] or task["state"] != "retry" or time.time() >= task["expires"]
                    or self.profiles.get(profile, {}).get("task") is not task
                    or self.store.run(household.read).generation != task["generation"]):
                raise ValueError("permission_denied")

        try:
            code, _ = await asyncio.to_thread(self.sender, sub, body, event, check)
        except (OSError, ValueError, HTTPException):
            return
        if 200 <= code < 300 and task["state"] == "retry":
            task["state"] = "delivered"
            self.watch.save()
