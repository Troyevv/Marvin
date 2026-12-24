"""Server policy checks against the installed wheel and private Linux profiles."""

import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import UUID

import pysqlite3 as sql

from marvin.mcp.dependencies import track_grants
from marvin.mcp.policy import LEGACY_BINDINGS, PolicyFiles
from marvin.server.runtime import CATALOG, open_core


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server"
        self.modules = self.profile / "access-policy.modules.json"

    def denied(self, access, grant, ticket=None):
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            access.require(grant, ticket)

    def observed(self, core):
        return core.registry.core.run(
            lambda db: dict(db.execute("SELECT grant_name, enabled FROM observed_grants")))

    def test_fixed_bindings_all_closed_and_no_implicit_grants(self):
        self.assertEqual(CATALOG.bindings, {
            "server_read": "core/1/read",
            "server_gaming": "gaming/1/read",
            "server_operations": "core/1/control",
            "server_workflow_catalog": "n8n/1/read",
            "server_workflow_read": "n8n/1/read",
            "server_workflow_change": "n8n/1/control",
            "server_admin": "linux/1/control",
            "server_command": "linux/1/control",
            "server_system_read": "linux/1/read",
            "server_logs_read": "linux/1/read",
            "server_network_read": "linux/1/read",
            "server_container_read": "linux/1/read",
            "server_config_read": "linux/1/read",
            "server_config_change": "linux/1/control",
            "server_service_change": "linux/1/control",
            "server_container_change": "linux/1/control",
        })
        with open_core(self.profile) as core:
            access = core.registry.access
            self.assertEqual(self.observed(core), dict.fromkeys(CATALOG.owners, 0))
            for grant in CATALOG.owners:
                self.denied(access, grant)
            for grant in ("read", "desktop_capture", "n8n_manage_read", "n8n_manage_propose", "unknown"):
                self.denied(access, grant)
                with self.assertRaisesRegex(ValueError, "invalid_policy"):
                    core.set_policy(grant, "always")
            with self.assertRaisesRegex(ValueError, "invalid_policy"):
                core.set_policy("server_read", "temporary")
            core.set_policy("server_operations", "session")
            for grant in CATALOG.owners.keys() - {"server_operations"}:
                self.denied(access, grant)

    def test_owner_revocation_and_durable_identities(self):
        with open_core(self.profile) as core:
            access = core.registry.access
            access.module("gaming", True)
            for grant in CATALOG.owners:
                core.set_policy(grant, "always")
            ids = {g: access.grant_identity(g) for g in CATALOG.owners}
            self.assertEqual(len(set(ids.values())), len(ids))
            self.assertTrue(all(UUID(key).version == 4 for key in ids.values()))
        with open_core(self.profile) as core:
            access = core.registry.access
            access.module("gaming", True)
            for grant in ids:
                self.assertEqual(access.grant_identity(grant), ids[grant])
            for owner in (None, "desktop", "unknown"):
                with self.assertRaisesRegex(ValueError, "invalid_policy"):
                    core.revoke_policy(owner)
            core.revoke_policy("n8n")
            for grant, owner in CATALOG.owners.items():
                if owner == "n8n":
                    self.denied(access, grant)
                else:
                    self.assertEqual(access.grant_identity(grant), ids[grant])
        with open_core(self.profile) as core:
            access = core.registry.access
            access.module("gaming", True)
            for grant, owner in CATALOG.owners.items():
                if owner == "n8n":
                    self.denied(access, grant)
                    core.set_policy(grant, "always")
                    self.assertNotEqual(access.grant_identity(grant), ids[grant])
                else:
                    self.assertEqual(access.grant_identity(grant), ids[grant])

    def test_changed_owner_revision_or_risk_parks_only_affected_grant(self):
        for binding in ("linux/1/read", "core/2/read", "core/1/control"):
            with self.subTest(binding=binding):
                with open_core(self.profile) as core:
                    core.set_policy("server_read", "always")
                    core.set_policy("server_logs_read", "always")
                    original = core.registry.access.grant_identity("server_read")
                    other = core.registry.access.grant_identity("server_logs_read")
                saved = json.loads(self.modules.read_bytes())
                saved["bindings"]["server_read"] = binding
                self.modules.write_text(json.dumps(saved))
                with open_core(self.profile) as core:
                    self.denied(core.registry.access, "server_read")
                    self.assertEqual(core.registry.access.grant_identity("server_logs_read"), other)
                saved = json.loads(self.modules.read_bytes())
                self.assertEqual(saved["inactive"], ["server_read"])
                self.assertNotIn("server_read", saved["grant_ids"])
                with open_core(self.profile) as core:
                    self.denied(core.registry.access, "server_read")
                    core.set_policy("server_read", "always")
                    self.assertNotEqual(core.registry.access.grant_identity("server_read"), original)

    def test_corrupt_grant_records_fail_closed_without_repair(self):
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
            core.set_policy("server_logs_read", "always")
        original = self.modules.read_bytes()
        other = json.loads(original)["grant_ids"]["server_logs_read"]
        for field, value in (("grant_ids", None), ("grant_ids", "bad"), ("grant_ids", other),
                             ("bindings", None), ("bindings", "core//read")):
            with self.subTest(field=field, value=value):
                saved = json.loads(original)
                if value is None:
                    del saved[field]["server_read"]
                else:
                    saved[field]["server_read"] = value
                data = json.dumps(saved).encode()
                self.modules.write_bytes(data)
                with self.assertRaises(ValueError):
                    with open_core(self.profile):
                        self.fail("accepted damaged policy")
                self.assertEqual(self.modules.read_bytes(), data)

    def test_revoke_and_reissue_during_request_blocks_result(self):
        with open_core(self.profile) as core, ThreadPoolExecutor(1) as pool:
            access = core.registry.access
            core.set_policy("server_operations", "session")
            core.set_policy("server_workflow_change", "always")
            primary = access.require("server_operations")
            waiting, resume = Event(), Event()

            def request():
                with track_grants(access, "server_operations", primary) as call:
                    access.require("server_workflow_change", primary)
                    waiting.set()
                    self.assertTrue(resume.wait(5))
                    call.verify(access.require)

            result = pool.submit(request)
            try:
                self.assertTrue(waiting.wait(5))
                core.revoke_policy("n8n")
                self.denied(access, "server_workflow_change")
                core.set_policy("server_workflow_change", "always")
                access.require("server_workflow_change")
                access.require("server_operations", primary)
            finally:
                resume.set()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                result.result(timeout=5)

    def test_audit_covers_scope_changes_and_shutdown_invalidates_old_core(self):
        with open_core(self.profile) as core:
            core.set_policy("server_read", "session")
            ticket = core.registry.access.require("server_read")
            self.assertEqual(self.observed(core)["server_read"], 1)
            core.set_policy("server_read", "always")
            self.denied(core.registry.access, "server_read", ticket)
            core.set_policy("server_read", "denied")
            self.assertEqual(self.observed(core)["server_read"], 0)
            events = core.registry.core.run(lambda db: [event for event, in db.execute(
                "SELECT event FROM audit WHERE object_id='server_read' ORDER BY id")])
            self.assertEqual(events, ["grant.disabled", "policy.session", "grant.enabled",
                                      "policy.pending", "policy.always", "policy.pending",
                                      "policy.denied", "grant.disabled"])
        with open_core(self.profile.parent / "other") as other:
            with self.assertRaisesRegex(ValueError, "policy_unavailable"):
                core.set_policy("server_read", "always")
            self.denied(other.registry.access, "server_read")

    def test_crash_recovery_ignores_stale_journal_and_downgraded_grants(self):
        subprocess.run([sys.executable, "-I", "-c", """
import os, sys
from pathlib import Path
from marvin.server.runtime import open_core
with open_core(Path(sys.argv[1])) as core:
    core.set_policy("server_read", "always")
    core.set_policy("server_logs_read", "always")
    core.set_policy("server_logs_read", "session")
    core.set_policy("server_workflow_read", "always")
    core.set_policy("server_workflow_read", "denied")
    core.set_policy("server_operations", "session")
    os._exit(0)
""", self.profile], timeout=10, check=True)
        with open_core(self.profile) as core:
            core.registry.access.require("server_read")
            for grant in ("server_logs_read", "server_workflow_read", "server_operations"):
                self.denied(core.registry.access, grant)
                self.assertEqual(self.observed(core)[grant], 0)

    def test_failed_disk_revoke_is_reported_disarms_live_and_can_be_retried(self):
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
            with patch("marvin.mcp.policy.atomic_write", side_effect=OSError), self.assertRaises(OSError):
                core.set_policy("server_read", "denied")
            self.denied(core.registry.access, "server_read")
            self.assertEqual(self.observed(core)["server_read"], 0)
            core.set_policy("server_read", "denied")
        with open_core(self.profile) as core:
            self.denied(core.registry.access, "server_read")

    def test_sqlite_write_failure_disarms_all_live_grants(self):
        with open_core(self.profile) as core:
            core.set_policy("server_read", "session")
            core.registry.core.run(lambda db: db.execute("PRAGMA query_only=ON"))
            try:
                with self.assertRaises(sql.Error):
                    core.set_policy("server_logs_read", "session")
                for grant in ("server_read", "server_logs_read"):
                    self.denied(core.registry.access, grant)
                with self.assertRaisesRegex(ValueError, "policy_unavailable"):
                    core.set_policy("server_read", "session")
            finally:
                core.registry.core.run(lambda db: db.execute("PRAGMA query_only=OFF"))

    def test_desktop_policy_files_are_rejected_without_rewrite(self):
        with open_core(self.profile):
            pass
        base = self.profile / "access-policy.json"
        for grant in ("desktop_capture", "read"):
            with self.subTest(grant=grant):
                PolicyFiles(base, LEGACY_BINDINGS).save({grant}, reviewed=grant)
                before = {p: p.read_bytes() for p in (base, self.modules)}
                with self.assertRaises(ValueError):
                    with open_core(self.profile):
                        self.fail("accepted Windows policy")
                for path, data in before.items():
                    self.assertEqual(path.read_bytes(), data)
