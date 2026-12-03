"""Cross-version grant persistence, explicit re-authorization and interrupted migration."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from marvin.core.config import atomic_write
from marvin.mcp import access
from marvin.mcp.policy import PORTABLE, PolicyFiles


class GrantCompatibility(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.profile / "access-policy.json"
        self.extra = self.profile / "access-policy.modules.json"

    def legacy(self, *names):
        raw = json.dumps({"version": 1, "allowed": list(names)}, indent=2).encode()
        atomic_write(self.path, raw)
        return raw

    def open(self):
        result = access.LocalAccess(self.profile)
        result.restore_policy()
        return result

    def denied(self, policy, *names):
        for name in names:
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                policy.require(name)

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
        with (
            patch.dict(access.OWNERS, {"codex": "core"}),
            patch.object(access, "GRANTS", (*access.GRANTS, "codex")),
        ):
            integrated = self.open()
            integrated.require("read")
            self.denied(integrated, "codex")
            integrated.set_policy("jobs", "always")
            self.denied(self.open(), "codex")
            integrated.set_policy("codex", "always")
            self.open().require("codex")
        # A build without the module sees a previously active v2 grant.
        self.denied(self.open(), "codex")
        self.assertIn("codex", json.loads(self.extra.read_bytes())["inactive"])
        with (
            patch.dict(access.OWNERS, {"codex": "core"}),
            patch.object(access, "GRANTS", (*access.GRANTS, "codex")),
        ):
            self.denied(self.open(), "codex")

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
        from hashlib import sha256
        from marvin.mcp import policy as codec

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
                    unavailable = access.LocalAccess(profile)
                    unavailable.restore_policy()
                    self.denied(unavailable, "read", "codex", "dot_read")
                restored = access.LocalAccess(profile)
                restored.restore_policy()
                restored.require("read")
                self.denied(restored, "codex")
                self.assertEqual(
                    (profile / "access-policy.before-v2.json").read_bytes(), original
                )
                disk = PolicyFiles(path, access.GRANTS)
                self.assertIn("codex", disk.inactive)
                self.assertIn("dot_read", disk.inactive | disk.allowed)
