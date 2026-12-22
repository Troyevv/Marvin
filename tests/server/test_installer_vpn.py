import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import vpn
    import wizard


class VPNTest(unittest.TestCase):
    def test_strict_profile_and_no_injection(self):
        key = base64.b64encode(bytes(range(32))).decode()
        profile = f"""[Interface]
Address=10.10.1.1/32
PrivateKey={key}
Jc=3
[Peer]
PublicKey={key}
AllowedIPs=0.0.0.0/0
Endpoint=1.1.1.1:1234
"""
        self.assertIn(b"jc=3\n", vpn.parse(profile)["uapi"])
        for bad in (profile + "PostUp=touch unsafe", profile.replace("Jc=3", "PreUp=anything"),
                    profile.replace("1.1.1.1", "localhost"), profile.replace("0.0.0.0/0", "10.0.0.0/8")):
            with self.assertRaises(ValueError):
                vpn.parse(bad)

    def test_fail_closed_and_stable_return(self):
        state = {}
        for up, standby, expected in [(1, 1, vpn.AWG), (0, 1, None), (0, 1, vpn.AD),
                                      (1, 1, vpn.AD), (1, 1, vpn.AD), (1, 1, vpn.AWG), (0, 0, None)]:
            state = vpn.transition(state, up, standby)
            self.assertEqual(state["active"], expected)

    def test_guard_does_not_flush_or_trust_lan_forwarding(self):
        cfg = dict(lan="192.168.1.0/24", endpoint="1.1.1.1", port=1234)
        rules = vpn.rules(cfg)
        self.assertNotIn("flush ruleset", rules)
        self.assertEqual(rules.count("policy drop"), 2)
        self.assertNotIn(cfg["lan"], rules.split("chain forward")[1])
        self.assertIn("meta mark 48240", rules)
        with self.assertRaises(ValueError):
            vpn.rules(cfg | {"lan": "0.0.0.0/0"})

    def test_beelink_requires_both(self):
        parts = wizard.profile(dict(schema=1, profile="beelink"))
        self.assertTrue({"core", "amnezia", "adguard"} <= parts)
