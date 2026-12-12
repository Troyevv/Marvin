"""E1 and E2 through real Collector/projections, in-process IPC and an offline provider."""
import asyncio
import json
import time
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import test_edgpt_cockpit as cockpit
from pydantic import ValidationError

from marvin.core.ipc import StationSearch
from marvin.edgpt.galaxy import GalaxySearch
from marvin.edgpt.projections import rebuild
from marvin.edgpt.spansh import Spansh, URL
from marvin.edgpt.stations import StationFilter

SCO = {"name":"Frame Shift Drive", "class":6, "rating":"A", "variant":"SCO"}
STANDARD = "Int_Hyperdrive_Size6_Class5"
OFFER = {"category":"standard", "name":"Frame Shift Drive (SCO)", "class":6, "rating":"A",
         "ed_symbol":"Int_Hyperdrive_Overcharge_Size6_Class5"}
SOL = 10477373803
BIG = 2**63 + 95
TRADERS = ["raw", "manufactured", "encoded"]


def response(**changes):
    port = dict(type="Orbis Starport", name="Example", market_id=BIG, system_name="Example System",
                system_id64=BIG + 1, distance=5, distance_to_arrival=456, large_pads=2,
                material_trader="Raw", updated_at=datetime.now(UTC).isoformat(),
                services=[{"name": "Repair"}, {"name": "Refuel"}, {"name": "Material Trader"}])
    return {"reference": {"name": "Sol", "id64": SOL}, "results": [{**port, **changes}], "count": 40}


def ipc(action, **kwargs):
    return StationSearch(op="edgpt_station_search", panel_token="a"*64, intent="d"*32, action=action, **kwargs)


class Stations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.f = cockpit.Flight()
        self.addCleanup(f.doCleanups)
        f.setUp()
        events = [("Loadout", {"Ship": "anaconda", "ShipID": 42, "Modules": []})]
        for i, trader in enumerate([*TRADERS, "raw", None, None, None]):
            system = dict(StarSystem=f"Star {i}", SystemAddress=100+i, StarPos=[i+1, 0, 0])
            dock = dict(StationType="FleetCarrier" if i == 6 else "Coriolis",
                        MarketID=BIG+i, StationName=f"Station {i}", DistFromStarLS=500-i*50,
                        StationServices=["Repair", "Refuel", "MaterialTrader"], **system)
            if i != 5:
                dock["LandingPads"] = dict(Small=2, Medium=1, Large=int(i != 3))
            events.extend([("FSDJump", system), ("Docked", dock)])
            if trader:
                events.append(("MaterialTrade", dict(MarketID=BIG+i, TraderType=trader.title(),
                    Paid={"Material":"iron","Quantity":1}, Received={"Material":"carbon","Quantity":2})))
        f.append(*events, ("FSDJump", dict(StarSystem="Sol", SystemAddress=SOL, StarPos=[0, 0, 0])))
        self.g = GalaxySearch(f.module)
        self.calls = []
        self.result = httpx.Response(200, json=response())

        def serve(request):
            self.calls.append(request)
            if isinstance(self.result, Exception):
                raise self.result
            return self.result
        self.g.spansh = Spansh(httpx.MockTransport(serve))
        self.q = StationFilter(trader="raw")

    async def test_module_is_one_offer_and_has_its_own_clock(self):
        self.g.configure("mcp")
        query = StationFilter(module=SCO, services=["repair"])
        stamp = datetime.now(UTC).isoformat()
        old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
        port = response(outfitting_updated_at=stamp, modules=[OFFER])["results"][0]
        ports = [
            port, dict(port, modules=[dict(OFFER, **{"class": 5}), dict(OFFER, rating="C"),
                                      dict(OFFER, name="Frame Shift Drive", ed_symbol=STANDARD)]),
            dict(port, modules=[], has_outfitting=True),
            dict(port, modules=[dict(OFFER, ed_symbol=STANDARD)]),
            dict(port, modules=[dict(OFFER, category="mercgear")]),
            dict(port, large_pads=0), dict(port, type="Fleet Carrier"),
            dict(port, outfitting_updated_at=old, distance=1),
            dict(port, outfitting_updated_at=None), dict(port, large_pads=None),
            dict(port, services=[{"name":"Outfitting"}]), dict(port, name="Stronghold Carrier"),
        ]
        self.result = httpx.Response(200, json=dict(response(), count=len(ports),
            results=[dict(row, market_id=BIG+i) for i, row in enumerate(ports)]))
        page = await self.g.search(query, limit=1)
        self.assertEqual(page.total, 4)
        first, = page.items
        self.assertEqual(first.eligibility, "eligible")
        self.assertEqual(first.matched_module.model_dump(), dict(SCO, ed_symbol=OFFER["ed_symbol"]))
        self.assertEqual(first.outfitting_updated_at, stamp)
        filters = json.loads(self.calls[0].content)["filters"]
        self.assertEqual(filters["modules"], [{"name":{"value":[OFFER["name"]]},
                       "class":{"value":[6]}, "rating":{"value":["A"]}}])
        normal = StationFilter(module=dict(SCO, variant=None), services=["repair"])
        with self.assertRaisesRegex(ValueError, "stale_cursor"):
            await self.g.search(normal, cursor=page.next_cursor)
        tail = await self.g.search(query, cursor=page.next_cursor)
        self.assertEqual([x.freshness for x in tail.items], ["stale", "unknown", "recent"])
        self.assertIsNone(tail.items[1].model_dump()["outfitting_updated_at"])
        for row in tail.items:
            self.assertEqual(row.eligibility, "unverified")
            with self.assertRaisesRegex(ValueError, "stale_target"):
                await self.g.guidance.set(page.revision, row.system_address, row.market_id)
        self.assertTrue((await self.g.search(query)).cached)
        self.g.spansh.next_call = 0
        base = await self.g.search(normal)
        self.assertEqual([row.market_id for row in base.items], [str(BIG+1)])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(base.cached)

    async def test_fuel_scoop_cache_failure_never_refreshes_equipment(self):
        self.g.configure("command")
        query = StationFilter(module={"name":"Fuel Scoop","class":6,"rating":"A"})
        stamp = datetime.now(UTC).isoformat()
        offer = dict(query.module.model_dump(exclude_none=True), category="internal",
                     ed_symbol="Int_FuelScoop_Size6_Class5")
        self.result = httpx.Response(200, json=response(modules=[offer], outfitting_updated_at=stamp))
        fresh = await self.g.search(query)
        self.assertEqual(fresh.items[0].eligibility, "eligible")
        adapter = self.g.spansh
        key, = adapter.cache
        _, result = adapter.cache[key]
        adapter.cache[key] = time.monotonic() - adapter.TTL, result
        adapter.next_call = 0
        self.result = httpx.Response(429, headers={"Retry-After":"45"})
        stale = await self.g.search(query)
        self.assertTrue(stale.cached)
        self.assertEqual(stale.retry_after_s, 45)
        port, = stale.items
        self.assertEqual((port.outfitting_updated_at, port.eligibility), (stamp, "unverified"))
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.g.guidance.set(stale.revision, port.system_address, port.market_id)
        adapter.cache[key] = time.monotonic() - adapter.MAX_AGE, result
        self.assertFalse((await self.g.search(query)).items)
        self.assertEqual(len(self.calls), 2)

    async def test_outfitting_projection_latest_only_and_station_ipc(self):
        cmd = ipc("start", module=SCO)
        query = StationFilter(module=SCO)
        self.assertFalse((await self.g.search(query)).items)
        event = dict(MarketID=BIG, StationName="Station 0", StarSystem="Star 0",
                     Items=[{"id":42, "Name":OFFER["ed_symbol"]}])
        self.f.append(("Outfitting", event))
        await self.g.command(cmd)
        await self.g.task
        page = (await self.g.command(ipc("read")))["page"]
        self.assertEqual(page["source"], "Journal")
        item, = page["items"]
        self.assertEqual(item["matched_module"]["class"], 6)
        self.assertEqual(item["matched_module"]["variant"], "SCO")
        self.assertEqual(item["eligibility"], "eligible")
        self.assertTrue(item["outfitting_updated_at"])
        self.assertFalse((await self.g.search(StationFilter(module=dict(SCO,variant=None)))).items)
        self.f.append(("Outfitting", dict(event, Items=[])))
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.g.guidance.set(page["revision"], item["system_address"], item["market_id"])
        self.assertFalse((await self.g.search(query)).items)
        self.assertFalse(self.calls)

    async def test_module_only_service_and_network_errors_cannot_create_offers(self):
        for bad in ({"class":True}, {"class":9}, {"class":-1}, {"name":" "},
                    {"rating":"AA"}, {"variant":"\n"}, {"extra":1}):
            with self.assertRaises(ValidationError):
                StationFilter(module=dict(SCO, **bad))
        self.g.configure("command")
        q = StationFilter(module=SCO)
        for response_code, reason in [(200,"schema_changed"),(429,"rate_limited"),(503,"server_error")]:
            self.g.spansh.next_call = self.g.spansh.blocked_until = 0
            self.result = httpx.Response(response_code, json=response(services=[{"name":"Outfitting"}]))
            page = await self.g.search(q)
            self.assertEqual(page.provider, reason)
            self.assertFalse(page.items)

    async def test_journal_filter_sort_ship_and_replay(self):
        for i, trader in enumerate(TRADERS):
            page = await self.g.search(StationFilter(trader=trader))
            self.assertEqual((page.origin, page.origin_mode, page.ship_pad), ("Sol", "live", "L"))
            self.assertEqual([(s.market_id, s.distance_ly, s.eligibility) for s in page.items],
                             [(str(BIG+i), i+1, "eligible")])
        q = StationFilter(services=["repair","refuel"])
        page = await self.g.search(q, sort="arrival_ls")
        self.assertEqual([s.name for s in page.items], ["Station 4","Station 2","Station 1","Station 0","Station 5"])
        self.assertEqual(page.items[-1].reasons, ["pad_unknown"])
        self.assertFalse((await self.g.search(StationFilter(services=["shipyard","repair"]))).items)
        self.assertFalse((await self.g.search(StationFilter(max_ls=10))).items)
        first = await self.g.search(q, limit=2)
        tail = await self.g.search(q, cursor=first.next_cursor)
        self.assertEqual(first.items + tail.items, (await self.g.search(q)).items)
        with self.assertRaisesRegex(ValueError, "stale_cursor"):
            await self.g.search(q, cursor=first.next_cursor, origin="Star 4")
        rebuild(self.f.store)
        self.assertEqual((await self.g.search(q)).items, first.items + tail.items)
        with self.assertRaisesRegex(ValueError, "stale_cursor"):
            await self.g.search(q, cursor=first.next_cursor)
        self.f.append(("Loadout", {"Ship":"python","ShipID":73,"Modules":[]}))
        page = await self.g.search(self.q, origin="star 4")
        self.assertEqual((page.ship_pad, page.origin_mode), ("M", "manual"))
        self.assertEqual([r.name for r in page.items], ["Station 3", "Station 0"])
        self.assertIn("unknown_origin", (await self.g.search(q, origin="Anywhere")).limitations)
        self.f.append(("FSDJump", dict(StarSystem="Star 4", SystemAddress=801, StarPos=[10, 0, 0])))
        self.assertIn("ambiguous_origin", (await self.g.search(q, origin="Star 4")).limitations)
        self.assertFalse(self.calls)

    async def test_opt_in_command_paging_and_egress(self):
        with self.assertRaises(ValidationError):
            StationSearch(op="edgpt_station_search", action="access", intent="d"*32, access="mcp")
        await self.g.search(self.q)
        await self.g.command(ipc("access", access="command"))
        await self.g.search(self.q, grant=3)
        await self.g.search(self.q, external=False)
        self.assertFalse(self.calls)
        cmd = ipc("start", external=True, trader="raw", services=["repair","refuel"], max_ly=70, max_ls=1200)
        self.assertEqual((await self.g.command(cmd))["status"], "loading")
        await self.g.task
        reply = await self.g.command(ipc("read"))
        port, = reply["page"]["items"]
        self.assertEqual(port["market_id"], str(BIG))
        self.assertIn("limited_sample", reply["page"]["limitations"])
        req, = self.calls
        self.assertEqual((req.method, str(req.url)), ("POST", URL))
        data = json.loads(req.content)
        self.assertEqual(set(data), {"reference_system","filters","sort","size","page"})
        self.assertEqual(data["reference_system"], "Sol")
        self.assertEqual(set(data["filters"]), {"type","services","distance","distance_to_arrival",
                                                "has_large_pad","material_trader"})
        self.assertEqual(data["size"], 12)
        await self.g.command(cmd)
        await self.g.command(ipc("cancel"))
        self.assertEqual((await self.g.command(ipc("read")))["status"], "cancelled")
        await self.g.command(ipc("access", access="off"))
        self.assertFalse(self.g.spansh.cache)
        self.assertEqual(len(self.calls), 1)

    async def test_guidance_only_accepts_current_displayed_and_verified_items(self):
        guide = self.g.guidance
        page = await self.g.search(StationFilter(), limit=1)
        first, = page.items
        key = page.revision
        for address, market in (("101",str(BIG+1)), ("100",str(BIG+5))):
            with self.assertRaisesRegex(ValueError, "stale_target"):
                await guide.set(key, address, market)
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await guide.set(key, first.system_address, first.market_id, grant=1, check=lambda: 1)
        tail = await self.g.search(StationFilter(), cursor=page.next_cursor)
        bad = tail.items[-1]
        self.assertEqual(bad.eligibility, "unverified")
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await guide.set(key, bad.system_address, bad.market_id)
        self.g.views.lookup(key).context["expires"] = 0
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await guide.set(key, first.system_address, first.market_id)
        page = await self.g.search(self.q)
        self.f.append(("FSDJump", dict(StarSystem="Elsewhere", SystemAddress=555, StarPos=[4, 0, 0])))
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await guide.set(page.revision, first.system_address, first.market_id)
        self.assertIsNone(guide.target)

    async def test_guidance_session_scope_and_revocation_while_setting(self):
        guide = self.g.guidance
        page = await self.g.search(self.q, grant=1)
        args = page.revision, "100", str(BIG)
        def revoke():
            raise ValueError("permission_denied")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await guide.set(*args, grant=1, check=revoke)
        self.assertIsNone(guide.target)
        await guide.set(*args, grant=1, check=lambda: 123)
        flight = self.f.page()["flight"]
        self.assertEqual(guide.project(dict(flight, docked_market=str(BIG))).status, "awaiting_route")
        self.assertEqual(guide.project(dict(flight, context="another-profile")).status, "none")
        self.assertIsNone((await guide.get()).target)
        page = await self.g.search(self.q)
        await guide.set(page.revision, "100", str(BIG))
        guide.created -= 11
        self.assertEqual((await guide.get()).target.clipboard, "failed")
        self.f.append(("Shutdown",{}))
        self.assertIsNone((await guide.get()).target)

    async def test_429_stale_and_negative_cache(self):
        self.g.configure("mcp")
        a, b = await asyncio.gather(*(self.g.search(self.q, grant=1) for _ in range(2)))
        self.assertEqual(a.items, b.items)
        self.assertNotEqual(a.cached, b.cached)
        adapter = self.g.spansh
        key = next(iter(adapter.cache))
        adapter.cache[key] = time.monotonic()-301, adapter.cache[key][1]
        adapter.next_call = 0
        self.result = httpx.Response(429, headers={"Retry-After":"90"})
        page = await self.g.search(self.q, grant=1)
        self.assertEqual((page.provider, page.retry_after_s, page.cached), ("rate_limited",90,True))
        self.assertEqual(page.items[0].freshness, "stale")
        self.assertEqual(page.items[0].eligibility, "unverified")
        adapter.cache[key] = time.monotonic()-3601, adapter.cache[key][1]
        self.assertEqual((await self.g.search(self.q, grant=1)).source, "Journal")
        self.assertEqual(len(self.calls), 2)
        adapter.next_call = adapter.blocked_until = 0
        self.result = httpx.Response(200, json={**response(), "results":[], "count":0})
        self.assertEqual((await self.g.search(self.q)).items, [])
        self.assertTrue((await self.g.search(self.q)).cached)
        self.assertEqual(len(self.calls), 3)

    async def test_reject_bad_response_and_unavailable_source(self):
        self.g.configure("command")
        for result, reason in [
            (httpx.ReadTimeout("test"), "timeout"), (httpx.ConnectError("test"), "offline"),
            (httpx.Response(503), "server_error"), (httpx.Response(302), "provider_rejected"),
            (httpx.Response(200, content=b"not json"), "schema_changed"),
            (httpx.Response(200, json=response(market_id=True)), "schema_changed"),
            (httpx.Response(200, json={**response(), "reference":{"name":"Sol","id64":77}}), "ambiguous_origin"),
            (httpx.Response(200, content=b"A"*2048), "response_too_large"),
        ]:
            self.g.spansh.next_call = self.g.spansh.blocked_until = 0
            self.result = result
            with patch("marvin.edgpt.spansh.MAX_BYTES", 1024):
                page = await self.g.search(self.q)
            self.assertEqual((page.provider,page.source), (reason,"Journal"))
        self.f.module.game_running = False
        self.assertEqual((await self.g.search(self.q)).provider, "confirm_origin")

    async def test_revoke_in_flight_or_move(self):
        for mode in ("access","grant","jump"):
            self.g.configure("mcp")
            self.g.spansh.next_call = 0
            allowed = True

            def check():
                if not allowed:
                    raise ValueError("permission_denied")

            def serve(request):
                nonlocal allowed
                if mode == "access":
                    self.g.configure("off")
                elif mode == "grant":
                    allowed = False
                else:
                    self.f.append(("FSDJump", dict(StarSystem="Away", SystemAddress=802, StarPos=[1,0,0])))
                return httpx.Response(200, json=response())

            self.g.spansh.transport = httpx.MockTransport(serve)
            with self.assertRaisesRegex(ValueError, "stale_cursor" if mode=="jump" else "permission_denied"):
                await self.g.search(self.q, grant=1, check_grant=check)
            if mode != "jump":
                self.assertFalse(self.g.spansh.cache)
