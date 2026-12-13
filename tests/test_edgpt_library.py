"""Private Command flows over the real Collector, projection, and SQLite store."""
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pysqlite3
import test_edgpt_stations as station
from test_edgpt_stations import BIG, SCO, ipc

from marvin.core.storage import Store
from marvin.edgpt.descriptor import SCHEMA
from marvin.edgpt.galaxy import GalaxySearch
from marvin.edgpt.knowledge import Notebook
from marvin.edgpt.projections import rebuild


class Library(unittest.IsolatedAsyncioTestCase):
    setUp = station.Stations.setUp

    async def call(self, action, **fields):
        fields.setdefault("pilot", self.f.page()["flight"]["context"])
        reply = await self.g.command(ipc(action, **fields))
        if action in ("verify", "start"):
            await self.g.task
            reply = await self.g.command(ipc("read"))
            self.assertEqual(reply["status"], "done")
            return reply["page"]
        return reply

    async def rows(self, shelf="favorite"):
        return (await self.call("library", shelf=shelf))["items"]

    async def pin(self, page, index=0):
        row = page["items"][index]
        fields = dict(market_id=row["market_id"], system_address=row["system_address"],
                      search_revision=page["revision"])
        await self.call("favorite", **fields)
        return fields

    async def test_recent_explicit_distinct_queries_only(self):
        await self.call("start", trader="raw")
        await self.g.search(self.q, grant=1)
        self.assertFalse(await self.rows("history"))
        for i in range(31):
            await self.call("start", remember=True, max_ls=i)
        for order in (["repair", "refuel"], ["refuel", "repair"]):
            await self.call("start", remember=True, services=order, pad="auto",
                            sort="arrival_ls", max_ly=20, max_ls=500)
        self.f.append(("FSDJump", dict(StarSystem="Home", SystemAddress=20, StarPos=[2,0,0])))
        await self.call("start", remember=True, services=["repair","refuel"], pad="auto",
                        sort="arrival_ls", max_ly=20, max_ls=500)
        await self.call("start", remember=True, origin="Sol", module=SCO)
        await self.call("start", remember=True, system={"name":"Sol","body_type":"star"})
        rows = await self.rows("history")
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["filters"]["system"], {"name":"Sol","body_type":"star"})
        self.assertEqual(rows[1]["filters"]["module"], SCO)
        self.assertEqual(rows[1]["filters"]["origin"], "Sol")
        self.assertIsNone(rows[2]["filters"]["origin"])
        self.assertEqual(rows[2]["anchor"], "Home")
        self.assertEqual(rows[3]["filters"]["max_ls"], 30)
        self.assertEqual(rows[-1]["filters"]["max_ls"], 4)
        self.assertEqual((await self.call("start", **rows[1]["filters"]))["origin"], "Sol")
        self.assertEqual((await self.call("start", **rows[2]["filters"]))["origin"], "Home")
        self.assertFalse(self.calls)

    async def test_profile_restart_no_auto_activation_and_independent_delete(self):
        page = await self.call("start", trader="raw", remember=True)
        fields = await self.pin(page)
        await self.pin(page)
        self.assertEqual(len(await self.rows()), 1)
        await self.call("guide", **fields)
        target = self.g.guidance.target
        self.assertEqual(target.market_id, str(BIG))
        await self.g.guidance.cancel(target.target_id)
        self.assertFalse(Notebook(self.f.store).search({},False,None,20)["entries"])
        rebuild(self.f.store)
        store = Store(self.f.store.path.parent,"edgpt")
        self.addCleanup(store.close)
        self.f.module.store = self.f.module.game.store = store
        self.g = GalaxySearch(self.f.module)
        self.assertIsNone((await self.g.guidance.get()).target)
        last, favorite = await self.rows()
        self.assertEqual([last["kind"],favorite["kind"]], ["last","favorite"])
        self.assertEqual(len(await self.rows("history")), 1)
        await self.call("forget", entry=last["key"], shelf="favorite")
        self.assertEqual(await self.rows(), [favorite])
        checked = await self.call("verify", entry=favorite["key"])
        self.assertEqual(checked["items"][0]["market_id"],str(BIG))
        self.assertIsNone(self.g.guidance.target)
        await self.call("guide", **dict(fields, search_revision=checked["revision"]))
        self.assertNotEqual(target.target_id, self.g.guidance.target.target_id)
        await self.call("forget", entry=favorite["key"])
        self.assertEqual([r["kind"] for r in await self.rows()],["last"])
        old = self.f.page()["flight"]["context"]
        self.f.append(("NewCommander", {"FID":"F-OTHER","Name":"Other"}),
                      ("LoadGame", {"FID":"F-OTHER","Commander":"Other","ShipID":19}))
        self.assertFalse(await self.rows())
        self.assertFalse(await self.rows("history"))
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.call("library", pilot=old)
        with self.assertRaisesRegex(ValueError,"not_found"):
            await self.call("verify", entry=last["key"])

    async def test_ship_change_and_recheck_before_confirmation(self):
        self.f.append(("Loadout", {"Ship":"python_nx","ShipID":73,"Modules":[]}))
        page = await self.call("start",trader="raw")
        fields = await self.pin(page, 1)
        self.assertEqual(fields["market_id"],str(BIG+3))
        key = (await self.rows())[0]["key"]
        check = await self.call("verify",entry=key)
        self.assertEqual(check["items"][0]["eligibility"],"eligible")
        self.f.append(("Loadout", {"Ship":"anaconda","ShipID":42,"Modules":[]}))
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.call("guide", **dict(fields,search_revision=check["revision"]))
        self.assertFalse((await self.call("verify",entry=key))["items"])
        self.assertFalse(self.calls)

    async def test_access_lease_expiry_no_egress_and_no_mcp_bookmark_write(self):
        self.g.configure("mcp")
        page = await self.call("start",external=True,trader="raw")
        fields = await self.pin(page)
        row, = await self.rows()
        self.assertNotIn("services", row)
        self.assertNotIn("distance_ly", row)
        check = await self.call("verify",entry=row["key"])
        self.assertTrue(check["cached"])
        self.assertEqual(check["items"][0]["name"], "Example")
        key = next(iter(self.g.spansh.cache))
        stamp, facts = self.g.spansh.cache[key]
        self.g.spansh.cache[key] = stamp-301, facts
        self.assertFalse((await self.call("verify",entry=row["key"]))["items"])
        self.g.configure("off")
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.call("guide", **dict(fields, search_revision=check["revision"]))
        self.assertFalse((await self.call("verify",entry=row["key"]))["items"])
        self.assertEqual(len(self.calls),1)
        remote = await self.g.search(self.q,grant=7)
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.call("favorite", search_revision=remote.revision, market_id=str(BIG),system_address="100")
        def denied():
            raise ValueError("permission_denied")
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            await self.g.guidance.set(remote.revision,"100",str(BIG),grant=7,check=denied)
        self.assertEqual(await self.rows(), [row])
        await self.g.guidance.set(remote.revision,"100",str(BIG),grant=7,check=lambda:1)
        self.assertEqual([r["kind"] for r in await self.rows()], ["last","favorite"])
        self.assertFalse(await self.rows("history"))

    def test_upgrade_v5_and_reject_downgrade(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        old = {"edgpt":(SCHEMA[0], SCHEMA[1][:5])}
        with closing(Store(folder,"edgpt",schemas=old)) as prev:
            prev.run(lambda db: db.execute("INSERT INTO knowledge_requests VALUES('a','b','c')"))
        with closing(Store(folder,"edgpt")) as current:
            self.assertEqual(current.db.execute("SELECT response FROM knowledge_requests").fetchone()[0],"c")
            self.assertEqual(current.db.execute("SELECT count(*) FROM knowledge_galaxy").fetchone()[0],0)
        with closing(pysqlite3.connect(folder/"backups/before-v5/edgpt.sqlite")) as backup:
            self.assertEqual(backup.execute("pragma user_version").fetchone()[0],5)
            self.assertEqual(backup.execute("SELECT response FROM knowledge_requests").fetchone()[0],"c")
        with self.assertRaises(ValueError):
            Store(folder,"edgpt",schemas=old)
