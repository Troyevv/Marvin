import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
import pysqlite3 as sql
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.storage import Store
from marvin.updates import feed
from marvin.updates.transaction import duplicate_profile, migrate


class SignedUpdates(unittest.TestCase):
    def setUp(self):
        self.body = b"Windows update" * 23000
        private = Ed25519PrivateKey.generate()
        self.key = base64.b64encode(private.public_key().public_bytes_raw())
        self.releases = []
        self.assets = {}
        for tag in ("v0.1.0-preview.10", "v0.1.0-preview.9", "v0.0.9"):
            name = f"MarvinApp-{tag[1:]}-full.nupkg"
            metadata = dict(protocol=1, product="MarvinApp", platform="windows-x64", version=tag,
                            revision="1"*40, channel="Preview" if "-" in tag else "Stable", filename=name,
                            size=len(self.body), unpacked=len(self.body), sha256=hashlib.sha256(self.body).hexdigest(),
                            changes=["Проверка обновления"])
            raw = json.dumps(metadata).encode()
            files = {feed.MANIFEST: raw, feed.MANIFEST + ".sig": base64.b64encode(private.sign(raw)), name: self.body}
            self.releases.append(dict(tag_name=tag, draft=False, prerelease="-" in tag, assets=[dict(name=n) for n in files]))
            self.assets.update({feed.asset_url(tag, n): data for n, data in files.items()})

    def http(self):
        def reply(request):
            if request.url.host == "api.github.com":
                if request.headers.get("If-None-Match") == '"1"':
                    return httpx.Response(304)
                return httpx.Response(200, json=self.releases, headers={"etag": '"1"'})
            return httpx.Response(200, content=self.assets[str(request.url)])
        return httpx.Client(transport=httpx.MockTransport(reply))

    def test_channels_order_cache_integrity_and_progress(self):
        with self.http() as http, tempfile.TemporaryDirectory() as tmp:
            cache = {}
            stable = feed.discover(http, "v0.0.8", "Stable", self.key, cache)[0]
            self.assertEqual(stable.version, "v0.0.9")
            release = feed.discover(http, stable.version, "Preview", self.key, cache)[0]
            self.assertEqual(release.version, "v0.1.0-preview.10")
            self.assertIsNone(feed.discover(http, release.version, "Stable", self.key))
            progress = []
            target = feed.download(http, release, Path(tmp), progress.append, threading.Event())
            self.assertEqual(target.read_bytes(), self.body)
            self.assertEqual(progress, sorted(progress))
            self.assertEqual(progress[-1], len(self.body))
            self.assets[feed.asset_url(release.version, release.filename)] = b"x" * len(self.body)
            with self.assertRaises(ValueError):
                feed.download(http, release, Path(tmp), progress.append, threading.Event())
            self.assertFalse(target.with_suffix(".part").exists())
            self.assets[feed.asset_url(release.version, feed.MANIFEST)] += b" "
            with self.assertRaises(InvalidSignature):
                feed.discover(http, "v0.0.9", "Preview", self.key)

    def test_space_before_transfer(self):
        with patch.object(feed.shutil, "disk_usage") as usage:
            usage.return_value.free = feed.MARGIN + 30
            with self.assertRaisesRegex(ValueError, "Недостаточно места"):
                feed.check_space(Path("."), 31)


class ProfileSnapshot(unittest.TestCase):
    def test_wal_unknown_files_policy_identity_and_failed_last_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile, stage = root / "user", root / "stage"
            profile.mkdir()
            (profile / "backups/manual").mkdir(parents=True)
            (profile / "backups/manual/game").write_bytes(b"archive")
            (profile / "access-policy.json").write_text('{"version":1,"allowed":["read"]}')
            (profile / "history.dat").write_bytes(os.urandom(256))
            with closing(Store(profile, "core")) as core:
                core.run(lambda db: db.execute("INSERT INTO audit VALUES (1,1,'example','one')"))
                with closing(sql.connect(profile / "system.sqlite")) as incompatible:
                    incompatible.execute("PRAGMA user_version=2147483647")
                duplicate_profile(profile, stage)
                with self.assertRaises(ValueError):
                    migrate(stage)
                self.assertEqual(core.run(lambda db: db.execute("SELECT event FROM audit").fetchone()[0]), "example")
            self.assertTrue((profile / "backups/manual/game").is_file())
            self.assertFalse((stage / "backups").exists())
            self.assertTrue((profile / "access-policy.json").samefile(stage / "access-policy.json"))
            self.assertEqual((profile / "history.dat").read_bytes(), (stage / "history.dat").read_bytes())
            with closing(sql.connect(stage / "core.sqlite")) as db:
                self.assertEqual(db.execute("SELECT event FROM audit").fetchone()[0], "example")


class CommitBoundary(unittest.TestCase):
    def test_committed_or_corrupt_profile_is_never_replaced(self):
        from marvin.updates import transaction as tx
        with tempfile.TemporaryDirectory() as directory:
            txn = Path(directory)
            live = txn / "live"
            live.mkdir()
            (live / "latest").write_text("new telemetry")
            original = txn / "profile"
            original.mkdir()
            (original / "old").write_text("prior history")
            tx.write(txn / "profile-inventory.json", tx.inventory(original))
            package = txn / "previous.nupkg"
            package.write_bytes(b"previous package")
            state = dict(old=dict(sha256=feed.digest(package)))
            with patch.object(tx, "JOURNAL", txn / "journal"), patch.object(tx, "PROFILE", live):
                tx.write(tx.JOURNAL, dict(phase="commit"))
                with self.assertRaisesRegex(ValueError, "принимает данные"):
                    tx.rollback(txn, state)
                tx.write(tx.JOURNAL, dict(phase="probe"))
                (original / "old").write_text("damaged")
                with self.assertRaisesRegex(ValueError, "целостность"):
                    tx.rollback(txn, state)
            self.assertEqual((live / "latest").read_text(), "new telemetry")
            self.assertTrue(original.is_dir())
