"""Issue 275. Ordinary journals start with Commander, without a save birth event."""
import json
import tempfile
import unittest
from pathlib import Path

from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.engineering.budget import catalog
from marvin.edgpt.engineering.contracts import Activate, Create, Details, Transition
from marvin.edgpt.engineering.plans import EngineeringPlans
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import advance, rebuild
from test_game_projections import HEADER, journal

COMMANDER = ("Commander", {"Name": "Test", "FID": "F-test"})
LOAD = ("LoadGame", {"Commander": "Test", "FID": "F-test", "ShipID": 15, "Ship": "python_nx"})
SLOTS = [dict(Slot=f"{size}Hardpoint{i+1}", Item="hpt_slugshot_gimbal_"+size.lower())
         for size, n in (("Large", 4), ("Medium", 2)) for i in range(n)]
BP = "Weapon_Overcharged"
EFFECT = "special_weapon_damage"
NEMO = dict(Engineer="Zacariah Nemo", Progress="Unlocked", Rank=1)
FLEET = ("StoredShips", dict(ShipsHere=[], ShipsRemote=[dict(ShipID=22, ShipType="anaconda")]))
LOOK = ("Loadout", dict(ShipID=15, Ship="python_nx", Modules=SLOTS))


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(lambda: self.store.close())
        self.restart()
        self.tick = 0
        self.login(0, COMMANDER, LOAD, LOOK, FLEET, ("EngineerProgress", dict(Engineers=[NEMO])),
                   ("Materials", dict(Raw=[], Encoded=[], Manufactured=[])))
        self.command = Create(op="create", title="Тест", ship_id="15", catalog_version=catalog()["version"],
            targets=[dict(slot_id=m["Slot"], expected_module_symbol=m["Item"], blueprint_id=BP,
                          grade=5, experimental_effect_id=EFFECT) for m in SLOTS])

    def restart(self):
        self.store = Store(self.root, "edgpt")
        self.game = GameData(self.store)
        self.plans = EngineeringPlans(self.game)
        self.collector = Collector(self.store, self.root)

    def login(self, number, *events, header=HEADER):
        self.file = self.root / f"Journal.{number}.log"
        self.observe(header, *events)

    def observe(self, *events):
        with self.file.open("a", encoding="utf-8") as f:
            f.write(journal(events, self.tick))
        self.tick += len(events)
        while self.collector.tick(0):
            pass
        while self.store.run(advance):
            pass

    def change(self, cmd, key="create"):
        return self.plans.change(key, cmd, lambda: None, lambda _: None)

    def test_normal_shutdown_new_journal_and_process(self):
        self.observe(("EngineerProgress", dict(NEMO, Rank=5)))
        receipt = self.change(self.command.model_copy(update=dict(
            activate=True, select_for_guidance=True, expected_focus_revision=0)))
        self.observe(("Shutdown", {}))
        self.store.close()
        self.restart()
        self.login(1, COMMANDER, LOAD, LOOK)
        for _ in range(2):
            sessions = self.game.scopes()["sessions"]
            self.assertEqual(len({s["session"] for s in sessions}), 2)
            self.assertEqual(len({s["scope"] for s in sessions}), 1)
            listing = self.plans.listing()
            self.assertEqual(listing["focused_plan_id"], receipt["plan_id"])
            self.assertEqual(len(listing["plans"]), 1)
            plan = listing["plans"][0]
            self.assertEqual((plan["revision"], plan["status"], plan["reserve_held"]), (1, "active", True))
            self.assertTrue(self.plans.detail(plan["plan_id"])["exact"])
            self.assertEqual({s["ship_id"] for s in self.plans.ships()}, {"15", "22"})
            rebuild(self.store)

    def test_rank_one_allows_planning_and_known_reserve(self):
        r = self.change(self.command)
        out = self.change(Activate(op="activate", plan_id=r["plan_id"], expected_revision=1,
                                   select_for_guidance=True, expected_focus_revision=0), "activate")
        self.assertEqual(out["status"], "active")
        self.assertTrue(out["reserve_held"])
        self.assertFalse(out["exact"])
        self.assertIsNone(out["deficit"])
        self.assertGreater(out["needed"], 66)
        self.assertIn("ранг", out["next_action"])

    def test_rank_delta_preserves_access(self):
        self.observe(("EngineerProgress", dict(Engineer=NEMO["Engineer"], Rank=5)))
        r = self.change(self.command)
        self.assertTrue(r["exact"])

    def test_unknown_access_keeps_recipe_and_partial_deficit(self):
        self.observe(("EngineerProgress", dict(Engineers=[])))
        r = self.change(self.command)
        for state in ("draft", "cancelled"):
            if state == "cancelled":
                self.change(Transition(op="cancel", plan_id=r["plan_id"], expected_revision=1), "cancel")
            d = Details(**self.plans.detail(r["plan_id"], "materials"))
            self.assertEqual(d.plan.status, state)
            self.assertFalse(d.exact)
            self.assertIsNone(d.deficit)
            self.assertGreater(d.needed, 0)
            self.assertGreaterEqual(next(m.deficit for m in d.materials if m.material_id=="mechanicalcomponents"),18)

    def fitted(self, **fields):
        mods = [dict(m, Engineering=dict(BlueprintName=BP, Level=5, **fields)) for m in SLOTS]
        self.observe(("Loadout", dict(LOOK[1], Modules=mods)))

    def test_evidence_without_engineer_and_incomplete_quality(self):
        r = self.change(self.command)
        self.observe(("EngineerProgress", dict(Engineers=[])))
        self.fitted(ExperimentalEffect=EFFECT)
        self.assertFalse(self.plans.detail(r["plan_id"])["exact"])
        self.fitted(ExperimentalEffect=EFFECT, Quality=1.)
        d = Details(**self.plans.detail(r["plan_id"], "progress"))
        self.assertEqual((d.plan.status, d.exact, d.needed, d.deficit), ("draft", True, 0, 0))
        self.assertTrue(all(p.complete and p.grade_complete and p.effect_complete for p in d.progress))
        self.fitted(Quality=1.)
        self.assertTrue(all(p["current_effect"]==EFFECT for p in self.plans.detail(r["plan_id"],"progress")["progress"]))

    def test_partial_ship_list_and_sale(self):
        self.observe(("StoredShips", dict(ShipsHere=[dict(ShipID=31, ShipType="python")])))
        self.assertEqual({s["ship_id"] for s in self.plans.ships()}, {"15", "22", "31"})
        self.observe(("ShipyardSell", dict(SellShipID=22)))
        self.assertEqual({s["ship_id"] for s in self.plans.ships()}, {"15", "31"})

    def test_reset_and_other_pilot_never_inherit(self):
        self.change(self.command)
        self.observe(("ClearSavedGame", dict(FID="F-test")))
        self.login(1, COMMANDER, LOAD)
        self.assertEqual(self.plans.listing()["plans"], [])
        self.assertEqual(len(self.plans.ships()), 1)
        self.observe(("Shutdown", {}))
        self.login(2, ("NewCommander", COMMANDER[1]), LOAD)
        self.assertEqual(self.plans.listing()["plans"], [])
        self.login(3, ("Commander", dict(FID="F-other", Name="Test")))
        self.assertEqual(self.plans.listing()["plans"], [])

    def test_recover_v7_namespaces_then_late_reset_splits_without_copy(self):
        from unittest.mock import patch
        self.observe(("Shutdown", {}))
        self.tick += 20
        # Simulate the published per-session reducer before upgrading.
        with patch("marvin.edgpt.reducers.GameEvent.continues_save", return_value=False):
            self.login(1, COMMANDER, LOAD, LOOK, ("EngineerProgress", dict(Engineers=[dict(NEMO, Rank=5)])),
                       ("Materials", dict(Raw=[], Encoded=[], Manufactured=[dict(Name="mechanicalcomponents", Count=10)])))
            create = self.command.model_copy(update=dict(activate=True, select_for_guidance=True, expected_focus_revision=0))
            receipt = self.change(create)
            self.observe(("Shutdown", {}))
            self.login(2, COMMANDER, LOAD, LOOK)
            self.assertEqual(self.plans.listing()["plans"], [])
        self.store.run(lambda db: db.execute("UPDATE projection_control SET version=7"))
        self.store.backup(self.root / "backup.sqlite")
        self.store.close()
        self.restart()
        self.observe(("Location", dict(StarSystem="Test")))
        pid = receipt["plan_id"]
        for _ in range(2):
            self.assertEqual(self.change(create), receipt)
            self.assertEqual(self.plans.listing()["focused_plan_id"], pid)
            self.assertEqual(len(self.plans.listing()["plans"]), 1)
            self.assertEqual(self.plans.detail(pid, "history")["history"][0]["reserve"]["mechanicalcomponents"],10)
            rebuild(self.store)
        self.change(Transition(op="pause", plan_id=pid, expected_revision=1), "pause")
        self.assertEqual(len(self.plans.detail(pid, "history")["history"]), 2)
        self.assertIsNone(self.plans.listing()["focused_plan_id"])
        # Late, previously unseen reset between the first and second journals.
        (self.root / "Journal.late.log").write_text(journal([HEADER, ("NewCommander",COMMANDER[1]), LOAD], 15))
        self.observe(("Location", dict(StarSystem="Test")))
        self.assertEqual(len(self.plans.listing()["plans"]), 1)
        self.assertEqual(len(self.plans.ships()), 1)
        self.assertIsNone(self.plans.listing()["focused_plan_id"])
        with self.game.read() as (db, c):
            self.assertEqual(db.execute("SELECT COUNT(*) FROM engineering_plans").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM engineering_receipts").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_ship_change_sale_and_fleet_pagination(self):
        from marvin.edgpt.queries import Queries
        self.change(self.command)
        self.observe(("ShipyardSwap", dict(ShipID=22, ShipType="anaconda", StoreShipID=15,
                                            StoreOldShip="python_nx")), ("Shutdown", {}))
        self.login(1, COMMANDER, ("LoadGame", dict(LOAD[1], ShipID=22, Ship="anaconda")),
                   ("StoredModules", dict(Items=[dict(StorageSlot=i, Name="item") for i in range(80)])))
        self.assertEqual({s["ship_id"]:s["current"] for s in self.plans.ships()}, {"15":False,"22":True})
        self.assertEqual(len(self.plans.listing()["plans"]), 1)
        q = Queries(self.game)
        cursor, rows = None, []
        while True:
            page = q.page("fleet", "", cursor, 17, view="current")
            rows += page["rows"]
            cursor = page["next_cursor"]
            if not cursor:
                break
        self.assertEqual(len([r for r in rows if r["kind"]=="stored_modules"]), 80)
        self.assertEqual([r["key"] for r in rows if r["kind"]=="fleet"], ["15"])
        self.assertTrue(self.plans.options("15", SLOTS[0]["Slot"])["options"])
        self.observe(("ShipyardSell", dict(SellShipID=15)))
        self.assertFalse(self.plans.options("15", SLOTS[0]["Slot"])["options"])
        self.assertEqual(len(self.plans.listing()["plans"]), 1)

    def test_unknown_effect_and_observed_completion_release_focus_once(self):
        active = self.change(self.command.model_copy(update=dict(
            activate=True, select_for_guidance=True, expected_focus_revision=0)))
        self.fitted(Quality=1.)
        pid = active["plan_id"]
        d = self.plans.detail(pid, "progress")
        self.assertIsNone(d["needed"])
        self.assertTrue(all(p["grade_complete"] and p["effect_complete"] is None for p in d["progress"]))
        self.assertEqual(d["plan"]["status"], "active")
        self.observe(("EngineerProgress", dict(Engineers=[])))
        self.fitted(Quality=1., ExperimentalEffect=EFFECT)
        for _ in range(2):
            d = self.plans.detail(pid, "progress")
            self.assertEqual((d["plan"]["status"], d["plan"]["revision"]), ("completed", 1))
            self.assertFalse(d["plan"]["reserve_held"])
            self.assertEqual(self.plans.listing()["focus_revision"], 2)
            self.assertIsNone(self.plans.listing()["focused_plan_id"])
            rebuild(self.store)

    def test_missing_shutdown_other_world_and_anonymous_clear(self):
        self.change(self.command)
        self.login(1, COMMANDER, LOAD)
        self.assertEqual(self.plans.listing()["plans"], [])
        self.observe(("Shutdown", {}))
        self.login(2, COMMANDER, LOAD, header=("Fileheader", dict(gameversion="3.8.1")))
        self.assertEqual(json.loads(self.game.scopes()["sessions"][0]["scope"])[0], "legacy")
        with self.assertRaisesRegex(ValueError, "engineering_live_required"):
            self.plans.listing()
        self.login(3, COMMANDER, LOAD, LOOK)
        self.change(self.command, "before-reset")
        self.observe(("ClearSavedGame", {}))
        self.login(4, COMMANDER, LOAD, LOOK)
        self.assertEqual(self.plans.listing()["plans"], [])

    def test_consent_rechecks_session_and_ignores_unrelated_events(self):
        def approve(_):
            self.observe(("Location", dict(StarSystem="Test")))
        self.plans.change("one", self.command, lambda: None, approve)
        def relog(_):
            self.observe(("Shutdown", {}))
            self.login(1, COMMANDER, LOAD, LOOK)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plans.change("two", self.command, lambda: None, relog)
        self.assertEqual(len(self.plans.listing()["plans"]), 1)
