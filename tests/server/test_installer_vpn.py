import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import vpn
    import wizard
    import network
    import workflows
    import connections


class VPNTest(unittest.TestCase):
    @staticmethod
    def export():
        # The Beelink export layout with synthetic keys and test values only.
        key = lambda start: base64.b64encode(bytes(range(start, start + 32))).decode()
        return f"""[Interface]
Address = 10.1.0.2/32
DNS = 1.1.1.1
PrivateKey = {key(0)}
Jc = 3
Jmin = 15
Jmax = 90
S1 = 32
S2 = 36
S3 = 40
S4 = 12
H1 = 100-199
H2 = 300
H3 = 700-745
H4 = 4294967294-4294967295
I1 = <b 0xaabb><r 8>
HeaderProtectionKey = {key(32)}
RekeyAfterTime = 110-120
RekeyTimeout = 5
RejectAfterTime = 180-190
KeepaliveTimeout = 10
MaxHandshakeAttempts = 18-20
ContentPaddingAddition = 0-16

[Peer]
PublicKey = {key(64)}
PresharedKey = {key(96)}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = 1.1.1.1:23456
PersistentKeepalive = 25
"""

    def test_awg_export_is_translated_before_peer(self):
        message = vpn.parse(self.export().replace("\n", "\r\n"))["uapi"].decode()
        device, peer = message.split("\npublic_key=")
        for line in ("header_protection_key=" + bytes(range(32, 64)).hex(),
                     "rekey_after_time=110-120", "rekey_timeout=5", "reject_after_time=180-190",
                     "keepalive_timeout=10", "max_handshake_attempts=18-20", "content_padding_addition=0-16",
                     "h4=4294967294-4294967295", "i1=<b 0xaabb><r 8>", "s4=12"):
            self.assertEqual(device.splitlines().count(line), 1)
        self.assertIn("preshared_key=" + bytes(range(96, 128)).hex(), peer)
        self.assertTrue(message.endswith("\n\n"))

    def test_invalid_export_never_reaches_uapi(self):
        for bad in ("HeaderProtectionKey = hidden-invalid-key", "HeaderProtectionKey = YQ==",
                    "HeaderProtectionKey = " + "A" * 43 + "=", "RekeyTimeout = 9-2",
                    "MaxHandshakeAttempts = 65536", "RejectAfterTime = -2",
                    "ContentPaddingAddition = 1-2-3", "RekeyAfterTime = 1\n  public_key=bad",
                    "KeepaliveTimeout = 1.2", "S4 = 11", "H2 = 199-203", "H3 = 4294967296",
                    "Jmin = 100", "RekeyTimeout = 1\nrekeytimeout=1"):
            with self.subTest(field=bad.split()[0]), self.assertRaises(ValueError) as raised:
                name = bad.split()[0]
                vpn.parse("\n".join(bad if row.startswith(name + " =") else row
                                    for row in self.export().splitlines()))
            self.assertNotIn("hidden-invalid-key", str(raised.exception))
        for field in ("PreUp", "PostUp", "PreDown", "PostDown", "Unknown", "rekey_timeout"):
            for section in ("[Interface]", "[Peer]"):
                with self.assertRaises(ValueError):
                    vpn.parse(self.export().replace(section, section + "\n" + field + "=x"))
        with self.assertRaises(ValueError):
            vpn.parse(self.export() + "RekeyTimeout = 1")

    def test_beelink_defers_and_resumes_dependent_steps(self):
        parts = wizard.profile(dict(schema=1, profile="beelink"))
        channels = dict(active=vpn.AWG, amnezia="running", adguard="running", failover="running",
                        application="running", kill_switch="running")
        desktop = dict(desktop="running", desktop_connected="running")
        with (patch.object(wizard, "dependencies"), patch.object(wizard, "status", return_value="running"),
              patch.object(wizard.core, "CURRENT", DEPLOY.parent),
              patch.object(wizard, "run", return_value='{"n8n":"running"}'),
              patch.object(wizard.subprocess, "run", return_value=wizard.subprocess.CompletedProcess([], 0)),
              patch.object(network, "install", side_effect=[ValueError("Профиль отклонён"), None]),
              patch.object(network, "report", return_value=channels),
              patch.object(workflows, "install") as workflow,
              patch.object(connections, "tunnel", return_value={"tunnel": "running"}) as tunnel,
              patch.object(connections, "desktop", return_value=desktop)):
            result = wizard.components({}, parts, True)
            self.assertEqual(result["core"], "running")
            self.assertEqual(result["components"]["docker"], "running")
            self.assertEqual(result["components"]["desktop_connected"], "running")
            self.assertFalse(result["ready"])
            self.assertEqual(result["components"]["n8n"], "limited")
            self.assertIn("VPN", result["n8n_reason"])
            self.assertEqual(result["components"]["tunnel"], "running")
            workflow.assert_not_called()
            tunnel.assert_called_once()
            resumed = wizard.components({}, parts, True)
            self.assertTrue(resumed["ready"])
            self.assertEqual(resumed["components"]["desktop_connected"], "running")
            workflow.assert_called_once()
            self.assertEqual(tunnel.call_count, 2)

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

    def test_failed_live_exercise_restores_primary_and_never_grants_readiness(self):
        with patch.object(vpn, "ip") as command, patch.object(vpn, "save") as save, \
                patch.object(vpn, "tick", side_effect=[dict(primary=True, reserve=True), {}, dict(active=None)]):
            with self.assertRaisesRegex(ValueError, "резерв"):
                vpn.exercise()
        command.assert_called_with("link", "set", vpn.AWG, "up")
        save.assert_called_once_with("failover", False)

    def test_beelink_requires_both(self):
        parts = wizard.profile(dict(schema=1, profile="beelink"))
        self.assertTrue({"core", "amnezia", "adguard"} <= parts)
