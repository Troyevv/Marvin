"""Branch switching and portable telemetry seeds use disposable profiles only."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QLockFile
from marvin import dev_profiles as profiles
from marvin.core.catalog import CATALOG
from marvin.core.config import Settings, load, save
from marvin.core.storage import Store
from marvin.mcp.policy import PolicyFiles
from marvin.edgpt.collector import Collector


class DevProfiles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ, LOCALAPPDATA=str(self.home / "local"), MARVIN_NO_PAUSE="1"
            )
        )
        self.checkout = self.home / "repo with spaces"
        self.checkout.mkdir()
        self.git("init", "-b", "main")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "fixture",
        )

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.checkout), *args], check=True, capture_output=True
        )

    def test_branch_explicit_detached_and_installed_profiles(self):
        self.git("switch", "-c", "codex/a-b")
        a = profiles.branch_profile(self.checkout)
        self.git("switch", "-c", "codex/a/b")
        b = profiles.branch_profile(self.checkout)
        self.assertNotEqual(a, b)
        self.git("switch", "codex/a-b")
        self.assertEqual(a, profiles.branch_profile(self.checkout))
        self.git("switch", "--detach", "HEAD")
        self.assertNotIn(profiles.branch_profile(self.checkout), (a, b))
        installed = profiles.profile_home() / "user"
        for path in (installed, installed / "test", installed.parent, installed.parent / "installed" / "user",
                     installed.parent / "updates" / "stage"):
            with self.assertRaises(ValueError):
                profiles.dev_destination(path)
        env = dict(os.environ, MARVIN_DEV_CHECKOUT=str(self.checkout))
        chosen = self.home / "explicit location"
        reply = subprocess.check_output(
            [
                sys.executable,
                "-m",
                "marvin",
                "--dev",
                "--profile",
                str(chosen),
                "--dev-profile-info",
            ],
            env=env,
        )
        info = json.loads(reply)
        self.assertEqual(Path(info["profile"]), chosen)
        self.assertEqual(Path(info["installed"]), installed)
        self.assertFalse(chosen.exists())
        self.assertFalse(installed.exists())

    @unittest.skipUnless(os.name == "nt", "requires Windows BAT")
    def test_actual_bat_follows_checked_out_branch(self):
        shutil.copyfile(
            Path(__file__).resolve().parents[1] / "start_dev.bat",
            self.checkout / "start_dev.bat",
        )
        envroot = Path(sys.executable).parent.parent
        self.assertTrue((envroot / "Scripts" / "python.exe").is_file())
        subprocess.run(
            [
                "cmd",
                "/d",
                "/c",
                "mklink",
                "/J",
                str(self.checkout / ".venv"),
                str(envroot),
            ],
            check=True,
            capture_output=True,
        )
        self.addCleanup((self.checkout / ".venv").rmdir)

        def info(*args):
            result = subprocess.run(
                ["cmd", "/d", "/c", r".\start_dev.bat", "--dev-profile-info", *args],
                cwd=self.checkout,
                capture_output=True,
                check=True,
            )
            return Path(json.loads(result.stdout)["profile"])

        self.git("switch", "-c", "codex/r23-edgpt-queries")
        edgpt = info()
        self.git("switch", "-c", "codex/r32-disk-file-operations")
        self.assertNotEqual(edgpt, info())
        self.assertEqual(edgpt, info("--profile", str(edgpt)))
        self.git("switch", "codex/r23-edgpt-queries")
        self.assertEqual(edgpt, info())

    def seed_source(self):
        source = self.home / "old"
        source.mkdir()
        with closing(Store(source, "core")) as core:
            core.run(lambda db: db.execute("INSERT INTO module_policy VALUES('dot',0)"))
            core.run(
                lambda db: db.execute(
                    "INSERT INTO messages VALUES('private','{}','displayed')"
                )
            )
            # A sibling branch can add Core tables without changing the portable settings.
            core.run(lambda db: db.execute("PRAGMA user_version=99"))
        save(source, Settings(tunnel_id="tunnel_fixture", connect_at_start=True))
        (source / "key-tunnel_fixture.dpapi").write_bytes(b"fixture only")
        (source / "appearance.json").write_text('{"assistant":"covas"}')
        PolicyFiles(source / "access-policy.json", CATALOG.bindings).save(
            {"jobs", "edgpt_read", "desktop_capture"}
        )
        return source

    def test_wal_consistent_seed_preserves_archive_and_semantic_grants(self):
        source = self.seed_source()
        backup = self.home / "backup"
        target = self.home / "new"
        with closing(Store(source, "edgpt")) as game:
            journal = self.home / "Журналы"
            journal.mkdir()
            rows = [
                {
                    "timestamp": "2026-01-01T00:00:00Z",
                    "event": "Fileheader",
                    "gameversion": "4.2",
                    "part": 1,
                },
                {
                    "timestamp": "2026-01-01T00:01:00Z",
                    "event": "FSDJump",
                    "StarSystem": "Fixture System",
                    "SystemAddress": 42,
                },
            ]
            (journal / "Journal.01.log").write_bytes(
                b"".join(json.dumps(row).encode() + b"\r\n" for row in rows)
            )
            collector = Collector(game, journal)
            while collector.tick(0):
                pass
            evidence = [
                tuple(r)
                for r in game.db.execute(
                    "SELECT position,event,raw FROM raw_events ORDER BY position"
                )
            ]
            self.assertEqual(len(evidence), 2)
            game.run(
                lambda db: db.execute(
                    "INSERT INTO source_health VALUES('SeedFixture',1,12,17,'fixture',3)"
                )
            )
            self.assertTrue((source / "edgpt.sqlite-wal").is_file())
            profiles.export_seed(source, backup)
            game.run(
                lambda db: db.execute(
                    "UPDATE source_health SET revision=4 WHERE source='SeedFixture'"
                )
            )
            core_hash = sha256((source / "core.sqlite").read_bytes()).digest()
            self.assertEqual(profiles.initialize_from_seed(backup, target), [])
            self.assertEqual(
                sha256((source / "core.sqlite").read_bytes()).digest(), core_hash
            )
            with closing(Store(target, "edgpt")) as copied:
                restored = Collector(copied, journal)
                while restored.tick(0):
                    pass
                self.assertEqual(
                    [
                        tuple(r)
                        for r in copied.db.execute(
                            "SELECT position,event,raw FROM raw_events ORDER BY position"
                        )
                    ],
                    evidence,
                )
                self.assertEqual(
                    copied.db.execute(
                        "SELECT revision FROM source_health WHERE source='SeedFixture'"
                    ).fetchone()[0],
                    3,
                )
            self.assertEqual(
                game.db.execute(
                    "SELECT revision FROM source_health WHERE source='SeedFixture'"
                ).fetchone()[0],
                4,
            )
        self.assertEqual(
            PolicyFiles(target / "access-policy.json", CATALOG.bindings).allowed,
            {"jobs", "edgpt_read", "desktop_capture"},
        )
        self.assertFalse(load(target).connect_at_start)
        self.assertEqual(load(target).tunnel_id, "")
        self.assertEqual(
            json.loads((target / "appearance.json").read_bytes())["assistant"], "covas"
        )
        self.assertFalse((target / "key-tunnel_fixture.dpapi").exists())
        with closing(Store(target, "core")) as core:
            self.assertEqual(
                core.db.execute(
                    "SELECT enabled FROM module_policy WHERE name='dot'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                core.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0
            )
        with self.assertRaises(ValueError):
            profiles.initialize_from_seed(backup, target)

    def test_locked_source_corrupt_or_newer_archive_cannot_overwrite(self):
        source = self.seed_source()
        backup = self.home / "backup"
        target = self.home / "new"
        lock = QLockFile(str(source / "runtime.lock"))
        self.assertTrue(lock.tryLock(0))
        try:
            with self.assertRaises(ValueError):
                profiles.export_seed(source, backup)
        finally:
            lock.unlock()
        self.assertFalse(backup.exists())
        with closing(Store(source, "edgpt")) as game:
            game.run(lambda db: db.execute("PRAGMA user_version=99"))
        profiles.export_seed(source, backup)
        with self.assertRaisesRegex(ValueError, "более новой"):
            profiles.initialize_from_seed(backup, target)
        self.assertFalse(target.exists())
        (backup / "edgpt.sqlite").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "сумма"):
            profiles.initialize_from_seed(backup, target)
        self.assertFalse(target.exists())
