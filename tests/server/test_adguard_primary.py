"""AdGuard-first installations are host-managed, including during a manual pause."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import install as core
    import network
    import wizard
    import adguard_primary as pair
    import vpn_portal as portal


class PreservationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(core, BASE=self.root, UNITS=self.root))
        self.unit = self.root / "marvin-failover.service"
        self.unit.write_text("owner unit")

    def test_incomplete_update_cannot_advance_current(self):
        tree = self.root / "incoming"
        tree.mkdir()
        with self.assertRaisesRegex(ValueError, "AmneziaWG"):
            core.stage(tree, "new")
        self.assertTrue(tree.is_dir())
        self.assertEqual(self.unit.read_text(), "owner unit")
        self.unit.unlink()
        self.assertEqual(core.stage(tree, "new"), self.root / "new")

    def test_paused_external_vpn_never_replaced_by_native_units(self):
        with patch.object(wizard, "read", return_value=None), patch("builtins.input", return_value="") as prompt:
            self.assertEqual(wizard.answers({"core", "amnezia", "adguard"}), {})
            prompt.assert_not_called()
        with (
            patch.object(network, "read", return_value=None),
            patch.object(network, "check_conflicts") as detect,
            patch.object(network, "install_units") as units,
            patch.object(network, "ctl") as ctl,
        ):
            network.install({}, False, {"amnezia", "adguard"})
            detect.assert_not_called()
            ctl.assert_not_called()
            units.assert_not_called()

    def test_conflicting_native_profile_blocks_switch(self):
        state = self.root / ".installer"
        state.mkdir()
        (state / "vpn").write_text("{}")
        with self.assertRaisesRegex(ValueError, "два контроллера"):
            core.check_failover(self.root)

    def test_status_does_not_claim_kill_switch_or_show_stale_channels(self):
        state = dict(active="amnezia", amnezia=True, adguard=True, manual=True)
        with patch.object(network, "snapshot", side_effect=[state, {}]):
            report = network.report()
            self.assertEqual(report["active"], "amnezia")
            self.assertTrue(report["manual"])
            self.assertEqual(report["kill_switch"], "unmanaged")
            self.assertIsNone(network.report()["active"])


class SwitchingTests(unittest.TestCase):
    def test_failover_flapping_recovery_manual_and_pause(self):
        state = False, 3, 0
        for ad, awg, pinned, expected in [
            (False, True, False, False),
            (False, True, False, True),
            (True, True, False, True),
            (False, True, False, True),
            (True, True, False, True),
            (True, True, False, True),
            (True, True, False, False),
            (True, True, True, True),
            (True, True, True, True),
            (True, True, False, False),
            (True, True, True, True),
            (True, False, True, False),
            (False, False, False, False),
        ]:
            state = pair.choose(state, ad, awg, pinned=pinned)
            self.assertEqual(state[0], expected)
        self.assertEqual(pair.choose((True, 1, 0), True, True, enabled=False, pinned=True), (False, 0, 0))

    def test_only_complete_primary_routes_are_mirrored(self):
        routes = [dict(dst=net, table="880", dev="tun0") for net in ("1.0.0.0/8", "8.0.0.0/8", "94.140.14.0/24")]
        routes.append(dict(dst="default", table="main", dev="wan"))
        with patch.object(pair, "ip", return_value=json.dumps(routes)):
            self.assertEqual(pair.prefixes(), [r["dst"] for r in routes[:3]])
        for bad in (
            routes[:2],
            routes + [dict(table=880, dev="tun0", dst="192.168.0.0/16")],
            routes + [dict(table=880, dev="other", dst="11.0.0.0/8")],
        ):
            with patch.object(pair, "ip", return_value=json.dumps(bad)):
                self.assertIsNone(pair.prefixes())

    def test_only_healthy_reserve_and_observed_mode_acknowledged(self):
        with TemporaryDirectory() as tmp, patch.object(portal, "MANUAL", Path(tmp) / "manual"):
            up = dict(active="adguard", adguard=True, amnezia=True, manual=False)
            pinned = dict(up, active="amnezia", manual=True)
            with patch.object(portal, "snapshot", side_effect=[{}, dict(up, amnezia=False), up, pinned, up]):
                for action in ("reserve", "reserve", "unknown"):
                    with self.assertRaises(ValueError):
                        portal.request_mode(action)
                    self.assertFalse(portal.MANUAL.exists())
                portal.request_mode("reserve")
                self.assertTrue(portal.MANUAL.exists())
                portal.request_mode("auto")
                self.assertFalse(portal.MANUAL.exists())

    def test_owner_panel_and_home_agree(self):
        d = dict(service=True, pending=False, autostart=True)
        v = dict(active="adguard", adguard=True, amnezia=True, manual=False)
        for snapshot, title, action in [
            (v, "AdGuard", "reserve"),
            (dict(v, manual=True, active="amnezia"), "AmneziaWG", "auto"),
            ({}, "Нет данных", None),
            (dict(v, amnezia=False), "AdGuard", None),
        ]:
            with patch.object(portal, "snapshot", return_value=snapshot):
                page = portal.panel(d, "test-csrf")
                self.assertEqual(portal.describe(snapshot)[0], title)
                self.assertIn(title, page)
                self.assertIn('name="csrf" value="test-csrf"', page)
                for candidate in ("reserve", "auto"):
                    self.assertEqual(f'value="{candidate}"' in page, candidate == action)
