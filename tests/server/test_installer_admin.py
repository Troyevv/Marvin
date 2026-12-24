from argparse import Namespace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import administration as admin
    import common
    import wizard
    import network


class AdministrationTests(unittest.TestCase):
    def test_existing_profile_needs_no_install_or_vpn(self):
        record = dict(digest="new", version="0.1.3", core_schema=2, selection=dict(profile="beelink"))
        state = dict(https="running", polling="limited", root="awaiting_owner")
        with (patch.object(wizard, "read", side_effect=lambda name: record if name == "installed" else None),
              patch.object(wizard.lifecycle, "verify_install"), patch.object(wizard, "dependencies"),
              patch.object(wizard, "approved", return_value=True), patch.object(wizard, "status", return_value="running"),
              patch.object(admin, "setup", return_value=state), patch.object(admin, "identity", return_value=("id", {})),
              patch.object(wizard.core, "install") as install, patch.object(wizard, "components") as components):
            with TemporaryDirectory() as tmp, patch.object(wizard.core, "BASE", Path(tmp)), patch.object(admin, "offer_permission"):
                result = wizard.apply(Namespace(action="admin", profile=None), dict(digest="new", core_schema=2), None)
            self.assertFalse(result["ready"])
            self.assertEqual(result["device_id"], "id")
            install.assert_not_called()
            components.assert_not_called()

    def test_managed_socket_limit_and_rollback(self):
        name = "marvin-shell.socket"
        new = (DEPLOY / "admin" / name).read_text()
        self.assertIn("MaxConnections=4", new)
        self.assertIn("MaxConnections=1", (DEPLOY / "admin" / "marvin-root.socket").read_text())
        old = new.replace("MaxConnections=4", "MaxConnections=1")
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            previous = directory / "previous"
            (previous / "admin").mkdir(parents=True)
            (previous / "admin" / name).write_text(old)
            path = directory / name
            path.write_text(old)
            def query(_, key, unit):
                self.assertEqual(unit, name)
                return dict(FragmentPath=str(path), DropInPaths="", ActiveState="active", NConnections="0",
                            MaxConnections=path.read_text().split("MaxConnections=")[1].splitlines()[0])[key]
            with (patch.object(admin, "read", return_value=True),
                  patch.object(admin, "verify_managed"),
                  patch.object(admin, "managed", side_effect=lambda p, text, mode: p.write_text(text)),
                  patch.multiple(admin.core, UNITS=directory, query=query),
                  patch.object(admin.core, "ctl") as ctl):
                admin.shell_slots(previous, DEPLOY)
                self.assertEqual(path.read_text(), new)
                admin.shell_slots(DEPLOY, previous)
                self.assertEqual(path.read_text(), old)
                self.assertEqual(ctl.call_count, 2)
                path.write_text("changed")
                with self.assertRaises((ValueError, PermissionError, RuntimeError)):
                    admin.shell_slots(previous, DEPLOY)

    def test_only_local_workers_installed(self):
        self.assertNotIn("marvin-admin-tunnel.service", admin.UNITS)
        self.assertIn("marvin-shell.socket", admin.UNITS)
        self.assertIn("marvin-root.socket", admin.UNITS)

    def test_independent_owner_origins_in_both_orders(self):
        for first in ("admin-local", "provisioned"):
            with (patch.object(common, "read", side_effect=lambda name: name == first),
                  patch.object(common, "managed") as write):
                common.administration(admin=first == "provisioned", workflows=first == "admin-local")
                env = write.call_args.args[1]
                for field in ("MARVIN_ADMIN_DIRECTORY=", "MARVIN_UNIFIED_SHELL=1", "MARVIN_WORKFLOWS_DIRECTORY="):
                    self.assertEqual(env.count(field), 1)

    def test_validate_browser_key_before_pinning(self):
        with self.assertRaises(ValueError):
            admin.fingerprint("04" + "0" * 128)
        key = ec.generate_private_key(ec.SECP256R1()).public_key()
        point = key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()
        self.assertEqual(len(admin.fingerprint(point)), 64)

    def test_return_active_manual_tunnel_without_enabling_or_changing_access(self):
        from contextlib import ExitStack
        with ExitStack() as stack:
            for name in ("units", "settings", "check_https", "managed", "verify_managed", "save", "administration"):
                stack.enter_context(patch.object(admin, name))
            for name in ("directory", "unit_paths"):
                stack.enter_context(patch.object(admin.core, name))
            stack.enter_context(patch.object(admin.tls, "certificates"))
            stack.enter_context(patch.object(admin, "read", side_effect=lambda name, default=None: default))
            stack.enter_context(patch.object(admin.core, "account")).return_value.pw_uid = 900
            stack.enter_context(patch.object(admin.core, "query", return_value="active"))
            credentials = stack.enter_context(patch.object(admin.core, "access_files", return_value={"route": "original"}))
            stack.enter_context(patch.object(Path, "exists", return_value=True))
            stack.enter_context(patch.object(Path, "is_file", return_value=True))
            stack.enter_context(patch.object(Path, "read_text", return_value=""))
            ctl = stack.enter_context(patch.object(admin.core, "ctl"))
            admin.provision("owner-test-only")
            self.assertEqual(credentials.call_count, 2)
            self.assertEqual([c.args for c in ctl.call_args_list if admin.core.TUNNEL in c.args],
                             [("stop", admin.core.TUNNEL), ("start", admin.core.TUNNEL)])

    def test_clean_profile_offers_admin_before_network_and_does_not_depend_on_it(self):
        sequence = []
        state = dict(https="running", polling="running", root="enrolled")
        with (patch.object(wizard, "read", return_value=None),
              patch.object(wizard, "approved", return_value=True), patch.object(wizard, "dependencies"),
              patch.object(wizard, "status", return_value="running"),
              patch.object(admin, "offer_permission", return_value="unchanged"),
              patch.object(admin.connections, "tunnel", return_value={"tunnel": "running"}),
              patch.object(admin, "setup", side_effect=lambda: sequence.append("admin") or state),
              patch.object(network, "install", side_effect=lambda *a: sequence.append("vpn")),
              patch.object(network, "report", side_effect=ValueError("pending"))):
            result = wizard.components({"profile": "beelink"}, {"core", "amnezia", "tunnel"}, True)
        self.assertEqual(sequence, ["admin", "vpn"])
        self.assertEqual(result["admin"], state)
        self.assertEqual(result["components"]["tunnel"], "running")
        self.assertFalse(result["ready"])

    def test_english_yes_and_unrecognized_input(self):
        for value in ("yes", " YES\r", "Да", "да"):
            with patch("builtins.input", return_value=value):
                self.assertTrue(common.approved("Test"))
        with patch("builtins.input", side_effect=["нуы", "yes"]):
            self.assertTrue(common.approved("Test"))
        with patch("builtins.input", return_value=""):
            self.assertFalse(common.approved("Test"))

    def test_mobile_network_only(self):
        self.assertEqual(admin.lan_address("192.168.1.21/24"), "192.168.1.21")
        for value in ("0.0.0.0/0", "127.0.0.1/8", "192.168.1.1/8", "1.1.1.1/24", "10.0.0.255/24"):
            with self.assertRaises(ValueError):
                admin.lan_address(value)

    def test_mobile_cold_start_and_permanent_failures(self):
        import subprocess
        refused = subprocess.CalledProcessError(7, ["curl"])
        with (patch.object(admin.tls, "check", side_effect=[refused] * 24 + [None]) as probe,
              patch.object(admin.time, "sleep")):
            admin.wait_mobile("192.168.1.123")
            self.assertEqual(probe.call_count, 25)
        for error in (subprocess.CalledProcessError(60, ["curl"]), refused):
            with (patch.object(admin.tls, "check", side_effect=error) as probe,
                  patch.object(admin.time, "monotonic", side_effect=[0, 121]),
                  self.assertRaises(subprocess.CalledProcessError)):
                admin.wait_mobile("192.168.1.123")
            self.assertEqual(probe.call_count, 1)

    def test_mobile_health_uses_real_interface(self):
        with patch.object(admin.tls, "run", return_value="200") as curl:
            admin.tls.check("192.168.1.123", 18446, "/v1/owner/shell", {200})
            self.assertIn("192.168.1.123:18446:192.168.1.123", curl.call_args.args)
            admin.tls.check("admin.marvin.localhost", 18445, "/v1/owner/shell", {200})
            self.assertIn("admin.marvin.localhost:18445:127.0.0.1", curl.call_args.args)

    def test_managed_readiness_binds_real_project_member_and_loopback(self):
        import json
        from marvin.server import managed
        from marvin.server.maintenance import Service
        from marvin.server.n8n import runtime
        from types import SimpleNamespace
        plan = {"started": True, "identity": "owner"}
        project = SimpleNamespace(COMPOSE=["docker", "compose"], PROJECT="marvin-p2d", volume=lambda _: None)
        cid = "a" * 64
        def probe(ip, image):
            bindings = {"5678/tcp": [{"HostIp": ip, "HostPort": "5678"}]}
            data = f"{image} owner marvin-p2d n8n running healthy " + json.dumps(bindings)
            with (patch.dict(sys.modules, {"workflows": project}), patch.object(common, "read", return_value=plan),
                  patch.object(common, "run", side_effect=[cid, data]) as run,
                  patch.object(runtime, "readiness_problem", return_value=None)):
                result = managed.n8n(Service(action="status", name="n8n"))
                self.assertEqual(run.call_args.args[-1], cid)
                return result
        self.assertEqual(probe("127.0.0.1", managed.protected.IMAGE)["health"], "ready")
        with self.assertRaisesRegex(ValueError, "wrong_binding"):
            probe("0.0.0.0", managed.protected.IMAGE)
        with self.assertRaisesRegex(ValueError, "wrong_image"):
            probe("127.0.0.1", "other")
