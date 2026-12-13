"""One volatile destination on EDGPT's runtime loop. Journal owns all progress."""
import asyncio
import time
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from .flight_state import snapshot
from .live import current_session
from .stations import select_ports

Address = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$", description="Decimal ID string from the selected search item.")]


class Destination(Model):
    target_id: str
    system: str
    system_address: str
    name: str
    market_id: str
    source: Literal["Journal", "Spansh"]
    source_time: str | None
    selected_by: Literal["command", "mcp"]
    clipboard: Literal["pending", "copied", "failed"] = "pending"


class GuidanceState(Model):
    target: Destination | None = None
    status: Literal["none", "unavailable", "awaiting_route", "other_route", "en_route", "in_system", "docked"] = "none"
    remaining_jumps: int | None = None
    next_system: str | None = None
    observed_at: str | None = None


class Guidance:
    def __init__(self, search):
        self.search = search
        self.target = self.context = self.ticket = None
        self.created = self.floor = 0
        self.version = 0

    def clear(self):
        self.target = self.context = self.ticket = None
        self.version += 1

    def flight(self):
        with self.search.module.game.read() as (db, control):
            return self.snapshot(db, control)

    def snapshot(self, db, control):
        module = self.search.module
        directory, session = current_session(module, db, control)
        return snapshot(module, db, control, session, directory)

    def project(self, flight):
        target = self.target
        if target is None:
            return GuidanceState()
        if (flight.get("context") != self.context or flight.get("reason") in
                {"module_stopped", "game_stopped", "session_closed", "session_mismatch"}):
            self.clear()
            return GuidanceState()
        if flight.get("data_revision", 0) < self.floor:
            return GuidanceState(status="unavailable")
        if target.clipboard == "pending" and time.monotonic() - self.created >= 10:
            self.acknowledge(target.target_id, False)
        if not flight.get("active"):
            return GuidanceState(target=target, status="unavailable")
        if flight["system_address"] == target.system_address:
            docked = flight.get("docked_market") == target.market_id
            return GuidanceState(target=target, status="docked" if docked else "in_system",
                                 observed_at=flight.get("location_time"))
        route = flight.get("route") or {}
        if route.get("status") in ("plotted", "en_route") and route.get("destination_address"):
            if route["destination_address"] != target.system_address:
                return GuidanceState(target=target, status="other_route")
            return GuidanceState(target=target, status="en_route", remaining_jumps=route.get("remaining_jumps"),
                                 next_system=route.get("next_system"),
                                 observed_at=route.get("progress_time") or route.get("source_time"))
        return GuidanceState(target=target, status="awaiting_route")

    def local(self, state):
        packet = dict(guidance=state.model_dump(), guidance_version=self.version)
        if self.target and self.target.clipboard == "pending" and self.ticket is not None:
            packet["clipboard_ticket"] = str(self.ticket)
        return packet

    def attach(self, flight):
        flight.update(self.local(self.project(flight)))

    def acknowledge(self, target_id, copied):
        if self.target and self.target.target_id == target_id and self.target.clipboard == "pending":
            self.target.clipboard = "copied" if copied else "failed"
            self.version += 1
        return {"status": "idle"}

    async def get(self):
        flight = await asyncio.to_thread(self.flight)
        return self.project(flight)

    async def cancel(self, target_id, check=None):
        flight = await asyncio.to_thread(self.flight)
        if check:
            check()
        current = self.project(flight)
        if current.target:
            if current.target.target_id != target_id:
                raise ValueError("conflict")
            self.clear()
        return GuidanceState() if check else self.local(GuidanceState())

    async def set(self, revision, address, market, expected=None, *, grant=None, check=None):
        view = self.search.views.lookup(revision)
        if view is None or view.context["grant"] != grant or not view.context["shown"]:
            raise ValueError("stale_target")
        data = view.context
        port = next((row for row in data["rows"] if row.system_address == address and row.market_id == market), None)
        if not port or market not in data["shown"] or port.eligibility != "eligible":
            raise ValueError("stale_target")
        # A newer local inventory can supersede a shown offer within the five-minute window.
        recheck = port.source == "Journal" and (data.get("saved") or port.matched_module is not None or port.matched_ship is not None)
        page, scope, flight, rows = await asyncio.to_thread(
            self.search.read, *data["args"], local=recheck, with_flight=True)
        ticket = check() if check else None
        if (not flight.get("active") or scope != flight.get("scope") or "last_known" in page.limitations
                or page.revision != data["page"].revision or self.search.views.lookup(revision) is not view
                or time.monotonic() >= data["expires"]):
            raise ValueError("stale_target")
        if data.get("saved") and not page.ship_pad:
            raise ValueError("stale_target")
        if recheck:
            original = port
            port = next((r for r in rows if r.market_id == market and r.system_address == address), None)
            if not port or (port.name, port.system) != (original.name, original.system):
                raise ValueError("stale_target")
        matches = select_ports([port], data["args"][2], page)
        if not matches or matches[0].eligibility != "eligible":
            raise ValueError("stale_target")
        current = self.project(flight)
        if current.target and (current.target.system_address, current.target.market_id) == (address, market):
            return current if check else self.local(current)
        if expected != (self.target.target_id if self.target else None):
            raise ValueError("conflict")
        # A delayed retry after cancellation must not resurrect a consumed choice.
        if check and market in data["used"]:
            raise ValueError("stale_target")
        # No clipboard/HUD publication until the private link is committed. A
        # competing selection, revoke or expiry invalidates a waiting writer.
        version = self.version

        def current_selection():
            if check:
                check()
            if self.version != version:
                raise ValueError("conflict")
            if self.search.views.lookup(revision) is not view or time.monotonic() >= data["expires"]:
                raise ValueError("stale_target")

        await asyncio.to_thread(self.search.save_port, view, port, flight["context"], "last", current_selection)
        current_selection()
        data["used"].add(market)
        self.context, self.floor = flight["context"], flight["data_revision"]
        self.ticket, self.created = ticket, time.monotonic()
        self.target = Destination(target_id=uuid4().hex, selected_by="mcp" if check else "command",
            system=port.system, system_address=address, name=port.name, market_id=market,
            source=port.source, source_time=port.source_time)
        self.version += 1
        state = self.project(flight)
        return state if check else self.local(state)
