"""E3 exercises real projections and shared panel/MCP search with synthetic HTTP."""
import asyncio
import json
import unittest
from datetime import UTC, datetime, timedelta

import httpx
from test_edgpt_stations import BIG, SOL, ipc, response
import test_edgpt_stations
from marvin.edgpt.stations import StationFilter


class Atlas(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = sample = test_edgpt_stations.Stations()
        # Reuse the enclosing test's runner, but never transfer its ownership.
        sample._asyncioRunner = self._asyncioRunner
        def cleanup():
            try:
                self.assertTrue(sample.doCleanups(), "station fixture cleanup failed")
                self.assertFalse(sample.f.store.path.parent.exists(), "station fixture profile leaked")
            finally:
                sample._asyncioRunner = None
        self.addCleanup(cleanup)
        sample.setUp()
        self.g, self.f = sample.g, sample.f
        self.now = datetime.now(UTC).isoformat()
        self.f.append(("Loadout", {"Ship":"python_nx", "ShipID":73, "Modules":[]}))

    async def test_shipyard_offer_identity_clock_and_guidance(self):
        self.g.configure("command")
        mk = dict(name="Python MkII",symbol="Python_NX")
        old = (datetime.now(UTC)-timedelta(days=8)).isoformat()
        p = response(ships=[mk], shipyard_updated_at=self.now, large_pads=0, medium_pads=2)["results"][0]
        rows = [p, dict(p, ships=[]), dict(p, ships=[dict(mk,symbol="Python"),dict(mk,name="Python")]),
                dict(p, medium_pads=0), dict(p, type="Fleet Carrier"), dict(p, shipyard_updated_at=old),
                dict(p, shipyard_updated_at=None), dict(p, has_shipyard=False)]
        self.fixture.result=httpx.Response(200,json=dict(response(),results=[
            dict(r,market_id=BIG+i) for i,r in enumerate(rows)]))
        page=await self.g.search(StationFilter(ship="Python Mk II"))
        self.assertEqual(page.ship_pad,"M")
        self.assertEqual([r.market_id for r in page.items],[str(BIG+i) for i in (0,5,6)])
        a,b,c=page.items
        self.assertEqual(a.matched_ship.ed_symbol,"Python_NX")
        self.assertEqual(a.shipyard_updated_at,self.now)
        self.assertEqual(json.loads(self.fixture.calls[0].content)["filters"]["ships"],[{"name":{"value":["Python MkII"]}}])
        for rejected in (b,c):
            self.assertEqual(rejected.eligibility,"unverified")
            with self.assertRaisesRegex(ValueError,"stale_target"):
                await self.g.guidance.set(page.revision,rejected.system_address,rejected.market_id)
        self.assertEqual((await self.g.guidance.set(page.revision,a.system_address,a.market_id))["guidance"]["target"]["market_id"],a.market_id)
        self.g.spansh.next_call=0
        self.assertFalse((await self.g.search(StationFilter(ship="Python"))).items)

    async def test_local_yard_latest_snapshot(self):
        event=dict(MarketID=BIG,StarSystem="Star 0",StationName="Station 0",
                   PriceList=[dict(id=1,ShipType="Python_NX",ShipPrice=100)])
        self.f.append(("Shipyard",event))
        await self.g.command(ipc("start",ship="python_nx"))
        await self.g.task
        page=(await self.g.command(ipc("read")))["page"]
        port,=page["items"]
        self.assertEqual(port["matched_ship"]["name"],"Python Mk II")
        self.assertFalse((await self.g.search(StationFilter(ship="Python"))).items)
        self.f.append(("Shipyard",dict(event,PriceList=[])))
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.g.guidance.set(page["revision"],port["system_address"],port["market_id"])
        self.assertFalse(self.fixture.calls)

    async def chart(self, *, limit=10, cursor=None, **filters):
        from marvin.core.station_search import SystemFilter
        return await self.g.search(StationFilter(),system=SystemFilter(**filters),limit=limit,cursor=cursor)

    async def test_current_local_tree_projection_and_view(self):
        self.f.append(*[("Scan",dict(StarSystem="Sol", SystemAddress=SOL, BodyID=i, BodyName=f"Sol {i}",
            **(dict(StarType="G") if i==0 else dict(PlanetClass="Icy body",SurfaceGravity=9.80665,
               Landable=False,Parents=[{"Star":0} if i==1 else {"Planet":1}])))) for i in range(45)])
        await self.g.command(ipc("start",system={}))
        await self.g.task
        page=(await self.g.command(ipc("read")))["page"]
        self.assertEqual(page["system"]["system_address"],str(SOL))
        self.assertEqual((len(page["items"]),page["total"]),(40,45))
        self.assertEqual(page["items"][1]["parent_id"],"0")
        self.assertEqual(page["items"][2]["gravity_g"],1)
        self.assertEqual(page["items"][2]["landable"],False)
        self.assertIn("partial_body_coverage",page["limitations"])
        self.assertEqual((await self.chart(cursor=page["next_cursor"])).items[0].body_id,"40")
        moon,=(await self.chart(name="sol",body_type="moon",body_name="SOL 4",body_id="42")).items
        self.assertEqual(moon.parent_id,"1")
        ports=await self.chart(system_address="100")
        self.assertEqual(ports.ports[0].market_id,str(BIG))
        self.assertFalse((await self.chart(name="Sol",system_address="100")).system)
        self.assertEqual(len((await self.chart(name="Star")).candidates),7)
        self.assertFalse(self.fixture.calls)
        self.f.append(("Loadout",dict(Ship="anaconda",ShipID=3,Modules=[])))
        with self.assertRaisesRegex(ValueError,"stale_cursor"):
            await self.chart(cursor=page["next_cursor"])
        self.f.append(("FSDJump",dict(StarSystem="Far",SystemAddress=BIG,StarPos=[4,5,6])))
        changed=await self.chart()
        self.assertEqual((changed.system.name,changed.ship_pad),("Far","L"))
        self.assertFalse(changed.items)

    async def test_three_calls_cache_ids_and_unknowns(self):
        self.g.configure("command")
        origin=dict(id64=BIG,name="Test",x=0,y=0,z=0)
        responses=[dict(count=22,results=[origin]),dict(record=dict(origin,body_count=8,needs_permit=True)),
            dict(count=24,results=[
                dict(id64=BIG+i,body_id=i,system_id64=BIG,name=f"Test {i}",type="Planet" if i else "Star",
                     parents=[] if not i else [dict(id64=BIG+parent,type=kind)])
                for i,(parent,kind) in enumerate([(0,""),(0,"Star"),(1,"Planet"),(77,"Null")])])]
        def serve(request):
            self.fixture.calls.append(request)
            self.g.spansh.next_call=0
            return httpx.Response(200,json=responses.pop(0))
        self.g.spansh.transport=httpx.MockTransport(serve)
        page=await self.chart(name="Test")
        self.assertEqual(page.known_bodies,4)
        self.assertEqual([v.parent_id for v in page.items],[None,"0","1",None])
        self.assertIn("unresolved_parent",page.items[-1].limitations)
        self.assertEqual(page.system.system_address,str(BIG))
        self.assertTrue(page.system.needs_permit)
        self.assertIsNone(page.items[1].gravity_g)
        self.assertIsNone(page.items[1].landable)
        self.assertIn("limited_bodies",page.limitations)
        self.assertEqual([c.method for c in self.fixture.calls],["GET","GET","POST"])
        self.assertEqual(json.loads(self.fixture.calls[-1].content)["filters"],{"system_id64":{"value":[BIG]}})
        cached=await self.chart(name="Test",body_type="moon")
        self.assertTrue(cached.cached)
        self.assertEqual([v.body_id for v in cached.items],["2"])
        self.assertEqual(len(self.fixture.calls),3)
        self.g.configure("off")
        self.assertFalse(self.g.spansh.cache)
        self.assertFalse((await self.chart(name="Test")).system)

    async def test_partial_outage_wrong_ids_stale_and_cancellation(self):
        self.g.configure("command")
        self.fixture.result=httpx.Response(200,json=dict(record=dict(name="Sol",id64=SOL+1)))
        self.assertEqual((await self.chart()).provider,"ambiguous_origin")
        self.g.spansh.next_call=0
        self.fixture.result=httpx.Response(200,json=dict(record=dict(name="Sol",id64=SOL)))
        page=await self.chart()
        self.assertEqual(page.system.source,"Spansh")
        self.assertEqual(page.provider,"schema_changed")
        self.assertFalse(page.items)
        self.g.spansh.TTL=0
        self.assertIn("expired_cache",(await self.chart()).limitations)
        for reply,expected in [(httpx.ReadTimeout(""),"timeout"),(httpx.ConnectError(""),"offline"),
                               (httpx.Response(429,headers={"Retry-After":"12"}),"rate_limited")]:
            self.g.spansh.next_call=self.g.spansh.blocked_until=0
            self.g.spansh.cache.clear()
            self.fixture.result=reply
            page=await self.chart()
            self.assertEqual((page.provider,page.system.name,page.source),(expected,"Sol","Journal"))
        self.assertEqual(page.retry_after_s,12)
        self.g.spansh.next_call=self.g.spansh.blocked_until=0
        started=asyncio.Event()
        async def wait(request):
            started.set()
            await asyncio.sleep(20)
        self.g.spansh.transport=httpx.MockTransport(wait)
        await self.g.command(ipc("start",system={},external=True))
        pending=self.g.task
        await asyncio.wait_for(started.wait(),2)
        await self.g.command(ipc("cancel"))
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertFalse(self.g.spansh.cache)

    async def test_ambiguous_names_conflicts_and_context_during_fetch(self):
        self.g.configure("command")
        self.fixture.result=httpx.Response(200,json={"count":1,"results":[dict(name="Sol",id64=BIG)]})
        result=await self.chart(name="Sol")
        self.assertIsNone(result.system)
        self.assertEqual({s.system_address for s in result.candidates},{str(SOL),str(BIG)})
        self.assertEqual(len(self.fixture.calls),1)
        self.g.spansh.next_call=0
        async def switch(request):
            self.f.append(("FSDJump",dict(StarSystem="Other",SystemAddress=42,StarPos=[6,7,8])))
            return httpx.Response(200,json={"record":dict(name="Sol",id64=SOL)})
        self.g.spansh.transport=httpx.MockTransport(switch)
        with self.assertRaisesRegex(ValueError,"stale_cursor"):
            await self.chart()
        self.assertFalse(any(key[1]=="bodies" for key in self.g.spansh.cache))
        self.g.spansh.next_call=0
        async def revoke(request):
            self.g.configure("off")
            return httpx.Response(200,json={"record":dict(name="Other",id64=42)})
        self.g.spansh.transport=httpx.MockTransport(revoke)
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            await self.chart()
        self.assertFalse(self.g.spansh.cache)

    async def test_malformed_data_and_conflicting_body_facts(self):
        from marvin.core.station_search import SystemFilter
        from marvin.edgpt.atlas import assemble, AtlasPage, Body, SystemCard
        from marvin.edgpt.spansh import decode_atlas, Unavailable
        star=dict(system_id64=SOL,id64=SOL,type="Star",body_id=0,name="Sol")
        for rows in ([star,star],[dict(star,system_id64=BIG)]):
            with self.assertRaises(Unavailable):
                decode_atlas("bodies",str(SOL),dict(count=len(rows),results=rows))
        page=AtlasPage(origin_mode="manual",system=SystemCard(name="Sol",system_address=str(SOL),source="Journal"))
        facts={"0":Body(body_id="0",name="Sol",kind="star",source="Journal",source_time=self.now),
               "1":Body(body_id="1",name="Sol 1",parent_id="2",kind="planet",source="Journal",source_time=None),
               "2":Body(body_id="2",name="Sol 2",parent_id="1",kind="moon",source="Journal",source_time=None)}
        other={"0":Body(body_id="0",name="Wrong",kind="planet",source="Spansh",source_time=self.now)}
        rows=assemble(page,SystemFilter(),(facts,{}),(other,{}))
        self.assertIn("body_identity_conflict",page.limitations)
        self.assertEqual(rows[0].name,"Sol")
        self.assertTrue(all(r.parent_id is None for r in rows))
        self.assertTrue(all("unresolved_parent" in r.limitations for r in rows[1:]))
        self.g.configure("command")
        self.fixture.result=httpx.Response(200,json={"record":dict(star,stations=[None])})
        self.assertEqual((await self.chart()).provider,"schema_changed")
