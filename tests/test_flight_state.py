"""Presentation admission and reading position cannot change EDGPT facts."""

from copy import deepcopy
from datetime import UTC, datetime
import unittest

from marvin.ui.flight_state import Candidate, FlightState, choose


def snapshot(**changes):
    return dict(version=1, revision="r1", data_revision=1, scope="live/A", session="s1",
                active=True, status="current", route={"nodes": [{"key": "node-1"}, {"key": "node-2"}]},
                primary=dict(semantic_key="nav/a", category="navigation", instrument={"value": "3"}), **changes)


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.state = FlightState()
        self.state.accept(snapshot(), monotonic=10)

    def event(self, identity="risk", level=1):
        return dict(id=identity, semantic_key=identity, category="warnings", scope="live/A", session="s1",
                    live=True, level=level, source={"source_time": datetime.now(UTC).isoformat()})

    def test_priority_and_return_to_latest_snapshot_without_restart(self):
        event = self.event()
        # Use an explicit compatible source time for a deterministic clock.
        event["source"]["source_time"] = datetime.fromtimestamp(100, UTC).isoformat()
        self.state.admit([event], duration=5, now=100)
        self.assertEqual(self.state.view(101)["primary"]["id"], "risk")
        newer = snapshot()
        newer.update(revision="r2", data_revision=2)
        newer["primary"]["instrument"]["value"] = "2"
        self.state.accept(newer, monotonic=11)
        self.state.admit([event], duration=5, now=103)
        self.assertEqual(self.state.view(106)["primary"]["instrument"]["value"], "2")
        self.assertFalse(self.state.transients)

    def test_current_target_keeps_source_identity_without_changing_reading_position(self):
        # Opening moved to a hotkey; the shared model no longer owns mouse
        # down/up. Its current semantic target still guards detail handoff.
        self.state.select_node("node-2")
        self.state.select_section("ship")
        self.state.zoom(1.6)
        before = deepcopy(self.state.ui)
        first = self.state.target()
        self.assertEqual(first, (("live/A", "s1"), "r1", "nav/a", "navigation"))
        self.state.accept(dict(snapshot(), revision="r2", data_revision=2), monotonic=11)
        self.assertNotEqual(self.state.target(), first)
        self.assertEqual(self.state.target()[1], "r2")
        self.assertEqual(self.state.ui, before)

    def test_view_preserved_across_read_and_fold_not_across_scope(self):
        self.state.select_node("node-2")
        self.state.select_section("missions")
        self.state.zoom(1.6)
        self.state.ui["mode"] = "command"
        facts = deepcopy(self.state.snapshot)
        self.state.accept(dict(facts, data_revision=2), monotonic=11)
        self.assertEqual(self.state.ui["selected_node"], "node-2")
        self.assertEqual(self.state.ui["zoom"], 1.6)
        self.assertEqual(self.state.snapshot["route"], facts["route"])
        self.state.accept(dict(facts, scope="legacy/B", data_revision=3), monotonic=12)
        self.assertEqual(self.state.ui, dict(mode="hud", section="navigation", selected_node="", zoom=1.0, route_scroll=0.0))

    def test_stale_ipc_cannot_activate_and_late_snapshot_cannot_regress(self):
        self.state.accept(dict(snapshot(), revision="r2", data_revision=20), monotonic=11)
        self.state.accept(snapshot(), monotonic=12)
        self.assertEqual(self.state.snapshot["revision"], "r2")
        self.state.stale(17)
        self.assertFalse(self.state.view()["active"])
        self.assertEqual(self.state.view()["status"], "unavailable")
        self.assertEqual(self.state.target()[1], "r2")

    def test_archives_foreign_scope_and_duplicate_cannot_reenter(self):
        now = datetime.now(UTC).timestamp()
        self.state.admit([dict(self.event(), live=False), dict(self.event("foreign"), scope="other")], duration=5, now=now)
        self.assertFalse(self.state.transients)
        event = self.event()
        self.state.admit([event], duration=5, now=now)
        self.state.view(now + 6)
        self.state.admit([event], duration=5, now=now + 7)
        self.assertFalse(self.state.transients)

    def test_arbiter_preempts_by_semantics_and_preserves_equal_winner(self):
        items = [Candidate("nav", 2, {}), Candidate("offer", 4, {}), Candidate("risk", 0, {}, until=105)]
        self.assertEqual(choose(items, 100, "nav").key, "risk")
        self.assertEqual(choose(items, 106, "nav").key, "nav")
        self.assertEqual(choose([Candidate("b", 1, {}), Candidate("a", 1, {})], 100, "b").key, "b")
        self.assertIsNone(choose([Candidate("bad", -1, {})], 100))

    def test_no_context_has_no_primary_or_fake_zero(self):
        self.state.accept(dict(snapshot(), route=None, primary=None), monotonic=11)
        self.assertTrue(self.state.view()["active"])
        self.assertIsNone(self.state.view()["primary"])
        self.state.zoom(float("nan"))
        self.assertEqual(self.state.ui["zoom"], 1)


if __name__ == "__main__":
    unittest.main()
