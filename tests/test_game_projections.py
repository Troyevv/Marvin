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
        feed = self.game.significant_events(limit=2)
        next_feed = self.game.significant_events(feed["next_revision"])
        self.assertTrue(
            set(x["id"] for x in feed["events"]).isdisjoint(
                x["id"] for x in next_feed["events"]
            )
        )
        self.assertEqual(next_feed["events"][-1]["event"], "Shutdown")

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
