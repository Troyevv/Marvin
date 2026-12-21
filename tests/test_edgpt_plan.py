"""EDGPT plans. The Windows job owns these scenarios and the native IPC replay."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from test_edgpt_cockpit import FlightFixture
from test_game_projections import LOGIN

from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import advance, rebuild


class Plan(FlightFixture):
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
        self.assertEqual(state.view(now=now + 1)["primary"]["instrument"]["value"], "14:59")
        self.assertFalse(self.page()["cards"])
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
            # A real v10 history has multiple "active" editions and no head flags.
            step = dict(key="42", kind="courier", target=dict(system="Sol", station="Galileo"))
            for revision in (1, 2):
                content = dict(plan_id="courier", status="active", revision=revision, steps=[step],
                               action="start" if revision == 1 else "revise", constraints={"pinned":"42"})
                prior.run(lambda db: db.execute("INSERT INTO activity_plans VALUES(?,?,?,?,?)",
                           ("pilot", revision, str(revision), "digest", json.dumps(content))))
            seq = prior.db.execute("SELECT max(seq) FROM observations").fetchone()[0]
        finally:
            prior.close()
        backup = path / "backups" / ("before-v" + str(len(migrations) - 1)) / "edgpt.sqlite"
        migrated = Store(path, "edgpt")
        try:
            self.assertTrue(backup.is_file())
            migrated.restore(backup)
            self.assertEqual(migrated.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            rows = migrated.db.execute("SELECT revision,request,digest,head,content FROM activity_plans ORDER BY revision").fetchall()
            self.assertEqual([tuple(row[:4]) for row in rows], [(1, "1", "digest", 0), (2, "2", "digest", 1)])
            self.assertEqual(json.loads(rows[1][4]), content)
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
        self.assertEqual(card["instrument"]["value"], "09:58")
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

    def test_redirect_while_docked_at_old_then_new_port(self):
        self.append(self.dock("B", 2, 8), self.dock(), self.delivery(1))
        self.plan("apply", **self.draft("1"))
        self.page()
        change = ("MissionRedirected", dict(MissionID=1, NewDestinationSystem="B", NewDestinationStation="Galileo"))
        self.append(change, change)
        card, = self.page()["cards"]
        self.assertTrue(card["plan_key"])
        self.assertIn("перед вылетом", card["instrument"]["state"])
        self.assertEqual([x["value"] for x in card["instrument"]["readings"]], ["A", "Galileo"])
        self.assertEqual(card["instrument"]["value"], "B")
        self.assertFalse(self.page()["cards"])
        self.append(self.dock("B", 2, 8))
        self.assertFalse(self.page()["flight"].get("plan_key"))
        self.append(change, change)
        reply = self.page()
        self.assertFalse(reply["flight"].get("plan_key"))
        self.assertFalse(reply["cards"])
        self.assertEqual(self.plan()["current"]["status"], "blocked")
        self.plan("apply", **self.draft("1", operation="revise"))
        self.assertEqual(self.page()["flight"]["plan_group"], "2/8")

    def test_route_change_rechecks_focus_without_replacing_accepted_order(self):
        from marvin.edgpt import plan_live

        self.append(self.dock("C", 3, 9), self.dock("B", 2, 8), self.dock(),
                    self.delivery(1, "C"), self.delivery(2, "B"))
        self.plan("apply", **self.draft("1", "2"))
        self.page()
        stops = self.route_stops(4)
        with patch.object(plan_live, "focus", wraps=plan_live.focus) as focus:
            for event, expected in [
                (("NavRoute", {"Route": stops}), "По маршруту"),
                (("NavRoute", {"Route": stops[:2] + stops[3:]}), "Вне текущего маршрута"),
                (("NavRouteClear", {}), "Сверьте маршрут"),
            ]:
                focus.reset_mock()
                self.append(event)
                self.assertEqual(self.page()["flight"]["plan_group"], "3/9")
                self.page()
                focus.assert_called_once()
                self.assertEqual(self.plan()["current"]["reason"], expected)

    def test_urgent_deadline_beats_route_and_batch(self):
        soon = (self.clock + timedelta(minutes=2)).isoformat()
        later = (self.clock + timedelta(minutes=12)).isoformat()
        self.append(self.dock("C", 3, 9), self.dock("B", 2, 8), self.dock(),
                    self.delivery(1, "B", Expiry=later, Reward=True), self.delivery(2, "B", Reward=-1),
                    self.delivery(3, "C", Expiry=soon, Reward=0), ("NavRoute", {"Route": self.route_stops(2)}))
        rows = self.plan("preview", context=self.plan()["context"], selection=["1", "2", "3"])["rows"]
        self.assertEqual([r["key"] for r in rows], ["3", "1", "2"])
        self.assertEqual([r["target"]["reward"] for r in rows], [0, None, None])
        self.assertIn("15 мин", rows[0]["target"]["basis"])
        self.assertIn("×2", rows[1]["target"]["basis"])

    def test_role_change_disarms_confirmation_and_other_pilot_has_no_plan(self):
        self.append(self.dock(), self.delivery(1))
        self.plan("apply", **self.draft("1"))
        proof = self.draft(operation="pause")
        self.append(("Embark", dict(Taxi=True)))
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.plan("apply", **proof)
        self.append(("Shutdown", {}))
        self.file = self.logs / "Journal.02.log"
        self.append(LOGIN[0], ("Commander", dict(FID="F-OTHER", Name="Pilot")),
                    ("LoadGame", dict(FID="F-OTHER", Commander="Pilot", Ship="python", ShipID=42)))
        self.assertEqual(self.plan()["status"], "empty")
        self.assertFalse(self.plan()["history"])


    def change(self, operation, **fields):
        state = self.plan()
        args = dict(operation=operation, context=state["context"], revision=state["revision"], **fields)
        check = self.plan("preview", **args)
        return self.plan("apply", **args, key=check["key"], digest=check["digest"])

    def test_multiple_pauses_obstacle_and_single_active_head(self):
        self.append(self.dock(), self.delivery(1), self.delivery(2))
        self.change("start", selection=["1"])
        first = self.plan()["plan_id"]
        self.change("block", obstacle="service")
        self.assertEqual(self.page()["flight"]["assistant"]["detail"], "Услуга недоступна")
        self.change("pause")
        self.change("start", selection=["2"])
        second = self.plan()["plan_id"]
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.change("resume", plan_id=first)
        self.change("pause")
        self.assertEqual([p["id"] for p in self.plan()["paused"]], [second, first])
        self.change("resume", plan_id=first)
        self.assertEqual(self.plan()["current"]["obstacle"], "Услуга недоступна")
        self.change("unblock")
        self.assertNotIn("obstacle", self.plan()["current"])
        self.append(("MissionCompleted", {"MissionID": 1}))
        self.assertEqual(self.plan()["status"], "completed")
        self.change("resume", plan_id=second)
        self.assertEqual(self.plan()["current"]["key"], "2")
        self.assertFalse(self.plan()["paused"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM activity_plans WHERE head=1").fetchone()[0], 1)

    def test_cockpit_plan_uses_live_prerequisites_without_delivery_credit(self):
        from marvin.ui.flight_state import FlightState

        self.append(self.dock("B", 2, 8), self.dock(), self.delivery(1, "B"))
        self.change("start", selection=["1"])
        hud = FlightState()
        def action():
            flight = self.page()["flight"]
            hud.accept(flight, now=self.clock.timestamp(), reset=True)
            card = hud.view(self.clock.timestamp())["primary"]
            self.assertEqual(card["completed"], 0)
            return card["title"]

        self.assertEqual(action(), "Постройте маршрут")
        self.append(("NavRoute", {"Route": self.route_stops(2)}))
        self.assertEqual(action(), "Следуйте по маршруту")
        self.append(("NavRouteClear", {}), ("FSDJump", dict(StarSystem="B", SystemAddress=2)))
        self.assertEqual(action(), "Пристыкуйтесь в целевом порту")
        self.append(self.dock("B", 2, 8))
        self.assertEqual(action(), "Сдайте задание")
        self.module.available = False
        hud.accept(self.page()["flight"])
        self.assertIsNone(hud.view()["primary"])
        self.module.available = True
        self.append(("Embark", dict(Taxi=True)))
        self.assertIsNone(self.page()["flight"]["assistant"])
        self.assertEqual(self.plan()["current"]["status"], "check")

    def test_risk_preempts_plan_and_returns_only_latest_action(self):
        from marvin.ui.flight_state import FlightState

        self.append(self.dock("B", 2, 8), self.dock(), self.delivery(1), self.delivery(2, "B"))
        self.change("start", selection=["1", "2"])
        hud = FlightState()
        flight = self.page()["flight"]
        now = self.clock.timestamp()
        hud.accept(flight, now=now)
        self.assertEqual(hud.view(now)["primary"]["title"], "Сдайте задание")
        risk = dict(category="warnings", semantic_key="risk", level=0, live=True,
                    scope=flight["scope"], session=flight["session"], effective_at=self.clock.isoformat())
        hud.admit([risk, risk], duration=3, now=now)
        self.assertEqual(hud.view(now)["primary"]["semantic_key"], "risk")
        self.append(("MissionCompleted", dict(MissionID=1)))
        hud.accept(self.page()["flight"], now=now+1)
        self.assertEqual(hud.view(now+1)["primary"]["semantic_key"], "risk")
        self.assertEqual(hud.view(now+6)["primary"]["title"], "Постройте маршрут")
        hud.disconnect()
        self.assertIsNone(hud.view(now+7)["primary"])

    def test_preview_craft_is_not_engineering_completion(self):
        from test_edgpt_engineering import EngineeringPlans, Create, catalog, scenario, targets, fsd_craft
        self.append(*scenario()[len(LOGIN):])
        service = EngineeringPlans(self.module.game)
        cmd = Create(op="create", title="Дальность прыжка", ship_id="42", catalog_version=catalog()["version"],
                     targets=targets(service)[1:], activate=True)
        ref = service.change("goal", cmd, lambda: None, lambda _: None)["plan_id"]
        self.change("start", engineering_id=ref)
        self.append(fsd_craft(5, 1.0, effect=True, preview=True))
        self.assertEqual(self.plan()["status"], "active")
        self.append(fsd_craft(5, 1.0), fsd_craft(5, 1.0, effect=True))
        self.assertEqual(self.plan()["status"], "completed")
        self.assertIsNone(self.page()["flight"]["assistant"])
        rebuild(self.store)
        self.assertEqual(self.plan()["status"], "completed")

    def test_new_criterion_rejects_late_receipt_and_relogin_needs_current_status(self):
        self.append(self.dock(), self.delivery(1), self.delivery(2))
        self.change("start", selection=["1"])
        old = self.clock.isoformat()
        self.append(("RefuelAll", {"Amount": 1}))
        self.change("revise", selection=["1", "2"])
        self.append(("MissionCompleted", {"MissionID": 2, "timestamp": old}))
        self.assertNotEqual(self.plan()["rows"][1]["status"], "done")
        self.append(("Shutdown", {}))
        self.file = self.logs / "Journal.02.log"
        self.append(LOGIN[0], ("Commander", dict(FID="F-TEST", Name="Pilot")), LOGIN[2], self.dock())
        self.assertEqual(self.plan()["current"]["status"], "check")
        self.assertFalse(self.plan()["options"])
        self.append(("Missions", {"Active": [{"MissionID": 1}]}))
        self.assertEqual(self.plan()["current"]["instruction"], "Сдайте задание")

    def test_engineering_link_rechecks_stock_ship_and_existing_reserve(self):
        from test_edgpt_engineering import EngineeringPlans, Create, catalog, scenario, targets
        self.append(*scenario()[len(LOGIN):])
        service = EngineeringPlans(self.module.game)
        cmd = Create(op="create", title="Перехватчик", ship_id="42", catalog_version=catalog()["version"],
                     targets=targets(service), activate=True, select_for_guidance=True, expected_focus_revision=0)
        ref = service.change("goal", cmd, lambda: None, lambda _: None)["plan_id"]
        self.assertEqual(self.plan()["engineering"][0]["id"], ref)
        self.change("start", engineering_id=ref)
        state = self.plan()
        self.assertEqual(state["current"]["kind"], "acquire_materials")
        self.assertEqual(sum(m["deficit"] for m in state["materials"]), 4)
        self.assertEqual(self.page()["flight"]["assistant"]["title"], "Соберите материалы")
        self.change("pause")
        self.assertTrue(service.detail(ref)["plan"]["reserve_held"])
        self.append(*[("MaterialCollected", dict(Name=name, Count=2, Category="Manufactured"))
                      for name in ("configurablecomponents", "pharmaceuticalisolators")])
        self.change("resume")
        self.assertEqual(self.plan()["current"]["kind"], "engineer_module")
        self.assertEqual(self.page()["flight"]["assistant"]["completed"], 1)
        self.append(("Loadout", dict(Ship="python", ShipID=43, Modules=[])))
        self.assertEqual(self.plan()["current"]["status"], "check")
        self.assertTrue(self.page()["flight"]["assistant"]["attention"])


class Expedition(FlightFixture):
    def setUp(self):
        from marvin.edgpt.descriptor import SCHEMA
        super().setUp(schemas={"edgpt": (SCHEMA[0], SCHEMA[1][:10])})

    def test_v10_open_expedition_continues_without_a_plan(self):
        from marvin.edgpt.galaxy import GalaxySearch
        from marvin.edgpt.live import Cockpit
        from test_edgpt_science import SYSTEM, example
        from test_edgpt_stations import ipc
        from test_edgpt_surface import event, fix

        def trip(action="expedition", **fields):
            cmd = ipc(action, pilot=self.page()["flight"]["context"], **fields)
            with patch("marvin.edgpt.knowledge.now", return_value=self.clock.isoformat()):
                return GalaxySearch(self.module).expedition(cmd)

        def archive():
            return [self.store.db.execute(query).fetchall() for query in (
                "SELECT seq, raw FROM observations ORDER BY seq",
                "SELECT id, offset, events FROM generations ORDER BY id",
                "SELECT * FROM replay_cursors ORDER BY consumer, version",
                "SELECT revision FROM projection_control",
                "SELECT * FROM knowledge_expeditions ORDER BY id")]

        def reopen():
            self.collector.close()
            self.store.close()
            self.store = self.module.store = Store(self.logs.parent, "edgpt")
            self.addCleanup(self.store.close)
            self.module.game = GameData(self.store)
            self.collector = Collector(self.store, self.logs)
            self.tracker = Cockpit(self.module)
            self.scan()
            reply = self.page(after=-1, context="")
            self.assertFalse(reply["cards"])
            self.assertIsNone(reply["flight"].get("assistant"))
            self.assertEqual(self.plan()["status"], "empty")
            return reply["flight"]

        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], 10)
        key = trip("begin_expedition", trip_name="Дальний путь")["entry"]
        route = self.route_stops()
        route[0]["StarSystem"] = SYSTEM
        self.append(*example(), ("NavRoute", {"Route": route}))
        fix(self, 0, "Log")
        fix(self, 600, "Sample")
        fix(self, 700)
        before = self.page()["flight"]
        self.assertEqual(before["route"]["remaining_jumps"], 7)
        self.assertEqual(before["exobiology"]["count"], 2)
        original = archive()

        flight = reopen()
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], 11)
        self.assertEqual(archive(), original)
        self.assertEqual(flight["route"], before["route"])
        self.assertEqual(trip()["summary"]["resume"]["progress"], 2)
        self.module.state = "stopped"
        stopped = self.page()["flight"]
        self.assertFalse(stopped["active"])
        self.assertIsNone(stopped["primary"])
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            self.plan()
        self.module.state = "running"
        fix(self, 1101)
        self.assertTrue(self.page()["flight"]["exobiology"]["ready"])
        self.append(event("Analyse"), event("Analyse"))
        self.assertIsNone(self.page()["flight"].get("exobiology"))
        self.assertEqual(trip()["summary"]["aboard"], 1)

        self.append(("Loadout", dict(Ship="asp", ShipID=43, Modules=[])))
        self.assertFalse(self.page()["dashboard"]["route"])
        self.append(("NavRoute", {"Route": route}), ("FSDJump", route[1]))
        self.assertEqual(reopen()["route"]["remaining_jumps"], 6)
        summary = trip()["summary"]
        self.assertEqual((summary["active"], summary["aboard"]), (key, 1))
        self.assertFalse(self.store.db.execute("SELECT 1 FROM activity_plans").fetchone())


class PlanTransport(unittest.TestCase):
    def test_command_guidance_and_hud_over_runtime_ipc(self):
        script = Path(__file__).with_name("test_flight_host.py").resolve()
        native = os.name == "nt" and os.getenv("GITHUB_ACTIONS")
        for theme in ("marvin", "covas"):
            with self.subTest(theme=theme), tempfile.TemporaryDirectory() as temp:
                output = Path(os.getenv("MARVIN_TEST_CAPTURE_CONNECTION") or temp) / "edgpt-plan"
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", str(script), "plan", theme, temp],
                    env=os.environ | {
                        "PYTHONPATH": str(script.parents[1] / "src"),
                        "QT_QPA_PLATFORM": "windows" if native else "offscreen",
                        "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1",
                        "MARVIN_PLAN_EVIDENCE": str(output),
                    }, capture_output=True, encoding="utf-8", timeout=40,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue((output / theme / "replay.json").is_file())
                self.assertEqual(len(list((output / theme).glob("*.png"))), 13)
