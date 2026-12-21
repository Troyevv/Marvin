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
