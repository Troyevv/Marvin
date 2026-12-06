"""Real observation times, bounded OS-only history and honest day comparisons."""

from contextlib import closing
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pysqlite3 as sql

from marvin.system import volume_history as history


class VolumeHistory(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sql.connect(":memory:")))
        for statement in history.SCHEMA:
            self.db.execute(statement)

    def add(self, at, free, *, volume="volume-a", capacity=100):
        return history.add(self.db, volume, capacity=capacity, used=capacity-free, free=free, observed_at=at)

    def test_latest_per_hour_preserves_actual_time_and_ignores_delayed_result(self):
        self.add(3601.125, 80)
        self.add(3665.5, 70)
        self.add(3610, 1)
        points = history.samples(self.db, "volume-a", until=7200)
        self.assertEqual(points, [dict(volume_id="volume-a", observed_at=3665.5,
                                       capacity=100, used=30, free=70, quality="os")])

    def test_volume_guid_allows_only_the_volume_identifier(self):
        volume = "\\\\?\\Volume{01234567-89ab-cdef-0123-456789abcdef}\\"
        self.add(100, 80, volume=volume)
        self.assertEqual(history.samples(self.db, volume, until=101)[0]["volume_id"], volume)
        with self.assertRaises(ValueError):
            self.add(100, 80, volume=volume + "private\\file")

    def test_ninety_days_are_hour_bounded_without_fabricated_points(self):
        start = 1700000000
        for hour in range(100 * 24):
            self.add(start + hour * 3600, 80)
        rows = self.db.execute("SELECT observed_at FROM volume_space_history ORDER BY observed_at").fetchall()
        self.assertLessEqual(len(rows), history.MAX_POINTS)
        self.assertEqual(rows[-1][0], start + (100 * 24 - 1) * 3600)
        self.assertEqual(rows[-1][0] - rows[0][0], history.RETENTION_SECONDS)
        self.assertIsNone(self.add(1, 9))

    def test_record_and_retention_rollback_together(self):
        with self.db:
            self.add(100, 80)
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.db:
            self.add(history.RETENTION_SECONDS + 200, 70)
            raise RuntimeError("rollback")
        self.assertEqual(self.db.execute("SELECT observed_at,free FROM volume_space_history").fetchall(), [(100, 80)])

    def test_day_delta_uses_real_elapsed_interval_and_one_volume_only(self):
        self.add(100000.25, 80)
        self.add(186900.75, 30)
        self.add(186900.75, 99, volume="volume-b")
        result = history.change24h(self.db, "volume-a", now=187000)
        self.assertEqual(result["quality"], "observed")
        self.assertEqual((result["free_delta"], result["used_delta"], result["capacity_delta"]), (-50, 50, 0))
        self.assertEqual(result["interval_seconds"], 86900.5)
        self.assertEqual(result["current"]["observed_at"], 186900.75)
        self.assertEqual(result["baseline"]["observed_at"], 100000.25)

    def test_unknown_stale_unavailable_and_changed_capacity_are_explicit(self):
        self.assertEqual(history.change24h(self.db, "volume-a", now=200000)["quality"], "insufficient_history")
        self.add(100000, 80)
        self.add(186400, 100, capacity=200)
        changed = history.change24h(self.db, "volume-a", now=186401)
        self.assertEqual((changed["quality"], changed["capacity_delta"]), ("capacity_changed", 100))
        self.assertEqual(history.change24h(self.db, "volume-a", now=190001)["quality"], "stale")
        history.add(self.db, "volume-a", capacity=None, used=None, free=None, observed_at=186450, quality="unavailable")
        unavailable = history.change24h(self.db, "volume-a", now=186451)
        self.assertEqual(unavailable["quality"], "unavailable")
        self.assertIsNone(unavailable["free_delta"])

    def test_missing_baseline_is_not_zero_or_interpolated(self):
        self.add(100, 99)
        self.add(200000, 20)
        result = history.change24h(self.db, "volume-a", now=200001)
        self.assertEqual(result["quality"], "insufficient_history")
        self.assertIsNone(result["baseline"])
        self.assertIsNone(result["free_delta"])

    def test_measure_reads_capacity_once_and_never_walks(self):
        with (patch.object(history.shutil, "disk_usage", return_value=SimpleNamespace(total=100, used=20, free=80)) as usage,
              patch("os.walk", side_effect=AssertionError("must not walk"))):
            point = history.measure(self.db, "volume-a", "selected-volume", observed_at=1234.5)
        usage.assert_called_once_with("selected-volume")
        self.assertEqual((point["observed_at"], point["free"]), (1234.5, 80))
        with patch.object(history.shutil, "disk_usage", side_effect=OSError("offline")):
            point = history.measure(self.db, "volume-a", "selected-volume", observed_at=1235)
        self.assertEqual(point["quality"], "unavailable")
        self.assertIsNone(point["capacity"])

    def test_invalid_values_and_unbounded_queries_fail_before_writes(self):
        for bad in (-1, True, 1.25, 1 << 63):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                history.add(self.db, "volume-a", capacity=100, used=20, free=bad, observed_at=100)
        for at in (float("nan"), float("inf"), -1, True):
            with self.subTest(at=at), self.assertRaises(ValueError):
                self.add(at, 80)
        for volume in ("", "a/b/file", "C:\\private\\file", "bad\x00id"):
            with self.subTest(volume=volume), self.assertRaises(ValueError):
                self.add(100, 80, volume=volume)
        for limit in (0, True, history.MAX_POINTS + 1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                history.samples(self.db, "volume-a", limit=limit)
        self.assertEqual(self.db.execute("SELECT count(*) FROM volume_space_history").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
