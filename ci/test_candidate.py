import base64
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, BadZipFile

import candidate


class Handoff(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = dict(repo="Troyevv/Marvin", run="11", workflow="main", tree="b"*40,
                           revision="a"*40, version="v0.1.0-preview.9", channel="Preview",
                           key=hashlib.sha256(bytes(32)).hexdigest(), recipe="recipe", lock="lock")
        self.sidecar = self.root / "REVISION.txt"
        self.sidecar.write_text(self.source["revision"])
        self.archive = self.root / "Marvin-v0.1.0-preview.9-Windows-x64.zip"
        self.setup = self.root / "MarvinApp-preview-Setup.exe"
        self.setup.write_bytes(b"MZsetup")
        self.package = self.root / "MarvinApp-0.1.0-preview.9-preview-full.nupkg"
        self.write_files()
        with patch("builtins.print"):
            self.fingerprint = candidate.seal(self.root, self.source, 1, {"uv": "pinned"})

    def write_files(self, revision="a"*40, version="v0.1.0-preview.9"):
        with ZipFile(self.archive, "w") as archive:
            archive.writestr("VERSION.txt", version)
            archive.writestr("REVISION.txt", revision)
            archive.writestr("Marvin.exe", b"MZfixture")
        (self.root / "SHA256SUMS.txt").write_text("".join(
            f"{candidate.digest(p)}  {p.name}\n" for p in (self.archive, self.sidecar)))
        with ZipFile(self.package, "w") as archive:
            archive.writestr("lib/app/VERSION.txt", version)
            archive.writestr("lib/app/REVISION.txt", revision)
            archive.writestr("lib/app/update-key.txt", base64.b64encode(bytes(32)))
            archive.writestr("MarvinApp.nuspec", "<package><metadata><id>MarvinApp</id>"
                             "<version>0.1.0-preview.9</version></metadata></package>")

    def verify(self, **overrides):
        return candidate.verify(self.root, self.source | overrides, self.fingerprint, 2)

    def test_earlier_attempt_same_run_and_artifact_only(self):
        with patch("builtins.print"):
            self.assertEqual(self.verify()["attempt"], 1)
        with patch.dict(os.environ, GITHUB_REPOSITORY_ID="22"):
            meta = dict(id=14, name="candidate-v0.1.0-preview.9-attempt-1", expired=False,
                        workflow_run=dict(id=11, repository_id=22))
            candidate.check_origin(meta, "14", self.source, 1)
            for change in (dict(id=13), dict(expired=True), dict(workflow_run=dict(id=12))):
                with self.assertRaises(ValueError):
                    candidate.check_origin(meta | change, "14", self.source, 1)
        for key in self.source:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "provenance"):
                self.verify(**{key: "different"})

    def test_missing_external_revision(self):
        self.sidecar.unlink()
        with self.assertRaisesRegex(ValueError, "REVISION.txt"):
            self.verify()

    def test_archive_corruption(self):
        self.archive.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            self.verify()
        (self.root / "SHA256SUMS.txt").write_text("".join(
            f"{candidate.digest(p)}  {p.name}\n" for p in (self.archive, self.sidecar)))
        with self.assertRaises(BadZipFile):
            self.verify()

    def test_mixed_files_and_changed_manifest(self):
        self.setup.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.verify()
        self.setup.unlink()
        with self.assertRaisesRegex(ValueError, "Setup.exe"):
            self.verify()
        (self.root / candidate.MANIFEST).write_text("{}")
        with self.assertRaisesRegex(ValueError, "manifest SHA-256"):
            self.verify()

    def test_inner_metadata_even_with_valid_sums(self):
        self.write_files(revision="c"*40)
        with self.assertRaisesRegex(ValueError, "ZIP/REVISION"):
            self.verify()
        self.write_files(version="v0.1.0-preview.8")
        with self.assertRaisesRegex(ValueError, "ZIP/VERSION"):
            self.verify()
        self.write_files()
        with ZipFile(self.package, "a") as archive:
            archive.writestr("lib/app/foreign.dll", "other")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.verify()


class WindowsToolchain(unittest.TestCase):
    def test_windows_bootstrap_matches_packaging(self):
        import re
        # The Actions Windows catalogue and uv's standalone CPython builds differ.
        # Keep all Windows bootstrap jobs on the same available setup-python build.
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        versions = set()
        for name in ("windows-package", "windows-updates", "r18-acceptance"):
            matches = re.findall(r"python-version: '([0-9.]+)'", (workflows / f"{name}.yml").read_text(encoding="utf-8"))
            self.assertTrue(matches, name)
            versions.update(matches)
        self.assertEqual(len(versions), 1, versions)

    def test_installed_sdk_is_selected_even_on_newer_runners(self):
        import re
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        pins = set()
        for name in ("windows-package", "windows-updates"):
            workflow = (workflows / f"{name}.yml").read_text(encoding="utf-8")
            pins.add(re.search(r"dotnet-version: '([0-9.]+)'", workflow)[1])
            self.assertIn("steps.sdk.outputs.dotnet-version", workflow, name)
            self.assertIn("rollForward = 'disable'", workflow, name)
            self.assertIn("Set-Content global.json", workflow, name)
            self.assertIn("dotnet --version", workflow, name)
        self.assertEqual(len(pins), 1)
