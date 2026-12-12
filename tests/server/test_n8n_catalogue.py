"""One private catalogue in a real locked Server profile. No external n8n calls."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from marvin.core.config import atomic_write
from marvin.server.n8n import catalogue
from marvin.server.n8n.catalogue import CatalogueError, Change, WorkflowCatalogue
from marvin.server.n8n.manifest import PublishedManifest
from marvin.server.runtime import open_core


ALIASES = frozenset({"alias"})


def target(slug="echo", revision=1, **overrides):
    schema = dict(type="object", additionalProperties=False, properties={"text": {"type": "string"}})
    values = dict(schema_version=1, id=slug, revision=revision, title="Эхо", description="Тест",
                  effect="read", n8n_workflow_id=f"wf-{slug}-{revision}", n8n_published_version_id=f"v{revision}",
                  credential_ref="alias", webhook_path=f"marvin/{slug}/v{revision}",
                  input_schema=schema, output_schema=schema, publication_fingerprint="a" * 64)
    return PublishedManifest(**(values | overrides))


def change(snapshot, action, slug="echo", manifest=None):
    previous = snapshot.get(slug)
    return Change(action=action, registration_id=slug, expected_catalogue_revision=snapshot.revision,
                  expected_revision=previous.manifest.revision if previous and action != "create" else None,
                  manifest=manifest)


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server"
        self.path = self.profile / "workflows.json"
        self.session = self.enterContext(ExitStack())
        self.core = self.session.enter_context(open_core(self.profile))
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=ALIASES)
        self.empty = self.catalogue.initialize()

    def commit(self, action, slug="echo", manifest=None):
        return self.catalogue.apply(change(self.catalogue.snapshot, action, slug, manifest))

    def rejected(self, proposal, code):
        before = self.catalogue.snapshot
        with self.assertRaisesRegex(CatalogueError, f"^{code}$") as failure:
            self.catalogue.apply(proposal)
        self.assertEqual(failure.exception.revision, before.revision)
        self.assertIs(self.catalogue.snapshot, before)
        self.assertEqual(self.path.read_bytes(), before.encode())

    def test_lifecycle_idempotence_restart_and_no_grants(self):
        first, second = target(), target(revision=2, effect="change")
        added = self.commit("create", manifest=first)
        self.assertTrue(added.get("echo").enabled)
        self.assertIsNone(self.empty.get("echo"))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.rejected(change(added, "update", manifest=second), "conflict")
        disabled = self.commit("disable")
        self.assertFalse(disabled.get("echo").enabled)
        self.assertIs(self.commit("disable"), disabled)
        self.assertEqual(disabled.get("echo").manifest.revision, 1)
        self.rejected(change(disabled, "enable", manifest=target(publication_fingerprint="f" * 64)),
                      "workflow_publication_changed")
        updated = self.commit("update", manifest=second)
        self.assertFalse(updated.get("echo").enabled)
        self.assertEqual(updated.get("echo").manifest.revision, 2)
        enabled = self.commit("enable", manifest=second)
        self.assertTrue(enabled.get("echo").enabled)
        self.assertIs(self.commit("enable", manifest=second), enabled)
        self.assertEqual([s.revision for s in (added, disabled, updated, enabled)], [1, 2, 3, 4])
        for grant in ("server_workflow_catalog", "server_workflow_read", "server_workflow_change"):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.core.registry.check(grant)
        self.assertEqual(self.core.registry.modules, {})
        self.session.close()
        with open_core(self.profile) as core:
            reopened = WorkflowCatalogue(core, credential_refs=ALIASES)
            self.assertEqual(reopened.load(expected_digest=enabled.digest).encode(), enabled.encode())
            self.assertEqual(list(self.profile.glob("*workflows*")), [self.path])

    def test_no_reuse_after_update_remove_or_restart(self):
        self.commit("create", manifest=target())
        off = self.commit("disable")
        for rev in (1, 3):
            proposal = change(off, "update", manifest=target(revision=rev, n8n_workflow_id="new"))
            self.rejected(proposal, "stale_revision")
        self.rejected(change(off, "update", manifest=target(revision=2, n8n_workflow_id="wf-echo-1")), "conflict")
        self.commit("update", manifest=target(revision=2))
        removed = self.commit("remove")
        self.assertIsNone(removed.get("echo"))
        self.assertEqual(removed.next_revision("echo"), 3)
        self.assertEqual([item.revision for item in removed.tombstones], [1, 2])
        self.session.close()
        self.core = self.session.enter_context(open_core(self.profile))
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=ALIASES)
        self.catalogue.load(expected_digest=removed.digest)
        for rev in (1, 2):
            self.rejected(change(removed, "create", manifest=target(revision=rev, n8n_workflow_id="fresh")),
                          "stale_revision")
            reused = target("other", n8n_workflow_id=f"wf-echo-{rev}")
            self.rejected(change(removed, "create", "other", reused), "conflict")
        restored = self.commit("create", manifest=target(revision=3))
        self.assertEqual(restored.get("echo").manifest.webhook_path, "marvin/echo/v3")
        self.assertEqual(restored.tombstones, removed.tombstones)

    def test_stale_actions_duplicate_ids_and_invalid_plans(self):
        self.rejected(change(self.empty, "create", manifest=target(credential_ref="absent")),
                      "workflow_publication_unverified")
        first = self.commit("create", manifest=target())
        self.rejected(change(first, "create", manifest=target(title="Другая")), "conflict")
        duplicate = target("other", n8n_workflow_id="wf-echo-1")
        self.rejected(change(first, "create", "other", duplicate), "conflict")
        old = change(first, "disable")
        self.commit("disable")
        self.commit("enable", manifest=target())
        self.rejected(old, "stale_revision")
        now = self.catalogue.snapshot
        self.rejected(change(now, "remove").model_copy(update={"expected_revision": 2}), "stale_revision")
        self.rejected(change(now, "remove").model_copy(update={"expected_revision": True}), "invalid_argument")
        self.rejected(change(now, "disable").model_copy(update={"action": "unknown"}), "invalid_argument")
        self.rejected(change(now, "remove").model_copy(update={"registration_id": "unknown"}), "workflow_not_found")
        self.rejected(change(now, "create", "other", target("other")).model_copy(
            update={"manifest": target("other").model_copy(update={"webhook_path": "marvin/echo/v1"})}),
            "invalid_argument")
        with self.assertRaises(ValueError):
            change(now, "enable")
        with self.assertRaises(ValueError):
            change(now, "update", manifest=target("other"))

    def test_create_existing_conflicts_even_with_identical_manifest(self):
        original = change(self.empty, "create", manifest=target())
        added = self.catalogue.apply(original)
        with patch.object(catalogue, "atomic_write", side_effect=AssertionError):
            self.assertIs(self.catalogue.apply(original), added)
            self.rejected(change(self.empty, "create", manifest=target(title="Другой")), "stale_revision")
            with self.subTest(enabled=True):
                self.rejected(change(added, "create", manifest=target()), "conflict")
        off = self.commit("disable")
        with patch.object(catalogue, "atomic_write", side_effect=AssertionError):
            self.rejected(original, "stale_revision")
            with self.subTest(enabled=False):
                self.rejected(change(off, "create", manifest=target()), "conflict")
            self.assertFalse(self.catalogue.snapshot.get("echo").enabled)

    def test_update_identical_requires_disabled_and_current_revisions(self):
        added = self.commit("create", manifest=target())
        active = change(added, "update", manifest=target())
        missing = active.model_copy(update={"registration_id": "other", "manifest": target("other")})
        self.rejected(missing, "workflow_not_found")
        with self.subTest(enabled=True):
            self.rejected(active, "conflict")
        off = self.commit("disable")
        second = target(revision=2)
        update = change(off, "update", manifest=second)
        saved = self.catalogue.apply(update)
        reopened = self.catalogue.load(expected_digest=saved.digest)
        with patch.object(catalogue, "atomic_write", side_effect=AssertionError):
            self.assertIs(self.catalogue.apply(update), reopened)
            current = change(reopened, "update", manifest=second)
            self.rejected(current.model_copy(update={"expected_revision": 1}), "stale_revision")
            self.rejected(current.model_copy(update={"expected_catalogue_revision": added.revision}), "stale_revision")
            self.assertIs(self.catalogue.apply(current), reopened)
            self.assertEqual(self.path.read_bytes(), saved.encode())
            self.assertFalse(reopened.get("echo").enabled)
        self.commit("enable", manifest=second)
        self.rejected(update, "stale_revision")

    def test_only_exact_replay_can_bypass_stale_catalogue_revision(self):
        first = self.commit("create", manifest=target())
        repeat = change(first, "create", manifest=target())
        insert = change(first, "create", "other", target("other"))
        saved = self.catalogue.apply(insert)
        reopened = self.catalogue.load(expected_digest=saved.digest)
        self.assertIs(self.catalogue.apply(insert), reopened)
        # Even a matching digest cannot authorize a replay across a revision gap.
        inconsistent = reopened.model_copy(update={"revision": reopened.revision + 1})
        with self.assertRaisesRegex(CatalogueError, "^stale_revision$"):
            catalogue._transition(inconsistent, insert, 32)
        self.rejected(repeat, "stale_revision")
        self.commit("disable", "other")
        self.rejected(insert, "stale_revision")

    def test_enum_type_changes_are_not_idempotent(self):
        def choice(value):
            return target(input_schema=dict(type="object", additionalProperties=False,
                                            properties={"x": dict(type="number", enum=[value])}))
        first = self.commit("create", manifest=choice(1))
        self.rejected(change(first, "create", manifest=choice(1.0)), "conflict")
        off = self.commit("disable")
        self.rejected(change(off, "update", manifest=choice(1.0)), "stale_revision")
        self.rejected(change(off, "enable", manifest=choice(1.0)), "workflow_publication_changed")

    def test_limit_boundaries_decrease_and_tombstones(self):
        for limit in (True, 1.0, "2", 0, 129):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                WorkflowCatalogue(self.core, credential_refs=ALIASES, max_registered_workflows=limit)
        for i in range(32):
            self.commit("create", f"s{i}", target(f"s{i}"))
        self.rejected(change(self.catalogue.snapshot, "create", manifest=target()), "workflow_limit_exceeded")
        default = self.catalogue.snapshot
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=ALIASES, max_registered_workflows=128)
        self.catalogue.load(expected_digest=default.digest)
        for i in range(32, 128):
            self.commit("create", f"s{i}", target(f"s{i}"))
        full = self.catalogue.snapshot
        self.rejected(change(full, "create", manifest=target()), "workflow_limit_exceeded")
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=ALIASES, max_registered_workflows=1)
        self.assertEqual(len(self.catalogue.load(expected_digest=full.digest).registrations), 128)
        self.commit("disable", "s0")
        self.commit("update", "s0", target("s0", 2))
        self.commit("enable", "s0", target("s0", 2))
        self.commit("disable", "s0")
        for i in range(1, 128):
            self.commit("remove", f"s{i}")
        self.rejected(change(self.catalogue.snapshot, "create", manifest=target()), "workflow_limit_exceeded")
        self.commit("remove", "s0")
        final = self.commit("create", manifest=target())
        self.assertEqual(len(final.tombstones), 129)
        self.assertEqual(len(final.registrations), 1)

    def test_concurrent_last_slot_and_consistent_read(self):
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=ALIASES, max_registered_workflows=1)
        self.catalogue.load(expected_digest=self.empty.digest)
        start = Barrier(2)
        writing, release = Event(), Event()

        def pause(path, data):
            writing.set()
            self.assertTrue(release.wait(5))
            atomic_write(path, data)

        def submit(slug):
            proposal = change(self.empty, "create", slug, target(slug))
            start.wait(5)
            try:
                return self.catalogue.apply(proposal).revision
            except CatalogueError as exc:
                return str(exc)

        with patch.object(catalogue, "atomic_write", pause), ThreadPoolExecutor(2) as workers:
            calls = [workers.submit(submit, slug) for slug in ("first", "second")]
            try:
                self.assertTrue(writing.wait(5))
                self.assertEqual(self.catalogue.snapshot.encode(), self.empty.encode())
            finally:
                release.set()
            self.assertCountEqual([call.result(5) for call in calls], [1, "stale_revision"])
        self.assertEqual(len(self.catalogue.snapshot.registrations), 1)
        self.assertEqual(self.catalogue.snapshot.encode(), self.path.read_bytes())

    def test_size_limit_includes_utf8_and_history(self):
        self.commit("create", manifest=target())
        removed = self.commit("remove")
        small = target(revision=2, description="я")
        preview = catalogue._transition(removed, change(removed, "create", manifest=small), 32)
        text = "я" + "x" * (4 * 1024 * 1024 - len(preview.encode()))
        self.rejected(change(removed, "create", manifest=target(revision=2, description=text + "x")), "size_limit")
        result = self.commit("create", manifest=target(revision=2, description=text))
        self.assertEqual(self.path.stat().st_size, 4 * 1024 * 1024)
        self.assertEqual(self.catalogue.load(expected_digest=result.digest).revision, result.revision)

    def test_schema_round_trip_is_typed_and_immutable(self):
        param = dict(type="array", maxItems=5, items=dict(type="number", enum=[1, 1.0, -0.0, 1.0000000000000002]))
        schema = dict(type="object", required=["n"], properties={"n": param}, additionalProperties=False)
        saved = self.commit("create", manifest=target(input_schema=schema))
        reopened = self.catalogue.load(expected_digest=saved.digest)
        row = reopened.get("echo")
        with self.assertRaises(ValueError):
            row.enabled = False
        with self.assertRaises(TypeError):
            row.manifest.input_schema.properties["x"] = None
        values = row.manifest.validate_input({"n": [1, 1.0, 0.0, 1.0000000000000002]})
        self.assertEqual([type(v) for v in values["n"]], [int, float, float, float])
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            row.manifest.validate_input({"n": [0]})

    def test_error_before_replace_preserves_last_commit(self):
        before = self.commit("create", manifest=target())
        for failure in ("os.fsync", "os.replace", "tempfile.mkstemp"):
            with self.subTest(failure=failure), patch(failure, side_effect=OSError("write failure")):
                self.rejected(change(before, "remove"), "catalogue_write_failed")
            self.assertEqual(list(self.profile.glob("*workflows*")), [self.path])
        self.assertEqual(self.commit("remove").revision, 2)

    def test_unknown_result_blocks_until_reconciled(self):
        before = self.commit("create", manifest=target())
        sync = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("directory fsync failed")
            sync(fd)

        with patch("os.fsync", fail_directory), patch("os.replace", wraps=os.replace) as replace:
            with self.assertRaisesRegex(CatalogueError, "^needs_review$") as failure:
                self.commit("remove")
            self.assertIsNone(failure.exception.revision)
            with self.assertRaisesRegex(CatalogueError, "^needs_review$"):
                self.catalogue.apply(change(before, "remove"))
            replace.assert_called_once()
        with self.assertRaisesRegex(CatalogueError, "^needs_review$"):
            self.catalogue.load(expected_digest=before.digest)
        saved = self.catalogue.load(expected_digest=failure.exception.candidate_digest)
        self.assertEqual(saved.revision, 2)
        self.assertEqual(saved.next_revision("echo"), 2)
        self.rejected(change(saved, "create", manifest=target()), "stale_revision")

    def test_no_overwrite_from_a_stale_writer_or_closed_core(self):
        other = WorkflowCatalogue(self.core, credential_refs=ALIASES)
        with self.assertRaisesRegex(CatalogueError, "conflict"):
            other.initialize()
        other.load(expected_digest=self.empty.digest)
        saved = self.commit("create", manifest=target())
        with self.assertRaisesRegex(CatalogueError, "needs_review"):
            other.apply(change(self.empty, "create", "other", target("other")))
        self.assertEqual(self.path.read_bytes(), saved.encode())
        self.session.close()
        with open_core(self.profile):
            with self.assertRaisesRegex(CatalogueError, "needs_review"):
                self.catalogue.apply(change(saved, "remove"))
        self.assertEqual(self.path.read_bytes(), saved.encode())

    def test_missing_or_rolled_back_history_never_provisions_an_empty_catalogue(self):
        added = self.commit("create", manifest=target())
        removed = self.commit("remove")
        self.session.close()
        atomic_write(self.path, added.encode())
        with open_core(self.profile) as core:
            reopened = WorkflowCatalogue(core, credential_refs=ALIASES)
            with self.assertRaisesRegex(CatalogueError, "needs_review"):
                reopened.load(expected_digest=removed.digest)
            with self.assertRaisesRegex(CatalogueError, "needs_review"):
                _ = reopened.snapshot
            self.path.unlink()
            with self.assertRaisesRegex(CatalogueError, "needs_review"):
                reopened.load(expected_digest=removed.digest)
            with self.assertRaisesRegex(CatalogueError, "needs_review"):
                reopened.initialize()
            self.assertFalse(self.path.exists())
            atomic_write(self.path, removed.encode())
            self.assertEqual(reopened.load(expected_digest=removed.digest).next_revision("echo"), 2)

    def test_invalid_document_fails_closed_even_with_matching_digest(self):
        self.commit("create", manifest=target())
        self.commit("remove")
        saved = self.commit("create", manifest=target(revision=2))
        valid = json.loads(saved.encode())
        rows, retired = valid["registrations"], valid["tombstones"]
        variants = [
            dict(schema_version=2), dict(revision=True), dict(revision=1), dict(device_id="foreign"),
            dict(extra=0), dict(tombstones=[]), dict(tombstones=retired * 2), dict(registrations=rows * 2),
            dict(tombstones=[retired[0] | {"n8n_workflow_id": "wf-echo-2"}]),
            dict(registrations=[rows[0] | {"enabled": 1}]),
        ]
        documents = [json.dumps(valid | update, ensure_ascii=False, separators=(",", ":")).encode()
                     for update in variants]
        documents.extend([b"{", b"\xff", b'{"revision":9,' + saved.encode()[1:], b"x" * (catalogue.MAX_BYTES + 1)])
        for i, data in enumerate(documents):
            with self.subTest(case=i):
                atomic_write(self.path, data)
                with self.assertRaisesRegex(CatalogueError, "^needs_review$"):
                    self.catalogue.load(expected_digest=sha256(data).hexdigest())
                with self.assertRaisesRegex(CatalogueError, "^needs_review$"):
                    self.catalogue.apply(change(saved, "remove"))
                self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.core.registry.modules, {})

    def test_unsafe_file_rejected_before_writing(self):
        alternate = self.profile / "other"
        atomic_write(alternate, self.empty.encode())
        for kind in ("symlink", "hardlink", "public"):
            with self.subTest(kind=kind):
                self.path.unlink()
                if kind == "symlink":
                    self.path.symlink_to(alternate)
                elif kind == "hardlink":
                    self.path.hardlink_to(alternate)
                else:
                    atomic_write(self.path, self.empty.encode())
                    self.path.chmod(0o644)
                with self.assertRaisesRegex(CatalogueError, "needs_review"):
                    self.catalogue.apply(change(self.empty, "create", manifest=target()))
                self.assertEqual(alternate.read_bytes(), self.empty.encode())
                atomic_write(self.path, self.empty.encode())
                self.catalogue.load(expected_digest=self.empty.digest)

    def test_process_exit_on_either_side_of_replace(self):
        before = self.commit("create", manifest=target())
        plan = change(before, "remove")
        after = catalogue._transition(before, plan, 32)
        self.session.close()
        child = """
import os, sys
from pathlib import Path
from marvin.server.n8n.catalogue import Change, WorkflowCatalogue
from marvin.server.runtime import open_core

with open_core(Path(sys.argv[1])) as core:
    writer = WorkflowCatalogue(core, credential_refs=frozenset({"alias"}))
    writer.load(expected_digest=sys.argv[2])
    replace = os.replace
    def interrupt(src, dest):
        if sys.argv[4] == "after":
            replace(src, dest)
        os._exit(81)
    os.replace = interrupt
    writer.apply(Change.model_validate_json(sys.argv[3]))
"""
        for point, expected in (("before", before), ("after", after)):
            with self.subTest(point=point):
                result = subprocess.run([sys.executable, "-I", "-c", child, str(self.profile),
                                         before.digest, plan.model_dump_json(), point], timeout=20)
                self.assertEqual(result.returncode, 81)
                self.assertEqual(self.path.read_bytes(), expected.encode())
                with open_core(self.profile) as core:
                    reader = WorkflowCatalogue(core, credential_refs=ALIASES)
                    self.assertEqual(reader.load(expected_digest=expected.digest).revision, expected.revision)
