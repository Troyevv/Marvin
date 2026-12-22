import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SERVER = Path(__file__).resolve().parents[2] / "packaging/server"
DEPLOY = SERVER / "deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import wizard
    import connections
    import workflows
    import private_https


class ComponentsTest(unittest.TestCase):
    def test_select_independent_components(self):
        self.assertEqual(wizard.profile(dict(schema=1, profile="beelink")),
                         {"core", "docker", "n8n", "desktop", "tunnel", "amnezia", "adguard"})
        self.assertEqual(wizard.profile(dict(schema=1, profile="custom", components=["n8n"])),
                         {"core", "docker", "n8n"})
        self.assertEqual(wizard.profile(dict(schema=1, profile="custom", components=["desktop"])),
                         {"core", "desktop"})

    def test_secrets_are_prompted_without_echo_and_never_accepted_in_profile(self):
        profile = dict(schema=1, profile="beelink")
        with patch.object(wizard, "read", return_value=None), \
                patch("builtins.input", side_effect=["/root/awg.conf", "192.168.1.0/24", "tunnel_probe"]), \
                patch.object(wizard.getpass, "getpass", side_effect=["email", "pass", "form", "owner", "key"]) as prompt:
            values = wizard.answers(wizard.profile(profile))
        self.assertEqual(prompt.call_count, 5)
        self.assertEqual(values["runtime_key"], "key")
        for extra in (dict(answers=values), dict(files={"unknown": "/root/other"})):
            with self.assertRaises(ValueError):
                wizard.profile(profile | extra)

    def test_control_plane_evidence_independent_of_http_200(self):
        details = dict(consecutive_failures=0)
        snapshot = dict(schema_version=1, ready=True, components={"control-plane": dict(status="ok", details=details)})
        self.assertEqual(connections.polling(snapshot), "limited")
        details.update(last_success=datetime.now(timezone.utc).isoformat())
        self.assertEqual(connections.polling(snapshot), "running")
        details.update(consecutive_failures=1)
        self.assertEqual(connections.polling(snapshot), "limited")
        details.update(http_status=429)
        self.assertEqual(connections.polling(snapshot), "rate_limited")

    def test_form_only_gets_dedicated_credentials(self):
        flow = json.loads((SERVER / "n8n/marvin-tools.json").read_bytes())
        ids = {key: {"name": key, "id": str(i)} for i, key in enumerate(("form", "read", "propose"))}
        result = workflows.bind_form(flow, "172.20.0.1", ids)
        links = [(node["name"], node["credentials"]) for node in result["nodes"] if "credentials" in node]
        self.assertEqual(len(links), 7)
        self.assertEqual(json.dumps(result).count("172.20.0.1:18767"), 5)
        for name, credentials in links:
            if name in ("Инструменты Marvin", "Результат"):
                self.assertEqual(credentials, {"httpBasicAuth": ids["form"]})
            else:
                self.assertEqual(credentials, {"httpHeaderAuth": ids["propose" if name == "Предложение" else "read"]})

    def test_unknown_post_is_not_sent_a_second_time(self):
        state = {}
        with patch.object(workflows, "read", return_value=state), patch.object(workflows, "save"):
            with self.assertRaises(TimeoutError):
                workflows.once("form", lambda: (_ for _ in ()).throw(TimeoutError()))
            with self.assertRaisesRegex(ValueError, "неизвестен"):
                workflows.once("form", lambda: self.fail("duplicate"))
            self.assertEqual(workflows.once("echo", lambda: "known"), "known")
            self.assertEqual(workflows.once("echo", lambda: self.fail("duplicate")), "known")

    def test_diagnostic_rejects_stale_or_untrusted_vpn_status(self):
        from marvin.server.linux import system
        from types import SimpleNamespace
        import os
        import time

        for uid, age, expected in ((0, 0, "adguard"), (0, 120, None), (1000, 0, None)):
            missing = []
            with tempfile.TemporaryFile() as f:
                f.write(b"mv-reserve\n")
                f.seek(0)
                info = SimpleNamespace(st_uid=uid, st_mode=0o100644, st_nlink=1, st_mtime=time.time() - age)
                with patch.object(system.os, "open", return_value=os.dup(f.fileno())), \
                        patch.object(system.os, "fstat", return_value=info):
                    self.assertEqual(system.vpn_egress(missing), expected)
            self.assertEqual(bool(missing), expected is None)

    def test_subnet(self):
        self.assertNotEqual(workflows.subnet([{"dst": "172.29.248.0/24"}]), "172.29.248.0/29")
        with self.assertRaises(ValueError):
            workflows.subnet([{"dst": "172.16.0.0/12"}])

    def test_distinct_tls_names_verified_by_system_openssl(self):
        with tempfile.TemporaryDirectory() as work, patch.object(private_https, "CONFIG", Path(work)), \
                patch.object(private_https, "read", return_value=None), patch.object(private_https, "save"), \
                patch.object(private_https, "managed", side_effect=lambda path, value: path.write_text(value)):
            private_https.certificates()
            self.assertNotEqual(Path(work, "owner.key").read_bytes(), Path(work, "forms.key").read_bytes())
            self.assertEqual(len(list(Path(work).glob("*.key"))), 2)
