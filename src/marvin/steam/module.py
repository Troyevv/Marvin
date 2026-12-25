"""Runtime lifecycle, protected connection, background observation and private IPC."""

import asyncio
import hashlib
import json
import logging
import os
import time
from datetime import UTC, datetime
from uuid import uuid4
from weakref import WeakValueDictionary

import httpx

from marvin.core.jobs import ProviderDeferred
from marvin.core.link import profile_device
from marvin.core.modules import Module
from marvin.core.observations import Observation, drain_outbox
from marvin.core.storage import Outbox
from marvin.mcp.dependencies import before_publication
from marvin.pr_testing.isolation import is_test_profile

from . import activity, profile, read, sources, sync, tools
from .descriptor import ACTIVITY, DESCRIPTOR, GRANTS, KINDS, LIBRARY, NEWS, WISHLIST
from .populate import Population, eligible

LOG = logging.getLogger(__name__)


def build(context):
    return Steam(context)


class Steam(Module):
    def __init__(self, context):
        super().__init__(DESCRIPTOR, {})
        self.store = context.stores.get("steam")
        self.registry = context.registry
        self.access = context.registry.access
        self.core = context.stores.get("core")
        self.jobs = context.jobs
        self.connection = None
        self._local_session = None
        self.workers = []
        self.secret = os.urandom(32)
        self.pending_requests = WeakValueDictionary()
        self.network = {host: asyncio.Semaphore(2) for host in ("web", *sync.HOST.values())}
        self.admission = {host: asyncio.Lock() for host in self.network}
        self.dispatch = {host: asyncio.Lock() for host in self.network}
        self.requests = set()
        self.next_start = {}
        self.pace = {host: sync.Pace(host) for host in self.network}
        self.visible_apps = ()
        self.population = None
        self.pausing = None
        if self.jobs:
            self.jobs.register_handler("steam_sync", self.run_job, inspect=self.check_job, admit=self.admit)

    def admit(self, identifier, plan):
        if self.state != "running":
            return False
        batch = self.population
        return not batch or batch.identifier != identifier or time.monotonic() >= batch.resume_at

    def population_plan(self, c):
        # Legacy per-process nonces never match the resumable consent shown in the panel.
        return [[c.generation, "populate", "one-pass-v1"]]

    def register_tools(self, gateway):
        tools.register(gateway, self)

    async def start(self):
        if self.state == "running":
            return
        if not self.store or not self.core:
            raise ValueError("storage_unavailable")
        root = self.store.path.parent
        self.device = await asyncio.to_thread(profile_device, self.core, isolated=is_test_profile(root))
        self.connection = await asyncio.to_thread(profile.load, root)
        self.secret = os.urandom(32)
        self.pausing = None
        if self.jobs and self.connection:
            # One approval covers only the original freshness window, never a periodic refresh.
            since = datetime.fromtimestamp(time.time() - sync.PERIOD["store"], UTC).isoformat()
            await asyncio.to_thread(
                self.jobs.resume_provider, "steam_sync", self.population_plan(self.connection), since
            )
        await super().start()
        self.launch()
        if self.jobs:
            self.jobs.wake.set()

    def launch(self):
        if self.connection:
            # Each existing collector owns one source: a slow response cannot hold
            # the next price or Wishlist check behind unrelated HTTP.
            self.workers = [
                asyncio.create_task(self.collect(source))
                for source in ("wishlist", "store", "news", "library", "fx")
            ] + [asyncio.create_task(self.observe())]

    async def suspend(self):
        # Pausing locally ends pending delivery authority. Process shutdown instead preserves replay.
        c = self.connection
        await self.stop(preserve=False)
        if c:
            await asyncio.to_thread(
                profile.save, self.store.path.parent, c.model_copy(update={"generation": uuid4().hex})
            )
            await asyncio.to_thread(self.expire_local)

    def expire_local(self):
        self.core.run(
            lambda db: db.execute("""UPDATE messages SET delivery='expired'
                          WHERE delivery='queued' AND id LIKE 'local:steam:%'""")
        )

    async def stop(self, preserve=True):
        self.pausing = self.population_plan(self.connection) if preserve and self.connection else None
        self.connection = None
        await super().stop()
        await self.halt()

    async def halt(self):
        self._local_session = None
        for task in (*self.workers, *self.requests):
            task.cancel()
        await asyncio.gather(*self.workers, *self.requests, return_exceptions=True)
        self.workers = []
        self.population = None
        self.visible_apps = ()
        if self.jobs:
            await asyncio.to_thread(self.jobs.cancel_provider, "steam_sync", preserve=self.pausing)

    def current(self, c):
        if not c or self.state != "running" or self.connection is not c or not self.access.enabled("steam"):
            raise ValueError("permission_denied")

    def research_subject(self, app=None):
        """Personalized store research needs both current collections, even after dispatch."""
        c = self.connection
        self.current(c)
        if not (c.profile.store and c.profile.library and c.profile.wishlist):
            raise ValueError("permission_denied")
        grants = [self.access.grant_identity(k) for k in (LIBRARY, WISHLIST, "dot_discovery")]
        with self.store.reader() as db:
            db.row_factory = self.store.db.row_factory
            db.execute("BEGIN")
            now = time.time()
            for source in ("library", "wishlist"):
                if read.source_status(db, c, source, now).state != "fresh":
                    raise ValueError("source_unavailable")
            if app and db.execute(
                "SELECT 1 FROM membership WHERE scope=? AND app=? AND source IN ('library','wishlist')",
                (c.scope, app),
            ).fetchone():
                raise ValueError("stale_target")
        self.current(c)
        return c.generation + "." + hashlib.sha256(json.dumps(grants).encode()).hexdigest()

    def request_research(self, now):
        c = self.connection
        subject = self.research_subject()
        self.current(c)
        return self.publish_observation(Observation(
            schema_version=1, kind="steam.research_requested", subject_id=subject,
            source_event_id=uuid4().hex, position=int(now * 1000000), transition="point",
            observed_at=sync.utc(now), expires_at=sync.utc(now + 1800), historical=False,
            facts=dict(country=c.profile.country, task=(
                "Independently research Steam games. Check steam_list_library by playtime and recent play, "
                "steam_list_wishlist and permitted activity/news. Search public Steam Store pages using "
                "available web search. Compare candidates, verify the official app page. Never send private "
                "profile data to search. Recommend one unowned, unwished game only if compelling. Explain "
                "the match, a tradeoff and cite https://store.steampowered.com/app/<appid>/. Use "
                "marvin_show_message with initiative, rich_response and finding kind store_recommendation "
                "with integer app_id, title and summary. If no verified match, stay silent."
            )),
        ))

    def authorize_observation(self, kind, subject):
        c = self.connection
        self.current(c)
        if not subject.startswith(c.generation + "."):
            raise ValueError("permission_denied")
        grant = next(k.read_permission for k in KINDS if k.name == kind)
        self.access.require(grant)
        if kind == "steam.research_requested":
            if self.research_subject() != subject:
                raise ValueError("permission_denied")
            return
        if grant == WISHLIST:
            # Authorization may already hold Dot's inbox lock. Use a separate WAL reader.
            with self.store.reader() as db:
                row = db.execute(
                    "SELECT state,reason FROM sync WHERE scope=? AND source='wishlist'", (c.scope,)
                ).fetchone()
            if (
                not row
                or row[0] in ("privacy_limited", "invalid_credentials")
                or row[1] == "ambiguous_empty_response"
            ):
                raise ValueError("permission_denied")

    def grant(self, name):
        try:
            return self.access.grant_identity(name)
        except (ValueError, OSError):
            return None

    def briefing_access(self, *, details=False):
        """Bind free-form cards to the complete set of sources Dot could combine."""
        c = self.connection
        if not c or self.state != "running":
            return None
        self.current(c)
        grants = {grant.removeprefix("steam_").removesuffix("_read"): grant for grant in GRANTS}
        rights = {name: self.grant(grant) for name, grant in grants.items() if getattr(c.profile, name)}
        rights = {name: token for name, token in rights.items() if token}
        if not rights:
            return None
        facts = {}
        now = time.time()
        # Dot may hold its publication transaction. Never take the Steam writer lock.
        with self.store.reader() as db:
            db.row_factory = self.store.db.row_factory
            db.execute("BEGIN")
            for name in ("library", "wishlist"):
                if name not in rights:
                    continue
                status = read.source_status(db, c, name, now)
                if not read.visible(status):
                    if status.state in ("privacy_limited", "invalid_credentials") or status.reason == "ambiguous_empty_response":
                        del rights[name]
                    continue
                if details:
                    facts[name + "_count"] = db.execute(
                        "SELECT count(*) FROM membership WHERE scope=? AND source=?", (c.scope, name)
                    ).fetchone()[0]
                    facts[name + "_observed_at"] = status.observed_at
            if details and rights:
                from .briefing import evidence

                visible = {grants[name]: token for name, token in rights.items()}
                facts.update(evidence(db, c, self.device, visible, self.secret, now))
        self.current(c)
        if any(self.grant(grants[name]) != token for name, token in rights.items()):
            raise ValueError("permission_denied")
        if not rights:
            return None
        identity = json.dumps([c.generation, rights], sort_keys=True).encode()
        return dict(revision=hashlib.sha256(identity).hexdigest(), sources=list(rights), **facts)

    def briefing_status(self):
        from .briefing import overview

        c = self.connection
        if self.state != "running":
            return {"state": "stopped"}
        if not c:
            return {"state": "disconnected"}
        self.current(c)
        rights = {name: self.grant(name) for name in GRANTS}
        result = self.store.run(overview, c, rights, time.time())
        self.current(c)
        if any(self.grant(name) != token for name, token in rights.items()):
            return {"state": "permission_denied"}
        return result

    def briefing(self, start, end, now, findings, excluded):
        from .briefing import project

        c = self.connection
        self.current(c)
        grants = {name: self.grant(name) for name in (*GRANTS, "dot_proactive")}
        if not any(grants[name] for name in GRANTS):
            return None
        card = self.store.run(project, c, self.device, start, end, now, grants, findings, excluded)
        self.current(c)
        if all(not token or self.grant(name) == token for name, token in grants.items()):
            return card

    def read(self, name, query, local=False, panel=None):
        c = self.connection
        if not c:
            raise ValueError("unavailable")
        self.current(c)
        rights = {grant: 0 for grant in GRANTS}
        if not local:
            rights = {}
            for grant in GRANTS:
                try:
                    rights[grant] = self.access.generation(grant)
                except ValueError:
                    pass
            if not rights:
                raise ValueError("permission_denied")
            before_publication(lambda: self.current(c))
        data = self.store.run(
            read.project, c, self.device, name, query, rights, time.time(), self.secret, local, panel
        )
        self.current(c)
        return data

    async def configure(self, new, clear=False):
        old = self.connection
        self.connection = None
        await self.halt()
        await asyncio.to_thread(self.expire_local)
        await asyncio.to_thread(self.access.invalidate_tickets, *GRANTS)
        if not new or old and old.scope != new.scope:
            await asyncio.to_thread(self.access.revoke_policy, "steam")
        await asyncio.to_thread(profile.save, self.store.path.parent, new)

        def retire(db):
            db.execute(
                "UPDATE observation_outbox SET observation=NULL,status='revoked' WHERE status='pending'"
            )
            if new and (not old or old.sealed != new.sealed):
                # Old private snapshots stay archived until this key proves access.
                db.execute(
                    """UPDATE sync SET due=0,observed=NULL,state='unverified',reason='key_changed'
                          WHERE scope=? AND source IN ('library','progress','schema')""",
                    (new.scope,),
                )
                if new.profile.library and not new.sealed:
                    sync.record(
                        db,
                        new,
                        "library",
                        0,
                        time.time(),
                        sources.Unavailable("invalid_credentials", "missing_key"),
                    )
            if clear and old:
                for table in (
                    "membership",
                    "metadata",
                    "achievement",
                    "prices",
                    "news",
                    "sessions",
                    "coverage",
                    "sync",
                    "event_scope",
                ):
                    db.execute(f"DELETE FROM {table} WHERE scope=?", (old.scope,))

        await asyncio.to_thread(self.store.run, retire)
        self.connection = new
        self.launch()

    async def command(self, cmd):
        if self.state != "running":
            raise ValueError("source_unavailable")
        options = cmd.options
        c = self.connection
        if cmd.action == "detect":
            return {"steam_id": await asyncio.to_thread(activity.active_account)}
        if cmd.action == "connect":
            p = profile.Profile.model_validate(options)
            same = c and c.profile.steam_id == p.steam_id
            scope = hashlib.sha256((self.device + ":" + p.steam_id).encode()).hexdigest()[:32]
            new = profile.Connection(
                profile=p,
                configured=time.time(),
                scope=scope,
                sealed=(cmd.sealed or (c.sealed if same else None)) if p.library else None,
            )
            if new.sealed:
                await asyncio.to_thread(new.secret)
            await self.configure(new)
            return {"connected": True}
        if cmd.action in {"disconnect", "clear"}:
            if cmd.action == "clear" and not c:
                raise ValueError("unavailable")
            await self.configure(None, cmd.action == "clear")
            return {"connected": False}
        if cmd.action == "settings":
            active = None
            if c and self.jobs:
                active = await asyncio.to_thread(
                    self.jobs.provider_status, "steam_sync", self.population_plan(c)
                )
                self.current(c)
            return {
                "population": active["job"] if active else None,
                "connected": bool(c),
                "has_key": bool(c and c.sealed),
                "profile": c.profile.model_dump(mode="json") if c else None,
            }
        self.current(c)
        if cmd.action == "fx":
            from .fx import Preferences

            prefs = Preferences.model_validate(options)
            updated = c.model_copy(
                update={"configured": time.time(), "profile": c.profile.model_copy(update={"fx": prefs})}
            )
            # Changing the display projection must not reset price baselines or pending alerts.
            await asyncio.to_thread(profile.save, self.store.path.parent, updated)
            self.connection = updated
            await self.halt()
            self.launch()
            return {"mode": prefs.mode}
        if cmd.action == "key":
            updated = c.model_copy(update={"sealed": cmd.sealed, "generation": uuid4().hex})
            if cmd.sealed:
                await asyncio.to_thread(updated.secret)
            await self.configure(updated)
            return {"has_key": bool(cmd.sealed)}
        if cmd.action == "view":
            if cmd.target not in tools.TOOLS:
                raise ValueError("invalid_argument")
            model = tools.TOOLS[cmd.target][0]
            # The panel needs list totals and page labels, never exposed in MCP responses.
            options = dict(options)
            visible = options.pop("visible", None)
            if visible is not None:
                self.set_visible(visible)
            panel = options.pop("panel", None)
            if panel is not None:
                panel = read.panel_options(panel)
            result = await asyncio.to_thread(self.read, cmd.target, model.model_validate(options), True, panel)
            payload = result.model_dump(mode="json", by_alias=True)
            if panel is not None:
                payload["panel"] = panel
            return payload
        if cmd.action == "seen":
            await asyncio.to_thread(
                self.store.run,
                lambda db: db.execute(
                    "UPDATE news SET seen=1 WHERE scope=? AND gid=?",
                    (c.scope, cmd.target.removeprefix("steam-")),
                ),
            )
            return {"ok": True}
        if cmd.action in {"job", "sync"} and "visible" in options:
            self.set_visible(options["visible"])
        if cmd.action == "job":
            job = await asyncio.to_thread(self.job_status, c, cmd.target)
            if options.get("cancel") is True and "population" in job:
                await asyncio.to_thread(self.jobs.cancel, cmd.target, authorize=lambda: self.current(c))
                return await asyncio.to_thread(self.job_status, c, cmd.target)
            return job
        if cmd.action == "sync":
            if options.get("foreground") is True:
                # One explicitly requested primary read, not a second durable queue.
                # Leave margin before the Runtime IPC server's 10s reply deadline;
                # closing the panel never stops independent background collectors.
                if cmd.target not in ("store", "wishlist"):
                    raise ValueError("invalid_argument")
                self.check_job([[c.generation, cmd.target, cmd.app_id]])
                try:
                    async with asyncio.timeout(8):
                        await self.request(c, cmd.target, cmd.app_id, manual=True)
                except TimeoutError:
                    self.current(c)
                    return {"state": "timeout"}
                return {"state": "succeeded"}
            return {"job_id": await self.submit(c, cmd.target, cmd.app_id)}
        raise ValueError("invalid_argument")

    def job_status(self, c, identifier):
        if not self.jobs:
            raise ValueError("unavailable")
        job = self.jobs.provider_request("steam_sync", identifier)
        plan = job["plan"]
        self.check_job(plan)

        if plan == self.population_plan(c):
            batch = self.population
            summary = job["result"] or (batch.report() if batch and batch.identifier == identifier else {})
            self.current(c)
            return dict(job_id=identifier, state=job["state"], error=job["error"], population=summary)

        def statuses(db):
            now = time.time()
            return {
                source: read.source_status(db, c, source, now, app).model_dump(mode="json")
                for _, source, app in plan
            }

        current = self.store.run(statuses)
        self.current(c)
        return {
            "job_id": identifier,
            "state": job["state"],
            "error": job["error"],
            "current_sources": current,
        }

    def set_visible(self, visible):
        if (
            not isinstance(visible, list)
            or len(visible) > 24
            or any(type(a) not in (int, float) or not 1 <= a <= 4294967295 or a != int(a) for a in visible)
        ):
            raise ValueError("invalid_argument")
        self.visible_apps = tuple(map(int, visible))

    async def submit(self, c, source, app):
        if not self.jobs:
            raise ValueError("unavailable")
        if source == "populate":
            if app:
                raise ValueError("invalid_argument")
            request = self.population_plan(c)
        else:
            targets = ("schema", "progress") if source == "achievements" else (source,)
            request = [[c.generation, name, app] for name in targets]
        self.check_job(request)
        job = await asyncio.to_thread(
            self.jobs.submit_provider,
            "steam_sync",
            uuid4().hex,
            request,
            lambda: self.current(c),
            reuse_active=True,
        )
        self.jobs.wake.set()
        return job

    def check_job(self, plan):
        c = self.connection
        self.current(c)
        if plan == self.population_plan(c) and (c.profile.library or c.profile.wishlist):
            return
        for generation, source, app in plan:
            if generation != c.generation or source not in sources.API.keys() | {"store", "fx"}:
                raise ValueError("permission_denied")
            flag = {"schema": "library", "progress": "library"}.get(source, source)
            if (
                not getattr(c.profile, flag)
                or source == "fx"
                and (c.profile.fx.mode != "auto" or c.profile.country != "KZ")
            ):
                raise ValueError("permission_denied")
            if bool(app) != (source in ("store", "schema", "progress", "news")):
                raise ValueError("invalid_argument")

    async def run_job(self, job_id, plan, progress):
        if plan == self.pausing:
            raise ProviderDeferred()
        self.check_job(plan)
        c = self.connection
        if plan == self.population_plan(c):
            if not self.population or self.population.identifier != job_id:
                self.population = Population(job_id)
            try:
                report = await self.population.run(self, c)
            except (asyncio.CancelledError, ValueError):
                if plan == self.pausing:
                    raise ProviderDeferred() from None
                raise
            await progress(1)
            return report
        for i, (_, source, app) in enumerate(plan):
            if source in ("schema", "progress") and not await asyncio.to_thread(
                self.store.run, eligible, c, source, app
            ):
                raise ValueError("permission_denied")
            if source == "schema" and len(plan) > 1:
                status = await asyncio.to_thread(
                    self.store.run, read.source_status, c, source, time.time(), app
                )
                if status.state == "fresh":
                    await progress(i + 1)
                    continue
            await self.request(c, source, app, manual=True)
            await progress(i + 1)
        return {"processed": len(plan)}

    async def request(self, c, source, app, manual=False, populate=False, background=False):
        task = asyncio.current_task()
        self.requests.add(task)
        try:
            return await self._request(c, source, app, manual, populate, background)
        finally:
            self.requests.discard(task)

    async def _request(self, c, source, app, manual=False, populate=False, background=False):
        grant = LIBRARY if source in sync.PRIVATE else {
            "wishlist": WISHLIST, "store": WISHLIST, "news": NEWS
        }.get(source)
        token = self.grant(grant) if background and grant else None

        def authorized():
            self.current(c)
            if background and grant and (not token or self.grant(grant) != token):
                raise ValueError("permission_denied")

        authorized()
        # Identical requests share a result. Different apps may overlap only when a response
        # outlives the adaptive host reservation. Never hold the database across HTTP.
        same = self.pending_requests.setdefault((c.generation, source, app), asyncio.Lock())
        waiting_since = time.time() if same.locked() else None
        host = sync.HOST.get(source, "web")
        gate = self.network[host]
        pace = self.pace[host]
        async with same, gate:

            def admit(db):
                authorized()
                now = time.time()
                row = sync.status(db, c, source, app)
                if (populate or background and source in ("schema", "progress")) and not eligible(db, c, source, app):
                    raise ValueError("source_unavailable")
                if row and row["state"] == "fresh":
                    if populate and row["due"] > now:
                        return None
                    if waiting_since is not None and row["observed"] and row["observed"] >= waiting_since:
                        return None
                if (row and row["due"] > now and (not manual or row["failures"])
                        and not (source == "fx" and row["state"] == "fresh" and self.missing_rate(db, now))):
                    if manual:
                        raise ValueError("source_unavailable")
                    return None
                return sync.reserve(db, source, now, pace.interval) or 0

            # FIFO admission prevents two waiters from competing for the same deadline.
            async with self.admission[host]:
                until = time.monotonic() + 2
                while True:
                    due = await asyncio.to_thread(self.store.run, admit)
                    if due is None:
                        return
                    if not due:
                        break
                    if not manual:
                        return
                    wait = max(0, due - time.time())
                    if wait > until - time.monotonic():

                        def deferred(db):
                            authorized()
                            sync.defer(db, c, source, app, due)

                        await asyncio.to_thread(self.store.run, deferred)
                        raise ValueError("source_unavailable")
                    await asyncio.sleep(max(0.02, wait))

            def commit(db, raw):
                authorized()
                result = sync.apply(db, c, source, app, time.time(), raw, self.grant)
                authorized()
                return result

            started = time.monotonic()
            applied = False
            try:
                try:
                    key = await asyncio.to_thread(c.secret) if source in sync.PRIVATE else None
                except Exception:
                    raise sources.Unavailable("invalid_credentials", "protected_key_unavailable") from None
                # Reservation and transport start can be separated by key decryption or WAL I/O.
                # Serialize starts, not responses, and keep the host slot through HTTP teardown.
                async def before_start():
                    nonlocal started
                    async with self.dispatch[host]:
                        while (gap := self.next_start.get(host, 0) - time.monotonic()) > 0:
                            await asyncio.sleep(gap)
                        authorized()
                        started = time.monotonic()
                        self.next_start[host] = started + pace.interval

                raw = await sources.fetch(source, c.profile, app, key, time.time(), before_start=before_start)
                elapsed = time.monotonic() - started
                # SQLite transactions cannot be cancelled once their worker starts. Join
                # that bounded transaction before releasing ownership or closing the Store.
                transaction = asyncio.create_task(asyncio.to_thread(self.store.run, commit, raw))
                try:
                    await asyncio.shield(transaction)
                except asyncio.CancelledError:
                    while not transaction.done():
                        try:
                            await asyncio.shield(transaction)
                        except asyncio.CancelledError:
                            continue
                    # Retrieve failures too; stale connection checks roll back the transaction.
                    transaction.result()
                    raise
                applied = True
                if partial := transaction.result():
                    raise partial
                pace.observe(elapsed)
                return
            except asyncio.CancelledError:
                raise
            except sources.Unavailable as exc:
                error = exc
            except (httpx.HTTPError, OSError):
                error = sources.Unavailable("offline", "network_error")
            except Exception as exc:
                LOG.info("Steam %s snapshot rejected (%s)", source, type(exc).__name__)
                error = sources.Unavailable("unverified", "invalid_snapshot")
            authorized()
            pace.observe(time.monotonic() - started, error)
            if not applied:
                def failed(db):
                    authorized()
                    sync.record(db, c, source, app, time.time(), error)
                    authorized()

                await asyncio.to_thread(self.store.run, failed)
            if manual:
                raise ValueError("source_unavailable")

    @staticmethod
    def missing_rate(db, now):
        return not db.execute(
            "SELECT 1 FROM fx WHERE effective<=? AND effective>?", (now, now - sync.DAY)
        ).fetchone()

    def due(self, db, c, source=None):
        self.current(c)
        now = time.time()
        sync.maintain(db, now)
        p = c.profile
        items = []
        rights = {name: self.grant(name) for name in (LIBRARY, WISHLIST, NEWS)}
        if p.wishlist and rights[WISHLIST] and source in (None, "wishlist"):
            items.append(("wishlist", 0))

        def members(name, field):
            if not getattr(p, name) or not read.visible(read.source_status(db, c, name, now)):
                return []
            rows = sync.members(db, c, name)
            return sorted(rows, key=lambda a: (-(json.loads(rows[a]["body"]).get(field) or 0), a))

        wishes = members("wishlist", "added") if rights[WISHLIST] and source in (None, "store", "news") else []
        owned = members("library", "last") if rights[LIBRARY] and source not in ("wishlist", "fx") else []
        recent = owned[:4]
        # Prices already observed on sale go first inside Wishlist, but viewport
        # and selected games remain first. No automatic whole-library enrichment.
        discounts = {}
        if p.store and source in (None, "store", "news"):
            discounts = {
                app: json.loads(price).get("discount_pct", 0)
                for app, price in db.execute(
                    "SELECT app,price FROM metadata WHERE scope=? AND region=? AND price IS NOT NULL",
                    (c.scope, p.region),
                )
            }
        wishes.sort(key=lambda a: -(discounts.get(a) or 0))
        if p.store and rights[WISHLIST] and source in (None, "store"):
            apps = dict.fromkeys([*self.visible_apps, *wishes, *p.interests, *recent])
            items.extend(("store", a) for a in apps)
        if p.news and rights[NEWS] and source in (None, "news"):
            # Cover the full library. Keep current games close to the front
            # even if a large wishlist is being refreshed.
            apps = dict.fromkeys([*wishes[:4], *p.interests, *recent, *wishes, *owned])
            items.extend(("news", a) for a in apps)
        if p.library and c.sealed and rights[LIBRARY] and source in (None, "library"):
            items.append(("library", 0))
            library = sync.status(db, c, "library")
            if source == "library" and library and library["state"] == "fresh":
                # Use idle capacity of this collector, not a second population job.
                for app in dict.fromkeys([*self.visible_apps, *recent]):
                    if app not in owned:
                        continue
                    schema = sync.status(db, c, "schema", app)
                    if not schema or schema["due"] <= now:
                        items.append(("schema", app))
                    elif schema["state"] == "fresh" and db.execute(
                        "SELECT 1 FROM achievement WHERE scope=? AND app=? AND source='schema' AND body<>'{}'",
                        (c.scope, app),
                    ).fetchone():
                        items.append(("progress", app))
        if p.country == "KZ" and p.fx.mode == "auto" and source in (None, "fx"):
            items.append(("fx", 0))
        if not items:
            return []
        deadlines = {
            (s, a): due
            for s, a, due in db.execute(
                "SELECT source,app,due FROM sync WHERE scope=? AND region IN ('',?)", (c.scope, p.region)
            )
        }
        if ("fx", 0) in items and self.missing_rate(db, now):
            previous = sync.status(db, c, "fx")
            if previous and previous["state"] == "fresh":
                deadlines.pop(("fx", 0), None)
        budget = dict(db.execute(
            "SELECT host,CASE WHEN day=? AND count>=3000 THEN max(due,?) ELSE due END FROM budget",
            (int(now // sync.DAY), (int(now // sync.DAY) + 1) * sync.DAY),
        ))
        ready = {}
        for item in items:
            host = sync.HOST.get(item[0], "web")
            deadline = max(deadlines.get(item, 0), budget.get(host, 0))
            # Preserve product priority among due sources, not the oldest epoch.
            if deadline <= now and item[0] not in ready:
                ready[item[0]] = item
                if source:
                    break
        return list(ready.values())

    async def collect(self, source=None):
        c = self.connection
        while self.connection is c:
            items = []
            try:
                items = await asyncio.to_thread(self.store.run, self.due, c, source)
                async with asyncio.TaskGroup() as group:
                    for item in items:
                        group.create_task(self.request(c, *item, background=True))
                # One collector owns outbox delivery; parallel source reads must
                # not publish the same pending observation concurrently.
                if source in (None, "store"):
                    await asyncio.to_thread(self.drain, c)
            except Exception as exc:
                LOG.warning("Steam sync deferred (%s)", type(exc).__name__)
            host = sync.HOST.get(source, "web")
            await asyncio.sleep(self.pace[host].interval if items else 5)

    def activity_permission(self):
        try:
            return self.access.generation(ACTIVITY)
        except ValueError:
            return None

    def local_game(self):
        """Read only a committed observation from this live local connection."""
        snapshot = self._local_session
        if snapshot:
            connection, permission, deadline, game = snapshot
            if (self.connection is connection and self.state == "running"
                    and connection.profile.activity and self.access.enabled("steam")
                    and time.monotonic() < deadline and self.activity_permission() == permission):
                return game
        return None

    async def observe(self):
        c = self.connection
        continuous = False
        while self.connection is c and c.profile.activity:
            start = time.monotonic()
            try:
                permission = self.activity_permission()
                titles = {}
                installed, live = await asyncio.to_thread(activity.scan, c.profile, titles)

                def save(db):
                    self.current(c)
                    closed = activity.sample(db, c, self.device, time.time(), installed, live, continuous)
                    self.current(c)
                    return closed

                ended, session = await asyncio.to_thread(self.store.run, save)
                self._local_session = None
                if session and permission is not None:
                    app, identifier = session
                    game = (titles.get(app) or f"AppID {app}", app, identifier)
                    self._local_session = c, permission, start + 2 * sync.PERIOD["activity"], game
                continuous = True
                if c.profile.library and c.sealed:
                    for app in ended:
                        try:
                            await self.submit(c, "achievements", app)
                        except Exception as exc:
                            # The observation already committed. Queue pressure is not a process gap.
                            LOG.warning("Steam achievement submission failed (%s)", type(exc).__name__)
            except Exception as exc:
                self._local_session = None
                continuous = False
                self.current(c)
                # Only expose known diagnostic codes, never exception text/paths.
                known = {
                    "account_unconfirmed", "account_changed", "invalid_library",
                    "library_unavailable", "invalid_manifest", "partial_manifest",
                    "invalid_directory", "ambiguous_directory", "clock_changed",
                    "process_unconfirmed",
                }
                reason = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "observation_failed"
                await asyncio.to_thread(
                    self.store.run,
                    sync.record,
                    c,
                    "activity",
                    0,
                    time.time(),
                    sources.Unavailable("unverified", reason),
                )
            await asyncio.sleep(
                max(0, sync.PERIOD["activity"] - (time.monotonic() - start))
                if continuous
                else sync.PERIOD["activity"]
            )

    def drain(self, c):
        self.current(c)

        def send(item):
            self.current(c)
            if item.expires_at.timestamp() <= time.time() or not item.subject_id.startswith(
                c.generation + "."
            ):
                raise ValueError("expired")
            if c.profile.alerts and (
                "news_type" not in item.facts or item.facts["news_type"] in c.profile.notify_news
            ):
                self.local_alert(c, item)
            grant = NEWS if "news_type" in item.facts else WISHLIST
            saved = self.store.run(
                lambda db: db.execute(
                    "SELECT grant_id FROM event_scope WHERE source_id=?", (item.source_event_id,)
                ).fetchone()
            )
            if (
                not saved
                or not saved[0]
                or saved[0] != self.grant(grant)
                or not self.registry.observation_receiver
            ):
                raise ValueError("expired")
            try:
                return self.publish_observation(item)
            except ValueError as exc:
                if str(exc) == "permission_denied":
                    raise ValueError("expired") from None
                raise

        drain_outbox(self.store, send)

    def local_alert(self, c, item):
        from datetime import datetime

        facts = item.facts
        title = {
            "steam.discount_started": "Началась скидка",
            "steam.price_dropped": "Цена снизилась",
            "steam.wishlist_released": "Игра вышла",
            "steam.official_news_published": "Новость Steam",
        }[item.kind]
        body = facts.get("title")
        if not body:
            row = self.store.run(lambda db: db.execute(
                "SELECT body FROM metadata WHERE scope=? AND app=? AND region=?",
                (c.scope, facts["app_id"], c.profile.region),
            ).fetchone())
            body = (json.loads(row[0]).get("title") if row else None) or f"Steam · AppID {facts['app_id']}"
        price = facts.get("current") or facts.get("price", {}).get("current")
        if price:
            from decimal import Decimal

            body += f" · {Decimal(price['minor']).scaleb(-price['scale'])} {price['currency']}"
        payload = dict(
            origin="local_rule",
            source="Steam",
            priority="info",
            title=title,
            content_markdown=body,
            expires_at=item.expires_at.timestamp(),
        )
        dot = self.registry.modules.get("dot")
        quiet = 22 <= datetime.now().hour or datetime.now().hour < 7
        if getattr(dot, "service", None):
            from marvin.dot.service import prefs

            quiet = dot.service.quiet(dot.store.run(prefs))

        def budget(db):
            return (
                db.execute("""SELECT count(*) FROM audit WHERE event='message.accept' AND object_id LIKE 'local:steam:%'
                    AND julianday(at)>=julianday('now','-1 minute')""").fetchone()[0]
                >= 3
            )

        Outbox(self.core).accept(
            "local:steam:" + item.source_event_id,
            json.dumps(payload, sort_keys=True),
            lambda: self.current(c),
            history_only=quiet or self.core.run(budget),
        )
