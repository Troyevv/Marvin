import sqlite3
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from marvin.core.link import Edition, Publication, ReaderCard
from marvin.server import editions, household


class Editions(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE local_preferences(name TEXT PRIMARY KEY, value TEXT)")
        self.db.execute("CREATE TABLE audit(id INTEGER PRIMARY KEY, at TEXT, event TEXT, object_id TEXT)")
        self.profile, self.other = str(uuid4()), str(uuid4())
        self.rows = [SimpleNamespace(device_id=str(uuid4()), digest=str(i)*64, kind=kind)
                     for i, kind in enumerate(("windows", "phone", "tablet", "phone", "tv", "windows"))]
        self.pc, self.phone, self.tablet, self.foreign, self.tv, self.laptop = self.rows
        owners = (self.profile, self.profile, self.profile, self.other, "shared", self.profile)
        self.family = household.Household(profiles={self.profile: "One", self.other: "Two"},
            assignments={r.device_id: household.Assignment(credential=r.digest, owner=o)
                         for r, o in zip(self.rows, owners)})
        self.db.execute("INSERT INTO local_preferences VALUES ('server.household',?)", (self.family.model_dump_json(),))
        stamp = time.time() - 10
        card = ReaderCard(category="news", title="News", text="Reader", provenance="Test",
                          severity="info", availability="available")
        self.edition = Edition(briefing_id="same", generated=stamp, valid_until=stamp+60, cards=[card])
        self.tools = {name: {"read": True} for name in ("dot_get_latest_briefing", "dot_get_context")}

    def publish(self, sender, edition, profile=None, generation=0):
        publication = Publication(profile_id=profile or self.profile, generation=generation, edition=edition)
        editions.accept(self.db, self.family, sender, publication, self.tools)

    def read(self, viewer, known=None):
        return editions.deliver(self.db, self.family, viewer, self.rows, known)

    def test_only_personal_devices_and_no_replay_after_transfer(self):
        self.publish(self.phone, self.edition)
        self.publish(self.pc, self.edition, self.other)
        self.publish(self.pc, self.edition, generation=42)
        self.assertIsNone(self.read(self.phone)["revision"])
        self.publish(self.pc, self.edition)
        result = self.read(self.phone)
        self.assertEqual(result["edition"]["briefing_id"], "same")
        self.assertEqual(result, self.read(self.tablet))
        self.assertNotIn("edition", self.read(self.phone, result["revision"]))
        for peer in (self.foreign, self.tv):
            self.assertIsNone(self.read(peer)["revision"])
        household.change(self.db, 0, {r.device_id: r.digest for r in self.rows}, "assign", self.pc.device_id, self.other)
        self.family = household.read(self.db)
        self.publish(self.pc, self.edition, self.other, 1)
        for peer in (self.phone, self.foreign):
            self.assertIsNone(self.read(peer, result["revision"])["revision"])

    def test_newest_survives_old_laptop_and_only_source_can_retract(self):
        self.publish(self.pc, self.edition)
        older = self.edition.model_copy(update={"generated": self.edition.generated-1, "briefing_id": "old"})
        self.publish(self.laptop, older)
        self.publish(self.laptop, None)
        self.assertEqual(self.read(self.phone)["edition"]["briefing_id"], "same")
        self.publish(self.pc, None)
        self.assertIsNone(self.read(self.phone)["revision"])
