import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


MODS = Path(__file__).resolve().parents[1] / "mods"
CAREERS = MODS / "x4_living_careers" / "md"


class LivingCareersTests(unittest.TestCase):
    def test_external_signals_address_the_toggle_cue_by_script_name(self):
        # X4 resolves external cues as md.Script.Cue, even for nested cues.
        script = ET.parse(CAREERS / "LivingCareers.xml").getroot()
        toggle = script.find("./cues/cue[@name='Service']/cues/cue[@name='Toggle']")
        self.assertIsNotNone(toggle)
        self.assertIsNotNone(toggle.find("./conditions/event_cue_signalled"))
        address = f"md.{script.attrib['name']}.{toggle.attrib['name']}"

        dialog = ET.parse(CAREERS / "npc_factionrepresentative.xml")
        choice = dialog.find(".//add_player_choice_sub[@section='cLivingCareers_Toggle']")
        self.assertIsNotNone(choice)
        signal = dialog.find(".//signal_cue_instantly[@param='$FactionRepresentative']")
        self.assertIsNotNone(signal)
        self.assertEqual(signal.get("cue"), address)

        probe = ET.parse(MODS / "x4_living_careers_probe" / "md" / "LivingCareersProbe.xml")
        signals = probe.findall(".//signal_cue_instantly[@param='$Representative']")
        self.assertEqual([item.get("cue") for item in signals], [address, address])

    def test_participation_requires_manual_control_and_two_samples(self):
        md = ET.parse(CAREERS / "LivingCareers.xml")
        duty = md.find(".//library[@name='ObserveDuty']/actions")
        check = duty.find(".//set_value[@name='$Participating']").get("exact")
        for guard in ("not @player.autopilottarget", "player.controlled == player.ship",
                      "player.ship.speed gt 5m", "le 20km"):
            self.assertIn(guard, check)
        increments = duty.findall(".//set_value[@name='Service.$Elapsed'][@operation='add']")
        self.assertEqual(len(increments), 1)
        self.assertIn(increments[0], duty.findall(
            ".//do_if[@value='$Participating and @Service.$SampleShip == player.ship']/set_value"))
        restore = md.find(".//cue[@name='Restore']")
        self.assertIsNotNone(restore.find(".//set_value[@name='$SampleShip'][@exact='null']"))
        self.assertFalse(any(n.get("name") == "$Elapsed" for n in restore.iter()))

    def test_unstable_orders_suspend_progress_before_closing_the_mission(self):
        md = ET.parse(CAREERS / "LivingCareers.xml")
        duty = md.find(".//library[@name='ObserveDuty']/actions")
        pause = duty.find("./do_if[@value='$Transient']")
        self.assertIsNotNone(pause)
        self.assertIsNotNone(pause.find("./set_value[@name='Service.$SampleShip'][@exact='null']"))
        self.assertIsNone(pause.find(".//write_to_logbook"))
        self.assertIsNone(pause.find(".//run_actions"))
        self.assertIsNone(duty.find(".//write_to_logbook"))
        self.assertIsNotNone(duty.find("./do_else//run_actions[@ref='CloseDuty']"))
        self.assertEqual(len(duty.findall("./do_else//create_mission")), 1)
        for cue in ("Toggle", "Observe"):
            self.assertIsNotNone(md.find(f".//cue[@name='{cue}']//remove_value[@name='$MissingSince']"))

    def test_only_one_payment_path_and_one_mission_per_contract(self):
        md = ET.parse(CAREERS / "LivingCareers.xml")
        observe = md.find(".//cue[@name='Observe']")
        self.assertEqual(len(md.findall(".//reward_player")), 1)
        pay = observe.find(".//do_if[@value='@$Commander.isoperational']/"
                           "do_if[@value='$Active and player.age ge $NextPay']")
        self.assertEqual(pay.find("reward_player").get("money"), "1000Cr")
        self.assertEqual(pay.find("set_value[@name='$NextPay']").get("exact"), "player.age + 5min")
        self.assertEqual(len(md.findall(".//create_mission")), 1)
        guard = next(n for n in md.iter("do_if") if n.find("create_mission") is not None)
        self.assertIn("not Service.hasmission", guard.get("value"))
        self.assertIn("player.age ge Service.$OfferAgainAt", guard.get("value"))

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
