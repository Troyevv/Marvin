"""Synthetic journal fragments, shaped from Frontier v38 and EDCD/EDDI published examples."""

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pysqlite3

from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import VERSION, advance, rebuild

BIG = 18446744073709551615
EPOCH = datetime(2026, 8, 5, tzinfo=UTC)


def journal(events, start=0):
    lines = []
    for n, (kind, fields) in enumerate(events, start):
        stamp = (EPOCH + timedelta(seconds=n)).isoformat().replace("+00:00", "Z")
        lines.append(json.dumps({"timestamp": stamp, "event": kind, **fields}) + "\n")
    return "".join(lines)


HEADER = ("Fileheader", {"gameversion": "4.4.0.3", "build": "r330683/r0", "part": 1})
LOGIN = [
    HEADER,
    ("NewCommander", {"FID": "F-TEST", "Name": "Pilot"}),
    (
        "LoadGame",
        {
            "FID": "F-TEST",
            "Commander": "Pilot",
            "Ship": "python",
            "ShipID": 42,
            "Credits": 10000,
        },
    ),
]


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path, "edgpt")
        self.addCleanup(self.store.close)
        self.logs = self.path / "logs"
        self.logs.mkdir()
        self.collector = Collector(self.store, self.logs)
        self.game = GameData(self.store)

    def scan(self):
        while self.collector.tick(0):
            pass
        while self.store.run(advance):
            pass

    def ingest(self, events, name="one", start=0):
        (self.logs / f"Journal.{name}.log").write_text(
            journal(events, start), encoding="utf8"
        )
        self.scan()
        return self.game.scopes()["sessions"][0]["scope"]

    def state(self, section):
        return self.game.state(self.scope, section)

    def items(self, section, kind):
        return [i for i in self.state(section)["items"] if i["kind"] == kind]

    def test_mission_battle_redemption_repair_exit(self):
        self.scope = self.ingest(
            LOGIN
            + [
                ("Rank", {"Combat": 3}),
                ("Reputation", {"Federation": 2.5}),
                ("Statistics", {"Mining": {"Mining_Profits": 90}}),
                (
                    "MissionAccepted",
                    {"MissionID": BIG, "Name": "Patrol", "PassengerCount": 2},
                ),
                (
                    "Passengers",
                    {"Manifest": [{"MissionID": BIG, "Count": 2, "VIP": True}]},
                ),
                ("Bounty", {"TotalReward": 150, "Target": "pirate"}),
                ("ShieldState", {"ShieldsUp": False}),
                ("HullDamage", {"Health": 0.79, "PlayerPilot": True}),
                ("MissionCompleted", {"MissionID": BIG, "Reward": 500}),
                ("RedeemVoucher", {"Type": "bounty", "Amount": 150}),
                ("RepairAll", {"Cost": 50}),
                ("Shutdown", {}),
            ]
        )
        self.assertEqual(self.items("commander", "balance")[0]["value"], 10600)
        self.assertEqual(
            self.items("missions", "missions")[0]["value"]["status"], "completed"
        )
        self.assertEqual(
            self.items("missions", "passengers")[0]["value"]["manifest"][0][
                "MissionID"
            ],
            str(BIG),
        )
        self.assertEqual(len(self.items("combat", "damage_observations")), 2)
        self.assertEqual(
            self.items("commander", "statistics")[0]["value"]["Mining_Profits"], 90
        )
        self.assertEqual(self.state("ships")["quality"], "last_known")
        session = self.state("commander")["session"]
        result = self.game.session_summary(self.scope, session)
        self.assertEqual(
            (
                result["known_net_credits"],
                result["known_transactions"],
                result["session_status"],
            ),
            (600, 3, "closed"),
        )
        self.assertEqual(
            len(
                self.game.history(self.scope, section="finance", limit=2, offset=2)[
                    "history"
                ]
            ),
            2,
        )
        period = self.game.period_summary(
            self.scope, EPOCH.isoformat(), (EPOCH + timedelta(minutes=5)).isoformat()
        )
        self.assertEqual(
            (period["known_net_credits"], period["sessions_with_changes"]),
            (600, [session]),
        )
        feed = self.game.significant_events(limit=2)
        next_feed = self.game.significant_events(feed["next_revision"])
        self.assertTrue(
            {x["id"] for x in feed["events"]}.isdisjoint(
                x["id"] for x in next_feed["events"]
            )
        )
        self.assertEqual(next_feed["events"][-1]["event"], "Shutdown")
        start, stop = self.game.session_observations()["observations"]
        self.assertEqual(
            (start["transition"], stop["transition"]), ("entered", "cleared")
        )
        self.assertEqual(start["subject_id"], stop["subject_id"])
        self.assertLess(start["position"], stop["position"])
        self.assertTrue(start["historical"])
        self.assertEqual(start["facts"], {})
        rebuild(self.store)
        self.assertEqual(
            self.game.session_observations()["observations"], [start, stop]
        )

    def test_materials_loadouts_odyssey_and_snapshots(self):
        seq = LOGIN + [("MaterialDiscarded", {"Name": "iron", "Count": 2})]
        self.scope = self.ingest(seq)
        self.assertEqual(self.items("inventory", "stock")[0]["value"], None)
        seq += [
            (
                "Materials",
                {
                    "Raw": [{"Name": "Iron", "Count": 8}],
                    "Manufactured": [],
                    "Encoded": [],
                },
            ),
            ("MaterialCollected", {"Name": "iron", "Count": 3}),
            (
                "MaterialTrade",
                {
                    "Paid": {"Material": "iron", "Quantity": 4},
                    "Received": {"Material": "carbon", "Quantity": 1},
                },
            ),
            (
                "Loadout",
                {
                    "ShipID": 42,
                    "Ship": "python",
                    "Modules": [{"Slot": "FSD", "Item": "drive", "Health": 0.8}],
                },
            ),
            (
                "EngineerProgress",
                {
                    "Engineers": [
                        {
                            "EngineerID": 12,
                            "Engineer": "Example",
                            "Progress": "Unlocked",
                            "Rank": 2,
                        }
                    ]
                },
            ),
            (
                "EngineerCraft",
                {
                    "Slot": "FSD",
                    "Module": "drive",
                    "EngineerID": 12,
                    "BlueprintID": BIG,
                    "Level": 2,
                    "Ingredients": [{"Name": "iron", "Count": 2}],
                },
            ),
            (
                "StoredShips",
                {
                    "ShipsHere": [{"ShipID": 11, "ShipType": "adder"}],
                    "ShipsRemote": [],
                    "MarketID": BIG,
                },
            ),
            (
                "StoredModules",
                {"Items": [{"StorageSlot": 5, "Name": "laser", "StarSystem": "Test"}]},
            ),
            (
                "ShipLocker",
                {
                    "Items": [{"Name": "sample", "Count": 3}],
                    "Components": [],
                    "Consumables": [],
                    "Data": [],
                },
            ),
            (
                "Backpack",
                {"Items": [], "Components": [], "Consumables": [], "Data": []},
            ),
            (
                "TransferMicroResources",
                {
                    "Transfers": [
                        {"Name": "sample", "Count": 1, "Direction": "ToBackpack"}
                    ]
                },
            ),
            ("BackpackChange", {"Added": [{"Name": "sample", "Count": 1}]}),
            (
                "SuitLoadout",
                {
                    "LoadoutID": 1,
                    "SuitID": BIG,
                    "Modules": [{"SuitModuleID": 2, "SlotName": "PrimaryWeapon1"}],
                },
            ),
            ("BuyWeapon", {"SuitModuleID": 2, "Name": "rifle", "Price": 1200}),
            ("Cargo", {"Vessel": "Ship", "Inventory": [{"Name": "gold", "Count": 9}]}),
        ]
        self.ingest(seq)
        stock = lambda: {
            (i["container"], i["item"]): i["value"]
            for i in self.items("inventory", "stock")
        }
        self.assertEqual(
            stock(),
            {
                ("materials", "iron"): 5,
                ("materials", "carbon"): 1,
                ("locker", "sample"): 2,
                ("backpack", "sample"): 1,
                ("cargo/42/Ship", "gold"): 9,
            },
        )
        self.assertEqual(
            self.items("ships", "modules")[0]["value"]["Engineering"]["BlueprintID"],
            str(BIG),
        )
        self.assertEqual(self.items("engineers", "engineers")[0]["value"]["Rank"], 2)
        self.assertEqual(self.items("fleet", "fleet")[0]["value"]["MarketID"], str(BIG))
        self.assertEqual(
            self.items("fleet", "stored_modules")[0]["value"]["StarSystem"], "Test"
        )
        self.assertEqual(
            self.items("inventory", "suit_loadouts")[0]["value"]["SuitID"], str(BIG)
        )
        self.assertEqual(
            self.items("inventory", "weapons")[0]["value"]["Name"], "rifle"
        )
        self.ingest(
            seq
            + [
                (
                    "Materials",
                    {
                        "Raw": [{"Name": "iron", "Count": 5}],
                        "Manufactured": [],
                        "Encoded": [],
                    },
                ),
                ("LaunchSRV", {}),
            ]
        )
        self.assertNotIn(("cargo/42/Ship", "gold"), stock())
        self.assertEqual(stock()[("materials", "iron")], 5)
        self.assertNotIn(("materials", "carbon"), stock())
        self.ingest(
            seq
            + [
                (
                    "Materials",
                    {
                        "Raw": [{"Name": "iron", "Count": 5}],
                        "Manufactured": [],
                        "Encoded": [],
                    },
                ),
                ("LaunchSRV", {}),
                ("DockSRV", {}),
                ("ShipyardSwap", {"ShipID": 11}),
            ]
        )
        self.assertFalse(self.items("ships", "modules"))
        self.assertFalse(self.items("missions", "passengers"))
        self.assertNotIn(("cargo/42/Ship", "gold"), stock())

    def test_stations_route_sidecar_and_stale_scopes(self):
        seq = LOGIN + [
            (
                "Docked",
                {
                    "Docked": True,
                    "StarSystem": "A",
                    "SystemAddress": 10,
                    "MarketID": BIG,
                },
            ),
            ("Market", {"MarketID": BIG}),
            ("NavRoute", {}),
            ("Cargo", {"Vessel": "Ship"}),
            ("Backpack", {}),
        ]
        for idx, fields in [
            (
                4,
                {
                    "MarketID": BIG,
                    "Items": [{"id": 20, "Name": "tea", "BuyPrice": 120}],
                },
            ),
            (
                5,
                {
                    "Route": [
                        {"StarSystem": "A", "SystemAddress": 10},
                        {"StarSystem": "B", "SystemAddress": 11},
                    ]
                },
            ),
            (6, {"Vessel": "Ship", "Inventory": [{"Name": "tea", "Count": 5}]}),
            (7, {"Items": [], "Data": [], "Consumables": [], "Components": []}),
        ]:
            name = seq[idx][0]
            (self.logs / (name + ".json")).write_text(journal([(name, fields)], idx))
        self.scope = self.ingest(seq)
        entry = self.items("economy", "services")[0]
        self.assertEqual(entry["quality"], "known")
        self.assertEqual(entry["provenance"]["filename"], "Market.json")
        self.assertEqual(self.items("inventory", "stock")[0]["value"], 5)
        (self.logs / "Market.json").unlink()
        self.scan()
        self.assertEqual(self.items("economy", "services")[0]["quality"], "last_known")
        seq += [
            ("FSDJump", {"SystemAddress": 1000, "StarSystem": "C"}),
            ("Docked", {"MarketID": 12, "StarSystem": "C"}),
        ]
        self.ingest(seq)
        self.assertFalse(
            any(i["key"] == "route" for i in self.items("navigation", "navigation"))
        )
        seq += [
            ("ClearSavedGame", {"FID": "F-TEST"}),
            ("NewCommander", {"FID": "F-TEST"}),
            ("LoadGame", {"FID": "F-TEST", "ShipID": 42}),
            ("Commander", {"FID": "OTHER"}),
        ]
        previous = self.scope
        self.scope = self.ingest(seq)
        self.assertNotEqual(previous, self.scope)
        self.assertFalse(self.items("inventory", "stock"))
        self.assertEqual(self.state("navigation")["quality"], "unknown")
        self.assertFalse(self.items("missions", "missions"))
        self.assertGreaterEqual(len(self.game.scopes()["sessions"]), 3)

    def test_exploration_carrier_power_colonisation(self):
        self.scope = self.ingest(
            LOGIN
            + [
                (
                    "Scan",
                    {
                        "SystemAddress": BIG,
                        "BodyID": 2,
                        "BodyName": "Test A",
                        "WasDiscovered": False,
                    },
                ),
                (
                    "SAAScanComplete",
                    {"SystemAddress": BIG, "BodyID": 2, "ProbesUsed": 4},
                ),
                (
                    "CodexEntry",
                    {
                        "SystemAddress": BIG,
                        "EntryID": 4,
                        "Name": "Bio",
                        "IsNewEntry": True,
                    },
                ),
                (
                    "ScanOrganic",
                    {
                        "ScanType": "Analyse",
                        "SystemAddress": BIG,
                        "Body": 2,
                        "Species": "Example",
                    },
                ),
                (
                    "SellOrganicData",
                    {"BioData": [{"Species": "Example", "Value": 100, "Bonus": 50}]},
                ),
                (
                    "CarrierStats",
                    {
                        "CarrierID": BIG,
                        "Callsign": "TST-111",
                        "FuelLevel": 100,
                        "Finance": {"CarrierBalance": 3000},
                    },
                ),
                ("CarrierDepositFuel", {"CarrierID": BIG, "Amount": 20, "Total": 120}),
                (
                    "CarrierLocation",
                    {"CarrierID": BIG, "StarSystem": "A", "SystemAddress": 10},
                ),
                ("Powerplay", {"Power": "Example", "Rank": 2, "Merits": 100}),
                ("PowerplayRank", {"Power": "Example", "Rank": 3}),
                (
                    "PowerplayMerits",
                    {"Power": "Example", "MeritsGained": 15, "TotalMerits": 115},
                ),
                (
                    "ColonisationSystemClaim",
                    {"StarSystem": "Test", "SystemAddress": BIG},
                ),
                (
                    "ColonisationConstructionDepot",
                    {
                        "MarketID": BIG,
                        "ConstructionProgress": 0.25,
                        "ConstructionComplete": False,
                        "ConstructionFailed": False,
                        "ResourcesRequired": [
                            {"Name": "tea", "RequiredAmount": 20, "ProvidedAmount": 5}
                        ],
                    },
                ),
                (
                    "ColonisationContribution",
                    {"MarketID": BIG, "Contributions": [{"Name": "tea", "Amount": 4}]},
                ),
            ]
        )
        self.assertEqual(
            self.items("exploration", "biology")[0]["value"]["ScanType"], "Analyse"
        )
        self.assertEqual(len(self.items("exploration", "surveys")), 2)
        self.assertEqual(self.items("exploration", "codex")[0]["key"], "4")
        self.assertEqual(self.items("commander", "balance")[0]["value"], 10150)
        carrier = {i["key"]: i["value"] for i in self.items("carrier", "carrier")}
        self.assertEqual(carrier["fuel"]["Total"], 120)
        self.assertEqual(carrier["location"]["StarSystem"], "A")
        power = self.items("powerplay", "powerplay")[0]["value"]
        self.assertEqual((power["Merits"], power["Rank"]), (115, 3))
        self.assertEqual(
            self.items("colonisation", "construction")[0]["value"]["resources"][0][
                "ProvidedAmount"
            ],
            5,
        )
        self.assertEqual(
            self.state("colonisation")["recent_history"][0]["details"]["contributions"][
                0
            ]["Amount"],
            4,
        )

    def test_late_import_replay_atomic_and_versioned(self):
        newer = [
            HEADER,
            ("Commander", {"FID": "F-TEST"}),
            ("LoadGame", {"FID": "F-TEST", "Credits": 100}),
            ("Repair", {"Cost": 20}),
            ("FutureObservation", {"Opaque": BIG}),
        ]
        self.scope = self.ingest(newer, "new", 100)
        self.assertEqual(self.items("commander", "balance")[0]["value"], 80)
        self.ingest(LOGIN + [("Repair", {"Cost": 5})], "old", 0)
        self.scope = next(
            i["scope"]
            for i in self.game.scopes()["sessions"]
            if i["event_count"] == 4 and i["first_seq"] == 2
        )
        before = self.state("commander")
        self.assertEqual(self.items("commander", "balance")[0]["value"], 80)
        self.assertEqual(
            len(self.game.history(self.scope, section="finance")["history"]), 4
        )
        with patch("marvin.edgpt.projections.BATCH_ROWS", 1):
            self.store.run(advance, True)
            self.assertEqual(self.state("commander")["items"], before["items"])
        rebuild(self.store)
        self.assertEqual(self.state("commander"), before)
        self.assertEqual(before["handler_version"], VERSION)
        self.store.verify()

    def test_extended_event_registry_and_current_state(self):
        from marvin.edgpt.domains import CARRIER, POWER

        rows = json.loads(
            (
                Path(__file__).parent / "fixtures/edgpt/extended-mechanics.json"
            ).read_text()
        )
        seq = [
            (row["event"], {k: v for k, v in row.items() if k != "event"})
            for row in rows
        ]
        self.scope = self.ingest(
            LOGIN + seq + [("UncataloguedGameEvent", {"FutureID": BIG})]
        )
        coverage = self.game.coverage()
        actual = {row["section"]: row["events"] for row in coverage["registry"]}
        seen = {r["action"] for r in self.game.history(self.scope)["history"]}
        for domain in ("carrier", "powerplay", "colonisation"):
            self.assertTrue(set(actual[domain]) <= seen, domain)
        self.assertEqual(set(actual["carrier"]), set(CARRIER))
        self.assertEqual(set(actual["powerplay"]), set(POWER))
        self.assertEqual(
            coverage["unhandled_events"],
            [{"event": "UncataloguedGameEvent", "count": 1}],
        )
        self.assertEqual(coverage["source_versions"][0]["version"], "4.4.0.3")
        self.assertEqual(
            self.items("powerplay", "powerplay")[0]["value"], {"pledged": False}
        )
        carrier = {i["key"]: i for i in self.items("carrier", "carrier")}
        self.assertEqual(carrier["ship"]["value"]["Name"], "Test 3")
        self.assertFalse(carrier["ship"]["value"]["PendingDecommission"])
        self.assertNotIn("pending_jump", carrier)
        self.assertEqual(carrier["finance"]["value"]["AvailableBalance"], 600)
        self.assertEqual(
            self.items("colonisation", "colony_claims")[0]["value"]["stage"],
            "ColonisationSystemClaimRelease",
        )

    def test_sidecar_after_marker_ambiguous_timestamp_and_shutdown(self):
        seq = LOGIN + [
            (
                "Location",
                {"StarSystem": "Example", "Body": "Example A", "SystemAddress": BIG},
            ),
            ("Cargo", {"Vessel": "Ship"}),
        ]
        self.scope = self.ingest(seq)
        (self.logs / "Cargo.json").write_text(
            journal(
                [
                    (
                        "Cargo",
                        {"Vessel": "Ship", "Inventory": [{"Name": "gold", "Count": 2}]},
                    )
                ],
                4,
            )
        )
        (self.logs / "Status.json").write_text(
            journal([("Status", {"BodyName": "Example A", "Flags": 100})], 3)
        )
        self.scan()
        self.assertEqual(self.items("inventory", "stock")[0]["value"], 2)
        self.assertEqual(
            self.items("navigation", "telemetry")[0]["value"]["Flags"], 100
        )
        (self.logs / "Cargo.json").write_text("{")
        self.scan()
        self.assertEqual(self.items("inventory", "stock")[0]["quality"], "last_known")
        # Second commander + same clock creates two matching witnesses. Both lose the ambiguous attribution.
        self.ingest(
            [
                ("Fileheader", {"gameversion": "4.4.0.3", "part": 2}),
                ("Commander", {"FID": "Other"}),
                ("LoadGame", {"FID": "Other", "ShipID": 99}),
                seq[3],
                seq[4],
                ("Shutdown", {}),
            ],
            "two",
        )
        self.assertFalse(self.items("inventory", "stock"))
        self.assertFalse(self.items("navigation", "telemetry"))
        self.assertTrue(
            all(
                not self.game.state(s["scope"], "inventory")["items"]
                for s in self.game.scopes()["sessions"]
            )
        )

    def test_profile_v2_upgrade_and_restart_before_projection_commit(self):
        from marvin.core.storage import SCHEMAS
        from marvin.edgpt import projections

        folder = self.path / "old"
        folder.mkdir()
        ident, migrations = SCHEMAS["edgpt"]
        with patch.dict(SCHEMAS, edgpt=(ident, migrations[:2])):
            legacy = Store(folder, "edgpt")
            try:
                (self.logs / "Journal.old.log").write_text(
                    journal(
                        LOGIN
                        + [
                            ("Bounty", {"TotalReward": 30}),
                            ("RepairAll", {"Cost": 10}),
                            ("Shutdown", {}),
                        ]
                    )
                )
                collector = Collector(legacy, self.logs)
                while collector.tick(0):
                    pass
                expected = [
                    tuple(r)
                    for r in legacy.db.execute(
                        "SELECT seq,raw FROM observations ORDER BY seq"
                    )
                ]
            finally:
                legacy.close()
        upgraded = Store(folder, "edgpt")
        self.addCleanup(upgraded.close)
        with pysqlite3.connect(
            str(folder / "backups/before-v2/edgpt.sqlite")
        ) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(
                backup.execute(
                    "SELECT seq,raw FROM observations ORDER BY seq"
                ).fetchall(),
                expected,
            )
        run = projections.apply

        def fail(db, edition, row, target):
            run(db, edition, row, target)
            if row["event"] == "RepairAll":
                raise RuntimeError("power loss")

        with (
            patch.object(projections, "apply", fail),
            self.assertRaisesRegex(RuntimeError, "power loss"),
        ):
            upgraded.run(advance)
        self.assertEqual(GameData(upgraded).scopes()["sessions"], [])
        with patch.object(projections, "BATCH_ROWS", 1):
            while upgraded.run(advance):
                pass
        game = GameData(upgraded)
        scope = game.scopes()["sessions"][0]["scope"]
        after = game.state(scope, "commander")
        self.assertEqual(
            next(i["value"] for i in after["items"] if i["kind"] == "balance"), 9990
        )
        with patch.object(projections, "BATCH_ROWS", 1):
            upgraded.run(advance, True)
            # Simulate an interrupted older handler, then restart on the current handler.
            upgraded.run(
                lambda db: db.execute(
                    "UPDATE projection_control SET processing_version=-1"
                )
            )
            while upgraded.run(advance):
                pass
        self.assertEqual(game.state(scope, "commander"), after)

    def test_parallel_pirate_objectives_and_confirmed_depot_progress(self):
        mission = {
            "Name": "Mission_Massacre",
            "TargetType": "$MissionUtil_FactionTag_Pirate;",
            "TargetFaction": "Pirates",
            "DestinationSystem": "Hunting ground",
            "KillCount": 3,
        }
        seq = LOGIN + [
            ("Location", {"StarSystem": "Hunting ground", "SystemAddress": 100}),
            ("MissionAccepted", mission | {"MissionID": BIG, "Faction": "Issuer A"}),
            (
                "MissionAccepted",
                mission | {"MissionID": 2, "Faction": "Issuer B", "KillCount": 5},
            ),
            ("MissionAccepted", mission | {"MissionID": 3, "TargetFaction": "Other"}),
            (
                "Bounty",
                {"VictimFaction": "Pirates", "Target": "anaconda", "TotalReward": 120},
            ),
            ("MissionAccepted", {"MissionID": 9, "Name": "Delivery", "Count": 8}),
            (
                "CargoDepot",
                {
                    "MissionID": 9,
                    "ItemsDelivered": 3,
                    "ItemsCollected": 6,
                    "TotalItemsToDeliver": 8,
                    "Progress": 0.375,
                },
            ),
            (
                "CargoDepot",
                {
                    "MissionID": 9,
                    "UpdateType": "WingUpdate",
                    "ItemsDelivered": 5,
                    "TotalItemsToDeliver": 8,
                },
            ),
        ]
        self.scope = self.ingest(seq)
        combat = self.game.history(self.scope, section="combat")["history"][0]
        candidates = combat["details"]["candidate_missions"]
        self.assertEqual({r["mission_id"] for r in candidates}, {str(BIG), "2"})
        self.assertTrue(all(r["confirmed_credit"] is None for r in candidates))
        active = {i["key"]: i["value"] for i in self.items("missions", "missions")}
        self.assertIsNone(active["2"]["objective_progress"]["remaining"])
        self.assertIsNone(active[str(BIG)]["objective_progress"]["confirmed"])
        depot = active["9"]["objective_progress"]
        self.assertEqual((depot["confirmed"], depot["remaining"]), (5, 3))
        change = self.game.history(self.scope, section="missions")["history"][0]
        self.assertEqual(change["details"]["previous_progress"]["confirmed"], 3)
        self.assertEqual(change["details"]["mission_id"], "9")
        self.ingest(
            seq
            + [
                (
                    "Missions",
                    {
                        "Active": [
                            {"MissionID": 2},
                            {"MissionID": 3},
                            {"MissionID": 9},
                        ],
                        "Complete": [{"MissionID": BIG}],
                        "Failed": [],
                    },
                ),
                (
                    "Bounty",
                    {
                        "VictimFaction": "Pirates",
                        "Target": "sidewinder",
                        "TotalReward": 50,
                    },
                ),
            ]
        )
        self.assertEqual(
            [
                c["mission_id"]
                for c in self.game.history(self.scope, section="combat")["history"][0][
                    "details"
                ]["candidate_missions"]
            ],
            ["2"],
        )

    def test_route_revisions_distances_fuel_off_route_and_replay(self):
        stops = [
            {"StarSystem": name, "SystemAddress": n, "StarPos": pos}
            for n, (name, pos) in enumerate(
                [("Start", [0, 0, 0]), ("Next", [3, 4, 0]), ("Goal", [3, 4, 12])], 10
            )
        ]
        seq = LOGIN + [
            ("Location", stops[0]),
            ("NavRoute", {"Route": stops}),
            ("StartJump", {"JumpType": "Hyperspace"}),
            ("FSDJump", stops[1] | {"JumpDist": 5.0, "FuelUsed": 0.4, "FuelLevel": 12}),
            ("SupercruiseEntry", {"StarSystem": "Next", "SystemAddress": 11}),
        ]
        self.scope = self.ingest(seq)
        route = lambda: next(
            i["value"]
            for i in self.items("navigation", "navigation")
            if i["key"] == "route"
        )
        plan = route()
        self.assertEqual(
            (plan["jump_index"], plan["total_jumps"], plan["remaining_jumps"]),
            (1, 2, 1),
        )
        self.assertEqual(
            (plan["route_length_ly"], plan["remaining_route_ly"], plan["flown_ly"]),
            (17, 12, 5),
        )
        self.assertEqual(len(plan["stops"]), 3)
        jump = self.game.history(self.scope, section="jumps")["history"][0]
        self.assertEqual(
            (jump["details"]["FuelLevel"], jump["details"]["revision_id"]),
            (12, plan["revision_id"]),
        )
        seq += [
            ("NavRoute", {"Route": stops[1:]}),
            ("FSDJump", stops[2] | {"JumpDist": 12}),
        ]
        self.ingest(seq)
        self.assertNotEqual(route()["revision_id"], plan["revision_id"])
        self.assertEqual(
            (route()["remaining_jumps"], route()["flown_ly"], route()["status"]),
            (0, 12, "arrived"),
        )
        self.assertEqual(
            len(self.game.history(self.scope, section="jumps")["history"]), 2
        )
        seq += [
            ("NavRouteClear", {}),
            ("NavRoute", {"Route": [stops[2], stops[0]]}),
            (
                "CarrierJump",
                {
                    "Docked": True,
                    "StarSystem": "Moved",
                    "SystemAddress": 123,
                    "MarketID": 99,
                },
            ),
        ]
        self.ingest(seq)
        self.assertFalse(
            any(i["key"] == "route" for i in self.items("navigation", "navigation"))
        )
        self.assertEqual(
            len(self.game.history(self.scope, section="jumps")["history"]), 2
        )
        self.assertTrue(
            not any(
                r["details"].get("status") == "cleared"
                for r in self.game.history(self.scope, section="routes")["history"]
            )
        )
        seq += [
            ("NavRoute", {"Route": [{"SystemAddress": 123}, {"SystemAddress": 200}]}),
            ("FSDJump", {"SystemAddress": 555, "StarSystem": "Outside"}),
        ]
        self.ingest(seq)
        self.assertEqual(
            self.game.history(self.scope, section="jumps")["history"][0]["details"][
                "status"
            ],
            "off_route",
        )
        before = self.game.changes()["changes"]
        rebuild(self.store)
        self.assertEqual(before, self.game.changes()["changes"])
        self.assertEqual(len(before), len({r["id"] for r in before}))

    def test_live_changes_cursor_ignores_cold_import_late_copy_and_rebuild(self):
        self.scope = self.ingest(LOGIN + [("MissionAccepted", {"MissionID": 2})])
        initial = self.game.changes()
        self.assertTrue(initial["changes"])
        self.assertFalse(self.game.changes(live_only=True)["changes"])
        stamp = datetime.now(UTC).replace(microsecond=0).isoformat()
        path = self.logs / "Journal.one.log"
        with path.open("a") as f:
            f.write(
                json.dumps(
                    {
                        "timestamp": stamp,
                        "event": "MissionCompleted",
                        "MissionID": 2,
                        "Reward": 20,
                    }
                )
                + "\n"
            )
        self.scan()
        page = self.game.changes(initial["next_revision"], limit=1, live_only=True)
        self.assertEqual(
            {r["section"] for r in page["changes"]}, {"missions", "finance"}
        )
        self.assertEqual({r["origin"] for r in page["changes"]}, {"live_append"})
        self.assertEqual(len({r["revision"] for r in page["changes"]}), 1)
        old = [
            ("Fileheader", {"gameversion": "4.4", "part": 7}),
            ("Commander", {"FID": "F-TEST"}),
            ("LoadGame", {"FID": "F-TEST", "Credits": 5}),
        ]
        self.ingest(old, "late", -100)
        rebuild(self.store)
        after = self.game.changes(page["next_revision"], live_only=True)
        self.assertFalse(after["changes"])
        self.assertTrue(after["reconcile_state"])
        self.assertEqual(len(self.game.changes(live_only=True)["changes"]), 2)
        self.assertFalse(
            self.game.significant_events(after["next_revision"], live_only=True)[
                "events"
            ]
        )

    def test_public_revision_follows_page_and_stream_order_survives_rename(self):
        self.scope = self.ingest(LOGIN)
        existing = self.game.scopes()["revision"]
        name = self.logs / "Journal.renamed.log"
        (self.logs / "Journal.one.log").rename(name)
        with name.open("a") as f:
            # Equal and regressing times in the same renamed generation.
            for cost in (2, 3, 5):
                f.write(journal([("Repair", {"Cost": cost})], 1))
        while self.collector.tick(0):
            pass
        with patch("marvin.edgpt.projections.BATCH_ROWS", 1):
            self.store.run(advance)
            actual = self.state("commander")
            delta = next(i for i in actual["items"] if i["kind"] == "balance")
            self.assertEqual(actual["revision"], existing + 1)
            self.assertEqual(delta["value"], 9998)
            while self.store.run(advance):
                pass
        self.assertEqual(self.items("commander", "balance")[0]["value"], 9990)
        finance = self.game.history(self.scope, section="finance")["history"]
        self.assertEqual(
            [r["details"]["credits_delta"] for r in finance], [-5, -3, -2, None]
        )
        self.assertEqual(finance[0]["provenance"]["filename"], name.name)
