"""Minute retention, exact profile boundaries and loss of permission, without a network."""
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from marvin.core.link import Measurement
from marvin.server import household, measurements as m


class Readings(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE local_preferences(name TEXT PRIMARY KEY, value TEXT)")
        self.db.execute("CREATE TABLE audit(id INTEGER PRIMARY KEY, at TEXT, event TEXT, object_id TEXT)")
        self.clock = self.enterContext(patch.object(m.time, "time", return_value=2000000042.5))
        m.initialize(self.db)
        self.a, self.b = str(uuid4()), str(uuid4())
        self.rows = [SimpleNamespace(device_id=str(uuid4()), digest=str(i)*64) for i in range(5)]
        self.family = household.Household(profiles={self.a: "One", self.b: "Two"},
            assignments={r.device_id: household.Assignment(credential=r.digest, owner=o)
                         for r, o in zip(self.rows, [self.a, self.a, self.b, "shared"])})
        self.db.execute("INSERT INTO local_preferences VALUES ('server.household',?)", (self.family.model_dump_json(),))
        self.peer = self.rows[0]
        self.device = self.peer.device_id
        self.key = m.binding(self.family, self.peer)

    def test_rollover_paging_gaps_and_receipt_boundaries(self):
        end = self.clock()
        for minute in range(10082, -1, -1):
            self.clock.return_value = end - 60 * minute
            m.save(self.db, self.device, self.key, Measurement(observed=self.clock()-2, battery=minute % 101))
        m.save(self.db, self.device, self.key, Measurement(observed=end, battery=92))
        m.initialize(self.db)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM server_measurements_v1").fetchone()[0], 10080)
        view = m.dashboard(self.db, [(self.device, self.key, True)], end)[self.device]
        self.assertEqual(view["latest"], dict(observed=end-2, received=end, battery=0))
        self.assertEqual(len(view["trend"]), 28)
        self.assertTrue(all(view["trend"]))
        self.assertTrue(view["fresh"])
        self.assertFalse(m.status(self.db, self.device, self.key, False, end)["fresh"])
        self.assertEqual(m.status(self.db, self.device, self.key, True, end+91)["reason"], "stale")
        boundary = end + 1
        found = []
        while boundary:
            page = m.history(self.db, self.device, self.key, end-604799, boundary, end)
            self.assertLessEqual(len(page["samples"]), 120)
            found.extend(s["received"] for s in page["samples"])
            boundary = page["next_end"]
        self.assertEqual(found, [end - i*60 for i in range(10080)])
        for start, finish in [(0, 604801), (12, 12), (13, 12)]:
            with self.assertRaises(ValueError):
                m.history(self.db, self.device, self.key, start, finish, end)
        self.assertIsNone(m.status(self.db, self.device, self.key, True, end+604800)["latest"])
        self.clock.return_value += 604800
        m.expire(self.db)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM server_measurements_v1").fetchone()[0], 0)

    def test_audiences_and_no_implicit_personal_mcp(self):
        online = {r.device_id: False for r in self.rows}
        for i, expected in enumerate([[0, 1, 3], [0, 1, 3], [2, 3], [3], [3]]):
            self.assertEqual([d for d, _, _ in m.shared_sources(self.family, self.rows[i], self.rows, online)],
                             [self.rows[j].device_id for j in expected])
        for profile in (None, self.b, str(uuid4())):
            with self.assertRaises(ValueError):
                m.authorize(self.family, self.peer, profile)
        self.assertEqual(m.authorize(self.family, self.peer, self.a), self.key)
        self.assertIsNotNone(m.authorize(self.family, self.rows[3], None))
        self.peer.digest = "f"*64
        with self.assertRaises(ValueError):
            m.authorize(self.family, self.peer, self.a)

    def test_transfer_withdrawal_and_in_flight_sample(self):
        frame = SimpleNamespace(measurement_generation=0, withdraw_measurements=False,
                                measurement=Measurement(observed=self.clock(), ram=77))
        tools = {"system_get_current_load": {"read": True}}
        def count():
            return self.db.execute("SELECT COUNT(*) FROM server_measurements_v1").fetchone()[0]
        m.accept(self.db, self.family, self.peer, frame, {})
        self.assertEqual(count(), 0)
        m.accept(self.db, self.family, self.peer, frame, tools)
        self.assertEqual(count(), 1)
        household.change(self.db, 0, {r.device_id: r.digest for r in self.rows}, "assign", self.device, self.b)
        family = household.read(self.db)
        m.accept(self.db, family, self.peer, frame, tools)
        self.assertEqual(count(), 0)
        frame.measurement_generation = 1
        m.accept(self.db, family, self.peer, frame, tools)
        self.assertEqual(count(), 1)
        frame.withdraw_measurements = True
        m.accept(self.db, family, self.peer, frame, {})
        self.assertEqual(count(), 0)

    def test_reject_content_and_clock_skew(self):
        for fields in ({"cpu": float("nan")}, {"ram": 101}, {"network": "10.0.0.1"}, {"path": "file"},
                       {"profile_id": self.b}, {"battery": True}):
            with self.assertRaises(ValueError):
                Measurement(observed=self.clock(), **fields)
        for offset in (-3600, 3600):
            m.save(self.db, self.device, self.key, Measurement(observed=self.clock()+offset, cpu=10))
        self.assertIsNone(m.status(self.db, self.device, self.key, True, self.clock())["latest"])
