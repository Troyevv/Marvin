"""One explicit pass over visible collections, executed by the steam_sync provider."""

import asyncio
import json
import time
from collections import Counter

from marvin.core.jobs import ProviderDeferred

from . import read, sync


def games(db, c):
    """First the last played games and newest wishes, independent of UI filters/pages."""

    def ordered(source, field):
        if not read.visible(read.source_status(db, c, source, time.time())):
            return []
        items = sync.members(db, c, source)
        return sorted(items, key=lambda a: (-(json.loads(items[a]["body"]).get(field) or 0), a))

    owned = ordered("library", "last")
    wishes = ordered("wishlist", "added") if c.profile.store else []
    installed = set()
    if c.profile.activity and read.source_status(db, c, "activity", time.time()).state == "fresh":
        installed = set(sync.members(db, c, "installed"))
    keys = dict.fromkeys([a for a in owned if a in installed] + owned[:4] + wishes + owned)
    library = set(owned)
    return [(app, app in library) for app in keys]


def eligible(db, c, source, app):
    if not app:
        return True
    for collection in ("library", "wishlist") if source == "store" else ("library",):
        if (
            read.visible(read.source_status(db, c, collection, time.time()))
            and db.execute(
                "SELECT 1 FROM membership WHERE scope=? AND source=? AND app=?",
                (c.scope, collection, app),
            ).fetchone()
        ):
            return True
    return False


def pending(db, c):
    """Skip warm items in one snapshot. Admission rechecks every outbound request."""
    now = time.time()
    fresh = {
        (source, app)
        for source, app, region in db.execute(
            "SELECT source,app,region FROM sync WHERE scope=? AND state='fresh' AND due>?",
            (c.scope, now),
        )
        if region == c.profile.region
    }
    empty = {
        r[0]
        for r in db.execute(
            "SELECT app FROM achievement WHERE scope=? AND source='schema' AND body='{}'", (c.scope,)
        )
    }
    items = games(db, c)
    store = [a for a, _ in items if c.profile.store and ("store", a) not in fresh]
    achievements = [
        a
        for a, owned in items
        if owned and (("schema", a) not in fresh or (a not in empty and ("progress", a) not in fresh))
    ]
    return len(items), store, achievements


async def bounded(items, run, pace):
    """Take a second slot only if the previous item outlives the host's start interval."""
    active = set()
    try:
        for item in items:
            active.add(asyncio.create_task(run(item)))
            done, active = await asyncio.wait(
                active,
                timeout=pace.interval if len(active) == 1 else None,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in done:
                task.result()
        if active:
            await asyncio.gather(*active)
    finally:
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)


class Population:
    """Two bounded work lists in one cancellable Runtime job. Only Store owns facts."""

    def __init__(self, identifier):
        self.identifier = identifier
        self.total = None
        self.library_ready = False
        self.store = {}
        self.achievements = {}
        self.failed = set()
        self.skipped = set()
        self.issues = Counter()
        self.blocked = {}
        self.reasons = {}
        self.resume_at = 0

    def report(self):
        remaining = self.store.keys() | self.achievements.keys()
        failed = self.failed - remaining
        return dict(
            total=self.total,
            library_ready=self.library_ready,
            processed=self.total - len(remaining) if self.total is not None else 0,
            remaining=len(remaining) if self.total is not None else None,
            failed=len(failed),
            deferred=len(self.skipped - remaining - failed),
            issues=dict(self.issues),
            reasons=dict(self.reasons),
            store_remaining=len(self.store),
            achievements_remaining=len(self.achievements),
        )

    async def run(self, service, c):
        async def check(source, app=0):
            # Do not spend the entire batch repeatedly probing a blocked host or a rejected key.
            host = sync.HOST.get(source, "web")
            if self.blocked.get(host, 0) > time.time() or (
                source in sync.PRIVATE and self.blocked.get("key")
            ):
                cached = await asyncio.to_thread(service.store.run, sync.status, c, source, app)
                if cached and cached["state"] == "fresh" and cached["due"] > time.time():
                    return "ready"
                return "deferred"
            try:
                await service.request(c, source, app, manual=True, populate=True)
                return "ready"
            except ValueError as exc:
                if str(exc) != "source_unavailable":
                    raise
                row = await asyncio.to_thread(service.store.run, sync.status, c, source, app)
                reason = row["reason"] if row else None
                self.issues[source] += 1
                if row:
                    self.reasons[source] = dict(
                        state=row["state"],
                        reason=reason,
                        retry_at=sync.utc(row["due"]).isoformat()
                        if row["state"] != "invalid_credentials"
                        else None,
                    )
                if row and row["state"] == "invalid_credentials":
                    self.blocked["key"] = True
                if row and (row["state"] in ("offline", "rate_limited") or reason == "host_backoff"):
                    self.blocked[host] = row["due"]
                return "deferred" if reason == "host_backoff" else "failed"

        if self.total is None:

            early = set()
            wishes_ready = False

            async def membership(name):
                nonlocal wishes_ready
                result = await check(name)
                if result == "deferred":
                    self.issues[name] = max(1, self.issues[name])
                if name == "wishlist":
                    wishes_ready = True
                    return
                self.library_ready = result == "ready"
                if not (self.library_ready and c.profile.store and c.profile.wishlist) or wishes_ready:
                    return
                # A slow wishlist must not prevent painting confirmed library cards.
                # Only request owned games. The normal admission check still enforces TTL.
                def first_cards(db):
                    if read.source_status(db, c, "wishlist", time.time()).state == "fresh":
                        return []
                    return [app for app, member in games(db, c) if member]

                owned = await asyncio.to_thread(service.store.run, first_cards)
                while owned and not wishes_ready:
                    app = next((a for a in service.visible_apps if a in owned), owned[0])
                    owned.remove(app)
                    early.add(app)
                    outcome = await check("store", app)
                    if outcome == "failed":
                        self.failed.add(app)
                    elif outcome == "deferred":
                        self.skipped.add(app)

            async with asyncio.TaskGroup() as group:
                for name in ("library", "wishlist"):
                    if getattr(c.profile, name):
                        group.create_task(membership(name))
            self.total, store, achievements = await asyncio.to_thread(service.store.run, pending, c)
            self.store = dict.fromkeys(a for a in store if a not in early)
            self.achievements = dict.fromkeys(achievements)

        # A fixed number of games couples fast Store replies to the slowest pair
        # of achievement calls (and vice versa). Share time, not item counts.
        deadline = time.monotonic() + 4

        async def lane(queue, source):
            async def enrich(app):
                service.current(c)
                result = await check(source, app)
                if source == "schema" and result == "ready":
                    has_achievements = await asyncio.to_thread(
                        service.store.run,
                        lambda db: db.execute(
                            "SELECT 1 FROM achievement WHERE scope=? AND app=? AND source='schema' AND body<>'{}'",
                            (c.scope, app),
                        ).fetchone(),
                    )
                    if has_achievements:
                        result = await check("progress", app)
                if result == "failed":
                    self.failed.add(app)
                elif result == "deferred":
                    self.skipped.add(app)
                del queue[app]

            # Choose only members of this approved pass, rechecking viewport before each start.
            def candidates():
                sent = set()
                while len(sent) < 20 and (not sent or time.monotonic() < deadline):
                    app = next((a for a in service.visible_apps if a in queue and a not in sent), None)
                    if app is None:
                        app = next((a for a in queue if a not in sent), None)
                    if app is None:
                        break
                    sent.add(app)
                    yield app

            await bounded(candidates(), enrich, service.pace[sync.HOST.get(source, "web")])

        # A Store reply already contains the price. Never request it twice.
        # Share the provider slot, cancel both lanes before yielding it on failure.
        jobs = [
            asyncio.create_task(lane(self.store, "store")),
            asyncio.create_task(lane(self.achievements, "schema")),
        ]
        try:
            await asyncio.gather(*jobs)
        finally:
            for task in jobs:
                task.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
        service.current(c)
        if self.store or self.achievements:
            # Leave the shared provider lane available to other modules between slices.
            self.resume_at = time.monotonic() + 0.1
            asyncio.get_running_loop().call_later(0.11, service.jobs.wake.set)
            raise ProviderDeferred()
        return self.report()
