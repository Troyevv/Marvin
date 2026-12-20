"""Exercise cockpit reads with the collector and real R2.2 projections."""

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_game_projections import LOGIN, journal

from marvin.core.ipc import CockpitRead
from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.game import GameData
from marvin.edgpt.live import Cockpit
from marvin.edgpt.projections import advance, rebuild
from marvin.ui.gameplay import Gameplay
from marvin.ui.preferences import Preferences


class Flight(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(path, "edgpt")
        self.addCleanup(self.store.close)
        self.logs = path / "Journal"
        self.logs.mkdir()
        self.file = self.logs / "Journal.01.log"
        self.file.write_text(
            journal(LOGIN + [("Location", {"StarSystem": "A", "SystemAddress": 1})]),
            encoding="utf-8",
        )
        self.collector = Collector(self.store, self.logs)
        self.scan()
        self.module = SimpleNamespace(
            game=GameData(self.store),
            store=self.store,
            source=self.logs / "Status.json",
            game_running=True,
            available=True,
            state="running",
        )
        self.tracker = Cockpit(self.module)
        self.cmd = CockpitRead(op="edgpt_cockpit", panel_token="a" * 64, dashboard=True)
        self.clock = datetime.now(UTC).replace(microsecond=0)
        self.initial = self.page()

    def scan(self):
        while self.collector.tick(0):
            pass
        while self.store.run(advance):
            pass

    def append(self, *events):
        self.clock += timedelta(seconds=1)
        stamp = self.clock.isoformat()
        with self.file.open("a", encoding="utf-8") as out:
            for a, fields in events:
                out.write(json.dumps({"timestamp": stamp, "event": a, **fields}) + "\n")
        with patch("marvin.edgpt.journal.now", return_value=stamp):
            self.scan()

    def page(self, **args):
        reply = self.tracker.read(self.cmd.model_copy(update=args), self.clock)
        self.cmd = self.cmd.model_copy(
            update={"context": reply["context"], "after": reply["revision"]}
        )
        return reply

    def plan(self, action="overview", provider=None, **args):
        from marvin.core.ipc import ActivityRequest
        from marvin.edgpt.planning import command

        cmd = ActivityRequest(op="edgpt_plan", panel_token="a" * 64, action=action, **args)
        return command(self.module, cmd, lambda: None, self.clock, provider)

    def draft(self, *selection, operation="start", provider=None):
        state = self.plan(provider=provider)
        args = dict(operation=operation, context=state["context"], revision=state["revision"],
                    selection=list(selection), provider=provider)
        preview = self.plan("preview", **args)
        return dict(args, digest=preview["digest"], key=preview["key"])

    @staticmethod
    def delivery(key, system="A", station="Galileo", **args):
        return ("MissionAccepted", dict(Name="Mission_Courier", MissionID=key, DestinationSystem=system,
                                        DestinationStation=station, **args))

    @staticmethod
    def dock(system="A", address=1, market=7):
        return ("Docked", dict(StarSystem=system, SystemAddress=address, StationName="Galileo",
                               StationType="Orbis", MarketID=market))

    def test_plan_contracts_group_confirm_and_recover(self):
        self.append(self.dock("B", 2, 8), self.dock(), self.delivery(1), self.delivery(2), self.delivery(3, "B"),
                    self.delivery(4, "C", ""), self.delivery(5, "D"), ("MissionAccepted", dict(
                        Name="Mission_Delivery", LocalisedName="Courier", MissionID=6)))
        self.assertEqual(len(self.plan()["options"]), 5)
        args = self.draft("3", "2", "1", "4", "5")
        self.assertEqual(self.plan("apply", **args), self.plan("apply", **args))
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plan("apply", **dict(args, selection=["1"]))
        state = self.plan()
        self.assertEqual([r["group"] for r in state["rows"]], ["1/7", "1/7", "2/8", "", ""])
        self.assertEqual(state["current"]["key"], "1")
        self.append(("Missions", {"Active": [{"MissionID": n} for n in range(2, 6)], "Complete": [{"MissionID": 1}]}))
        self.assertEqual(self.plan()["current"]["key"], "1")
        self.append(("MissionCompleted", {"MissionID": 2}), ("MissionCompleted", {"MissionID": 2}))
        self.assertEqual(self.plan()["rows"][1]["status"], "done")
        self.plan("apply", **self.draft(operation="pause"))
        self.append(("MissionCompleted", {"MissionID": 1}))
        self.assertFalse(self.page()["flight"].get("plan_key"))
        self.assertEqual(self.plan()["status"], "paused")
        self.plan("apply", **self.draft(operation="resume"))
        self.assertEqual(self.plan()["current"]["key"], "3")
        self.assertEqual(len(self.plan()["history"]), 3)
        self.plan("apply", **self.draft(operation="cancel"))
        self.assertEqual(self.plan()["status"], "cancelled")

    def test_plan_redirect_disarms_old_confirmation(self):
        self.append(self.dock(), self.delivery(1), self.delivery(2))
        self.plan("apply", **self.draft("1", "2"))
        self.append(("Undocked", {"MarketID": 7, "StationName": "Galileo"}))
        self.page()
        old = self.draft("1", "2", operation="revise")
        change = ("MissionRedirected", dict(MissionID=1, NewDestinationSystem="B", NewDestinationStation="X"))
        self.append(change)
        reply = self.page()
        cards = [c for c in reply["cards"] if c.get("plan_key")]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["title"], "Место сдачи изменилось")
        self.assertFalse(self.page()["cards"])
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plan("apply", **old)
        self.assertEqual(self.plan()["current"]["status"], "blocked")
        self.plan("apply", **self.draft("1", "2", operation="revise"))
        self.assertFalse(self.page()["flight"].get("plan_key"))
        self.assertEqual(self.plan()["rows"][1]["target"]["station"], "X")
        self.append(("MissionFailed", {"MissionID": 2}))
        self.assertEqual(self.plan()["current"]["status"], "blocked")

    def test_plan_deadline_only_in_port(self):
        from marvin.ui.flight_state import FlightState

        expiry = self.clock + timedelta(minutes=16)
        self.append(self.dock(), self.delivery(1, Expiry=expiry.isoformat()))
        self.plan("apply", **self.draft("1"))
        self.assertFalse(self.page()["flight"].get("plan_key"))
        self.clock = expiry - timedelta(minutes=15)
        checked = int(self.clock.timestamp() * 1000) - 1000
        reply = self.page(checked_ms=checked)
        cards = [c for c in reply["cards"] if c.get("plan_key")]
        self.assertEqual(len(cards), 1)
        state = FlightState()
        now = self.clock.timestamp()
        state.accept(reply["flight"], now=now)
        state.admit(cards, duration=5, now=now)
        self.assertEqual(len(state.transients), 1)
        self.append(("Undocked", {"MarketID": 7, "StationName": "Galileo"}))
        state.accept(self.page()["flight"], now=now + 1)
        state.admit(cards, duration=5, now=now + 1)
        self.assertFalse(state.transients)
        self.clock = expiry
        self.assertEqual(self.plan()["current"]["status"], "check")
        self.append(("MissionCompleted", {"MissionID": 1}))
        self.assertEqual(self.plan()["status"], "completed")

    def test_plan_material_rule_shares_lifecycle_and_admission(self):
        from marvin.edgpt.planning import Outcome, Step, alert_key, latest
        from marvin.ui.flight_state import FlightState

        stock = dict(observed=6, reserve=3)

        class MaterialReview:
            def __init__(self, *context):
                self.rules = {"available_stock": self.check}

            def propose(self, operation, keys, pinned):
                return [Step("iron", "available_stock", {"minimum": 4})]

            def options(self):
                return []

            def check(self, step):
                available = stock["observed"] - stock["reserve"]
                if available < step.target["minimum"]:
                    return Outcome("blocked", "Пополните железо", alert="shortage")
                return Outcome("done", "Запас подтверждён", str(available))

        def apply(operation):
            args = self.draft(operation=operation, provider=MaterialReview)
            first = self.plan("apply", **args)
            self.assertEqual(self.plan("apply", **args), first)

        apply("start")
        row = self.plan(provider=MaterialReview)["current"]
        self.assertEqual(row["status"], "blocked")
        flight = self.initial["flight"]
        scope = flight["scope"]
        plan = self.store.run(latest, scope)
        self.assertEqual(self.store.run(latest, scope + "/other")["status"], "empty")
        key = alert_key(scope, plan, row, "first")
        self.assertTrue(key)
        card = dict(plan_key=key, semantic_key=key, category="inventory", level=2, live=True,
                    scope=scope, session=flight["session"], effective_at=self.clock.isoformat(), title=row["reason"])
        hud = FlightState()
        hud.accept(dict(flight, plan_key=key), now=self.clock.timestamp())
        hud.admit([card, card], duration=5, now=self.clock.timestamp())
        self.assertEqual(list(hud.transients), [key])
        apply("pause")
        self.assertFalse(alert_key(scope, self.store.run(latest, scope), row, "first"))
        hud.accept(flight, now=self.clock.timestamp())
        self.assertFalse(hud.transients)
        stock.update(observed=7)
        apply("resume")
        result = self.plan(provider=MaterialReview)
        self.assertEqual((result["status"], result["rows"][0]["evidence"]), ("completed", "4"))

    def test_plan_migration_rollback_and_replay(self):
        from marvin.edgpt.descriptor import SCHEMA

        path = self.logs.parent / "old"
        path.mkdir()
        ident, migrations = SCHEMA
        old = {"edgpt": (ident, migrations[:-1])}
        prior = Store(path, "edgpt", schemas=old)
        try:
            collector = Collector(prior, self.logs)
            while collector.tick(0):
                pass
            while prior.run(advance):
                pass
            prior.run(lambda db: db.execute("INSERT INTO engineering_plans VALUES('pilot','build',1,'{}')"))
            seq = prior.db.execute("SELECT max(seq) FROM observations").fetchone()[0]
        finally:
            prior.close()
        backup = path / "backups" / ("before-v" + str(len(migrations) - 1)) / "edgpt.sqlite"
        migrated = Store(path, "edgpt")
        try:
            self.assertTrue(backup.is_file())
            migrated.restore(backup)
            self.assertEqual(migrated.db.execute("SELECT id FROM engineering_plans").fetchone()[0], "build")
            self.assertEqual(migrated.db.execute("SELECT revision FROM projection_control").fetchone()[0], seq)
            self.assertFalse(Collector(migrated, self.logs).tick(0))
            self.assertEqual(migrated.db.execute("SELECT max(seq) FROM observations").fetchone()[0], seq)
        finally:
            migrated.close()
        with self.assertRaisesRegex(ValueError, "Несовместимая схема"):
            Store(path, "edgpt", schemas=old)
        self.append(self.delivery(1))
        self.plan("apply", **self.draft("1"))
        self.append(("MissionCompleted", {"MissionID": 1}))
        rebuild(self.store)
        self.module.game = GameData(self.store)
        self.assertEqual(self.plan()["status"], "completed")
        self.assertFalse(self.page(after=-1, context="")["cards"])

    def test_plan_urgent_local_stop_while_another_is_pinned(self):
        expiry = self.clock + timedelta(minutes=10)
        self.append(self.dock(), self.dock("B", 2, 8), self.delivery(1, "B"),
                    self.delivery(2, Expiry=expiry.isoformat()))
        args = dict(context=self.plan()["context"], selection=["1", "2"], pinned="1")
        preview = self.plan("preview", **args)
        self.plan("apply", **args, key=preview["key"], digest=preview["digest"])
        self.assertFalse(self.page()["flight"].get("plan_key"))
        self.append(self.dock())
        reply = self.page()
        card, = [c for c in reply["cards"] if c.get("plan_key")]
        self.assertEqual(card["instrument"]["value"], expiry.strftime("%H:%M"))
        self.assertEqual(reply["flight"]["plan_group"], "2/8")
        self.assertEqual(self.plan()["current"]["key"], "1")

    def test_plan_pinned_port_and_uncertain_redirect(self):
        self.append(self.dock("B", 2, 8), self.dock(), self.delivery(1), self.delivery(2, "B"))
        args = dict(context=self.plan()["context"], selection=["1", "2"], pinned="2")
        preview = self.plan("preview", **args)
        self.assertEqual(preview["rows"][0]["key"], "2")
        self.plan("apply", **args, key=preview["key"], digest=preview["digest"])
        self.assertEqual(self.page()["flight"]["plan_group"], "2/8")
        self.append(("MissionRedirected", dict(MissionID=2, NewDestinationSystem="C")))
        reply = self.page()
        self.assertFalse(reply["flight"]["plan_group"])
        self.assertFalse(reply["flight"].get("plan_key"))
        self.assertEqual(self.plan()["current"]["status"], "check")
        self.assertFalse(next(o for o in self.plan()["options"] if o["key"] == "2")["station"])

    def test_plan_order_on_route_and_deadline_conflict(self):
        expiry = self.clock + timedelta(minutes=8)
        self.append(self.dock("C", 3, 9), self.dock("B", 2, 8), self.dock(), self.delivery(1, "C"),
                    self.delivery(2, "B"), self.delivery(3, Expiry=expiry.isoformat()),
                    ("NavRoute", {"Route": self.route_stops(4)}))
        stale = self.draft("1", "2", "3")
        self.clock = expiry
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plan("apply", **stale)
        self.plan("apply", **self.draft("1", "2", "3"))
        self.assertEqual([r["key"] for r in self.plan()["rows"]], ["2", "1", "3"])
        self.assertEqual(self.plan()["rows"][-1]["status"], "check")
        self.page()
        with patch("marvin.edgpt.plan_live.focus", side_effect=AssertionError("unrelated journal read")):
            self.append(("MaterialCollected", {"Name": "iron", "Count": 2}))
            self.page()
            self.page()

    @staticmethod
    def route_stops(size=8):
        return [
            {"StarSystem": chr(65 + i) if i < 26 else f"System {i}",
             "SystemAddress": i + 1, "StarPos": [i * 3, (i % 4) * 2, i / 2],
             "StarClass": "K" if i % 2 else "M"}
            for i in range(size)
        ]

    def test_hud_route_repeats_allow_one_fresh_window_per_episode(self):
        from marvin.ui.flight_state import FlightState

        for category, event in (
            ("inventory", ("MaterialCollected", {"Name": "iron", "Count": 2})),
            ("missions", ("MissionAccepted", {"MissionID": 7, "LocalisedName": "Delivery"})),
            ("combat", ("Bounty", {"Target": "cobra", "VictimFaction": "Raiders", "TotalReward": 200})),
        ):
            with self.subTest(category=category):
                state = FlightState()
                gameplay = Gameplay(SimpleNamespace(flight=state, prefs=Preferences()))
                self.append(("NavRoute", {"Route": self.route_stops()}))
                start = self.clock.timestamp()
                state.accept(self.page()["flight"], now=start)
                self.append(event)
                result = self.page()
                card, = result["cards"]
                self.assertEqual(card["category"], category)
                with patch("time.time", return_value=start + 1):
                    state.accept(result["flight"])
                    gameplay.enqueue(result["cards"])
                self.assertIn(card["id"], state.seen)
                for second in range(2, 7):
                    state.accept(self.page()["flight"], now=start + second)
                    self.assertEqual(state.view(start + second)["primary"]["category"], "navigation")
                self.assertEqual(state.view(start + 7)["primary"], card)
                # A selection alone is not a displayed frame.
                state.presented(card["id"], now=start + 8)
                state.admit([card] * 20, duration=5, now=start + 10)
                self.assertEqual(state.view(start + 12.9)["primary"], card)
                self.assertIsNone(state.view(start + 13)["primary"])
                state.admit([card], duration=5, now=start + 14)
                self.assertIsNone(state.view(start + 14)["primary"])

    def test_hud_context_change_cancels_waiting_and_live_cards(self):
        from marvin.ui.flight_state import FlightState

        state = FlightState()
        def feed(*events):
            self.append(*events)
            result = self.page()
            now = self.clock.timestamp()
            state.accept(result["flight"], now=now)
            state.admit(result["cards"], duration=5, now=now)
            return state.view(now)["primary"]

        material = ("MaterialCollected", {"Name": "iron", "Count": 1})
        self.assertEqual(feed(material)["category"], "inventory")
        self.assertIsNone(feed(("StartJump", {"JumpType": "Hyperspace", "SystemAddress": 2})))
        self.assertIsNone(feed(material))
        self.assertIsNone(feed(("FSDJump", {"StarSystem": "B", "SystemAddress": 2})))
        self.assertEqual(feed(material)["category"], "inventory")
        self.assertIsNone(feed(("UnderAttack", {"Target": "You"})))
        self.assertIsNone(feed(("Bounty", {"TotalReward": 100})))
        self.assertIsNone(state.view(self.clock.timestamp() + 8)["primary"])

    def test_hud_burst_uses_latest_balance_and_separates_subjects(self):
        from marvin.ui.flight_state import FlightState

        state = FlightState()
        self.append(("Materials", {"Raw": [], "Encoded": [], "Manufactured": []}),
                    ("MaterialCollected", {"Name": "iron", "Count": 2}),
                    ("MaterialCollected", {"Name": "iron", "Count": 3}))
        page = self.page()
        now = self.clock.timestamp()
        state.accept(page["flight"], now=now)
        state.admit(page["cards"] * 2, duration=5, now=now)
        first = state.view(now)["primary"]
        self.assertEqual(first["instrument"]["value"], "+5")
        self.assertEqual(first["instrument"]["readings"][0]["value"], "5 ед.")
        self.append(("MaterialCollected", {"Name": "carbon", "Count": 1}))
        page = self.page()
        state.accept(page["flight"], now=now+1)
        state.admit(page["cards"], duration=5, now=now+1)
        self.assertEqual(state.view(now+1)["primary"]["instrument"]["value"], "+1")
        self.assertEqual(len(state.transients), 1)

    def test_hud_risk_survives_more_than_one_cockpit_batch(self):
        self.append(("HullDamage", {"PlayerPilot": True, "Health": 0.2}),
                    *(("MaterialCollected", {"Name": "iron", "Count": 1}) for _ in range(60)))
        cards = self.page(dashboard=False)["cards"]
        self.assertLessEqual(len(cards), 12)
        self.assertEqual(cards[0]["level"], 1)
        self.assertEqual(cards[0]["instrument"]["kind"], "hull")

    def test_hud_login_list_does_not_bury_real_acceptance_or_repeat_delivery(self):
        active = [{"MissionID": i} for i in range(20)]
        self.append(("Missions", {"Active": active, "Complete": [], "Failed": []}),
                    ("MissionAccepted", {"MissionID": 21, "LocalisedName": "Delivery", "Reward": 700}))
        result = self.page()
        mission, = result["cards"]
        self.assertEqual(mission["title"], "Delivery")
        self.assertEqual(mission["instrument"]["value"], "Принята")
        self.assertTrue(result["dashboard"]["more_missions"])
        delivery = ("CargoDepot", {"MissionID": 21, "ItemsDelivered": 1, "TotalItemsToDeliver": 3})
        self.append(delivery)
        self.assertEqual(self.page()["cards"][0]["instrument"]["state"], "Осталось доставить 2 ед.")
        self.append(delivery)
        self.assertFalse(self.page()["cards"])
        self.append(("Docked", {"StationName": "Galileo", "StarSystem": "A", "SystemAddress": 1}),
                    ("MissionCompleted", {"MissionID": 21, "Reward": 900}))
        result = self.page()
        done = next(c for c in result["cards"] if c["category"] == "missions")
        self.assertEqual(done["instrument"]["value"], "Сдана")
        self.assertEqual(done["instrument"]["readings"], [{"label": "Сдача", "value": "Galileo"},
                                                          {"label": "Награда", "value": "900 CR"}])
        self.assertFalse(self.page(after=-1, context="")["cards"])

    def test_hud_local_activity_and_unverified_values(self):
        from marvin.ui.flight_state import FlightState

        self.append(("Docked", {"StationName": "Galileo", "StarSystem": "A", "SystemAddress": 1}),
                    ("NavRoute", {"Route": self.route_stops()}))
        page = self.page()
        state = FlightState()
        state.accept(page["flight"], now=self.clock.timestamp())
        self.append(("MaterialCollected", {"Name": "iron", "Count": 2}))
        page = self.page()
        now = self.clock.timestamp()
        state.accept(page["flight"], now=now)
        state.admit(page["cards"], duration=5, now=now)
        card = state.view(now)["primary"]
        self.assertEqual(card["title"], "Железо")
        self.assertEqual(card["instrument"]["readings"][0]["value"], "Неизвестно")
        self.append(("Bounty", {"Target": "$not_a_ship;", "TotalReward": False}))
        bounty, = self.page()["cards"]
        self.assertEqual(bounty["instrument"]["unit"], "Сумма неизвестна")
        self.assertFalse(bounty["instrument"]["readings"])

    def test_flight_snapshot_restores_route_without_replaying_notifications(self):
        stops = self.route_stops()
        self.append(("NavRoute", {"Route": stops}))
        original = self.page(dashboard=False)
        flight = original["flight"]
        self.assertTrue(flight["active"])
        self.assertEqual(flight["status"], "current")
        self.assertEqual(flight["route"]["remaining_jumps"], 7)
        self.assertEqual(flight["primary"]["instrument"]["value"], "7")
        self.assertEqual(flight["primary"]["instrument"]["unit"], "прыжков")
        self.assertEqual(flight["primary"]["level"], 2)
        self.assertEqual(flight["route"]["next_system"], "B")
        restored = self.page(after=-1, context="", dashboard=False)
        self.assertFalse(restored["cards"])
        self.assertEqual(restored["flight"], flight)
        self.clock += timedelta(minutes=5)
        later = self.page(dashboard=False)["flight"]
        self.assertEqual(later["revision"], flight["revision"])
        self.assertEqual(later["source_time"], flight["source_time"])
        self.assertEqual(later["observed_at"], flight["observed_at"])
        self.append(("MaterialCollected", {"Name": "iron", "Count": 1}))
        unrelated = self.page(dashboard=False)["flight"]
        self.assertGreater(unrelated["data_revision"], flight["data_revision"])
        self.assertEqual(unrelated["revision"], flight["revision"])
        rebuild(self.store)
        replay = self.page(after=-1, context="", dashboard=False)
        self.assertFalse(replay["cards"])
        self.assertEqual(replay["flight"]["revision"], flight["revision"])

    def test_flight_progress_and_map_frame_use_confirmed_full_route(self):
        stops = self.route_stops(12)
        self.append(("NavRoute", {"Route": stops}))
        first = self.page()["flight"]
        points = {n["key"]: (n["x"], n["y"]) for n in first["route"]["nodes"]}
        self.append(("StartJump", {**stops[1], "JumpType": "Hyperspace"}))
        intent = self.page()["flight"]
        self.assertEqual(intent["revision"], first["revision"])
        self.assertEqual(intent["route"]["remaining_jumps"], 11)
        self.append(("FSDJump", {**stops[1], "JumpDist": 4}))
        second = self.page()["flight"]
        self.assertEqual(second["route"]["remaining_jumps"], 10)
        self.assertEqual(second["route"]["jump_index"], 1)
        self.assertEqual(second["route"]["source_time"], first["route"]["source_time"])
        self.assertNotEqual(second["route"]["progress_time"], first["route"]["progress_time"])
        self.assertEqual(second["route"]["geometry_revision"], first["route"]["geometry_revision"])
        for node in second["route"]["nodes"]:
            self.assertEqual((node["x"], node["y"]), points[node["key"]])
        for node in second["primary"]["instrument"]["nodes"]:
            self.assertEqual((node["x"], node["y"]), points[node["key"]])
        self.assertEqual([n["index"] for n in second["route"]["nodes"] if n["current"]], [1])
        self.assertEqual([n["index"] for n in second["route"]["nodes"] if n["next"]], [2])
        # A replacement is a different subject, including its selected node keys.
        self.append(("NavRoute", {"Route": stops[1:]}))
        replacement = self.page()["flight"]
        self.assertNotEqual(replacement["route"]["revision"], first["route"]["revision"])
        self.assertTrue(set(points).isdisjoint(n["key"] for n in replacement["route"]["nodes"]))

    def test_flight_missing_coordinates_are_schematic_and_unknown_is_not_zero(self):
        stops = [{"StarSystem": "Elsewhere", "SystemAddress": 99},
                 {"StarSystem": "B", "SystemAddress": 2}]
        self.append(("NavRoute", {"Route": stops}))
        flight = self.page()["flight"]
        self.assertEqual(flight["route"]["map_mode"], "schematic")
        self.assertIsNone(flight["route"]["remaining_jumps"])
        self.assertEqual(flight["primary"]["instrument"]["value"], "—")
        self.assertEqual(flight["route"]["reason_text"], "Начало маршрута не подтверждено")
        self.assertTrue(all(n["state"] == "unconfirmed" for n in flight["route"]["nodes"]))
        self.assertTrue(all(n["leg_ly"] is None for n in flight["route"]["nodes"]))
        self.append(("NavRoute", {"Route": self.route_stops(2)}),
                    ("FSDJump", {**self.route_stops(2)[1], "JumpDist": 4}))
        arrived = self.page()["flight"]
        self.assertEqual(arrived["route"]["remaining_jumps"], 0)
        self.assertEqual(arrived["primary"]["instrument"]["value"], "0")
        self.assertEqual(arrived["route"]["status"], "arrived")

    def test_flight_game_and_source_health_fail_closed_but_keep_dated_command(self):
        self.append(("NavRoute", {"Route": self.route_stops()}))
        first = self.page()["flight"]
        for field, value, reason in (("game_running", None, "game_unknown"),
                                     ("game_running", False, "game_stopped"),
                                     ("available", False, "source_unavailable"),
                                     ("available", None, "source_unknown"),
                                     ("state", "stopped", "module_stopped")):
            previous = getattr(self.module, field)
            setattr(self.module, field, value)
            view = self.page()["flight"]
            self.assertFalse(view["active"])
            self.assertEqual(view["status"], "last_known")
            self.assertEqual(view["reason"], reason)
            self.assertIsNone(view["primary"])
            self.assertEqual(view["route"], first["route"])
            setattr(self.module, field, previous)
        self.module.game.game_started = self.clock.timestamp() + 60
        self.assertEqual(self.page()["flight"]["reason"], "session_mismatch")
        self.module.game.game_started = None
        self.append(("Shutdown", {}))
        self.assertEqual(self.page()["flight"]["reason"], "session_closed")

    def test_flight_scope_and_absent_route_never_reuse_previous_subject(self):
        quiet = self.page()["flight"]
        self.assertTrue(quiet["active"])
        self.assertIsNone(quiet["route"])
        self.assertIsNone(quiet["primary"])
        self.append(("NavRoute", {"Route": self.route_stops()}))
        first = self.page()["flight"]
        self.append(("NewCommander", {"FID": "F-OTHER", "Name": "Other"}),
                    ("LoadGame", {"FID": "F-OTHER", "Commander": "Other", "ShipID": 19}))
        other = self.page()["flight"]
        self.assertNotEqual(other["context"], first["context"])
        self.assertIsNone(other["route"])
        self.assertIsNone(other["primary"])
        self.assertEqual(other["commander"], "Other")
        self.module.source = self.logs.parent / "other" / "Status.json"
        absent = self.page()["flight"]
        self.assertEqual(absent["status"], "no_session")
        self.assertIsNone(absent["scope"])
        self.assertIsNone(absent["route"])

    def test_flight_projection_lag_and_unavailable_module_are_explicit(self):
        self.append(("NavRoute", {"Route": self.route_stops()}))
        before = self.page()["flight"]
        with self.file.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"timestamp": self.clock.isoformat(), "event": "MaterialCollected",
                                  "Name": "iron", "Count": 1}) + "\n")
        while self.collector.tick(0):
            pass
        lag = self.page()["flight"]
        self.assertFalse(lag["active"])
        self.assertEqual(lag["reason"], "projection_pending")
        self.assertEqual(lag["data_revision"], before["data_revision"])
        self.scan()
        self.assertTrue(self.page()["flight"]["active"])
        self.module.store = None
        missing = self.page()["flight"]
        self.assertEqual(missing["status"], "unavailable")
        self.assertIsNone(missing["route"])

    def test_flight_journal_count_does_not_fabricate_geometry_or_next_leg(self):
        self.append(("NavRoute", {}),
                    ("FSDTarget", {"Name": "B", "SystemAddress": 2, "RemainingJumpsInRoute": 2}))
        first = self.page()["flight"]
        self.assertEqual(first["route"]["remaining_jumps"], 2)
        self.assertEqual(first["route"]["reason"], "missing_route_geometry")
        self.assertFalse(first["route"]["nodes"])
        self.append(("StartJump", {"StarSystem": "B", "SystemAddress": 2, "JumpType": "Hyperspace"}),
                    ("FSDTarget", {"Name": "C", "SystemAddress": 3, "RemainingJumpsInRoute": 1}))
        in_jump = self.page()["flight"]
        self.assertEqual(in_jump["route"]["remaining_jumps"], 2)
        self.assertIsNone(in_jump["route"]["next_system"])

    def test_flight_stale_route_keeps_evidence_without_current_jump_claim(self):
        side = self.logs / "NavRoute.json"
        stamp = (self.clock + timedelta(seconds=1)).isoformat()
        side.write_text(json.dumps({"timestamp": stamp, "event": "NavRoute",
                                    "Route": self.route_stops()}), encoding="utf-8")
        self.collector.last_sidecars = float("-inf")
        self.append(("NavRoute", {}))
        before = self.page()["flight"]
        # A partial sidecar write makes the existing plan unavailable without
        # creating a replacement observation or reattributing old coordinates.
        side.write_text('{"timestamp":', encoding="utf-8")
        self.collector.last_sidecars = float("-inf")
        self.scan()
        stale = self.page()["flight"]
        self.assertEqual(stale["route"]["status"], "stale_plan")
        self.assertIsNone(stale["route"]["remaining_jumps"])
        self.assertEqual(stale["primary"]["instrument"]["value"], "—")
        self.assertEqual(stale["route"]["source_time"], before["route"]["source_time"])
        self.assertFalse(any(n["current"] or n["next"] for n in stale["route"]["nodes"]))

    def test_flight_overview_is_bounded_and_cannot_displace_risk(self):
        from marvin.core.ipc import REPLY_LIMIT, Reply

        stops = self.route_stops(2000)
        self.append(("NavRoute", {"Route": stops}),
                    ("FSDJump", {**stops[1], "JumpDist": 4, "FuelLevel": 1}),
                    *(("MissionAccepted", {"MissionID": i, "LocalisedName": "Задание " * 40,
                                            "DestinationSystem": "Система " * 30,
                                            "Reward": 123456789}) for i in range(20)))
        result = self.page()
        route = result["flight"]["route"]
        self.assertTrue(route["truncated"])
        self.assertEqual(route["node_count"], 2000)
        self.assertLessEqual(route["returned_count"], 96)
        self.assertEqual(route["returned_count"], len(route["nodes"]))
        self.assertTrue({0, 1, 2, 1999} <= {n["index"] for n in route["nodes"]})
        self.assertTrue(any(c["category"] == "warnings" and c["level"] == 1 for c in result["cards"]))
        self.assertLess(len(Reply(version=1, id="a" * 32, result=result).model_dump_json().encode()), REPLY_LIMIT)

    def test_pirates_parallel_cargo_and_lifecycle(self):
        for mission in (7, 8):
            self.append(
                (
                    "MissionAccepted",
                    {
                        "MissionID": mission,
                        "LocalisedName": f"Patrol {mission}",
                        "KillCount": 4,
                        "TargetType": "Pirate",
                        "TargetFaction": "Raiders",
                        "DestinationSystem": "A",
                        "Reward": 500,
                    },
                )
            )
        self.append(
            (
                "Bounty",
                {"VictimFaction": "Raiders", "TotalReward": 200, "Target": "cobra"},
            )
        )
        page = self.page()
        combat = next(c for c in page["cards"] if c["category"] == "combat")
        self.assertIn("не подтверждён", combat["detail"])
        possible = [f for f in combat["facts"] if f["label"].startswith("Patrol")]
        self.assertEqual({f["label"] for f in possible}, {"Patrol 7", "Patrol 8"})
        self.assertTrue(
            all("Raiders" in f["value"] and "4" in f["value"] for f in possible)
        )
        for mission in page["dashboard"]["missions"]:
            self.assertIsNone(mission["current"])
            self.assertEqual(mission["total"], 4)
        self.append(
            ("MissionAccepted", {"MissionID": 9, "LocalisedName": "Delivery"}),
            (
                "CargoDepot",
                {"MissionID": 9, "ItemsDelivered": 1, "TotalItemsToDeliver": 3},
            ),
            (
                "CargoDepot",
                {"MissionID": 9, "ItemsDelivered": 3, "TotalItemsToDeliver": 3},
            ),
            (
                "Missions",
                {
                    "Active": [{"MissionID": 7}, {"MissionID": 8}],
                    "Complete": [{"MissionID": 9}],
                    "Failed": [],
                },
            ),
        )
        cards = self.page()["cards"]
        self.assertTrue(any(c["detail"] == "Готова к сдаче" for c in cards))
        delivery = next(c for c in cards if "Цель поставки" in c["detail"])
        self.assertIn(
            {"label": "Зачтено / цель", "value": "1 → 3 / 3"}, delivery["facts"]
        )
        self.assertEqual(delivery["title"], "Delivery")
        self.append(
            ("MissionCompleted", {"MissionID": 9, "Reward": 900}),
            ("MissionAbandoned", {"MissionID": 7}),
            ("MissionFailed", {"MissionID": 8}),
        )
        end = self.page()
        self.assertFalse(end["dashboard"]["missions"])
        self.assertEqual({c["category"] for c in end["cards"]}, {"missions"})
        self.assertEqual(len(end["cards"]), 3)

    def test_replot_jump_clear_deviation_arrival_and_fuel(self):
        stops = [
            {"StarSystem": name, "SystemAddress": i, "StarPos": pos}
            for i, (name, pos) in enumerate(
                [("A", [0, 0, 0]), ("B", [3, 0, 0]), ("C", [3, 4, 0])], 1
            )
        ]

        def jump(idx, dist, fuel):
            return ("FSDJump", stops[idx] | {"JumpDist": dist, "FuelLevel": fuel})

        self.append(("NavRoute", {"Route": stops}), jump(1, 3, 1.9))
        first = self.page()
        card = next(
            c
            for c in first["cards"]
            if c["source"]["event"] == "FSDJump" and c["category"] == "navigation"
        )
        self.assertEqual((card["current"], card["total"]), (1, 2))
        self.assertIn(
            {"label": "По маршруту осталось", "value": "4 св. л."}, card["facts"]
        )
        self.assertIn({"label": "Длина плана", "value": "7 св. л."}, card["facts"])
        self.assertEqual(
            len([c for c in first["cards"] if c["category"] == "warnings"]), 1
        )
        self.append(
            ("SupercruiseEntry", {}),
            ("NavRoute", {"Route": stops[1:]}),
            jump(2, 4, 1.5),
        )
        second = self.page()
        self.assertFalse(any(c["category"] == "warnings" for c in second["cards"]))
        arrival = next(c for c in second["cards"] if c["source"]["event"] == "FSDJump")
        self.assertEqual(arrival["title"], "Конечная точка достигнута")
        self.assertEqual(arrival["detail"], "C")
        self.assertEqual((arrival["current"], arrival["total"]), (1, 1))
        self.append(("NavRouteClear", {}), jump(0, 5, 4))
        cleared = self.page()
        self.assertFalse(cleared["dashboard"]["route"])
        self.assertEqual(
            sum(c["title"] == "Маршрут отменён" for c in cleared["cards"]), 0
        )
        self.assertIsNone(
            next(c for c in cleared["cards"] if c["source"]["event"] == "FSDJump")[
                "current"
            ]
        )
        self.append(("NavRoute", {"Route": stops}), jump(2, 5, 1.8))
        off = self.page()
        self.assertFalse(off["dashboard"]["route"])
        self.assertTrue(any("Отклонение" in c["detail"] for c in off["cards"]))
        self.assertTrue(any(c["category"] == "warnings" for c in off["cards"]))

    def test_journal_only_final_target_survives_clear_and_replay(self):
        def stop(i):
            return {"Name": chr(64 + i), "StarSystem": chr(64 + i), "SystemAddress": i}
        self.append(("NavRoute", {}), ("FSDTarget", stop(2) | {"RemainingJumpsInRoute": 2}),
                    ("StartJump", stop(2) | {"JumpType": "Hyperspace"}),
                    ("FSDTarget", stop(3) | {"RemainingJumpsInRoute": 1}),
                    ("FSDJump", stop(2) | {"JumpDist": 4}))
        self.page()
        self.append(("StartJump", stop(3) | {"JumpType": "Hyperspace"}), ("NavRouteClear", {}))
        pending = self.page()
        self.assertFalse(any(c["category"] == "navigation" for c in pending["cards"]))
        self.append(("FSDJump", stop(3) | {"JumpDist": 7, "FuelLevel": 10}),
                    ("NavRouteClear", {}), ("FSDJump", stop(3)))
        result = self.page()
        arrivals = [c for c in result["cards"] if c["category"] == "navigation"]
        self.assertEqual(len(arrivals), 1)
        card = arrivals[0]
        self.assertEqual((card["title"], card["detail"], card["current"], card["total"]),
                         ("Конечная точка достигнута", "C", 2, 2))
        self.assertEqual(card["instrument"]["tone"], "success")
        self.assertIn({"label":"Пройдено","value":"11 св. л."}, card["facts"])
        self.assertEqual(result["dashboard"]["route"]["instrument"]["tone"], "success")
        self.assertFalse(self.page()["cards"])

    def test_interrupted_leg_manual_clear_and_replot(self):
        stops = [{"StarSystem":"A","SystemAddress":1},{"StarSystem":"B","SystemAddress":2}]
        plot = ("NavRoute", {"Route": stops})
        self.append(plot, ("NavRouteClear", {}), plot)
        self.assertFalse(any(c["title"] == "Маршрут отменён" for c in self.page()["cards"]))
        self.append(("NavRouteClear", {}), ("Docked", stops[0]))
        self.assertEqual(sum(c["title"] == "Маршрут отменён" for c in self.page()["cards"]), 1)
        self.append(plot, ("StartJump", stops[1] | {"JumpType": "Hyperspace"}),
                    ("NavRouteClear", {}), ("SupercruiseEntry", {}))
        cards = self.page()["cards"]
        self.assertTrue(any(c["title"] == "Прыжок прерван" for c in cards))
        self.assertFalse(any(c["title"] == "Конечная точка достигнута" for c in cards))

    def test_cold_restart_replay_late_import_and_scope(self):
        self.assertFalse(self.initial["cards"])
        self.append(("MissionAccepted", {"MissionID": 1, "KillCount": 5}))
        page = self.page()
        self.assertTrue(page["cards"][0]["source"]["prefix_hash"])
        self.assertEqual(
            page["cards"][0]["observed_at"], page["cards"][0]["source"]["observed_at"]
        )
        self.assertFalse(self.page()["cards"])
        self.assertFalse(self.page(after=-1, context="")["cards"])
        rebuild(self.store)
        self.assertFalse(self.page(after=self.initial["revision"])["cards"])
        (self.logs / "Journal.old.log").write_text(
            journal(LOGIN + [("Bounty", {"TotalReward": 60})], -86400), encoding="utf8"
        )
        self.scan()
        self.assertFalse(self.page()["cards"])
        self.append(
            ("NewCommander", {"FID": "F-NEW", "Name": "Other"}),
            (
                "LoadGame",
                {"FID": "F-NEW", "Commander": "Other", "ShipID": 17, "Ship": "adder"},
            ),
        )
        other = self.page()
        self.assertTrue(other["reset"])
        self.assertFalse(other["dashboard"]["missions"])
        self.assertFalse(other["dashboard"]["history"])
        self.module.state = "stopped"
        self.assertFalse(self.page()["dashboard"]["fresh"])

    def test_other_projected_observations_and_handover(self):
        self.append(
            ("Materials", {"Raw": [], "Encoded": [], "Manufactured": []}),
            ("MaterialCollected", {"Name": "iron", "Count": 2}),
            (
                "Docked",
                {
                    "StationName": "Galileo",
                    "MarketID": 27,
                    "StarSystem": "A",
                    "SystemAddress": 1,
                },
            ),
            (
                "MissionCompleted",
                {"MissionID": 11, "LocalisedName": "Transit", "Reward": 220},
            ),
            (
                "ScanOrganic",
                {
                    "ScanType": "Analyse",
                    "Species": "Aleoida",
                    "Body": 1,
                    "SystemAddress": 1,
                },
            ),
            ("CodexEntry", {"Name": "Aleoida", "EntryID": 3}),
            ("Promotion", {"Explore": 3}),
            ("Shutdown", {}),
        )
        page = self.page()
        self.assertTrue(
            {"inventory", "station", "missions", "exploration", "commander"}
            <= {c["category"] for c in page["cards"]}
        )
        card = next(c for c in page["cards"] if c["category"] == "missions")
        self.assertIn({"label": "Сдача", "value": "Galileo"}, card["facts"])
        summary = next(c for c in page["cards"] if c["title"] == "Сеанс завершён")
        self.assertIn(
            {"label": "По известным операциям", "value": "220 CR"},
            summary["instrument"]["readings"],
        )
        self.assertFalse(page["dashboard"]["fresh"])

    def test_session_without_known_transactions_omits_credit_total(self):
        self.append(("Shutdown", {}))
        summary = self.page()["cards"][0]
        self.assertEqual(summary["instrument"]["readings"], [])
        self.assertEqual(summary["instrument"]["value"], "0")

    def test_single_candidate_id_is_not_a_count_and_rank_is_named(self):
        self.append(
            (
                "MissionAccepted",
                {
                    "MissionID": 71,
                    "LocalisedName": "Патруль в системе Sol",
                    "KillCount": 8,
                    "TargetFaction": "Raiders",
                },
            ),
            ("Bounty", {"VictimFaction": "Raiders", "TotalReward": 125400}),
            ("Promotion", {"Explore": 6}),
        )
        page = self.page()
        bounty = next(c for c in page["cards"] if c["category"] == "combat")
        self.assertIn(
            {
                "label": "Патруль в системе Sol",
                "value": "Уничтожить цели · 8 · Raiders",
            },
            bounty["facts"],
        )
        self.assertNotIn("71", json.dumps(bounty["instrument"], ensure_ascii=False))
        rank = next(c for c in page["cards"] if c["source"]["event"] == "Promotion")
        self.assertEqual(rank["instrument"]["value"], "Скиталец")
        self.append(("Promotion", {"Explore": 512}))
        self.assertEqual(
            self.page()["cards"][0]["instrument"]["value"], "Название пока неизвестно"
        )

    def test_many_candidate_names_fit_ipc_and_remain_in_history(self):
        from marvin.core.ipc import REPLY_LIMIT, Reply

        names = ["Патруль " + "дальнего сектора " * 4 + str(i) for i in range(20)]
        self.append(
            *[
                (
                    "MissionAccepted",
                    {
                        "MissionID": i + 1,
                        "LocalisedName": title,
                        "KillCount": 8,
                        "TargetFaction": "Raiders",
                        "TargetType": "Pirate",
                    },
                )
                for i, title in enumerate(names)
            ]
        )
        self.page()
        self.append(
            *[
                ("Bounty", {"VictimFaction": "Raiders", "TotalReward": 1250})
                for _ in range(18)
            ]
        )
        page = self.page()

        def verify(payload):
            packet = Reply(version=1, id="0" * 32, result=payload)
            self.assertLess(len(packet.model_dump_json().encode()), REPLY_LIMIT)

        verify(page)
        self.assertIn("ещё в хронологии", page["cards"][0]["instrument"]["state"])
        ids = set()
        while True:
            history = page["dashboard"]
            for row in history["history"]:
                if row["category"] == "combat":
                    self.assertTrue(set(names) <= {f["label"] for f in row["facts"]})
                    ids.add(row["id"])
            if not history["more_history"]:
                break
            page = self.page(history_offset=history["next_history"])
            verify(page)
        self.assertEqual(len(ids), 18)

    def test_unknown_game_tokens_and_ids_stay_out_of_player_fields(self):
        self.append(
            (
                "MissionAccepted",
                {
                    "MissionID": 997117,
                    "Name": "$Mission_Unknown_Internal;",
                    "KillCount": 3,
                    "TargetType": "$unknown_enum;",
                    "Target": "$target_internal;",
                    "DestinationStation": 91000,
                },
            ),
            ("MaterialCollected", {"Name": "future_material_enum", "Count": 1}),
            ("CodexEntry", {"Name": "$Codex_Entry_Internal;", "EntryID": 999179}),
            (
                "ScanOrganic",
                {
                    "Species": "$future_species;",
                    "ScanType": "PrivateEnum",
                    "Body": 1,
                    "SystemAddress": 1,
                },
            ),
        )
        page = self.page()
        self.assertEqual(page["dashboard"]["commander"], "Pilot")
        self.assertEqual(page["dashboard"]["missions"][0]["instrument"]["value"], "?")
        for card in page["cards"]:
            visible = json.dumps(
                [card[k] for k in ("title", "detail", "facts", "instrument")],
                ensure_ascii=False,
            )
            for internal in [
                "997117",
                "91000",
                "999179",
                "$",
                "future_material_enum",
                "PrivateEnum",
                "target_internal",
            ]:
                self.assertNotIn(internal, visible)

    def test_published_deadline_crossing_is_separate_from_failure(self):
        expiry = (self.clock + timedelta(seconds=5)).isoformat()
        self.append(("MissionAccepted", {"MissionID": 10, "Expiry": expiry}))
        p = self.page()
        self.clock += timedelta(seconds=5)
        due = self.page(checked_ms=p["checked_ms"])
        self.assertIn("исход миссии пока неизвестен", due["cards"][0]["detail"])
        self.assertEqual(due["cards"][0]["effective_at"], expiry)
        self.assertEqual(len(due["dashboard"]["missions"]), 1)
        self.assertFalse(self.page(checked_ms=due["checked_ms"])["cards"])
        self.assertFalse(self.page(after=-1, context="")["cards"])

    def test_stale_sidecar_and_ship_or_carrier_movement(self):
        stops = [
            {"StarSystem": "A", "SystemAddress": 1},
            {"StarSystem": "B", "SystemAddress": 2},
        ]
        stamp = (self.clock + timedelta(seconds=1)).isoformat()
        side = self.logs / "NavRoute.json"
        side.write_text(
            json.dumps({"timestamp": stamp, "event": "NavRoute", "Route": stops}),
            encoding="utf-8",
        )
        self.collector.last_sidecars = float("-inf")
        self.append(("NavRoute", {}))
        self.assertEqual(self.page()["dashboard"]["route"]["total"], 1)
        side.write_text(
            json.dumps(
                {"timestamp": self.clock.isoformat(), "event": "NavRoute", "Route": []}
            ),
            encoding="utf-8",
        )
        self.collector.last_sidecars = float("-inf")
        self.scan()
        self.assertIsNone(self.page()["dashboard"]["route"]["total"])
        self.append(
            ("NavRoute", {"Route": stops}), ("Loadout", {"ShipID": 99, "Ship": "adder"})
        )
        self.assertFalse(self.page()["dashboard"]["route"])
        self.append(
            ("NavRoute", {"Route": stops}), ("CarrierJump", dict(stops[1], Docked=True))
        )
        relocated = self.page()
        self.assertFalse(relocated["dashboard"]["route"])
        self.assertFalse(
            any(c["source"]["event"] == "FSDJump" for c in relocated["cards"])
        )

    def test_hull_latch_and_stale_delivery(self):
        self.append(
            *[
                ("HullDamage", {"Health": fraction, "PlayerPilot": True})
                for fraction in (0.3, 0.35, 0.42, 0.39, 0.5, 0.38)
            ]
        )
        alerts = [x for x in self.page()["cards"] if x["category"] == "warnings"]
        self.assertEqual(len(alerts), 2)
        self.assertNotEqual(alerts[0]["id"], alerts[1]["id"])
        old = self.cmd.model_copy(update={"after": self.initial["revision"]})
        self.assertFalse(
            self.tracker.read(old, datetime.now(UTC) + timedelta(minutes=1))["cards"]
        )
        self.assertFalse(self.page(after=-1)["cards"])


class Queue(unittest.TestCase):
    def test_priorities_aggregation_quiet_categories_and_expiry(self):
        panel = Mock(prefs=Preferences())
        view = Gameplay(panel)
        stamp = datetime.now(UTC).isoformat()

        def item(i, cat):
            return {
                "id": str(i),
                "title": cat,
                "category": cat,
                "session": "s",
                "priority": 3 if cat == "warnings" else 1,
                "revision": i,
                "source": {"source_time": stamp},
            }

        view.enqueue([item(1, "combat"), item(2, "combat"), item(3, "warnings")])
        self.assertEqual([x["category"] for x in view.pending], ["warnings", "combat"])
        self.assertEqual(view.pending[1]["grouped"], 2)
        panel.prefs = Preferences(gameplayQuiet=True)
        view.clear()
        view.enqueue([item(4, "combat")])
        self.assertFalse(view.pending)
        panel.prefs = Preferences(gameplayCategories=["missions"])
        view.enqueue(
            [
                item(5, "combat"),
                item(6, "missions")
                | {"source": {"source_time": "2020-01-01T00:00:00Z"}},
            ]
        )
        self.assertFalse(view.pending)
