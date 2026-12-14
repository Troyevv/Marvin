"""One station search for trusted Command and the guarded EDGPT MCP adapter."""

from marvin.core.language import tr
import asyncio
import json
import time

from . import atlas
from .flight_state import digest
from .guidance import Guidance
from .knowledge import Notebook
from .live import current_session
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

    def read(self, scope, origin, station, sort, local=False, with_flight=False, pilot=None):
        with self.module.game.read() as (db, c):
            page, base, session, loc = context(self.module, db, c, scope, origin, station, sort)
            if pilot:
                self.pilot(db, pilot, base[1])
            address = uid((loc or {}).get("SystemAddress")) if not origin else None
            page.revision = signature([base, c["replay_revision"], str(self.module.source.parent),
                session and session["id"], session and session["ship"], page.ship,
                page.origin, page.origin_mode, address, "last_known" in page.limitations])
            rows = journal_ports(db, base, page, loc, station.module, station.ship) if local else []
            if with_flight:
                return page, base[1], self.guidance.snapshot(db, c), rows
            return page, base[1], address, rows

    async def search(self, station, *, origin=None, scope="", sort="distance_ly", limit=10,
                     cursor=None, grant=None, check_grant=None, external=True, system=None):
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
        binding = signature([page.revision, station.model_dump(), sort, grant, epoch, online,
                             system.model_dump() if system is not None else None])
        if cursor:
            view, start, part = self.views.resume(cursor, binding)
            if part or start >= len(view.context["rows"]) or time.monotonic() >= view.context["expires"]:
                raise ValueError("stale_cursor")
            return self.slice(view, start, limit)
        if not page.origin and system is None:
            page.limitations.append("missing_origin")
            return page
        page.provider = "disabled" if not online else "ready"
        if online and resolved and json.loads(resolved)[0] != "live":
            page.provider = "world_unsupported"
        elif online and page.origin_mode == "last_known" and not (system and (system.name or system.system_address)):
            page.provider = "confirm_origin"
        async def before_send():
            current, *_ = await asyncio.to_thread(self.read, *args)
            check()
            if current.revision != page.revision:
                raise ValueError("stale_cursor")

        if system is not None:
            result, items = await self.system_page(system, page, resolved, address, check, before_send,
                                                   signature([resolved, grant, epoch]))
            await before_send()
            return self.freeze(binding, resolved, result, items, args, grant, limit)

        expired = False
        if page.provider == "ready":
            request = payload(page, station)
            key = self.cache_key(page, grant, epoch, request, address, station)
            try:
                rows, more, page.cached, issue = await self.spansh.search(
                    key, request, address, check, before_send, station.module, station.ship)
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
        if station.ship:
            page.limitations.append("shipyard_snapshot_only")
        if station.module:
            page.limitations.append("outfitting_snapshot_only")
        page.limitations.append("verify_docking_access")
        items = await asyncio.to_thread(select_ports, rows, station, page, expired=expired)
        check()
        if not items:
            page.limitations.append("no_matches_in_sample")
        return self.freeze(binding, resolved, page, items, args, grant, limit)

    def freeze(self, binding, resolved, page, items, args, grant, limit, *, deadline=None, saved=False):
        page.total = len(items)
        # Do not spool third-party data to disk. Continuations share the bounded
        # in-memory selection and expire with the projection/access binding.
        view = PageView(binding, resolved, {}, {}, {"rows": items, "page": page,
            "saved": saved, "expires": deadline or time.monotonic() + self.views.IDLE_SECONDS, "args": args,
            "grant": grant, "used": set(), "shown": set()})
        if items:
            self.views.remember(view)
        return self.slice(view, 0, limit)

    @staticmethod
    def slice(view, start, limit):
        page, rows = view.context["page"], view.context["rows"]
        end = start + limit
        items = rows[start:end]
        if isinstance(page, atlas.AtlasPage):
            # Bound a page even for exceptionally rich material lists.
            budget = 100000 - len(page.model_dump_json().encode())
            for i, row in enumerate(items):
                budget -= len(row.model_dump_json().encode()) + 1
                if budget < 0:
                    if not i:
                        raise ValueError("response_too_large")
                    end, items = start+i, items[:i]
                    break
        else:
            view.context["shown"].update(r.market_id for r in items)
        return page.model_copy(update=dict(revision=view.key, items=items,
            next_cursor=continuation(view.key, end) if end < len(rows) else None))

    def pilot(self, db, token, expected=None):
        control = db.execute("SELECT active FROM projection_control").fetchone()
        directory, session = current_session(self.module, db, control)
        if not session or self.module.state != "running":
            raise ValueError("source_unavailable")
        scope = session["scope"]
        if (expected and scope != expected) or token != digest([directory, scope, session["id"]]):
            raise ValueError("stale_target")
        return scope

    def library(self, cmd):
        book = Notebook(self.module.store)
        if cmd.action == "forget":
            book.galaxy_remove(cmd.entry, lambda db: self.pilot(db, cmd.pilot))
        with self.module.game.read() as (db, _):
            scope = self.pilot(db, cmd.pilot)
            return book.galaxy_list(db, scope, cmd.shelf, cmd.offset,
                                    cmd.entry if cmd.action == "verify" else None)

    def save_port(self, view, port, pilot, kind, check=None):
        data = view.context
        _, origin, query, sort = data["args"]
        note = dict(filters=dict(query.model_dump(), origin=origin, sort=sort),
                    anchor=data["page"].origin, name=port.name, system=port.system,
                    system_address=port.system_address, market_id=port.market_id,
                    port_type=port.port_type, source=port.source, source_time=port.source_time)

        def verify(db):
            scope = self.pilot(db, pilot, view.scope)
            if check:
                check()
            if kind == "favorite" and (self.views.lookup(view.key) is not view
                                       or time.monotonic() >= data["expires"]):
                raise ValueError("stale_target")
            return scope
        Notebook(self.module.store).galaxy_save(kind, note, verify)

    async def panel_search(self, cmd, station):
        page = await self.search(station, origin=cmd.origin, sort=cmd.sort, cursor=cmd.cursor,
                                 external=cmd.external, system=cmd.system, limit=40 if cmd.system else 10)
        if cmd.remember and cmd.pilot and not cmd.cursor:
            filters = (dict(system=cmd.system.model_dump(exclude_none=True)) if cmd.system else
                       dict(station.model_dump(), origin=cmd.origin, sort=cmd.sort))
            note = dict(filters=filters, anchor=page.origin)

            await asyncio.to_thread(Notebook(self.module.store).galaxy_save, "history", note,
                                    lambda db: self.pilot(db, cmd.pilot))
        return page

    async def verify_station(self, cmd):
        # A bookmark contains intent, never evidence. No provider fetch on this path.
        epoch = self.epoch
        note = await asyncio.to_thread(self.library, cmd)
        if note["kind"] not in ("favorite", "last"):
            raise ValueError("invalid_argument")
        fields = dict(note["filters"])
        origin, sort = fields.pop("origin"), fields.pop("sort")
        query = StationFilter(**fields)
        args = ("", origin, query, sort)
        page, scope, address, local = await asyncio.to_thread(self.read, *args, local=True)
        if epoch != self.epoch:
            raise ValueError("permission_denied")
        with_origin = page.origin and page.origin_mode != "last_known"
        def match(rows):
            return [row for row in rows if row.system_address == note["system_address"]
                    and row.market_id == note["market_id"] and row.name == note["name"]
                    and row.system == note["system"]]

        rows = match(local)
        deadline = None
        if (with_origin and self.access != "off" and scope and json.loads(scope)[0] == "live"):
            key = self.cache_key(page, None, epoch, payload(page, query), address, query)
            hit = self.spansh.cache.get(key)
            if hit and time.monotonic() < hit[0] + self.spansh.TTL:
                cached = match(hit[1][0])
                if cached and (not rows or note["source"] == "Spansh"):
                    rows = cached
                    page.source, page.cached, page.provider = "Spansh", True, "ready"
                    deadline = hit[0] + self.spansh.TTL
        items = select_ports(rows, query, page)
        if not items:
            page.limitations.append("saved_unconfirmed")
        elif not page.ship_pad or "last_known" in page.limitations:
            items[0].eligibility = "unverified"
            items[0].reasons.append("check_ship")
        current, *_ = await asyncio.to_thread(self.read, *args, pilot=cmd.pilot)
        if current.revision != page.revision or epoch != self.epoch:
            raise ValueError("stale_target")
        return self.freeze("", scope, page, items, args, None, 1, deadline=deadline, saved=True)

    @staticmethod
    def cache_key(page, grant, epoch, request, address, station):
        return signature([page.revision, grant, epoch, request, address,
                          station.module.model_dump() if station.module else None])

    def expedition(self, cmd):
        from . import expedition
        from .game import wire

        if cmd.action != "expedition":
            entry = Notebook(self.module.store).expedition(cmd, lambda db: self.pilot(db, cmd.pilot))
            return {"status": "saved", "entry": entry}
        with self.module.game.read() as (db, c):
            scope = self.pilot(db, cmd.pilot)
            page = expedition.panel(self.module.game.expedition(db, c, scope, display=True), cmd)
            return wire(dict(page, revision=c["revision"], current=self.module.game.envelope(db, c)["up_to_date"]))

    def mark(self, cmd):
        def verify(db):
            scope = self.pilot(db, cmd.pilot)
            control = db.execute("SELECT * FROM projection_control").fetchone()
            _, session = current_session(self.module, db, control)
            if session["closed"] or cmd.skipped is None:
                raise ValueError("stale_target")
            summary, bodies, _ = self.module.game.science(db, control, scope, session["id"])
            target = next((b for b in bodies if b["body_id"] == cmd.body_id), None)
            if not target or summary["system_address"] != cmd.system_address:
                raise ValueError("stale_target")
            known = {g["token"] for g in target["genera"]} | {r["genus"] for r in target["cycles"]}
            if cmd.genus and cmd.genus not in known and cmd.genus not in target["skipped_genera"]:
                raise ValueError("invalid_argument")
            return scope
        Notebook(self.module.store).mark_surface(cmd, verify)
        return {"status": "saved"}

    async def command(self, cmd):
        # The shared local socket serializes commands. Never wait for a provider
        # or a large Journal read on this path. A single visible intent owns the result.
        if cmd.action in ("expedition", "begin_expedition", "end_expedition"):
            return await asyncio.to_thread(self.expedition, cmd)
        if cmd.action == "mark":
            return await asyncio.to_thread(self.mark, cmd)
        if cmd.action == "refine":
            if not cmd.system or not cmd.pilot:
                raise ValueError("invalid_argument")
            page, *_ = await asyncio.to_thread(self.read, "", None, StationFilter(), "distance_ly", pilot=cmd.pilot)
            note = dict(filters=dict(system=cmd.system.model_dump(exclude_none=True)), anchor=page.origin)
            await asyncio.to_thread(Notebook(self.module.store).galaxy_save, "history", note,
                                    lambda db: self.pilot(db, cmd.pilot))
            return {"status": "saved"}
        if cmd.action in ("library", "forget"):
            return await asyncio.to_thread(self.library, cmd)
        if cmd.action == "favorite":
            view = self.views.lookup(cmd.search_revision)
            if not view or view.context["grant"] is not None or cmd.market_id not in view.context["shown"]:
                raise ValueError("stale_target")
            port = next((r for r in view.context["rows"] if r.market_id == cmd.market_id
                         and r.system_address == cmd.system_address), None)
            if not port:
                raise ValueError("stale_target")
            await asyncio.to_thread(self.save_port, view, port, cmd.pilot, "favorite")
            return {"status": "saved"}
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
        elif cmd.action == "verify":
            if not cmd.entry:
                raise ValueError("invalid_argument")
            self.cancel()
            self.intent = cmd.intent
            self.task = asyncio.create_task(self.verify_station(cmd))
        elif cmd.action == "start":
            if cmd.system is not None and (cmd.module or cmd.ship or cmd.origin or cmd.services or cmd.trader
                    or cmd.pad != "auto" or cmd.max_ly is not None or cmd.max_ls is not None or cmd.sort != "distance_ly"):
                raise ValueError("invalid_argument")
            self.cancel()
            self.intent = cmd.intent
            station = StationFilter(module=cmd.module, ship=cmd.ship, services=cmd.services, trader=cmd.trader, pad=cmd.pad,
                                    max_ly=cmd.max_ly, max_ls=cmd.max_ls)
            self.task = asyncio.create_task(self.panel_search(cmd, station))
        elif cmd.action == "read":
            if not self.task or self.intent != cmd.intent:
                return {"status": "cancelled", "access": self.access}
            if self.task.done():
                task = self.task
                self.task = self.intent = None
                page = await asyncio.to_thread(task.result().model_dump)
                if page["ship"]:
                    page["ship"] = SHIPS.get(page["ship"].casefold(), (tr("edgpt.galaxy", "Unknown model"),))[0]
                return {"status": "done", "access": self.access, "page": page}
        return {"status": "loading" if self.task else "idle", "access": self.access}

    async def system_page(self, query, context_page, scope, address, check, before_send, lease):
        manual = bool(query.name or query.system_address)
        target = query.system_address if manual else address
        name = query.name if manual else context_page.origin
        page = atlas.AtlasPage(origin=context_page.origin, origin_mode=context_page.origin_mode,
            ship=context_page.ship, ship_pad=context_page.ship_pad, provider=context_page.provider,
            limitations=list(context_page.limitations))
        if not name and not target:
            page.limitations.append("missing_origin")
            return page, []

        def read(fn, *args):
            with self.module.game.read() as (db, control):
                return fn(db, (control["active"], scope), *args)

        async def remote(kind, value):
            data, stamp, hit, error = await self.spansh.atlas(lease, kind, value, check, before_send)
            check()
            page.cached |= hit
            if error:
                page.limitations.append("expired_cache")
                page.provider, page.retry_after_s = error.reason, error.delay
            page.fetched_at = stamp
            return data

        local = await asyncio.to_thread(read, atlas.local_systems, name, target)
        check()
        candidates = {r.system_address:r for r in local}
        external_bodies, external_ports = {}, {}
        try:
            if not target and page.provider == "ready":
                suggestions, partial = await remote("names", name)
                if partial:
                    page.limitations.append("limited_candidates")
                candidates.update((r.system_address,r) for r in suggestions)
            if not target:
                exact = [r for r in candidates.values() if r.name.casefold() == name.casefold()]
                if len(exact) == 1:
                    target = exact[0].system_address
            if target and page.provider == "ready":
                card, ports = await remote("system", target)
                if name and card.name.casefold() != name.casefold():
                    raise Unavailable("ambiguous_origin")
                page.system, external_ports = card, ports
                external_bodies, count = await remote("bodies", target)
                if count > len(external_bodies):
                    page.limitations.append("limited_bodies")
        except Unavailable as error:
            page.provider, page.retry_after_s = error.reason, error.delay or None
        check()
        if page.provider != "ready":
            page.limitations.append(page.provider)
        if not target:
            exact = [r for r in local if r.name.casefold() == name.casefold()]
            if len(exact) == 1 and page.provider != "ready":
                target = exact[0].system_address
        if not page.system:
            page.system = next((r for r in local if r.system_address == target), None)
        if not page.system:
            if len(candidates)>20:
                page.limitations.append("limited_candidates")
            page.candidates = sorted(candidates.values(), key=lambda c:c.name.casefold() != (name or "").casefold())[:20]
            if any(c.source == "Spansh" for c in page.candidates):
                page.source = "Spansh"
            page.limitations.append("select_system" if page.candidates else "unknown_system")
            return page, []
        if not external_bodies:
            page.limitations.append("local_bodies_only")
        facts = await asyncio.to_thread(read, atlas.local_facts, page.system)
        items = await asyncio.to_thread(atlas.assemble, page, query, facts, (external_bodies, external_ports))
        return page, items
