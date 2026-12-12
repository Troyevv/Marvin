"""Cross-version grant persistence, explicit re-authorization and interrupted migration."""

import json
import re
import tempfile
import unittest
from dataclasses import replace
from marvin.core.catalog import CATALOG, Catalog
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from marvin.core.config import atomic_write
from marvin.mcp import access
from marvin.mcp import policy as codec
from marvin.mcp.policy import PORTABLE, PolicyFiles


class GrantCompatibility(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # The R1.6 fixture intentionally omits Codex and the two R1.7 permissions.
        self.catalog = Catalog(
            replace(m, permissions=tuple(p for p in m.permissions if p.id not in {"desktop_capture", "desktop_metadata"}))
            for m in CATALOG.modules.values() if m.name != "codex"
        )
        self.path = self.profile / "access-policy.json"
        self.extra = self.profile / "access-policy.modules.json"

    def legacy(self, *names):
        raw = json.dumps({"version": 1, "allowed": list(names)}, indent=2).encode()
        atomic_write(self.path, raw)
        return raw

    def open(self, catalog=None):
        result = access.LocalAccess(self.profile, catalog or self.catalog)
        result.module("dot", True)
        if "codex" in result.modules:
            result.module("codex", True)
        result.restore_policy()
        return result

    def denied(self, policy, *names):
        for name in names:
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                policy.require(name)

    def test_windows_catalog_has_local_controls_including_specialized_pages(self):
        qml = Path(__file__).resolve().parents[1] / "src/marvin/ui/qml"
        controls = set()
        for page in ("AccessPage", "CodexGrant", "DotPolicy", "InitiativeSettings"):
            source = (qml / f"{page}.qml").read_text(encoding="utf-8")
            controls.update(re.findall(r'GrantRow\s*\{[^{}]*grantName:\s*"(\w+)"', source))
            for model in re.findall(r'model:[^\n]*?(\["[^\n]+?\])[^\n]*\s+GrantRow\s*\{[^{}]*grantName: modelData', source):
                controls.update(json.loads(model))
        self.assertEqual(set(CATALOG.permissions), controls)

    def test_upgraded_profile_does_not_infer_immediate_analysis(self):
        previous = Catalog(
            replace(m, permissions=tuple(p for p in m.permissions if p.id != "system_file_analysis"))
            for m in CATALOG.modules.values()
        )
        old = self.open(previous)
        for name in ("jobs", "system_file_metadata"):
            old.set_policy(name, "always")
        current = self.open(CATALOG)
        current.generation("jobs", "system_file_metadata")
        self.denied(current, "system_file_analysis")

    def test_r15_and_r17_names_survive_without_authority(self):
        foreign = ["codex", "desktop_capture", "desktop_metadata", "Future.read/v3"]
        raw = self.legacy(*PORTABLE, *foreign, "dot_read")
        policy = self.open()
        self.assertFalse(policy.policy_problem)
        for name in (*PORTABLE, "dot_read"):
            policy.require(name)
        self.denied(policy, *foreign)
        with self.assertRaisesRegex(ValueError, "invalid_policy"):
            policy.set_policy("codex", "always")
        policy.configure({"codex"})
        self.denied(policy, "codex", "read")
        policy.restore_policy()
        policy.set_policy("message", "denied")
        policy.set_policy("dot_notify", "always")
        policy.set_policy("jobs", "session")
        restored = self.open()
        restored.require("dot_notify")
        self.denied(restored, "message", "jobs", *foreign)
        legacy = json.loads(self.path.read_bytes())
        self.assertEqual(set(legacy), {"version", "allowed"})
        self.assertEqual(set(legacy["allowed"]), set(PORTABLE) - {"message", "jobs"})
        self.assertCountEqual(json.loads(self.extra.read_bytes())["inactive"], foreign)
        self.assertEqual(
            (self.profile / "access-policy.before-v2.json").read_bytes(), raw
        )
        restored.revoke_policy()
        self.denied(self.open(), "read", "dot_notify", *foreign)
        self.assertCountEqual(json.loads(self.extra.read_bytes())["inactive"], foreign)

    def test_integrated_registry_requires_a_new_local_decision(self):
        self.legacy("read", "codex")
        self.open()
        integrated = self.open(CATALOG)
        integrated.require("read")
        self.denied(integrated, "codex")
        integrated.set_policy("jobs", "always")
        self.denied(self.open(CATALOG), "codex")
        integrated.set_policy("codex", "always")
        self.open(CATALOG).require("codex")
        self.denied(self.open(), "codex")
        self.assertIn("codex", json.loads(self.extra.read_bytes())["inactive"])
        self.denied(self.open(CATALOG), "codex")

    def test_old_writer_cannot_resurrect_a_module_after_global_revoke(self):
        policy = self.open()
        policy.set_policy("dot_events", "always")
        raw = self.path.read_bytes()
        # Even identical base contents replaced by a legacy writer are a new revision.
        atomic_write(self.path, raw)
        self.denied(self.open(), "dot_events")
        self.assertIn("dot_events", json.loads(self.extra.read_bytes())["inactive"])
        self.open().set_policy("dot_events", "always")
        self.open().require("dot_events")
        self.path.unlink()
        self.denied(self.open(), "dot_events")

    def test_legacy_revoke_is_detectable_on_coarse_filesystems(self):
        old_bytes = self.legacy()
        self.open().set_policy("dot_events", "always")
        self.assertNotEqual(self.path.read_bytes(), old_bytes)
        # Simulate the legacy writer on a filesystem that reuses both inode and mtime.
        # The remaining content digest must independently disarm the old approval.
        revision = json.loads(self.extra.read_bytes())["base_revision"]
        legacy_revision = (
            revision.rsplit(":", 1)[0] + ":" + sha256(old_bytes).hexdigest()
        )
        atomic_write(self.path, old_bytes)
        with patch.object(
            codec, "read_base", return_value=(old_bytes, legacy_revision)
        ):
            self.denied(self.open(), "dot_events")
        self.assertIn("dot_events", json.loads(self.extra.read_bytes())["inactive"])

    def test_unknown_format_and_invalid_types_are_read_only(self):
        for name, value in (
            ("access-policy.json", {"version": True, "allowed": ["read"]}),
            ("access-policy.json", {"version": 9, "allowed": ["read"]}),
            ("access-policy.json", {"version": 1, "allowed": [True]}),
            ("access-policy.modules.json", {"version": 9, "allowed": ["read"]}),
        ):
            with self.subTest(name=name, value=value):
                self.legacy("read")
                target = self.profile / name
                raw = json.dumps(value).encode()
                target.write_bytes(raw)
                policy = self.open()
                self.assertTrue(policy.policy_problem)
                self.denied(policy, "read")
                with self.assertRaisesRegex(ValueError, "policy_unavailable"):
                    policy.set_policy("read", "always")
                self.assertEqual(target.read_bytes(), raw)
                target.unlink()

    def test_interruption_preserves_evidence_and_never_grants_foreign_name(self):
        for fail_at in range(1, 5):
            with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as temp:
                profile = Path(temp)
                path = profile / "access-policy.json"
                path.write_bytes(b'{"version":1,"allowed":["read","codex","dot_read"]}')
                original = path.read_bytes()
                calls = 0

                def interrupted(target, data, stop=fail_at):
                    nonlocal calls
                    calls += 1
                    if calls == stop:
                        raise OSError("interrupted")
                    atomic_write(target, data)

                with patch("marvin.mcp.policy.atomic_write", interrupted):
                    unavailable = access.LocalAccess(profile, self.catalog)
                    unavailable.restore_policy()
                    self.denied(unavailable, "read", "codex", "dot_read")
                restored = access.LocalAccess(profile, self.catalog)
                restored.restore_policy()
                restored.require("read")
                self.denied(restored, "codex")
                self.assertEqual(
                    (profile / "access-policy.before-v2.json").read_bytes(), original
                )
                disk = PolicyFiles(path, self.catalog.bindings)
                self.assertIn("codex", disk.inactive)
                self.assertIn("dot_read", disk.inactive | disk.allowed)


class InFlightPermissions(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.access = access.LocalAccess(self.profile)
        self.access.module("dot", True)

    def test_admission_survives_independent_changes_and_same_decision(self):
        self.access.set_policy("read", "always")
        ticket = self.access.require("read")
        identity = self.access.grant_identity("read")
        self.access.set_policy("desktop_metadata", "session")
        self.access.set_policy("read", "always")
        self.access.module("desktop", False)
        self.access.module("desktop", True)
        self.assertEqual(self.access.require("read", ticket), ticket)
        self.assertEqual(self.access.grant_identity("read"), identity)
        self.access.set_policy("read", "denied")
        self.access.set_policy("read", "always")
        self.assertNotEqual(self.access.grant_identity("read"), identity)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("read", ticket)

    def test_grants_acquired_after_admission_cannot_complete_old_work(self):
        self.access.set_policy("read", "session")
        earlier = self.access.require("read")
        self.access.set_policy("jobs", "session")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("jobs", earlier)
        both = self.access.generation("read", "jobs")
        self.access.set_policy("desktop_metadata", "session")
        self.access.set_policy("jobs", "session")
        self.assertEqual(both, self.access.generation("read", "jobs"))
        self.access.require("read", both)
        self.access.require("jobs", both)
        self.access.set_policy("jobs", "denied")
        self.access.set_policy("jobs", "session")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("jobs", both)
        self.access.require("read", both)
        for invalid in (1, self.access.require("read") + 1, True, 1.0):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "permission_denied"):
                self.access.require("read", invalid)

    def test_generation_checks_support_both_targeted_and_global_invalidation(self):
        self.access.configure({"read", "desktop_capture"})
        read = self.access.require("read")
        capture = self.access.require("desktop_capture")
        self.access.invalidate_capture()
        self.assertEqual(read, self.access.require("read", read))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("desktop_capture", capture)
        fresh = self.access.require("desktop_capture")
        self.access.invalidate_tickets()
        for grant, ticket in (("read", read), ("desktop_capture", fresh)):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.access.require(grant, ticket)

    def test_temporary_pause_persistent_identity_and_global_stop_during_pause(self):
        self.access.set_policy("dot_events", "always")
        self.access.set_policy("dot_read", "session")
        self.access.set_policy("read", "always")
        identity = self.access.grant_identity("dot_events")
        read, events = self.access.require("read"), self.access.require("dot_events")
        self.access.module("dot", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events")
        self.access.module("dot", True)
        self.assertEqual(self.access.grant_identity("dot_events"), identity)
        self.access.require("read", read)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events", events)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_read")
        self.access.module("dot", False)
        self.access.configure(set())
        self.access.module("dot", True)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events")
        self.access.restore_policy()
        self.assertEqual(self.access.grant_identity("dot_events"), identity)
        self.access.module("dot", False)
        self.access.revoke_policy("dot")
        self.access.module("dot", True)
        self.access.restore_policy()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events")

    def test_restart_preserves_portable_identity_but_invalidates_old_ticket(self):
        self.access.set_policy("read", "always")
        ticket = self.access.require("read")
        identity = self.access.grant_identity("read")
        self.access.set_policy("dot_events", "always")
        reopened = access.LocalAccess(self.profile)
        reopened.restore_policy()
        self.assertEqual(reopened.grant_identity("read"), identity)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            reopened.require("read", ticket)
        # An old writer replacing v1 may have revoked and reissued the same name.
        path = self.profile / "access-policy.json"
        atomic_write(path, path.read_bytes())
        reopened = access.LocalAccess(self.profile)
        reopened.restore_policy()
        self.assertNotEqual(reopened.grant_identity("read"), identity)

    def test_regrant_after_failed_disk_revoke_replaces_old_identity(self):
        self.access.set_policy("dot_events", "always")
        before = self.access.grant_identity("dot_events")
        admitted = self.access.require("dot_events")
        with patch("marvin.mcp.policy.atomic_write", side_effect=OSError("full")), self.assertRaises(OSError):
            self.access.set_policy("dot_events", "denied")
        self.access.restore_policy()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events")
        self.access.set_policy("dot_events", "always")
        self.assertNotEqual(before, self.access.grant_identity("dot_events"))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require("dot_events", admitted)

    def test_provider_pause_invalidates_only_its_dependents_even_without_its_grants(self):
        self.access.set_policy("dot_image", "session")
        admitted = self.access.require("dot_image")
        self.access.require_module("desktop", admitted)
        self.access.module("system", False)
        self.access.module("system", True)
        self.access.require_module("desktop", admitted)
        self.access.module("desktop", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require_module("desktop", admitted)
        self.access.module("desktop", True)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.access.require_module("desktop", admitted)
        self.access.require("dot_image", admitted)
        self.access.require_module("desktop", self.access.require("dot_image"))

    def test_legacy_v3_writer_cannot_rebind_an_opaque_portable_identity(self):
        self.access.set_policy("read", "always")
        before = self.access.grant_identity("read")
        path = self.profile / "access-policy.json"
        sidecar = self.profile / "access-policy.modules.json"
        # v3 binds its known extension IDs to the replacement base. It also
        # preserves opaque fields unchanged, including our older portable binding.
        atomic_write(path, path.read_bytes())
        saved = json.loads(sidecar.read_bytes())
        saved["base_revision"] = codec.read_base(path)[1]
        atomic_write(sidecar, json.dumps(saved).encode())
        reopened = access.LocalAccess(self.profile)
        reopened.restore_policy()
        self.assertNotEqual(reopened.grant_identity("read"), before)
