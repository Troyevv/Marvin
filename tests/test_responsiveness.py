"""The Stable observer has no application RPC, policy lock or database dependency."""
import json
import multiprocessing
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch

from marvin.core import responsiveness as ui


class StableDiagnostics(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.block = ui.Block(multiprocessing.get_context("spawn"))
        self.observer = ui.Observer(self.profile, self.block, SimpleNamespace(pid=os.getpid()))
        self.enterContext(patch.object(ui, "_events", ui.deque(maxlen=ui.CAPACITY)))
        self.enterContext(patch.object(ui, "_enabled", True))
        self.native = self.enterContext(patch.object(ui, "native_probe", return_value=2))
        self.awake = self.enterContext(patch.object(ui, "awake_ms", return_value=None))

    def publish(self, now, state="visible"):
        self.block.publish(state, "private text", 123, now)
        self.observer.poll(now)

    def reports(self):
        return ui.export(self.profile)["reports"]

    def test_building_steady_close_and_stale_generation(self):
        self.publish(1000, "building")
        self.publish(9000)
        for i in range(1, 21):
            self.publish(9000+i*100, ("visible", "minimized", "hidden")[i % 3])
        self.publish(13000, "closing")
        self.assertEqual(self.block.values[7], 0)
        self.assertFalse(any(self.profile.iterdir()))
        self.native.assert_not_called()
        self.block.values[0] += 1
        self.assertIsNone(self.block.snapshot(True))
        self.block.values[0] += 1
        self.block.values[1] += 1
        self.assertIsNone(self.block.snapshot())

    def test_only_one_probe_actual_recovery_and_missed_poll(self):
        self.publish(1000)
        for now in (1100, 1200, 1350):
            self.observer.poll(now)
        self.native.assert_not_called()
        for now in (1351, 1500, 1600):
            self.observer.poll(now)
        self.native.assert_called_once_with(os.getpid(), self.block.values[3], 123)
        self.publish(1660)
        row = self.reports()[0]["episode"][0]
        self.assertEqual(row[6:12], [0, 1000, 1660, 660, 560, 2])
        self.assertEqual(row[-1], 1)
        self.publish(70000, "building")
        self.publish(70100)
        self.observer.poll(70400)
        self.publish(70460)
        self.native.assert_called_once()
        self.assertIn(360, [item["episode"][0][9] for item in self.reports()])

    def test_suspend_needs_independent_clock_and_gaps_are_not_attributed(self):
        self.awake.side_effect = [500, 530, 630, 80630]
        for now in (1000, 9000, 9100, 89100):
            self.publish(now)
        self.assertCountEqual([ui.NATIVE[r["episode"][0][11]] for r in self.reports()],
                              ["suspend", "observer_gap"])
        self.assertTrue(all(r["cause"] == "unknown" for r in self.reports()))
        self.native.assert_not_called()

    def test_writer_lost_mid_update(self):
        self.publish(1000)
        self.observer.poll(1300)
        self.observer.poll(1400)
        self.block.values[0] += 1
        self.observer.record(self.observer.previous, self.observer.start, 1500, recovered=False)
        item, = self.reports()
        self.assertEqual(item["episode"][0][-1], 0)
        self.assertEqual(item["panel"], [])

    def test_rate_rotation_retention_and_untrusted_export(self):
        self.publish(1000)
        for i in range(500):
            ui.mark("worker", context=(i, 1), depth=i, size=1 << 25)
            ui.mark("secret string", context=(i, 1))
        self.publish(1400)
        row, = self.reports()
        self.assertEqual(len(row["panel"]), ui.CAPACITY)
        self.assertEqual(row["panel"][-1][2], 499)
        self.assertEqual(row["panel"][-1][-2:], [255, 23])
        self.publish(1900)
        self.assertEqual(len(self.reports()), 1)
        self.publish(62000)
        self.assertIn(1, [r["episode"][0][13] for r in self.reports()])
        self.publish(123000)
        self.assertEqual(len(self.reports()), 2)
        paths = ui.files(self.profile)
        self.assertLessEqual(sum(p.stat().st_size for p in paths), 512*1024)
        old = time.time() - ui.RETENTION - 1
        os.utime(paths[0], (old, old))
        self.assertEqual(len(self.reports()), 1)
        target = paths[1]
        target.write_text(json.dumps(dict(row, text="private text", cause="secret string")))
        summary = json.dumps(ui.export(self.profile))
        self.assertNotIn("private text", summary)
        self.assertNotIn("secret string", summary)
        for bad in (["private text"] * 8, [True] * 8, [0] * 7, [999] * 8, [1 << 64] * 8):
            target.write_text(json.dumps(dict(row, panel=[bad])))
            self.assertEqual(self.reports(), [])
        target.write_bytes(b"x" * (ui.FILE_LIMIT + 1))
        self.assertEqual(self.reports(), [])
        target.write_bytes(b'{"episode":[')
        self.assertEqual(self.reports(), [])
