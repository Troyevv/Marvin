"""Release scenarios using local Git and a simulated GitHub API."""

import base64
import hashlib
import os
import sys
import importlib.util
import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "packaging/windows-release.py"
SPEC = importlib.util.spec_from_file_location("windows_release", SCRIPT)
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
REPO = "Troyevv/Marvin"


class SystemScannerWheelTests(unittest.TestCase):
    def test_native_system_file_requires_the_windows_tag_and_packaged_dll(self):
        verify = runpy.run_path(str(SCRIPT.with_name("check-wheel.py")))["verify"]
        source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        system = source / "src/marvin/system"
        system.mkdir(parents=True)
        (system / "__init__.py").touch()
        (source / "pyproject.toml").write_text("[tool.hatch.build.targets.wheel.force-include]\n")

        for tag, include_dll, pure, valid in (
            ("win_amd64", True, False, True), ("win_amd64", False, False, False),
            ("win_amd64", True, True, False), ("any", True, False, False),
        ):
            with self.subTest(tag=tag, include_dll=include_dll, pure=pure), patch("sysconfig.get_platform", return_value="win-amd64"):
                wheel = source / f"marvin-0.1.0-py3-none-{tag}.whl"
                with ZipFile(wheel, "w") as archive:
                    archive.writestr("marvin/system/__init__.py", "")
                    if include_dll:
                        archive.writestr("marvin/system/MarvinDirectoryScan.dll", b"package inventory fixture")
                    archive.writestr("marvin-0.1.0.dist-info/WHEEL", f"Root-Is-Purelib: {str(pure).lower()}\nTag: py3-none-{tag}\n")
                if valid:
                    verify(wheel, source)
                else:
                    with self.assertRaises(ValueError):
                        verify(wheel, source)


class PlanTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("RELEASE_CHANNEL", None)
        self.notes = self.root / "notes.md"
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "CI")
        self.git("config", "user.email", "ci@example.invalid")
        project = self.root / "pyproject.toml"
        project.write_text(
            '[project]\nversion = "0.1.0"\n'
            '[tool.hatch.build.targets.wheel.force-include]\n'
            '"docs/runtime.svg" = "marvin/runtime.svg"\n', encoding="utf-8"
        )
        self.git("add", "pyproject.toml")
        self.git("commit", "-m", "Initial")
        self.first = self.commit("First change")
        project.write_text(project.read_text().replace("0.1.0", "0.2.0"), encoding="utf-8")
        self.git("add", "pyproject.toml")
        self.second = self.commit("Second change")
        self.git("update-ref", "refs/remotes/origin/main", self.second)

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout

    def commit(self, message):
        self.git("commit", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def plan(self, revision, pages, *, reported_count=None, event_sha="", automatic=False, associated=None):
        pr = {
            "number": 23, "merged": True, "base": {"ref": "main"},
            "merge_commit_sha": revision,
            "changed_files": reported_count if reported_count is not None else sum(map(len, pages)),
            "body": "<!-- release-notes:start -->\n- Добавлена проверка версии.\n<!-- release-notes:end -->",
        }
        def command(executable, *args):
            if executable == "git":
                return self.git(*args)
            self.assertEqual((executable, *args[2:]), ("gh", "--paginate", "--jq", ".[]"))
            if "/commits/" in args[1]:
                self.assertEqual(args[1], f"repos/{REPO}/commits/{event_sha}/pulls?per_page=100")
                return "\n".join(json.dumps(row) for row in associated or [])
            return "\n".join(json.dumps(file) for page in pages for file in page)

        with patch.object(release, "api", return_value=pr), patch.object(
            release, "command", side_effect=command,
        ):
            return release.prepare(REPO, "" if automatic else "23", event_sha)

    def association(self, revision, *, number=23, branch="main", merged=True, repo=REPO):
        return {
            "number": number, "merge_commit_sha": revision,
            "merged_at": "2026-12-03T15:00:00Z" if merged else None,
            "base": {"ref": branch, "repo": {"full_name": repo}},
        }

    def test_main_push_resolves_exact_merged_pull_request(self):
        files = [[{"filename": "src/marvin/runtime.py"}]]
        associated = [
            self.association(self.second, number=24),
            self.association(self.first, number=25, branch="other"),
            self.association(self.first, number=26, merged=False),
            self.association(self.first, number=27, repo="someone/Marvin"),
            self.association(self.first),
        ]
        plan = self.plan(self.first, files, event_sha=self.first, automatic=True,
                         associated=associated)
        self.assertEqual(plan["revision"], self.first)
        self.assertEqual(plan["number"], "23")
        self.assertEqual(plan["version"], "v0.1.2")

    def test_same_base_version_advances_and_manual_preview_precedes_stable(self):
        files = [[{"filename": "src/marvin/runtime.py"}]]
        third = self.commit("Third change")
        self.git("update-ref", "refs/remotes/origin/main", third)
        with patch.dict(os.environ, RELEASE_CHANNEL="Stable"):
            self.assertEqual(self.plan(self.second, files)["version"], "v0.2.3")
            self.assertEqual(self.plan(third, files)["version"], "v0.2.4")
        with patch.dict(os.environ, RELEASE_CHANNEL="Preview"):
            self.assertEqual(self.plan(third, files)["version"], "v0.2.4-preview.4")
        with patch.dict(os.environ, RELEASE_CHANNEL="unknown"), self.assertRaises(ValueError):
            self.plan(third, files)

    def test_main_push_without_exact_match_skips_release(self):
        files = [[{"filename": "src/marvin/runtime.py"}]]
        associated = [self.association(self.second)]
        self.assertEqual(self.plan(self.first, files, event_sha=self.first, automatic=True,
                                   associated=associated), {"eligible": "false"})
        self.assertFalse(self.notes.exists())

    def test_ambiguous_main_push_does_not_publish(self):
        associated = [self.association(self.first), self.association(self.first, number=24)]
        with self.assertRaisesRegex(ValueError, "More than one merged main PR"):
            self.plan(self.first, [], event_sha=self.first, automatic=True, associated=associated)

    def test_docs_only_main_push_skips_release(self):
        files = [[{"filename": "docs/guide.md"}]]
        self.assertEqual(self.plan(self.first, files, event_sha=self.first, automatic=True,
                                   associated=[self.association(self.first)]), {"eligible": "false"})
        self.assertFalse(self.notes.exists())

    def test_docs_tests_and_ci_skip(self):
        files = ["docs/setup.md", "docs/mockup.svg", "tests/test_example.py",
                 ".github/workflows/windows-release.yml", "packaging/windows-smoke.py"]
        plan = self.plan(self.first, [[{"filename": name} for name in files]])
        self.assertEqual(plan, {"eligible": "false"})
        self.assertFalse(self.notes.exists())

    def test_mixed_diff_with_runtime_svg_and_rename_on_second_page(self):
        pages = [
            [{"filename": f"docs/guide-{index}.md"} for index in range(100)],
            [{"filename": "docs/archive.svg", "previous_filename": "docs/runtime.svg"}],
        ]
        self.assertEqual(self.plan(self.first, pages)["version"], "v0.1.2")
        self.assertFalse(self.notes.exists())  # Content is composed under the publication lock.

    def test_publication_lock_assigns_fragment_once_and_preserves_old_release(self):
        item = dict(schema=1, id="core.history", component="core", category="new",
                    title="История версий", detail="Изменения видны в настройках.", pr=23)
        directory = self.root / "changes/core"
        directory.mkdir(parents=True)
        (directory / "history.json").write_bytes(release.notes.encode(item))
        self.git("add", "changes")
        revision = self.commit("First authored fragment")
        previous_tag = "v0.2.0-preview.9"
        rows = []
        raw = ""
        def run(executable, *args):
            if executable == "git":
                return self.git(*args)
            self.assertEqual(args[:2], ("release", "download"))
            return raw
        with patch.object(release, "command", side_effect=run), patch.object(release, "api_items", return_value=rows):
            self.assertTrue(release.compose(REPO, "23", revision, previous_tag, self.notes))
            raw = self.notes.with_name(release.notes.ASSET).read_text(encoding="utf-8")
            self.assertIn(item["title"], self.notes.read_text(encoding="utf-8"))
            rows.append(dict(draft=False, tag_name=previous_tag, id=1, body=self.notes.read_text(encoding="utf-8"),
                             published_at="2026-11-20T12:00:00Z",
                             assets=[dict(name=release.notes.ASSET, digest="sha256:" + release.notes.checksum(raw.encode()))]))
            self.assertTrue(release.compose(REPO, "23", revision, "v0.2.0", self.notes))
            doc = json.loads(self.notes.with_name(release.notes.ASSET).read_bytes())
            self.assertEqual(doc["entries"], [])
            self.assertEqual(doc["active"], [item["id"]])
            self.assertEqual(doc["dates"][previous_tag], "2026-11-20")
            self.assertIn(previous_tag, self.notes.read_text(encoding="utf-8"))
            with patch.object(release, "ensure_tag") as tag:
                self.assertFalse(release.compose(REPO, "23", revision, previous_tag, self.notes))
                tag.assert_called_once_with(REPO, previous_tag, revision, False)

    def test_two_merges_and_manual_recovery_use_each_exact_revision(self):
        files = [[{"filename": "src/marvin/runtime.py"}]]
        earlier = self.plan(self.first, files, event_sha=self.first)
        later = self.plan(self.second, files, event_sha=self.second)
        self.assertEqual(earlier["version"], "v0.1.2")
        self.assertEqual(later["version"], "v0.2.3")
        self.assertEqual(self.plan(self.first, files), earlier)

    def test_rejects_unknown_revision_incomplete_diff_and_shallow_history(self):
        files = [[{"filename": "src/marvin/runtime.py"}]]
        with self.assertRaisesRegex(ValueError, "Unexpected merge SHA"):
            self.plan(self.first, files, event_sha=self.second)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.plan(self.first, files, reported_count=2)
        with self.assertRaisesRegex(ValueError, "first-parent"):
            self.plan(self.commit("Outside the tracked main ref"), files)
        (self.root / ".git/shallow").write_text(self.second + "\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "complete main history"):
            self.plan(self.first, files)


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tags = {}
        self.releases = {}
        self.attempts = []
        self.fail_upload = False
        self.enterContext(patch.object(release, "api", side_effect=self.api))
        self.enterContext(patch.object(release, "api_items", side_effect=lambda _: list(self.releases.values())))
        self.enterContext(patch.object(release, "command", side_effect=self.command))

    def api(self, endpoint, *args, **kwargs):
        if "/git/ref/tags/" in endpoint:
            return self.tags.get(endpoint.rsplit("/", 1)[1])
        if endpoint.endswith("/git/refs"):
            tag = args[3].rsplit("/", 1)[1]
            self.tags[tag] = {"object": {"type": "commit", "sha": args[5].split("=")[1]}}
            return self.tags[tag]
        raise AssertionError(endpoint)

    def command(self, executable, resource, operation, version, *args):
        assert (executable, resource) == ("gh", "release")
        self.attempts.append((operation, version))
        preview = "-preview." in version
        if operation in ("create", "edit"):
            self.assertIn("--prerelease" if preview else "--prerelease=false", args)
            self.assertIn("--latest=false" if preview else "--latest", args)
        if operation == "create":
            assert version in self.tags and version not in self.releases
            assert "--draft" in args
            notes = Path(args[args.index("--notes-file") + 1]).read_text(encoding="utf-8")
            self.releases[version] = {
                "tag_name": version, "draft": True, "prerelease": preview, "body": notes, "assets": [],
            }
        elif operation == "upload":
            assert self.releases[version]["draft"]
            if self.fail_upload:
                raise RuntimeError("Upload failed")
            paths = map(Path, args[args.index("--clobber") + 1:])
            self.releases[version]["assets"] = [
                {"name": path.name, "digest": f"sha256:{release.digest(path)}"} for path in paths
            ]
        elif operation == "edit":
            assert "--draft=false" in args
            self.releases[version]["draft"] = False
        else:
            raise AssertionError(operation)

    def bundle(self, version, revision):
        directory = self.root / version
        directory.mkdir()
        notes = directory / "notes.md"
        notes.write_text(f"<!-- marvin-windows-release {revision} -->\n", encoding="utf-8")
        history = release.notes.assemble("marvin", version, revision, [], {})
        (directory / release.notes.ASSET).write_bytes(release.notes.encode(history))
        archive = directory / f"Marvin-{version}-Windows-x64.zip"
        rev = directory / "REVISION.txt"
        rev.write_text(revision + "\n", encoding="ascii")
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("./Marvin.exe", b"MZtest fixture")
            bundle.writestr("./VERSION.txt", version + "\n")
            bundle.writestr("./REVISION.txt", revision + "\n")
        (directory / "SHA256SUMS.txt").write_text(
            "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (archive, rev)),
            encoding="ascii",
        )
        return (REPO, version, revision, notes, directory)

    def test_late_build_and_rerun_preserve_published_versions(self):
        older = self.bundle("v0.1.0-preview.2", "a" * 40)
        newer = self.bundle("v0.1.0-preview.3", "b" * 40)
        release.publish(*newer)
        release.publish(*older)
        release.publish(*newer)
        self.assertEqual(self.attempts.count(("create", newer[1])), 1)
        self.assertEqual(self.attempts.count(("edit", newer[1])), 1)
        self.assertEqual(self.attempts.count(("edit", older[1])), 1)

    def test_corrupt_or_missing_build_and_conflicting_tag_cannot_publish(self):
        args = self.bundle("v0.1.0-preview.2", "a" * 40)
        archive = next(args[-1].glob("*.zip"))
        original = archive.read_bytes()
        archive.unlink()
        with self.assertRaises(FileNotFoundError):
            release.publish(*args)
        archive.write_bytes(original + b"corrupt")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            release.publish(*args)
        archive.write_bytes(original)
        self.tags[args[1]] = {"object": {"type": "commit", "sha": "b" * 40}}
        with self.assertRaisesRegex(ValueError, "must point"):
            release.publish(*args)
        self.assertFalse(self.attempts)

    def test_signed_package_and_history_are_verified_before_tagging(self):
        self.check_signed_package("v0.1.9-preview.9", "preview")

    def test_stable_requires_signature_and_reaches_preview_installations(self):
        with self.assertRaisesRegex(ValueError, "signed installable"):
            release.publish(*self.bundle("v0.1.8", "b" * 40))
        self.assertFalse(self.tags)
        self.check_signed_package("v0.1.9", "stable")

    def check_signed_package(self, version, channel):
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        args = self.bundle(version, "a" * 40)
        _, version, revision, _, directory = args
        key = Ed25519PrivateKey.generate()
        public = base64.b64encode(key.public_key().public_bytes_raw())
        package = directory / f"MarvinApp-{version[1:]}-{channel}-full.nupkg"
        (directory / f"MarvinApp-{channel}-Setup.exe").write_bytes(b"MZsetup")
        with ZipFile(package, "w") as archive:
            archive.writestr("lib/app/VERSION.txt", version)
            archive.writestr("lib/app/REVISION.txt", revision)
            archive.writestr("lib/app/update-key.txt", public)
        history = directory / release.notes.ASSET
        subprocess.run([sys.executable, str(SCRIPT.with_name("update-manifest.py")),
                        str(directory), version, revision, str(history)], check=True,
                       env=dict(os.environ, MARVIN_SIGNING_KEY=base64.b64encode(key.private_bytes_raw()).decode()))
        with patch.dict(os.environ, MARVIN_UPDATE_PUBLIC_KEY=public.decode()):
            for name in ("marvin-update.json.sig", release.notes.ASSET + ".sig", release.notes.ENGLISH + ".sig"):
                path = directory / name
                original = path.read_bytes()
                path.write_bytes(base64.b64encode(bytes(64)))
                with self.assertRaises(InvalidSignature):
                    release.publish(*args)
                self.assertEqual(self.tags, {})
                self.assertFalse(self.attempts)
                path.write_bytes(original)
            release.publish(*args)
            self.assertFalse(self.releases[version]["draft"])
            self.assertEqual(len(self.releases[version]["assets"]), 11)

        from marvin.updates import feed

        def read_asset(http, url, limit, cache=None):
            if url.startswith("https://api.github.com/"):
                return json.dumps(list(self.releases.values())).encode()
            return (directory / url.rsplit("/", 1)[1]).read_bytes()

        with patch.object(feed, "small", side_effect=read_asset):
            offer = feed.discover(None, "v0.1.0-preview.119", "Preview", public)[0]
            self.assertEqual((offer.version, offer.channel), (version, channel.title()))
            stable = feed.discover(None, "v0.1.0-preview.119", "Stable", public)
            if channel == "stable":
                self.assertEqual(stable[0], offer)
            else:
                self.assertIsNone(stable)

    def test_upload_failure_leaves_draft_and_retry_finishes(self):
        args = self.bundle("v0.1.0-preview.2", "a" * 40)
        self.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "Upload failed"):
            release.publish(*args)
        self.assertTrue(self.releases[args[1]]["draft"])
        self.fail_upload = False
        release.publish(*args)
        self.assertFalse(self.releases[args[1]]["draft"])
        self.assertEqual(self.attempts.count(("create", args[1])), 1)


if __name__ == "__main__":
    unittest.main()
