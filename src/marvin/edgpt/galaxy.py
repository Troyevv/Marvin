"""One station search for trusted Command and the guarded EDGPT MCP adapter."""
import asyncio
import json
import time

from .guidance import Guidance
from .page_views import PageView, PageViews
from .player_labels import SHIPS
from .paging import continuation, signature
from .spansh import Spansh, Unavailable, payload
from .stations import StationFilter, context, journal_ports, select_ports, uid


class GalaxySearch:
    def __init__(self, module):
        self.module = module
        self.spansh = Spansh()
        self.guidance = Guidance(self)
        self.views = PageViews()
        self.views.CAPACITY = 8
        self.views.IDLE_SECONDS = 300
        self.access = "off"
        self.epoch = 0
        self.mcp_generation = None
        self.intent = self.task = None

    def cancel(self):
        if self.task:
            if self.task.done() and not self.task.cancelled():
                self.task.exception()
            else:
                self.task.cancel()
        self.task = self.intent = None

    def configure(self, access):
        self.cancel()
        self.access = access
        self.mcp_generation = None
        if access == "mcp" and getattr(self.module, "probe", None):
            try:
                self.mcp_generation = self.module.probe.access.generation("edgpt_game")
            except ValueError:
                # The local panel may open before the first game grant.
                pass
        self.epoch += 1
        self.spansh.cache.clear()
        self.views.clear()

    def read(self, scope, origin, station, sort, local=False, with_flight=False):
        with self.module.game.read() as (db, c):
            page, base, session, loc = context(self.module, db, c, scope, origin, station, sort)
            address = uid((loc or {}).get("SystemAddress")) if not origin else None
            page.revision = signature([base, c["replay_revision"], str(self.module.source.parent),
                session and session["id"], session and session["ship"], page.ship,
                page.origin, page.origin_mode, address, "last_known" in page.limitations])
            rows = journal_ports(db, base, page, loc, station.module) if local else []
            if with_flight:
                return page, base[1], self.guidance.snapshot(db, c), rows
            return page, base[1], address, rows

    async def search(self, station, *, origin=None, scope="", sort="distance_ly", limit=10,
                     cursor=None, grant=None, check_grant=None, external=True):
        epoch = self.epoch

        def check():
            if check_grant:
                check_grant()
            if epoch != self.epoch:
                raise ValueError("permission_denied")

        check()
        # A reissued game grant must not resurrect a previously used external lease.
        if grant is not None and self.access == "mcp":
            if self.mcp_generation is None:
                self.mcp_generation = grant
            elif grant != self.mcp_generation:
                self.configure("command")
                epoch = self.epoch
        online = external and (self.access == "mcp" or (self.access == "command" and grant is None))
        args = (scope, origin, station, sort)
        page, resolved, address, rows = await asyncio.to_thread(self.read, *args)
        check()
        binding = signature([page.revision, station.model_dump(), sort, grant, epoch, online])
        if cursor:
            view, start, part = self.views.resume(cursor, binding)
            if part or start >= len(view.context["rows"]) or time.monotonic() >= view.context["expires"]:
                raise ValueError("stale_cursor")
            return self.slice(view, start, limit)
        if not page.origin:
            page.limitations.append("missing_origin")
            return page
        page.provider = "disabled" if not online else "ready"
        if online and resolved and json.loads(resolved)[0] != "live":
            page.provider = "world_unsupported"
        elif online and page.origin_mode == "last_known":
            page.provider = "confirm_origin"
        expired = False
        if page.provider == "ready":
            request = payload(page, station)
            key = signature([resolved, grant, epoch, request, address, station.module.model_dump() if station.module else None])
            async def before_send():
                current, *_ = await asyncio.to_thread(self.read, *args)
                check()
                if current.revision != page.revision:
                    raise ValueError("stale_cursor")

            try:
                rows, more, page.cached, issue = await self.spansh.search(
                    key, request, address, check, before_send, station.module)
                page.source = "Spansh"
                if more:
                    page.limitations.append("limited_sample")
                if issue:
                    expired = True
                    page.provider, page.retry_after_s = issue.reason, issue.delay
                    page.limitations.append("expired_cache")
            except Unavailable as issue:
                page.provider, page.retry_after_s = issue.reason, issue.delay or None
            check()
        # No SQLite transaction spans the remote operation. Reject late replies.
        fresh, _, _, local = await asyncio.to_thread(self.read, *args, local=page.source == "Journal")
        check()
        if fresh.revision != page.revision:
            raise ValueError("stale_cursor")
        if page.source == "Journal":
            rows = local
            page.limitations = [*fresh.limitations, "visited_only"]
        if page.provider != "ready":
            page.limitations.append(page.provider)
        if station.module:
            page.limitations.append("outfitting_snapshot_only")
        page.limitations.append("verify_docking_access")
        items = await asyncio.to_thread(select_ports, rows, station, page, expired=expired)
        check()
        page.total = len(items)
        if not items:
            page.limitations.append("no_matches_in_sample")
        # Do not spool third-party data to disk. Continuations share the bounded
        # in-memory selection and expire with the projection/access binding.
        view = PageView(binding, resolved, {}, {}, {"rows": items, "page": page,
            "expires": time.monotonic() + self.views.IDLE_SECONDS, "args": args,
            "grant": grant, "used": set(), "shown": set()})
        if items:
            self.views.remember(view)
        return self.slice(view, 0, limit)

    @staticmethod
    def slice(view, start, limit):
        page, rows = view.context["page"], view.context["rows"]
        end = start + limit
        items = rows[start:end]
        view.context["shown"].update(r.market_id for r in items)
        return page.model_copy(update=dict(revision=view.key, items=items,
            next_cursor=continuation(view.key, end) if end < len(rows) else None))

    async def command(self, cmd):
        # The shared local socket serializes commands. Never wait for a provider
        # or a large Journal read on this path. A single visible intent owns the result.
        if cmd.action == "guide":
            return await self.guidance.set(cmd.search_revision, cmd.system_address, cmd.market_id, cmd.target_id)
        if cmd.action == "release":
            return await self.guidance.cancel(cmd.target_id)
        if cmd.action == "clipboard":
            return self.guidance.acknowledge(cmd.target_id, cmd.copied)
        if cmd.action == "access":
            self.configure(cmd.access)
        elif cmd.action == "cancel":
            if self.intent == cmd.intent:
                self.cancel()
        elif cmd.action == "start":
            self.cancel()
            self.intent = cmd.intent
            station = StationFilter(module=cmd.module, services=cmd.services, trader=cmd.trader, pad=cmd.pad,
                                    max_ly=cmd.max_ly, max_ls=cmd.max_ls)
            self.task = asyncio.create_task(self.search(station, origin=cmd.origin, sort=cmd.sort,
                                                       cursor=cmd.cursor, external=cmd.external))
        elif cmd.action == "read":
            if not self.task or self.intent != cmd.intent:
                return {"status": "cancelled", "access": self.access}
            if self.task.done():
                task = self.task
                self.task = self.intent = None
                page = task.result().model_dump()
                if page["ship"]:
                    page["ship"] = SHIPS.get(page["ship"].casefold(), ("Неизвестная модель",))[0]
                return {"status": "done", "access": self.access, "page": page}
        return {"status": "loading" if self.task else "idle", "access": self.access}
