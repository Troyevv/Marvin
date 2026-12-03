import base64
import hashlib
import tempfile
import unittest
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin import release_notes as notes
from marvin.updates.history import History, history_page, page_rows
from release_history_fixture import VERSIONS, ITEMS, DENSE, build


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = Ed25519PrivateKey.generate()
        key = base64.b64encode(self.key.public_key().public_bytes_raw())
        self.store = History(self.root / "cache", key)
        self.assets = {}
        for tag in VERSIONS:
            doc = build(self.root, tag, "a" * 40)
            doc["manifest"] = hashlib.sha256(tag.encode()).hexdigest()
            raw = notes.encode(doc)
            (self.root / tag / notes.ASSET).write_bytes(raw)
            self.assets[tag, notes.ASSET] = raw
            self.assets[tag, notes.ASSET + ".sig"] = base64.b64encode(self.key.sign(raw))
        def get(req):
            return httpx.Response(200, content=self.assets[tuple(req.url.path.split("/")[-2:])])
        self.http = self.enterContext(httpx.Client(transport=httpx.MockTransport(get)))

    def test_skip_versions_promotion_and_offline(self):
        first, stable, p1, p2, final = VERSIONS
        target = self.store.read(final, self.http, manifest=notes.checksum(final.encode()))
        groups = self.store.interval(target, first, "Stable", self.http)
        self.assertEqual([tag for tag, _, _ in groups], [final, stable])
        ids = [e["id"] for _, entries, _ in groups for e in entries]
        self.assertCountEqual(ids, [e["id"] for e in ITEMS[1:] + DENSE])
        self.assertEqual(len(target["entries"]), 1)
        self.assertEqual(self.store.interval(target, p2, "Stable", self.http)[0][1], [ITEMS[-1]])
        # Reopen the store with no HTTP client, including the promoted Preview entries.
        offline = History(self.root / "cache", base64.b64encode(self.key.public_key().public_bytes_raw()))
        self.assertEqual(offline.interval(offline.read(final), first, "Stable"), groups)
        interval = offline.interval(target, stable, "Preview")
        self.assertEqual([tag for tag, _, _ in interval], [final, p2, p1])
        self.assertTrue(any(row.get("urgent") for row in page_rows(interval)))

    def test_dense_release_filter_priority_and_dates(self):
        target = self.store.read(VERSIONS[3], self.http)
        rows = page_rows(self.store.interval(target, VERSIONS[0], "Preview", self.http), target["dates"])
        view = history_page(rows, "offer")
        self.assertEqual(len(view["versions"]), 3)
        self.assertEqual(len(view["rows"]), 12)
        self.assertEqual(view["date"], "2026-11-23")
        self.assertTrue(view["rows"][0]["urgent"])
        self.assertGreaterEqual(len(view["modules"]), 5)
        narrowed = history_page(rows, "offer", module="edgpt")
        self.assertEqual(len(narrowed["rows"]), 3)
        self.assertTrue(all(r["component"] == "edgpt" for r in narrowed["rows"]))
        self.assertEqual(history_page(rows, "offer", VERSIONS[1])["version"], VERSIONS[1])

    def test_long_release_survives_summary_and_pagination(self):
        items = [dict(ITEMS[0], id=f"edgpt.entry-{n}", title=f"Запись {n}") for n in range(53)]
        doc = notes.assemble("edgpt", "v1.0.0", "b"*40, items, {})
        self.assertEqual(len(notes.legacy_summary(doc)), 40)
        rows = page_rows([("v1.0.0", doc["entries"], "")])
        pages = [history_page(rows, "installed", page=n) for n in range(5)]
        self.assertEqual([len(p["rows"]) for p in pages], [12, 12, 12, 12, 5])
        self.assertCountEqual([row["title"] for p in pages for row in p["rows"]], [i["title"] for i in items])

    def test_signature_identity_cache_and_history_tampering(self):
        version = VERSIONS[-1]
        with self.assertRaises(ValueError):
            self.store.read(version, self.http, manifest="b" * 64)
        self.assertFalse(self.store.directory.exists())
        target = self.store.read(version, self.http)
        (self.store.directory / (version + ".json")).write_bytes(b"{}")
        with self.assertRaises(InvalidSignature):
            self.store.read(version)
        self.assets[VERSIONS[1], notes.ASSET] += b" "
        with self.assertRaises(ValueError):
            self.store.interval(target, VERSIONS[0], "Stable", self.http)
        self.assets[version, notes.ASSET + ".sig"] = self.assets[VERSIONS[1], notes.ASSET + ".sig"]
        with self.assertRaises(InvalidSignature):
            self.store.read(version, self.http)

    def test_legacy_signed_summary_offline_and_no_downgrade(self):
        version = VERSIONS[1]
        release = dict(protocol=1, product="MarvinApp", platform="windows-x64", version=version,
                       revision="a"*40, channel="Stable", filename="MarvinApp-0.1.0-full.nupkg",
                       size=3, unpacked=4, sha256="d"*64, changes=["Сохранены настройки."])
        raw = notes.encode(release)
        rows = self.store.legacy(version, supplied=(raw, base64.b64encode(self.key.sign(raw))))
        self.assertEqual(self.store.legacy(version, revision="a"*40), rows)
        release["changes"] = [notes.LEGACY_HINT]
        raw = notes.encode(release)
        with self.assertRaises(ValueError):
            self.store.legacy(version, supplied=(raw, base64.b64encode(self.key.sign(raw))))

    def test_isolated_packages_immutable_ids_and_safe_text(self):
        ver = "v1.0.0"
        first = notes.assemble("edgpt", ver, "a"*40, ITEMS[:1], {})
        raw = notes.encode(first)
        history = {ver: notes.checksum(raw)}
        with self.assertRaises(ValueError):
            notes.document(first, "core", ver)
        promoted = notes.assemble("edgpt", "v1.0.1", "b"*40, ITEMS[:1], history, first)
        self.assertFalse(promoted["entries"])
        with self.assertRaises(ValueError):
            notes.assemble("edgpt", "v1.0.1", "b"*40, [dict(ITEMS[0], title="Новый текст")], history, first)
        markup = dict(ITEMS[0], detail='<img src="x"> [x](https://a) @all')
        markdown = "\n".join(notes.markdown(notes.assemble("edgpt", ver, "a"*40, [markup], {})))
        for text in ("<img", "](https:", "@all"):
            self.assertNotIn(text, markdown)
        for bad in (dict(markup, title="текст\u202e"), dict(markup, title=""), dict(markup, category="internal")):
            with self.assertRaises(ValueError):
                notes.fragment(bad)
        self.assertLess(notes.version_key("v1.0.0-preview.9"), notes.version_key("v1.0.0-preview.10"))
