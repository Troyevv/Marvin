"""X3. Synthetic Journal through the collector, projections and HUD."""

import unittest

import test_edgpt_cockpit

from marvin.edgpt.projections import rebuild

# Journal v38 §12.24. No scan system or body in this sale.
TUBUS = dict(Genus="$Codex_Ent_Tubus_Genus_Name;", Species="$Codex_Ent_Tubus_01_Name;",
             Variant="$Codex_Ent_Tubus_01_A_Name;")
SALE = dict(**TUBUS, Value=2415500, Bonus=9662000)


class Sale(unittest.TestCase):
    def setUp(self):
        self.f = test_edgpt_cockpit.Flight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_receipt_and_replay(self):
        f = self.f
        f.append(("SellOrganicData", dict(MarketID=128001536, BioData=[SALE])))
        card, = f.page()["cards"]
        self.assertEqual(card["level"], 2)
        m = card["instrument"]
        self.assertEqual(m["value"].split(), ["12", "077", "500"])
        self.assertEqual(m["readings"][1]["value"].split(), ["9", "662", "000", "CR"])
        self.assertFalse(f.page()["cards"])
        rebuild(f.store)
        f.scan()
        self.assertFalse(f.page()["cards"])

    def test_partial_is_not_total(self):
        f = self.f
        for bad in [None, dict(Value=100), dict(Value=True, Bonus=0), dict(Value=2, Bonus=-3)]:
            f.append(("SellOrganicData", dict(MarketID=11, BioData=[SALE, bad])))
            card, = f.page()["cards"]
            self.assertIn("неизвестна", card["instrument"]["state"])
            self.assertFalse(card["instrument"]["readings"])
        f.append(("SellOrganicData", dict(MarketID=11, BioData=[SALE, SALE])))
        card, = f.page()["cards"]
        self.assertEqual(card["instrument"]["value"].split(), ["24", "155", "000"])


def scan(stage="Analyse", body=1, **more):
    return "ScanOrganic", dict(dict(**TUBUS, SystemAddress=1, Body=body, ScanType=stage), **more)


class Log(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from marvin.edgpt.galaxy import GalaxySearch
        self.f = test_edgpt_cockpit.Flight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.search = GalaxySearch(self.f.module)

    async def call(self, action="expedition", **kw):
        from unittest.mock import patch
        from test_edgpt_stations import ipc
        kw.setdefault("pilot", self.f.page()["flight"]["context"])
        with patch("marvin.edgpt.knowledge.now", return_value=self.f.clock.isoformat()):
            return await self.search.command(ipc(action, **kw))

    async def test_roundtrip(self):
        f = self.f
        self.assertIsNone((await self.call())["trip"])
        key = (await self.call("begin_expedition", trip_name="Путь", goal_cr=1000000))["entry"]
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.call("begin_expedition", trip_name="Ещё")
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.call("end_expedition", entry="999")
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.call("end_expedition", entry=key, pilot="b"*64)
        f.append(scan("Log"))
        f.append(scan("Sample"), scan("Sample"))
        rebuild(f.store)
        self.assertEqual((await self.call())["summary"]["resume"]["progress"], 2)
        f.append(scan(), scan())
        f.append(scan())
        before = (await self.call())["summary"]
        self.assertEqual(before["aboard"], 1)
        self.assertEqual(before["base_cr"], 2415500)
        self.assertEqual(before["possible_bonus_cr"], 9662000)
        sale = ("SellOrganicData", dict(MarketID=11, BioData=[SALE]))
        f.append(sale, sale)
        self.assertEqual(len([c for c in f.page()["cards"] if c["title"]=="Проданы биоданные"]), 1)
        page = await self.call(journal_tab="sales")
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["summary"]["aboard"], 0)
        self.assertEqual(page["trip"]["attributed_cr"], 12077500)
        self.assertIsNone(page["trip"]["cr_per_hour"])
        f.append(("Shutdown", {}))
        await self.call("end_expedition", entry=key)
        rebuild(f.store)
        archive = await self.call(journal_tab="archive")
        self.assertIsNone(archive["trip"])
        trip, = archive["items"]
        self.assertEqual(trip["play_s"], 6)
        self.assertEqual(trip["goal_cr"], 1000000)
        self.assertEqual(trip["cr_per_hour"], 7246500000)
        self.assertEqual((await self.call(entry=key))["trip"], trip)
        f.append(("NewCommander", {"FID":"F-TEST","Name":"Pilot"}))
        self.assertEqual((await self.call(journal_tab="archive"))["items"], [])

    async def test_ambiguous_sale_and_loss(self):
        await self.call("begin_expedition", trip_name="Три тела")
        self.f.append(*(scan(body=i) for i in range(3)))
        self.assertEqual((await self.call())["summary"]["aboard"], 3)
        self.f.append(("SellOrganicData", dict(MarketID=11, BioData=[SALE, SALE])))
        p = await self.call(journal_tab="sales")
        self.assertEqual(p["trip"]["paid_cr"], 24155000)
        self.assertIsNone(p["trip"]["attributed_cr"])
        self.assertEqual({i["index"] for i in p["items"]}, {0, 1})
        self.assertTrue(all(i["finding_id"] is None for i in p["items"]))
        self.assertEqual(p["summary"]["uncertain"], 3)
        self.f.append(scan(body=4))
        self.f.append(("Died", {}))
        p = await self.call(journal_tab="samples")
        self.assertEqual(p["summary"]["uncertain"], 4)
        self.assertEqual(p["items"][0]["state"], "uncertain_loss")
        self.assertIsNone(p["summary"]["base_cr"])

    async def test_partial_and_skipped(self):
        await self.call("begin_expedition", trip_name="Наблюдения")
        self.f.append(scan(body=0, Species="unknown"), scan("Sample", 2))
        page = await self.call(journal_tab="samples")
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["summary"]["priced"], 0)
        self.assertIsNone(page["summary"]["base_cr"])
        self.assertIsNone(page["summary"]["resume"]["progress"])
        self.f.append(("SellOrganicData", dict(BioData=[dict(Value=100)])))
        page = await self.call()
        self.assertIsNone(page["trip"]["paid_cr"])
        self.assertIn("incomplete_sale", page["summary"]["limitations"])

    async def test_one_projection_per_journal_profile_and_intervals(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from marvin.edgpt import expedition
        f = self.f
        f.append(scan())
        with patch.object(expedition, "read", wraps=expedition.read) as build:
            start = await self.call()
            for tab in ("archive", "events", "sales", "samples", "bodies"):
                await self.call(journal_tab=tab, stop_id=start["stop"]["id"], offset=8)
            self.assertEqual(build.call_count, 1)
            key = (await self.call("begin_expedition", trip_name="Проверка"))["entry"]
            with patch.object(expedition, "datetime", wraps=datetime) as clock:
                clock.now.return_value = f.clock + timedelta(minutes=3)
                page = await self.call()
                clock.now.return_value += timedelta(minutes=1)
                self.assertEqual((await self.call())["trip"]["duration_s"], 240)
                self.assertEqual(page["trip"]["duration_s"], 180)
            self.assertEqual(build.call_count, 2)
            f.module.source.write_text('{"event":"Status","Flags":1}', encoding="utf-8")
            f.scan()
            await self.call()
            self.assertEqual(build.call_count, 2)
            f.append(scan(body=2))
            self.assertEqual((await self.call())["summary"]["aboard"], 2)
            self.assertEqual(build.call_count, 3)
            rebuild(f.store)
            await self.call()
            self.assertEqual(build.call_count, 4)
            await self.call("end_expedition", entry=key)
            self.assertIsNone((await self.call())["trip"])
            self.assertEqual(build.call_count, 5)
            f.append(("LoadGame", {"FID": "Other", "Commander": "Other", "Credits": 333}))
            other = await self.call(journal_tab="archive")
            self.assertEqual(other["items"], [])
            self.assertEqual(other["summary"]["aboard"], 0)
            self.assertEqual(build.call_count, 6)

    async def test_previous_session_not_a_confirmed_sample(self):
        from test_game_projections import LOGIN
        self.f.append(scan("Log"))
        self.f.append(scan("Sample"))
        self.f.append(("Shutdown", {}))
        self.f.append(LOGIN[-1], ("Location", {"StarSystem": "A", "SystemAddress": 1}))
        sample = (await self.call())["summary"]["resume"]
        self.assertTrue(sample["previous_session"])
        self.assertEqual(sample["progress"], 2)
        self.f.append(("FSDJump", {"StarSystem": "B", "SystemAddress": 2}))
        self.assertIsNone((await self.call())["summary"]["resume"])

    async def test_landable_bodies_and_variants(self):
        f = self.f
        f.append(("FSDJump", dict(StarSystem="B", SystemAddress=2, BodyID=0, BodyType="Star")),
                 ("Scan", dict(BodyName="B 1", SystemAddress=2, BodyID=1, Landable=True)),
                 ("Scan", dict(BodyName="B 2", SystemAddress=2, BodyID=2, Landable=False)))
        page = await self.call()
        self.assertEqual(page["stop"]["bodies_count"], 1)
        self.assertEqual(page["bodies"][0]["body"], "B 1")
        f.append(scan("Log", SystemAddress=2))
        f.append(("Touchdown", dict(SystemAddress=2, BodyID=3, Body="B 3")))
        self.assertIsNone((await self.call())["summary"]["resume"])
        f.append(scan(SystemAddress=2, Variant=None))
        f.append(("SellOrganicData", dict(BioData=[SALE, dict(SALE, Variant="other")])))
        self.assertEqual((await self.call())["summary"]["uncertain"], 1)

    async def test_two_scopes_in_one_revision(self):
        f = self.f
        await self.call("begin_expedition", trip_name="Первая")
        original = f.initial["flight"]["scope"]
        f.append(scan())
        f.append(("LoadGame", {"FID":"Other","Commander":"Other","Credits":333}))
        other = f.page()["flight"]["scope"]
        with f.module.game.read() as (db, c):
            for scope in (original, other, original):
                book = f.module.game.expedition(db, c, scope)
                self.assertEqual(book["summary"]["aboard"], int(scope == original))
                self.assertEqual(len(book["trips"]), int(scope == original))

    async def test_late_import_and_reopen(self):
        from contextlib import closing
        from marvin.core.storage import Store
        from marvin.edgpt.game import GameData
        from test_game_projections import LOGIN, journal

        f = self.f
        key = (await self.call("begin_expedition", trip_name="Дальний путь"))["entry"]
        f.append(scan("Log", body=3))
        self.assertEqual((await self.call())["summary"]["aboard"], 0)
        old = [LOGIN[0], LOGIN[-1], scan(), ("Shutdown", {})]
        (f.logs / "Journal.00.log").write_text(journal(old, 45), encoding="utf-8")
        f.scan()
        page = await self.call()
        self.assertEqual(page["summary"]["aboard"], 1)
        self.assertEqual(page["summary"]["resume"]["body_id"], "3")
        self.assertFalse(f.page()["cards"])
        with closing(Store(f.logs.parent, "edgpt")) as store:
            game = GameData(store)
            with game.read() as (db, c):
                book = game.expedition(db, c, f.initial["flight"]["scope"])
            self.assertEqual(book["summary"]["active"], key)
            self.assertEqual(book["summary"]["aboard"], 1)
            self.assertEqual(book["summary"]["resume"]["progress"], 1)
            self.assertIsNone(book["findings"][0]["trip_id"])

    async def test_missing_baseline(self):
        self.f.append(("LoadGame", {"FID":"Other","Commander":"Other","Credits":333}))
        page = await self.call()
        self.assertFalse(page["summary"]["baseline_known"])
        self.assertIsNone(page["summary"]["base_cr"])


class Migration(unittest.TestCase):
    def test_backup_resume_and_downgrade(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import pysqlite3
        from marvin.core.storage import Store
        from marvin.edgpt.descriptor import SCHEMA
        root = Path(self.enterContext(TemporaryDirectory()))
        old = {"edgpt": (SCHEMA[0], SCHEMA[1][:7])}
        with closing(Store(root, "edgpt", schemas=old)) as store:
            store.run(lambda db: db.execute("INSERT INTO knowledge_surface VALUES('s','1','0','')"))
        with closing(Store(root, "edgpt")) as store:
            store.run(lambda db: db.execute("INSERT INTO knowledge_expeditions VALUES(1,'s','A','2026-01-01T00:00:00Z',NULL,12)"))
        with closing(Store(root, "edgpt")) as store:
            self.assertEqual(store.db.execute("SELECT goal FROM knowledge_expeditions").fetchone()[0], 12)
            self.assertEqual(store.db.execute("SELECT count(*) FROM knowledge_surface").fetchone()[0], 1)
        with closing(pysqlite3.connect(root / "backups/before-v7/edgpt.sqlite")) as backup:
            self.assertEqual(backup.execute("pragma user_version").fetchone()[0], 7)
        with self.assertRaises(ValueError):
            Store(root, "edgpt", schemas=old)
