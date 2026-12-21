import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


MODS = Path(__file__).resolve().parents[1] / "mods"
CAREERS = MODS / "x4_living_careers" / "md"


class LivingCareersTests(unittest.TestCase):
    def setUp(self):
        self.md = ET.parse(CAREERS / "LivingCareers.xml")
        self.ui = ET.parse(CAREERS / "npc_factionrepresentative.xml")
        self.probe = ET.parse(MODS / "x4_living_careers_probe" / "md" / "LivingCareersProbe.xml")

    def library(self, name):
        return self.md.find(f".//library[@name='{name}']/actions")

    def exact(self, element, variable):
        return element.find(f".//set_value[@name='{variable}']").get("exact")

    def test_connections_resolve_and_enlistment_is_not_a_toggle(self):
        cues = {f"md.LivingCareers.{cue.get('name')}" for cue in self.md.iter('cue')
                if cue.find('./conditions/event_cue_signalled') is not None}
        for source in (self.ui, self.probe):
            self.assertEqual({signal.get('cue') for signal in source.iter('signal_cue_instantly')}, cues)
        for node in self.md.iter("run_actions"):
            lib = self.md.find(f".//library[@name='{node.get('ref')}']")
            self.assertIsNotNone(lib)
            args = {p.get("name") for p in node.iter("param")}
            defaults = {p.get("name"): p.get("default") for p in lib.findall("./params/param")}
            self.assertTrue(args <= defaults.keys())
            self.assertTrue(all(v is not None or k in args for k, v in defaults.items()))
        join = self.md.find(".//cue[@name='Toggle']")
        self.assertIsNone(join.find(".//run_actions[@ref='Release']"))
        check = self.md.find(".//cue[@name='Personnel']//check_value").get("value")
        for guard in ("$Active", "event.param.{2} == $Contract", "owner == $Employer"):
            self.assertIn(guard, check)

    def test_dialog_and_translation_integrity(self):
        choices = {n.get("section") for n in self.ui.iter() if n.get("section")}
        sections = {n.get("value").split("'")[1] for n in self.ui.iter("do_elseif")
                    if n.get("value").startswith("event.param ==")}
        self.assertEqual(choices, sections)
        self.assertGreaterEqual(len(sections), 10)
        translations = []
        for lang in ("007", "044"):
            xml = ET.parse(CAREERS.parent / "t" / f"0001-L{lang}.xml")
            rows = xml.findall("./page[@id='1950311']/t")
            keys = {row.get("id"): row.text.count("%s") for row in rows}
            self.assertEqual(len(keys), len(rows))
            translations.append(keys)
        self.assertEqual(*translations)
        for tree in (self.md, self.ui):
            ids = set(re.findall(r"\{1950311,(\d+)\}", ET.tostring(tree.getroot(), encoding="unicode")))
            self.assertLessEqual(ids, translations[0].keys())

    def test_migration_and_restoration_do_not_pay_or_reset_the_dossier(self):
        patch = self.md.find(".//cue[@name='Service']/patch[@sinceversion='3']")
        self.assertEqual(patch.find("do_if").get("value"), "not $Schema?")
        self.assertIsNotNone(patch.find(".//remove_value[@name='$NextPay']"))
        self.assertIsNone(patch.find(".//run_actions[@ref='Credit']"))
        restore = self.md.find(".//cue[@name='Restore']")
        self.assertIsNotNone(restore.find(".//remove_value[@name='$SampleShip']"))
        self.assertIsNone(restore.find(".//run_actions"))
        self.assertIsNone(self.library("Release").find(".//remove_value[@name='Service.$Files']"))
        self.assertIn("Service.$Employer", self.exact(self.library("Sign"), "Service.$File"))

    def test_grade_thresholds_are_distinct_from_pay_for_the_accepted_post(self):
        init = self.library("InitRecords")
        for key, expected in {
            "Rates": [120000, 180000, 270000, 400000, 600000, 850000, 1200000],
            "Reputations": [10, 10, 15, 20, 20, 25, 27],
            "Thresholds": [0, 6, 16, 30, 50, 75, 105],
        }.items():
            values = self.exact(init, f"Service.${key}")
            self.assertEqual([int(n) for n in re.findall(r"\d+", values)], expected)
        self.assertEqual(self.exact(self.library("Accrue"), "$Rate"), "Service.$Rates.{Service.$Post}")
        self.assertIsNone(self.library("Review").find(".//set_value[@name='Service.$Post']"))

    def test_participation_requires_manual_control_and_evidence(self):
        duty = self.library("Participation")
        valid = self.exact(duty, "$Valid")
        for guard in ("not @player.autopilottarget", "$Ship == player.ship",
                      "$Ship.speed gt 5m", "le 20km", "Service.$Personal"):
            self.assertIn(guard, valid)
        self.assertIn("$Continuity", self.exact(duty, "$Moving"))
        self.assertIn("$T.lastattacker == $Ship", self.exact(duty, "$Engaged"))
        objectives = [n.get("value") for n in duty.iter("do_if")
                      if n.find("run_actions[@ref='Conclude']") is not None]
        self.assertTrue(any("zone != Service.$FirstZone" in v and "5km" in v for v in objectives))
        self.assertTrue(any("$Here != Service.$OriginSector" in v for v in objectives))
        kill = self.md.find(".//cue[@name='ConfirmedKill']//check_value").get("value")
        self.assertIn("event.param == $SeenTarget", kill)
        self.assertIn("$Useful", kill)

    def test_order_and_mission_guards(self):
        read = ET.tostring(self.library("ReadOrder"), encoding="unicode")
        for guard in ("$primarytarget", "$station", "lastattacker", "mayattack", "ishostileto", "isknown"):
            self.assertIn(guard, read)
        self.assertEqual(len(self.md.findall(".//create_mission")), 1)
        duty = self.library("ObserveDuty")
        guard = next(n for n in duty.iter() if n.find("create_mission") is not None)
        self.assertIn("not Service.hasmission", guard.get("value"))
        self.assertIn("$DutyOpen", guard.get("value"))
        self.assertIn("Service.$Ledger", self.exact(duty, "Service.$DutyOpen"))
        self.assertNotIn("player.age", self.exact(self.library("ReadOrder"), "$Key"))
        pause = duty.find("./do_if[@value='not $R.$Family']")
        self.assertIsNotNone(pause.find("./remove_value[@name='Service.$SampleShip']"))
        self.assertIsNone(pause.find("./run_actions"))

    def test_payment_intent_precedes_only_transfer_and_xp_is_limited(self):
        self.assertEqual(len(self.md.findall(".//reward_player")), 1)
        credit = self.library("Credit").find("do_if")
        self.assertIn("not Service.$Ledger.$Keys.indexof.{$Key}", credit.get("value"))
        nodes = list(credit)
        self.assertLess(nodes.index(credit.find("set_value[@exact=\"'pending'\"]")),
                        nodes.index(credit.find("do_if")))
        for lib, prefix in (("Settle", "salary:"), ("Conclude", "bonus:")):
            key = self.library(lib).find(".//run_actions[@ref='Credit']/param[@name='Key']")
            self.assertIn(prefix, key.get("value"))
        end = self.library("Conclude")
        self.assertIn("90min", end.find(".//do_while").get("value"))
        self.assertIsNotNone(end.find(".//do_if[@value='$Times.count lt 2']//set_value[@name='$F.$XP']"))
        self.assertIn("not $Refused", self.exact(end, "$Partial"))


    def test_native_unit_conversion_and_ledger_key_types(self):
        pay = self.library("Credit")
        pending = pay.find(".//set_value[@name='Service.$Ledger.$State.{$Slot}']")
        self.assertEqual(pending.get("exact"), "'pending'")
        guard = next(n for n in pay.iter("do_if") if n.find("reward_player") is not None)
        self.assertIn("$Slot gt 0", guard.get("value"))
        self.assertIn("== 'pending'", guard.get("value"))
        self.assertIsNotNone(pay.find(".//append_to_list[@name='Service.$Ledger.$Keys']"))
        self.assertNotIn("Service.$Ledger.{", ET.tostring(self.md.getroot(), encoding="unicode"))
        accrual = self.library("Accrue")
        self.assertEqual(self.exact(accrual, "Service.$EarnedUnits"), "($Rate)F * ($Span)F")
        self.assertEqual(self.exact(accrual, "Service.$Wages"), "(Service.$EarnedUnits / 3600)ct")
        self.assertIn("$T.sector.macro.id", self.exact(self.library("ReadOrder"), "$Key"))

    def test_war_attribution_requires_the_live_faction_goal_and_assigned_ship(self):
        front = self.library("Front")
        source = ET.tostring(front, encoding="unicode")
        for token in ("global.$FactionManagers.{Service.$Employer}.$Goals",
                      "FactionGoal_Invade_Space.Start", "FactionGoal_Hold_Space.Start",
                      "$G.$Target == $Target.sector", "$G.$CurrentPhaseSubGoals",
                      "$Unit.$OwnerGoal == $G", "$Unit.$Ships.indexof.{$Ship}",
                      "$G.$Phase == 'beachhead'", "$G.$Phase == 'retreat'"):
            self.assertIn(token, source)
        for action in self.md.iter("set_value"):
            self.assertFalse(action.get("name").startswith(("global.", "$G.", "$Unit.", "$Row.")))

    def test_temporary_personal_wing_has_a_revision_roster_and_revocation(self):
        wing = ET.tostring(self.library("Wing"), encoding="unicode")
        for token in ("assignment.interception", "assignment.defence", "$Ship.allsubordinates.count le 3",
                      "$Member.isclass.ship_s", "$Member.isplayerowned", "Service.$WingOffer == Service.$Revision"):
            self.assertIn(token, wing)
        validate = ET.tostring(self.library("ValidateWing"), encoding="unicode")
        self.assertIn("$M.{4} != Service.$Revision", validate)
        self.assertIn("Service.$Standing lt 15", validate)
        self.assertIsNotNone(self.library("Conclude").find(".//run_actions[@ref='EndWing']"))
        self.assertEqual(self.exact(self.library("EndWing"), "Service.$Post"), "2")

    def test_research_probe_operates_only_on_a_new_hull(self):
        game = ET.parse(CAREERS / "LivingCareers.xml")
        probe = ET.parse(MODS / "x4_living_careers_probe" / "md" / "LivingCareersProbe.xml")
        for action in ("create_ship", "create_order", "set_owner", "set_object_commander",
                       "remove_object_commander", "set_object_sellable", "destroy_object"):
            self.assertIsNone(game.find(f".//{action}"))
        self.assertEqual([ship.get("name") for ship in probe.iter("create_ship")], ["$Loan"])
        self.assertIsNone(probe.find(".//destroy_object"))
        self.assertIsNone(probe.find(".//create_order"))
        for action in ("set_owner", "set_object_commander", "remove_object_commander", "set_object_sellable"):
            self.assertEqual({n.get("object") for n in probe.iter(action)}, {"$Loan"})
        self.assertEqual([n.get("faction") for n in probe.iter("set_owner")],
                         ["faction.player", "faction.argon"])
        self.assertEqual([n.get("sellable") for n in probe.iter("set_object_sellable")],
                         ["false", "true"])
