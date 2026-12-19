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
