"""Presentation admission and reading position cannot change EDGPT facts."""

from copy import deepcopy
from datetime import UTC, datetime
import unittest
import unittest.mock

from marvin.ui.flight_state import Candidate, FlightState, choose


def snapshot(**changes):
    return dict(version=1, revision="r1", data_revision=1, scope="live/A", session="s1",
                active=True, status="current", route={"status":"plotted","geometry_revision":"A","jump_index":0,"remaining_jumps":3,
                "source_time":datetime.fromtimestamp(100, UTC).isoformat(),"nodes": [{"key": "node-1"}, {"key": "node-2"}]},
                primary=dict(semantic_key="nav/a", category="navigation", instrument={"value": "3"}), **changes)


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.state = FlightState()
        self.state.accept(snapshot(), monotonic=10, now=100)

    def event(self, identity="risk", level=1):
        return dict(id=identity, semantic_key=identity, category="warnings", scope="live/A", session="s1",
                    live=True, level=level, source={"source_time": datetime.now(UTC).isoformat()})

    def test_station_confirmation_respects_hud_a_priorities_and_does_not_replay(self):
        for duration in (3, 5, 10):
            state = FlightState()
            target = dict(name="Port", system="Sol", target_id="1", clipboard="copied")
            data = snapshot(guidance=dict(status="awaiting_route", target=target))
            data.update(route=None, primary=None)
            state.accept(data, duration=duration, now=100)
            self.assertEqual(state.view(100)["primary"]["title"], "Port")
            state.accept(data, duration=duration, now=102)
            self.assertIsNone(state.view(100+duration)["primary"])
            state.accept(dict(data, guidance=dict(status="awaiting_route", target=dict(target,target_id="2"))),
                         duration=duration, now=120)
            risk = dict(self.event(level=0), source={"source_time":datetime.fromtimestamp(120, UTC).isoformat()})
            state.admit([risk], duration=duration, now=120)
            self.assertEqual(state.view(120)["primary"]["level"], 0)
            self.assertIsNone(state.view(120+duration)["primary"])
            state.restrict([])
            state.accept(data, duration=duration, now=140, reset=True)
            state.restrict(["navigation"])
            state.accept(data, duration=duration, now=141)
            self.assertIsNone(state.view(141)["primary"])

    def test_route_deadlines_replay_reroute_jump_and_arrival(self):
        state = self.state
        def put(at, **changes):
            view = snapshot()
            view["data_revision"] = at
            view["route"].update(changes, progress_time=datetime.fromtimestamp(at, UTC).isoformat())
            state.accept(view, now=at)
        self.assertIsNotNone(state.view(106.9)["primary"])
        put(106, next_system="Only metadata")
        self.assertIsNone(state.view(107)["primary"])
        put(108, geometry_revision="B", destination="Sirius")
        self.assertIsNotNone(state.view(114)["primary"])
        put(115, geometry_revision="B", destination="Sirius", status="clear_pending")
        self.assertIsNone(state.view(115)["primary"])
        jump = dict(geometry_revision="B", status="en_route", destination="Sirius", jump_index=1, remaining_jumps=2)
        put(116, **jump)
        put(119, **jump)
        self.assertIsNotNone(state.view(120)["primary"])
        self.assertIsNone(state.view(121)["primary"])
        put(122, **dict(jump, status="arrived", jump_index=3, remaining_jumps=0))
        self.assertIsNotNone(state.view(126)["primary"])
        self.assertIsNone(state.view(127)["primary"])
        state.disconnect()
        state.accept(dict(snapshot(), data_revision=129), now=128, reset=True)
        self.assertIsNone(state.view(128)["primary"])
        self.assertTrue(state.view(128)["active"])

    def test_transport_sampling_and_new_revision_of_same_path_do_not_extend_visibility(self):
        for now, truncated, revision in [(103, True, "A"), (105, False, "A"), (106, False, "B")]:
            value = snapshot()
            value["route"].update(truncated=truncated, geometry_revision=revision)
            if truncated:
                value["route"]["nodes"].pop()
            self.state.accept(value, now=now)
        self.assertIsNone(self.state.view(107)["primary"])
        changed = snapshot()
        changed["route"].update(geometry_revision="C")
        changed["route"]["nodes"][1]["name"] = "New leg"
        self.state.accept(changed, now=108)
        self.assertIsNotNone(self.state.view(114)["primary"])

    def test_recovery_and_quiet_time_do_not_rearm_route(self):
        for reset, now in [(True, 100), (False, 140)]:
            state = FlightState()
            state.accept(snapshot(), now=now, reset=reset)
            state.accept(snapshot(), now=now+1)
            self.assertIsNone(state.view(now+1)["primary"])
        state = FlightState()
        state.accept(snapshot(), now=100, duration=10)
        state.accept(snapshot(), now=113, duration=10)
        self.assertIsNotNone(state.view(113)["primary"])
        self.assertIsNone(state.view(114)["primary"])
        self.assertIsNotNone(state.snapshot["route"])

    def test_priority_and_return_to_latest_snapshot_without_restart(self):
        event = self.event()
        # Use an explicit compatible source time for a deterministic clock.
        event["source"]["source_time"] = datetime.fromtimestamp(100, UTC).isoformat()
        self.state.admit([event], duration=5, now=100)
        self.assertEqual(self.state.view(101)["primary"]["id"], "risk")
        newer = snapshot()
        newer.update(revision="r2", data_revision=2)
        newer["route"].update(status="en_route",jump_index=1,remaining_jumps=2,progress_time=datetime.fromtimestamp(102, UTC).isoformat())
        newer["primary"]["instrument"]["value"] = "2"
        self.state.accept(newer, monotonic=11, now=102)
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
        with unittest.mock.patch("time.time", return_value=101):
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

    def test_hud_expiry_risk_preemption_and_muted_replays(self):
        def event(key, level, source):
            return dict(self.event(key, level), source={"source_time": datetime.fromtimestamp(source, UTC).isoformat()})

        state = self.state
        old = event("old", 3, 76)
        state.admit([old], duration=10, now=101)
        self.assertEqual(state.view(105)["primary"]["category"], "navigation")
        self.assertIsNone(state.view(107)["primary"])
        for duration in (3, 5, 10):
            state = FlightState()
            state.accept(dict(snapshot(), route=None, primary=None), now=100)
            info, warning, critical = event("info", 3, 100), event("warn", 1, 101), event("critical", 0, 102)
            state.admit([info], duration=duration, now=100)
            self.assertEqual(state.view(100)["primary"], info)
            state.presented("info", now=100)
            state.admit([warning], duration=duration, now=101)
            self.assertEqual(state.view(101)["primary"], warning)
            state.admit([critical, event("blocked", 2, 102)], duration=duration, now=102)
            self.assertEqual(state.view(102)["primary"], critical)
            state.presented("critical", now=102)
            state.admit([info, critical, warning] * 50, duration=duration, now=103)
            self.assertIsNone(state.view(102 + duration)["primary"])
            self.assertFalse(state.transients)
            state.restrict([])
            muted = event("disabled", 0, 115)
            state.admit([muted], duration=duration, now=115)
            with unittest.mock.patch("time.time", return_value=116):
                state.restrict(["warnings"])
            state.admit([muted], duration=duration, now=116)
            self.assertIsNone(state.view(116)["primary"])

    def test_hud_waiting_context_cancelled_by_reroute_and_scope_change(self):
        state = self.state
        event = dict(self.event("waiting", 2), source={"source_time": datetime.fromtimestamp(100, UTC).isoformat()})
        state.admit([event], duration=5, now=101)
        newer = snapshot()
        newer["route"].update(destination="Elsewhere", geometry_revision="B")
        state.accept(newer, now=102)
        self.assertIsNone(state.view(110)["primary"])
        state.admit([dict(event, semantic_key="second")], duration=5, now=111)
        state.accept(dict(newer, session="other"), now=112, reset=True)
        state.admit([event], duration=5, now=113)
        self.assertIsNone(state.view(113)["primary"])

    def test_no_context_has_no_primary_or_fake_zero(self):
        self.state.accept(dict(snapshot(), route=None, primary=None), monotonic=11)
        self.assertTrue(self.state.view()["active"])
        self.assertIsNone(self.state.view()["primary"])
        self.state.zoom(float("nan"))
        self.assertEqual(self.state.ui["zoom"], 1)


if __name__ == "__main__":
    unittest.main()
