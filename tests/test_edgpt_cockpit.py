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
