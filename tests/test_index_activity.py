from threading import Barrier, Thread
from types import SimpleNamespace
import unittest

from marvin.system.index_activity import IndexActivity
from marvin.system.index_status import OrdinaryScan


class OrdinaryTelemetry(unittest.TestCase):
    def setUp(self):
        self.ns = 0
        self.fullscreen = False
        self.monitor = SimpleNamespace(settings={})
        self.activity = IndexActivity(SimpleNamespace(monitor=self.monitor), clock=lambda: self.ns,
                                      fullscreen=lambda: self.fullscreen)

    def advance(self, seconds):
        self.ns += round(seconds * 1e9)

    def test_scoped_priority_does_not_follow_reads_or_survive_completion(self):
        self.assertIsNone(OrdinaryScan(**self.activity.snapshot("C")).elapsed_seconds)
        self.monitor.settings["file_index_quiet"] = True
        self.assertEqual(self.activity.budget("D").workers, 1)
        self.activity.start("C")
        self.advance(3)
        self.activity.start("C")
        self.assertEqual(self.activity.snapshot("C")["elapsed_seconds"], 3)
        self.assertGreater(self.activity.budget("C").workers, self.activity.budget("D").workers)
        self.activity.milestone("C", "durable")
        self.advance(20)
        self.assertFalse(self.activity.requested("C"))
        self.assertEqual(self.activity.snapshot("C")["elapsed_seconds"], 3)
        self.assertEqual(self.activity.snapshot("C")["mode"], "game")
        self.activity.step("C", active=True, enumerated=900)
        retained = self.activity.snapshot("C")
        self.assertEqual((retained["origin"], retained["enumerated"], retained["elapsed_seconds"]), ("requested", 0, 3))
        self.activity.discard("C")
        self.assertIsNone(OrdinaryScan(**self.activity.snapshot("C")).durable_seconds)

    def test_fullscreen_signal_is_cached_background_policy_does_not_change(self):
        self.fullscreen = True
        status = self.activity.snapshot("C")
        self.assertEqual((status["mode"], status["background_mode"], status["mode_reason"]),
                         ("game", "background", "fullscreen_direct3d"))
        self.fullscreen = False
        self.advance(.5)
        self.assertEqual(self.activity.snapshot("C")["mode"], "game")
        self.advance(2)
        self.assertEqual(self.activity.snapshot("C")["mode"], "background")

    def test_costs_partition_wall_time_and_readers_can_overlap(self):
        self.activity.step("C", active=True, backend="native_directory")
        self.advance(2)
        self.activity.step("C", stage="pin", elapsed_ns=1_000_000_000)
        self.advance(3)
        self.activity.step("C", stage="enumerate", enumerated=8, elapsed_ns=3_000_000_000,
                           worker_ns=13_000_000_000)
        self.advance(1)
        self.activity.step("C", stage="sql_apply", elapsed_ns=1_000_000_000)
        self.advance(1)
        self.activity.step("C", stage="sql_commit", committed=8, elapsed_ns=1_000_000_000)
        self.advance(2)
        self.activity.step("C", stage="idle", elapsed_ns=2_000_000_000)
        self.activity.milestone("C", "durable")
        data = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(data.elapsed_seconds, sum(data.wall_seconds.model_dump().values()))
        self.assertEqual((data.wall_seconds.unattributed, data.elapsed_seconds, data.worker_seconds), (1, 9, 13))
        self.assertEqual((data.enumerated, data.committed), (8, 8))

    def test_writer_wait_and_throttle_partition_active_and_parked_observations(self):
        self.activity.start("C")
        self.activity.park("C", "wait")
        self.advance(1)
        self.assertEqual(self.activity.snapshot("C")["wall_seconds"]["wait"], 1)
        self.activity.unpark("C")
        self.advance(2)
        self.activity.step("C", stage="sql_apply", elapsed_ns=2_000_000_000)
        self.activity.park("C", "idle")
        self.advance(3)
        self.activity.report_cost("C", 1_500_000_000)
        self.activity.milestone("C", "durable")
        status = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(status.last_report_seconds, 1.5)
        self.assertEqual((status.wall_seconds.wait, status.wall_seconds.idle, status.wall_seconds.unattributed), (1, 3, 0))
        self.assertEqual(sum(status.wall_seconds.model_dump().values()), status.elapsed_seconds)

    def test_owner_probes_leave_actual_dispatch_and_parked_wait_separate(self):
        self.activity.start("C")
        self.advance(2)
        with self.activity.measure("C", "grant"):
            self.advance(.75)
        self.activity.service_enter("C")
        self.advance(.25)
        for stage in ("sql_state", "prune_check", "ticket_check", "publication_lock"):
            with self.activity.measure("C", stage):
                self.advance(.5)
        self.activity.milestone("C", "durable")
        self.activity.service_exit("C")
        wall = self.activity.snapshot("C")["wall_seconds"]
        self.assertEqual({stage: seconds for stage, seconds in wall.items() if seconds},
                         {"grant": .75, "sql_state": .5, "prune_check": .5, "ticket_check": .5,
                          "publication_lock": .5, "wait": 2, "dispatch": .25})
        self.assertEqual(sum(wall.values()), 5)

    def test_startup_turn_and_reader_phases_stay_separate(self):
        admitted = self.ns
        self.advance(2)
        self.activity.service_enter("C")
        self.advance(.1)
        self.activity.step("C", active=True, started_at_ns=admitted, backend="native_directory")
        self.advance(1)
        self.activity.step("C", stage="schedule", elapsed_ns=1_000_000_000)
        self.advance(3)
        self.activity.step("C", worker_ns=8_000_000_000, worker_timing_ns={
            "pin": 7_000_000_000, "page": 1_000_000_000, "backpressure": 12_000_000_000},
            page_facts=30, cache_hits=5, cache_misses=1, live_size_reads=0)
        self.activity.park("C", "wait")
        self.activity.service_exit("C")
        self.advance(2)
        self.activity.service_enter("C")
        self.advance(.5)
        self.activity.step("C", stage="sql_commit", elapsed_ns=500_000_000)
        self.activity.milestone("C", "durable")
        self.activity.service_exit("C")
        value = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(value.wall_seconds.admission, 2)
        self.assertEqual(value.wall_seconds.dispatch, 3.1)
        self.assertEqual(value.wall_seconds.unattributed, 0)
        self.assertAlmostEqual(sum(value.wall_seconds.model_dump().values()), value.elapsed_seconds)
        self.assertEqual(value.reader_seconds.backpressure, 12)
        self.assertEqual(value.reader_seconds.pin, 7)
        self.assertEqual((value.reader_counts.page_facts, value.reader_counts.live_size_reads), (30, 0))

    def test_first_page_never_recharges_admission_before_the_writer_turn(self):
        # 3.12 Windows can supply a nonzero QPC duration between identical
        # monotonic clock ticks. The earlier interval already belongs to admission.
        admitted = self.ns
        self.advance(.015625)
        self.activity.service_enter("C")
        self.activity.step("C", active=True, started_at_ns=admitted)
        self.activity.step("C", stage="pin", elapsed_ns=420_000)
        first = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(first.wall_seconds.admission, .015625)
        self.assertEqual(first.wall_seconds.pin, 0)
        self.advance(.015625)
        self.activity.step("C", stage="schedule", elapsed_ns=32_000_000)
        self.activity.park("C", "wait")
        self.activity.service_exit("C")
        self.advance(.015625)
        self.activity.service_enter("C")
        self.activity.step("C", stage="sql_commit", elapsed_ns=3_000_000)
        self.activity.milestone("C", "durable")
        self.activity.service_exit("C")
        frozen = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(frozen.wall_seconds.schedule, .015625)
        self.assertEqual(frozen.wall_seconds.wait, .015625)
        self.assertEqual(frozen.wall_seconds.sql_commit, 0)
        self.assertEqual(frozen.wall_seconds.unattributed, 0)
        self.assertEqual(frozen.elapsed_seconds, sum(frozen.wall_seconds.model_dump().values()))

    def test_report_and_durable_commit_share_each_interval_once(self):
        a = self.activity
        a.start("C")
        self.advance(1)
        a.service_enter("C")
        self.advance(2)
        a.step("C", stage="schedule", elapsed_ns=4_000_000_000)
        self.advance(1)
        ready, issued = Barrier(2), Barrier(2)
        snapshots = []

        def read():
            ready.wait(timeout=4)
            snapshots.append(a.snapshot("C"))
            issued.wait(timeout=4)
            ready.wait(timeout=4)
            snapshots.append(a.snapshot("C"))

        reader = Thread(target=read)
        reader.start()
        ready.wait(timeout=4)
        issued.wait(timeout=4)
        a.step("C", stage="sql_commit", elapsed_ns=1_000_000_000)
        a.milestone("C", "durable")
        a.service_exit("C")
        self.advance(5)
        a.milestone("C", "durable")
        ready.wait(timeout=4)
        reader.join(timeout=4)
        self.assertFalse(reader.is_alive())
        active, frozen = (OrdinaryScan(**reading) for reading in snapshots)
        self.assertIsNone(active.durable_seconds)
        self.assertEqual(active.wall_seconds.dispatch, 1)
        self.assertEqual((frozen.wall_seconds.dispatch, frozen.wall_seconds.sql_commit), (0, 1))
        for data in (active, frozen):
            self.assertEqual((data.wall_seconds.wait, data.wall_seconds.schedule), (1, 2))
            self.assertEqual(sum(data.wall_seconds.model_dump().values()), data.elapsed_seconds)
        self.assertEqual(frozen.durable_seconds, 4)

    def test_ready_without_observed_reads_never_fabricates_traversal_or_report_latency(self):
        self.activity.start("C")
        self.advance(2)
        self.activity.milestone("C", "traversal")
        self.activity.milestone("C", "durable")
        initial = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertIsNone(initial.traversal_seconds)
        self.assertIsNone(initial.first_ranking_seconds)
        self.assertIsNone(initial.last_report_seconds)
        self.advance(3)
        self.activity.report_cost("C", 14_000_000)
        self.activity.observe_report("C", {"state": "ready", "folders": [
            {"path":"documents","bytes":13}, {"path":"games","bytes":10}]})
        data = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual(data.first_ranking_seconds, 5)
        self.assertEqual(data.last_report_seconds, .014)
        self.assertEqual(data.durable_seconds, 2)

    def test_ranked_subtrees_and_three_independent_milestones(self):
        self.activity.start("C")
        def read(*rows):
            self.activity.observe_report("C", {"state": "indexing", "live_folders": list(rows)})
        def folder(path, count, size=200, coverage="verified_subtotal"):
            return dict(path=path, file_count=count, logical_bytes=size, coverage=coverage)
        read(folder("photos", 2), folder("photos/year", 4), folder("games", 1), folder("cache", 3, 0))
        self.assertNotIn("first_ranking_seconds", self.activity.snapshot("C"))
        self.advance(2)
        read(folder("photos", 2), folder("games", 1, coverage="complete"))
        self.advance(3)
        self.activity.accept_terminal("C", self.ns)
        self.advance(2)
        self.activity.milestone("C", "traversal")
        self.advance(2)
        self.activity.milestone("C", "durable")
        result = OrdinaryScan(**self.activity.snapshot("C"))
        self.assertEqual((result.first_ranking_seconds, result.traversal_seconds, result.durable_seconds), (2, 5, 9))
