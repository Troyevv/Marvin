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
        return sorted(
            items, key=lambda a: (-(json.loads(items[a]["body"]).get(field) or 0), a)
        )

    owned = ordered("library", "last")
    wishes = ordered("wishlist", "added") if c.profile.store else []
    keys = dict.fromkeys(owned[:4] + wishes + owned)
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


class Population:
    """Transient cursor for a single Runtime job. Facts and retry deadlines stay in Store."""

    def __init__(self, identifier):
        self.identifier = identifier
        self.items = None
        self.done = self.failed = self.skipped = 0
        self.issues = Counter()
        self.blocked = {}
        self.resume_at = 0

    def report(self):
        total = len(self.items) if self.items is not None else None
        return dict(
            total=total,
            processed=self.done,
            remaining=total - self.done if total is not None else None,
            failed=self.failed,
            deferred=self.skipped,
            issues=dict(self.issues),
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
                row = await asyncio.to_thread(
                    service.store.run, sync.status, c, source, app
                )
                reason = row["reason"] if row else None
                self.issues[source] += 1
                if row and row["state"] == "invalid_credentials":
                    self.blocked["key"] = True
                if row and (
                    row["state"] in ("offline", "rate_limited")
                    or reason == "host_backoff"
                ):
                    self.blocked[host] = row["due"]
                return "deferred" if reason == "host_backoff" else "failed"

        if self.items is None:
            for name in ("library", "wishlist"):
                if getattr(c.profile, name):
                    if await check(name) == "deferred":
                        self.issues[name] = max(1, self.issues[name])
            self.items = await asyncio.to_thread(service.store.run, games, c)
        for app, owned in self.items[self.done : self.done + 4]:
            service.current(c)
            results = []
            if c.profile.store:
                results.append(await check("store", app))
            if owned:
                schema = await check("schema", app)
                results.append(schema)
                if schema == "ready":
                    has_achievements = await asyncio.to_thread(
                        service.store.run,
                        lambda db: db.execute(
                            "SELECT 1 FROM achievement WHERE scope=? AND app=? AND source='schema' AND body<>'{}'",
                            (c.scope, app),
                        ).fetchone(),
                    )
                    if has_achievements:
                        results.append(await check("progress", app))
            self.done += 1
            self.failed += "failed" in results
            self.skipped += "deferred" in results and "failed" not in results
        service.current(c)
        if self.done < len(self.items):
            # Leave the shared provider lane available to other modules between slices.
            self.resume_at = time.monotonic() + 0.1
            asyncio.get_running_loop().call_later(0.11, service.jobs.wake.set)
            raise ProviderDeferred()
        return self.report()
