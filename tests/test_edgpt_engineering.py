"""PR 1 acceptance through the real collector, SQLite projections and plan service."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import advance
from marvin.edgpt.engineering.budget import catalog
from marvin.edgpt.engineering.contracts import Create, Details, Select, Transition
from marvin.edgpt.engineering.plans import EngineeringPlans
from test_game_projections import LOGIN, journal

MODULES = [
    dict(Slot="MainEngines", Item="int_engine_size6_class5",
         Engineering=dict(BlueprintName="Engine_Dirty", Level=2, Quality=1.0)),
    dict(Slot="FrameShiftDrive", Item="int_hyperdrive_overcharge_size5_class5",
         Engineering=dict(BlueprintName="FSD_LongRange", Level=4, Quality=1.0)),
]
PEOPLE = [dict(Engineer=name, Progress="Unlocked", Rank=5) for name in ("Professor Palin", "Felicity Farseer")]


def scenario():
    # The approved fixture starts two units short of each of these manufactured materials.
    amounts = {"configurablecomponents": 2, "pharmaceuticalisolators": 3,
               "chemicalmanipulators":21, "mechanicalcomponents":15}
    materials = {category:[dict(Name=name, Count=amounts.get(name, 10)) for name in names]
                 for category,names in catalog()["material_categories"].items()}
    return [*LOGIN, ("Loadout", dict(Ship="python_nx",ShipID=42,ShipName="Астра",Modules=MODULES)),
            ("EngineerProgress", dict(Engineers=PEOPLE)), ("Materials", materials)]


def targets(service):
    result = []
    for slot in MODULES:
        options = service.options("42", slot["Slot"])
        row = options["options"][0]
        result.append(dict(slot_id=slot["Slot"], expected_module_symbol=slot["Item"],
                           blueprint_id=row["blueprint_id"], grade=5, experimental_effect_id=row["effects"][0],
                           snapshot_id=options["snapshot_id"]))
    return result


def competing_ship_events():
    slot = {**MODULES[1], "Engineering": {"BlueprintName": "FSD_LongRange", "Level": 3, "Quality": 1.0}}
    return (
        ("Loadout", {"ShipID": 43, "Ship": "python_nx", "Modules": [slot]}),
        ("Loadout", {"ShipID": 42, "Ship": "python_nx", "Modules": [slot]}),
        ("StoredShips", {"ShipsHere": [{"ShipID": 43, "ShipType": "python_nx"}], "ShipsRemote": []}),
        ("MaterialDiscarded", {"Name": "hyperspacetrajectories", "Count": 3}),
    )


def fsd_craft(level, quality, *, effect=False, preview=False):
    bp = catalog()["blueprints"]["FSD_LongRange"]
    recipe = (catalog()["effects"]["special_fsd_heavy"]["ingredients"] if effect else bp["grades"][level-1])
    fields = dict(Slot="FrameShiftDrive", Module=MODULES[1]["Item"], BlueprintName="FSD_LongRange",
                  Engineer="Felicity Farseer", Level=level,
                  Ingredients=[dict(Name=k, Count=v) for k, v in recipe.items()])
    if quality is not None:
        fields["Quality"] = quality
    if effect:
        fields.update(ApplyExperimentalEffect="special_fsd_heavy", ExperimentalEffect="special_fsd_heavy")
    if preview:
        fields["IsPreview"] = True
    return "EngineerCraft", fields


class EngineeringTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.path, "edgpt")
        self.addCleanup(lambda: self.store.close())
        self.plans = EngineeringPlans(GameData(self.store))
        self.logs = self.path / "Journal.test.log"
        self.collector = Collector(self.store, self.path)
        self.logs.write_text(journal(scenario()), encoding="utf-8")
        self.scan()
        self.command = Create(op="create", title="Перехватчик", ship_id="42", catalog_version=catalog()["version"],
                              targets=targets(self.plans), activate=True, select_for_guidance=True, expected_focus_revision=0)

    def scan(self):
        while self.collector.tick(0):
            pass
        while self.store.run(advance):
            pass

    def change(self, key, cmd, consent=lambda _: None, authorize=lambda: None):
        return self.plans.change(key, cmd, authorize, consent)

    def test_reference_budget_restart_and_trade(self):
        receipt = self.change("one", self.command)
        self.assertEqual((69, 4, True), (receipt["needed"],receipt["deficit"],receipt["exact"]))
        plan_id = receipt["plan_id"]
        materials = Details(**self.plans.detail(plan_id, "materials")).materials
        self.assertEqual(len(materials),18)
        progress = Details(**self.plans.detail(plan_id, "progress")).progress
        self.assertEqual([("Professor Palin",[]),("Felicity Farseer",[])],[(p.engineer.name,p.reasons) for p in progress])
        self.assertEqual(1894.1,progress[1].comparison[0].after)
        self.assertEqual(self.change("one", self.command, lambda _: self.fail("duplicate consent")),receipt)
        self.store.close()
        self.store = Store(self.path, "edgpt")
        self.plans = EngineeringPlans(GameData(self.store))
        self.collector = Collector(self.store, self.path)
        self.assertEqual(self.plans.listing()["focused_plan_id"],plan_id)
        for i,(paid,got) in enumerate([("chemicalmanipulators","pharmaceuticalisolators"),
                                      ("mechanicalcomponents","configurablecomponents")]):
            with self.logs.open("a",encoding="utf-8") as file:
                file.write(journal([("MaterialTrade",dict(Paid=dict(Material=paid,Quantity=12),
                                                          Received=dict(Material=got,Quantity=2)))], 30+i))
            self.scan()
            self.assertEqual(2-2*i,self.plans.detail(plan_id)["deficit"])
        self.assertEqual(len(Details(**self.plans.detail(plan_id,"history")).history),1)
        self.assertEqual(self.plans.detail(plan_id)["plan"]["revision"],1)

    def test_consent_scope_and_state(self):
        def deny(*_):
            raise ValueError("permission_denied")
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            self.change("deny",self.command,deny)
        self.assertEqual(self.plans.listing()["plans"],[])
        with patch("marvin.edgpt.engineering.plans.time.monotonic",side_effect=[0,31]):
            with self.assertRaisesRegex(ValueError,"timeout"):
                self.change("time",self.command)
        checks = iter([None,None,"revoked"])
        def verify():
            if next(checks):
                deny()
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            self.change("revoke",self.command,authorize=verify)
        self.assertEqual(self.plans.listing()["plans"],[])
        r = self.change("create",self.command)
        with self.assertRaisesRegex(ValueError,"conflict"):
            self.change("create",self.command.model_copy(update={"title":"Другой"}))
        with self.assertRaisesRegex(ValueError,"conflict"):
            self.change("sel",Select(op="select",plan_id=r["plan_id"],expected_revision=1,expected_focus_revision=0))
        pause = Transition(op="pause",plan_id=r["plan_id"],expected_revision=1)
        paused = self.change("pause",pause)
        self.assertTrue(paused["reserve_held"])
        self.assertIsNone(paused["focused_plan_id"])
        with self.assertRaisesRegex(ValueError,"conflict"):
            self.change("pause-again",pause)
        released = self.change("release",Transition(op="release_reserve",plan_id=r["plan_id"],expected_revision=2))
        self.assertFalse(released["reserve_held"])
        self.assertTrue(self.change("resume",Transition(op="resume",plan_id=r["plan_id"],expected_revision=3))["reserve_held"])
        self.assertEqual("cancelled",self.change("cancel",Transition(op="cancel",plan_id=r["plan_id"],expected_revision=4))["status"])

    def test_conflict_after_prompt_and_partial_inputs(self):
        def swap(_):
            with self.logs.open("a",encoding="utf-8") as file:
                file.write(journal([("ModuleBuy",dict(Slot="MainEngines",BuyItem="int_engine_size6_class4"))],40))
            self.scan()
        with self.assertRaisesRegex(ValueError,"source_unavailable|conflict"):
            self.change("swap",self.command,swap)
        self.assertFalse(self.plans.listing()["plans"])
        draft=self.command.model_copy(update={"activate":False,"select_for_guidance":False,"expected_focus_revision":None})
        r=self.change("draft",draft)
        self.assertFalse(r["exact"])
        self.assertIsNone(r["deficit"])
        self.assertFalse(self.plans.options("other","MainEngines")["options"])

    def test_concurrent_plans_and_pagination(self):
        first=self.change("one",self.command)
        with self.assertRaisesRegex(ValueError,"conflict"):
            self.change("slot-conflict",self.command)
        self.change("pause",Transition(op="pause",plan_id=first["plan_id"],expected_revision=1))
        second=self.change("two",self.command.model_copy(update={"expected_focus_revision":2}))
        mats=self.plans.detail(second["plan_id"],"materials")["materials"]
        self.assertEqual(5,next(r["other_reserve"] for r in mats if r["material_id"]=="chemicalmanipulators"))
        page=self.plans.listing(limit=1)
        self.assertNotEqual(page["plans"],self.plans.listing(cursor=page["next_cursor"],limit=1)["plans"])
        with self.assertRaisesRegex(ValueError,"stale_cursor"):
            self.plans.listing(ship_id="other",cursor=page["next_cursor"])

    def observe(self, *events):
        with self.logs.open("a", encoding="utf-8") as file:
            file.write(journal(events, self.event_clock))
        self.event_clock += len(events)
        self.scan()

    def competing_plans(self):
        # Both ships need four G4 rolls and one Mass Manager payment in the same material.
        self.event_clock = 30
        self.observe(*competing_ship_events())
        ids = []
        for ship_id in ("42", "43"):
            target = self.command.targets[1].model_copy(update={
                "snapshot_id": self.plans.options(ship_id, "FrameShiftDrive")["snapshot_id"]})
            cmd = Create(op="create", title=ship_id, ship_id=ship_id, catalog_version=catalog()["version"],
                         targets=[target], activate=True)
            ids.append(self.change(ship_id, cmd)["plan_id"])
        return ids

    def shared_material(self, plan_id):
        rows = self.plans.detail(plan_id, "materials")["materials"]
        return next(r for r in rows if r["material_id"] == "hyperspacetrajectories")

    def restart(self):
        self.store.close()
        self.store = Store(self.path, "edgpt")
        self.plans = EngineeringPlans(GameData(self.store))
        self.collector = Collector(self.store, self.path)

    def test_confirmed_craft_reconciles_other_plan_and_replenishment(self):
        first, second = self.competing_plans()
        def balance(expected):
            row = self.shared_material(second)
            self.assertEqual(expected, (row["stock"], row["other_reserve"], row["available"], row["deficit"]))
        balance((7, 5, 2, 3))
        self.observe(*(fsd_craft(4, quality) for quality in (.25, .5, .75, 1.0)))
        self.assertEqual(self.shared_material(first)["needed"], 1)
        balance((3, 1, 2, 3))
        self.observe(("MaterialCollected", {"Name": "hyperspacetrajectories", "Count": 3}))
        balance((6, 1, 5, 0))
        self.observe(*(fsd_craft(5, quality) for quality in (.2, .4, .6, .8, 1.0)),
                     fsd_craft(5, 1.0, effect=True))
        self.assertEqual(self.plans.detail(first)["needed"], 0)
        balance((5, 0, 5, 0))
        self.restart()
        balance((5, 0, 5, 0))
        self.assertEqual(self.plans.detail(first, "history")["history"][0]["reserve"]["hyperspacetrajectories"], 5)

    def test_uncertain_or_preview_equipment_never_releases_reserve(self):
        first, second = self.competing_plans()
        self.observe(fsd_craft(5, 1.0, effect=True, preview=True))
        row = self.shared_material(second)
        self.assertEqual((7, 5), (row["stock"], row["other_reserve"]))
        for uncertain_quality in (None, .5, True):
            self.observe(fsd_craft(4, uncertain_quality))
            self.assertFalse(self.plans.detail(first)["exact"])
            self.assertEqual(self.shared_material(second)["other_reserve"], 5)
        self.restart()
        self.assertEqual(self.shared_material(second)["other_reserve"], 5)
        self.observe(fsd_craft(4, 1.0))
        self.assertEqual(self.shared_material(second)["other_reserve"], 1)
        self.observe(("ModuleBuy", {"Slot":"FrameShiftDrive", "BuyItem":MODULES[1]["Item"]}))
        self.assertFalse(self.plans.detail(first)["exact"])
        self.assertEqual(self.shared_material(second)["other_reserve"], 1)

    def test_pause_freezes_outstanding_reserve_and_resume_rechecks(self):
        first, second = self.competing_plans()
        def transition(op, revision):
            return self.change(op + str(revision), Transition(op=op, plan_id=first, expected_revision=revision))
        self.observe(fsd_craft(4, 1.0))
        transition("pause", 1)
        self.observe(fsd_craft(5, 1.0, effect=True))
        self.restart()
        self.assertEqual(self.shared_material(second)["other_reserve"], 1)
        self.assertEqual(self.plans.detail(first)["plan"]["status"], "paused")
        transition("resume", 2)
        self.assertEqual(self.shared_material(second)["other_reserve"], 0)
        self.assertEqual(self.plans.detail(first)["plan"]["status"], "active")

    def test_manual_release_stays_released_until_resume(self):
        first, second = self.competing_plans()
        self.change("pause", Transition(op="pause", plan_id=first, expected_revision=1))
        self.change("release", Transition(op="release_reserve", plan_id=first, expected_revision=2))
        self.observe(("MaterialCollected", {"Name": "hyperspacetrajectories", "Count": 1}))
        self.restart()
        self.assertEqual(self.shared_material(second)["other_reserve"], 0)
        self.change("resume", Transition(op="resume", plan_id=first, expected_revision=3))
        self.assertEqual(self.shared_material(second)["other_reserve"], 5)

    def test_existing_commitment_reconciled_when_old_projection_replays(self):
        first, second = self.competing_plans()
        self.observe(fsd_craft(4, 1.0))
        def old_version(db):
            # Stored by e3ad0b1: original promise still present after the craft.
            plan = json.loads(db.execute("SELECT content FROM engineering_plans WHERE id=?", (first,)).fetchone()[0])
            plan["reserve"]["hyperspacetrajectories"] = 5
            db.execute("UPDATE engineering_plans SET content=? WHERE id=?", (json.dumps(plan), first))
            db.execute("UPDATE projection_control SET version=6")
        self.store.run(old_version)
        self.restart()
        self.scan()
        self.assertEqual(self.shared_material(second)["other_reserve"], 1)
        self.observe(("ModuleBuy", {"Slot": "FrameShiftDrive", "BuyItem": MODULES[1]["Item"]}))
        self.assertEqual(self.shared_material(second)["other_reserve"], 1)
        history = self.plans.detail(first, "history")["history"]
        self.assertEqual([(h["revision"], h["reserve"]["hyperspacetrajectories"]) for h in history], [(1, 5)])
