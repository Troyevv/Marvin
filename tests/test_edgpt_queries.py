"""Exercise the published MCP catalog and read a synthetic archive through its normal adapters."""

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator
from test_game_projections import BIG, LOGIN, journal
from test_probe import WireHarness

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import SCHEMAS, Store
from marvin.edgpt.acceptance import verify_copy
from marvin.edgpt.collector import Collector
from marvin.edgpt.projections import advance, rebuild
from marvin.edgpt.queries import SECTION_TOOLS
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway

EVENTS = LOGIN + [
    ("Location", {"StarSystem": "Sol", "SystemAddress": BIG}),
    ("MissionAccepted", {"MissionID": BIG, "Name": "Patrol", "KillCount": 5}),
    (
        "Materials",
        {"Raw": [{"Name": "iron", "Count": 0}], "Encoded": [], "Manufactured": []},
    ),
    ("Bounty", {"TotalReward": 700}),
    ("RedeemVoucher", {"Amount": 700, "Type": "bounty"}),
    ("RepairAll", {"Cost": 25}),
]


def load(module, folder):
    folder.mkdir(exist_ok=True)
    (folder / "Journal.test.log").write_text(journal(EVENTS), encoding="utf-8")
    module.source = folder / "Status.json"
    module.source.write_text(
        '{"event":"Status","timestamp":"2026-08-05T00:00:03Z","Flags":4}',
        encoding="utf-8",
    )
    collector = Collector(module.store, folder)
    while collector.tick(0):
        pass
    while module.store.run(advance):
        pass
    return module.game.scopes()["sessions"][0]


class PublicQueries(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stores = {name: Store(self.path, name) for name in ("core", "edgpt")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.window = SimpleNamespace(call=lambda *a: True)
        self.probe = SimpleNamespace(
            access=self.access, check=self.access.require, window=self.window
        )
        self.jobs = Jobs(stores, self.path)
        self.registry = Registry(stores, EventBus(), self.access, self.jobs, self.probe)
        self.module = self.registry.modules["edgpt"]
        self.access.module("edgpt", True)
        self.gateway = Gateway("EDGPT", probe=self.probe)
        self.registry.register_tools(self.gateway)
        self.access.configure({"edgpt_game", "edgpt_knowledge", "jobs"})
        self.scope_data = load(self.module, self.path / "journal")
        self.scope = self.scope_data["scope"]
        await self.jobs.start()
        self.addAsyncCleanup(self.jobs.stop)

    async def call(self, name, **args):
        reply = await self.gateway.call_tool(name, args)
        if hasattr(reply, "isError"):
            self.fail(str(reply.structuredContent))
        return reply[1]["data"]

    async def error(self, code, name, **args):
        response = await self.gateway.call_tool(name, args)
        self.assertTrue(response.isError)
        self.assertEqual(response.structuredContent["code"], code)

    async def prepare(self, kind, key, **args):
        data = await self.call(
            "edgpt_prepare_report",
            kind=kind,
            idempotency_key=key,
            scope=self.scope,
            **args,
        )
        async with asyncio.timeout(10):
            while (job := self.jobs.get(data["task_id"], True))["state"] in {
                "queued",
                "running",
            }:
                await asyncio.sleep(0.03)
        self.assertEqual(job["state"], "succeeded", job)
        self.assertEqual(job["result"], {"report_id": data["task_id"]})
        return data["task_id"]

    def append_events(self, events, start):
        path = self.module.source.parent / "Journal.test.log"
        with path.open("a", encoding="utf-8") as out:
            out.write(journal(events, start))
        collector = Collector(self.module.store, path.parent)
        while collector.tick(0):
            pass
        while self.module.store.run(advance):
            pass

    async def test_ship_panel_retains_confirmed_readings_per_vessel_after_shutdown(self):
        from marvin.edgpt.panel import project

        def card():
            return project(self.module.game, 1)["sections"]["loadout"]

        self.append_events([
            ("Loadout", {"ShipID": 42, "Ship": "Anaconda", "ShipName": "Argo", "ShipIdent": "QA-42",
                         "FuelCapacity": {"Main": 32}, "CargoCapacity": 64, "HullHealth": 0.72}),
            ("FSDJump", {"StarSystem": "A", "FuelLevel": 17.5}),
            ("Cargo", {"Vessel": "Ship", "Count": 0, "Inventory": []}),
            ("FSDJump", {"StarSystem": "B", "Taxi": True, "FuelLevel": 1}),
            ("Shutdown", {})], 30)
        ship = card()
        self.assertEqual((ship["model"], ship["manufacturer"], ship["callsign"], ship["ident"]),
                         ("Anaconda", "Faulcon DeLacy", "Argo", "QA-42"))
        self.assertEqual((ship["fuel"], ship["fuel_capacity"], ship["cargo"], ship["hull"]),
                         (17.5, 32, 0, 72.0))
        self.assertIsNone(ship["shields"])
        self.assertTrue(project(self.module.game, 1)["last_known"])
        self.append_events([("LoadGame", {"FID": "F-TEST", "Commander": "Pilot",
                                         "ShipID": 45, "Ship": "future-model"})], 60)
        self.assertEqual(card()["silhouette"], "unknown")
        self.assertIsNone(card()["fuel"])

    async def test_observed_tank_and_rank_badges_in_cockpit(self):
        from marvin.edgpt.panel import project

        def loadout(tank):
            return ("Loadout", {"ShipID": 42, "Ship": "Anaconda",
                                "Modules": [{"Slot": "FuelTank", "Item": tank}]})

        self.append_events([
            ("LoadGame", {"FID": "F-TEST", "Commander": "Pilot", "ShipID": 42,
                          "Ship": "Anaconda", "FuelLevel": 25, "FuelCapacity": 32}),
            loadout("int_fueltank_size5_class3"), loadout("int_fueltank_size5_class3"),
            ("Rank", {"Combat": 0, "Trade": 8, "Explore": 11, "Empire": 6, "Soldier": 2}),
        ], 30)
        self.assertEqual(project(self.module.game, 1)["sections"]["loadout"]["fuel_capacity"], 32)
        cards = {row["label"]: row["glyph"] for row in
                 project(self.module.game, 0)["sections"]["commander"]["cards"] if "glyph" in row}
        self.assertEqual(cards, {"Бой": "pilot-rank-1", "Торговля": "pilot-rank-9", "Исследования": "",
                                 "Империя": "", "Наёмничество": ""})
        self.append_events([loadout("int_fueltank_size3_class3")], 90)
        self.assertIsNone(project(self.module.game, 1)["sections"]["loadout"]["fuel_capacity"])

    async def test_cockpit_matches_ship_loadout_inventory_and_localised_equipment(self):
        from marvin.edgpt.panel import project
        self.append_events([
            ("Loadout", {"ShipID": 42, "Ship": "Anaconda", "ShipIdent": "QA-01", "ShipName": "Argo",
                         "Modules": [{"Slot": "MediumHardpoint1", "Item":"hpt_beamlaser_gimbal_medium",
                                      "Engineering": {"BlueprintName":"Weapon_Efficient", "Level": 5},
                                      "Health": 0.78},
                                     {"Slot":"Decal1","Item":"unknown_livery"}]}),
            ("ShieldState", {"ShieldsUp": False}),
            ("Cargo", {"Vessel":"Ship","Count":2,"Inventory":[{"Name":"drones","Name_Localised":"Дроны","Count":2}]}),
            ("StoredShips", {"ShipsHere": [], "ShipsRemote":[]}),
        ], 30)
        ship = project(self.module.game, 1)["sections"]
        summary = project(self.module.game, 0)["sections"]
        self.assertEqual(summary["ship"], {"value":"Anaconda","detail":"Argo · QA-01"})
        self.assertEqual(ship["loadout"]["shields"], "Опущены")
        weapon, finish = ship["modules"]["groups"]
        laser = weapon["items"][0]
        self.assertEqual((laser["rating"],laser["mount"],laser["level"],laser["health"]), ("2D","Карданный подвес",5,78))
        self.assertIn("лазер", laser["title"].lower())
        self.assertIn("эффектив",laser["blueprint"].lower())
        self.assertEqual(finish["title"],"Косметические элементы")
        self.assertEqual(ship["cargo"]["rows"][0][0],"Дроны")
        self.assertEqual(ship["fleet"]["subtitle"],"Кораблей на хранении нет")

    async def test_session_period_excludes_old_sessions_and_bounds_totals(self):
        from marvin.edgpt.panel import project
        self.append_events([("FSDJump", {"SystemAddress":3,"JumpDist":12}),
                            ("CarrierBankTransfer",{"PlayerBalance":1300}),
                            ("Shutdown", {})], 40)
        self.assertEqual(project(self.module.game, 4, period=0)["sections"]["distance"]["value"], "12 св. л.")
        from datetime import UTC, datetime
        class AfterArchive(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030,1,1,tzinfo=UTC)
        with patch("marvin.edgpt.panel.datetime", AfterArchive):
            recent = project(self.module.game, 4, period=7)["sections"]
            self.assertFalse(recent["sessions"]["rows"])
            self.assertEqual(recent["timePlayed"]["value"], "—")
            self.assertEqual(recent["playtime"]["value"], "0")

    async def test_legacy_location_follows_journal_order_across_types(self):
        for kind, name in [
            ("FSDJump", "A"),
            ("CarrierJump", "B"),
            ("Location", "C"),
            ("FSDJump", "D"),
        ]:
            # Same timestamp; journal position is the tie breaker.
            self.append_events([(kind, {"StarSystem": name, "Docked": True})], 20)
            reply = await self.gateway.call_tool("get_elite_state", {})
            location = json.loads(reply[0].text)["location_event"]
            self.assertEqual((location["event"], location["StarSystem"]), (kind, name))

    async def test_pagination_completes_during_continuous_import(self):
        self.module.state = "running"
        self.module.game_running = True
        self.module.available = True
        cases = [
            ("edgpt_get_history", {"scope": self.scope}),
            ("edgpt_get_ledger", {"scope": self.scope}),
            ("edgpt_get_observations", {"generation": 1}),
            ("edgpt_get_state", {}),
            ("edgpt_get_combat", {"view": "activity"}),
            ("edgpt_get_inventory", {}),
            ("edgpt_get_coverage", {}),
            ("edgpt_list_sessions", {}),
        ]
        self.append_events(
            [
                (
                    "MaterialCollected",
                    {"Category": "Raw", "Name": "tungsten", "Count": 1},
                ),
                ("Bounty", {"TotalReward": 50}),
                (
                    "LoadGame",
                    {
                        "FID": "F-TEST",
                        "Commander": "Pilot",
                        "Credits": 10700,
                        "Ship": "python",
                        "ShipID": 42,
                    },
                ),
            ],
            25,
        )
        active = []
        for name, options in cases:
            full = await self.call(name, **options, limit=50)
            self.assertGreaterEqual(len(full["rows"]), 1, name)
            self.assertIsNone(full["next_cursor"], name)
            first = await self.call(name, **options, limit=1)
            active.append(
                (name, options, full, first["rows"].copy(), first["next_cursor"])
            )
        self.assertTrue(
            all(x[-1] for x in active),
            [name for name, _, _, _, cursor in active if not cursor],
        )
        for step in range(50):
            if not any(x[-1] for x in active):
                break
            self.append_events(
                [
                    ("RepairAll", {"Cost": 1}),
                    (
                        "MaterialCollected",
                        {"Category": "Raw", "Name": "iron", "Count": 1},
                    ),
                ],
                100 + step * 2,
            )
            self.module.game_running = False
            for i, (name, options, full, seen, cursor) in enumerate(active):
                if cursor:
                    page = await self.call(name, **options, cursor=cursor, limit=1)
                    self.assertEqual(page["revision"], full["revision"], name)
                    self.assertEqual(page["collector"], full["collector"], name)
                    seen.extend(page["rows"])
                    active[i] = (name, options, full, seen, page["next_cursor"])
        for name, _, full, seen, cursor in active:
            self.assertIsNone(cursor, name)
            self.assertEqual(seen, full["rows"], name)
        self.assertGreater(
            (await self.call("edgpt_get_state"))["revision"], active[0][2]["revision"]
        )

    async def test_compare_evidence_without_value_change(self):
        self.module.state = "running"
        self.module.available = self.module.game_running = True
        # A collector transition during the first snapshot affects the next report.
        health = self.module.game.collector_health

        def observe_then_stop():
            observed = health()
            self.module.game_running = False
            return observed

        with patch.object(
            self.module.game, "collector_health", side_effect=observe_then_stop
        ):
            before = await self.prepare("snapshot", "observed")
        self.assertFalse(self.module.game_running)
        after = await self.prepare("snapshot", "offline")
        changes = await self.call(
            "edgpt_compare_states",
            scope=self.scope,
            before=before,
            after=after,
            limit=50,
        )
        balance = next(r for r in changes["rows"] if r["kind"] == "balance")
        self.assertEqual(balance["value"]["before"], balance["value"]["after"])
        self.assertEqual(
            (balance["quality"], balance["freshness"]), ("last_known", "last_known")
        )
        self.assertIn("last_known", changes["limitations"])
        # ModuleBuy sees the item and slot, Loadout confirms the same configuration.
        self.module.game_running = True
        slot, item = "PowerPlant", "int_powerplant_size2_class1"
        self.append_events(
            [
                (
                    "ModuleBuy",
                    {"ShipID": 42, "Slot": slot, "BuyItem": item, "BuyPrice": 0},
                )
            ],
            30,
        )
        partial = await self.prepare("snapshot", "partial-module")
        self.append_events(
            [
                (
                    "Loadout",
                    {
                        "Ship": "python",
                        "ShipID": 42,
                        "Modules": [{"Slot": slot, "Item": item}],
                    },
                )
            ],
            31,
        )
        complete = await self.prepare("snapshot", "confirmed-module")

        async def delta(old, new):
            return await self.call(
                "edgpt_compare_states",
                scope=self.scope,
                before=old,
                after=new,
                limit=50,
            )

        def module_change(diff):
            return next(
                r for r in diff["rows"] if r["kind"] == "modules" and r["key"] == slot
            )

        added = module_change(await delta(before, partial))
        self.assertEqual(
            (added["quality"], added["value"]["change"]), ("partial", "added")
        )
        removed = module_change(await delta(partial, before))
        self.assertEqual(
            (removed["quality"], removed["value"]["change"]), ("partial", "removed")
        )
        changes = await delta(partial, complete)
        module = module_change(changes)
        self.assertEqual(module["value"]["before"], module["value"]["after"])
        self.assertEqual(
            (module["quality"], module["freshness"]), ("partial", "observed")
        )
        self.assertIn("partial_observations", changes["limitations"])
        self.assertEqual(
            module_change(await delta(complete, partial))["quality"], "partial"
        )
        self.assertEqual((await delta(complete, complete))["rows"], [])
        self.append_events(
            [
                (
                    "Loadout",
                    {
                        "Ship": "python",
                        "ShipID": 42,
                        "Modules": [{"Slot": slot, "Item": item}],
                    },
                )
            ],
            32,
        )
        repeated = await self.prepare("snapshot", "reobserved")
        self.assertFalse(
            any(
                r["kind"] == "modules"
                for r in (await delta(complete, repeated))["rows"]
            )
        )

    async def test_replay_and_grant_boundaries_between_pages(self):
        scope = self.scope
        initial = await self.call("edgpt_get_state", limit=50)
        state = await self.call("edgpt_get_state", limit=1)
        history = await self.call("edgpt_get_history", scope=scope, limit=1)
        raw = await self.call("edgpt_get_observations", generation=1, limit=1)
        self.access.set_policy("desktop_metadata", "session")
        rebuild(self.module.store)
        continued = await self.call(
            "edgpt_get_state", cursor=state["next_cursor"], limit=50
        )
        self.assertEqual(state["rows"] + continued["rows"], initial["rows"])
        await self.error(
            "stale_cursor",
            "edgpt_get_history",
            scope=scope,
            cursor=history["next_cursor"],
        )
        self.assertTrue(
            (
                await self.call(
                    "edgpt_get_observations", generation=1, cursor=raw["next_cursor"]
                )
            )["rows"]
        )
        self.access.configure({"edgpt_read"})
        await self.error(
            "permission_denied", "edgpt_get_state", cursor=state["next_cursor"]
        )
        self.access.configure({"edgpt_game"})
        await self.error("stale_cursor", "edgpt_get_state", cursor=state["next_cursor"])

    async def test_expedition_wire_and_grant(self):
        from test_edgpt_expedition import scan, SALE

        tool = "edgpt_get_exploration"
        self.append_events([scan(), ("SellOrganicData", dict(BioData=[SALE]))], 40)
        first = await self.call(tool, view="expedition", limit=1)
        self.assertEqual(first["rows"][0]["kind"], "expedition_summary")
        more = dict(view="expedition", cursor=first["next_cursor"])
        self.append_events([scan(body=7)], 44)
        rows = (await self.call(tool, **more))["rows"]
        self.assertEqual([r["value"]["body_id"] for r in rows if r["kind"] == "expedition_finding"], ["1"])
        self.assertEqual(next(r for r in rows if r["kind"]=="expedition_sale")["value"]["paid_cr"], 12077500)
        self.access.configure({"edgpt_read"})
        await self.error("permission_denied", tool, **more)
        self.access.configure({"edgpt_game"})
        await self.error("stale_cursor", tool, **more)

    async def test_science_wire_and_grant(self):
        from test_edgpt_science import example

        self.append_events(example(), 40)
        tool = "edgpt_get_exploration"
        head = await self.call(tool, view="science", limit=1)
        self.assertEqual(head["rows"][0]["kind"], "science_summary")
        self.assertEqual(head["rows"][0]["value"]["signals"], 6)
        more = dict(view="science", cursor=head["next_cursor"])
        self.assertEqual((await self.call(tool, **more))["rows"][0]["kind"], "science_body")
        self.access.configure({"edgpt_read"})
        await self.error("permission_denied", tool, **more)
        self.access.configure({"edgpt_game"})
        await self.error("stale_cursor", tool, **more)

    async def test_domains_catalog_history_and_limits(self):
        self.module.game_running = False
        for name in SECTION_TOOLS.values():
            current = await self.call(name, scope=self.scope)
            self.assertEqual(current["scope"], self.scope)
            self.assertTrue(
                all(r["freshness"] == "last_known" for r in current["rows"])
            )
            activity = await self.call(name, scope=self.scope, view="activity", limit=1)
            self.assertLessEqual(len(activity["rows"]), 1)
        p = await self.call(
            "edgpt_get_history",
            scope=self.scope,
            action="MissionAccepted",
            object_id=str(BIG),
        )
        self.assertEqual(p["rows"][0]["value"]["action"], "MissionAccepted")
        self.assertEqual(p["rows"][0]["provenance"]["filename"], "Journal.test.log")
        first = await self.call("edgpt_get_history", scope=self.scope, limit=1)
        second = await self.call(
            "edgpt_get_history", scope=self.scope, limit=1, cursor=first["next_cursor"]
        )
        self.assertNotEqual(first["rows"][0]["key"], second["rows"][0]["key"])
        await self.error(
            "stale_cursor",
            "edgpt_get_history",
            scope=self.scope,
            action="Other",
            cursor=first["next_cursor"],
        )
        await self.error(
            "invalid_argument", "edgpt_get_history", scope=self.scope, limit=0
        )
        await self.error("not_found", "edgpt_get_state", scope="bad")
        result = await self.call("edgpt_get_inventory", scope=self.scope)
        stock = next(r for r in result["rows"] if r["kind"] == "stock")
        self.assertEqual(stock["value"]["value"], 0)
        self.assertEqual(
            (await self.call("edgpt_get_coverage", dataset="journal_files"))["rows"][0][
                "value"
            ]["events"],
            len(EVENTS),
        )
        self.access.configure({"edgpt_read"})
        await self.error("permission_denied", "edgpt_get_state")

    async def test_original_records_and_large_route_fragments(self):
        journal_path = self.module.source.parent / "Journal.test.log"
        with journal_path.open("a", encoding="utf-8") as f:
            f.write(
                journal(
                    [("Statistics", {"Exploration": {"Systems": list(range(2400))}})],
                    20,
                )
            )
        collector = Collector(self.module.store, journal_path.parent)
        while collector.tick(0):
            pass
        while self.module.store.run(advance):
            pass
        page = await self.call(
            "edgpt_get_observations", generation=1, fields=True, limit=1
        )
        self.assertEqual(page["rows"][0]["value"]["fields"]["event"], "Fileheader")
        items, cursor = [], None
        while True:
            page = await self.call(
                "edgpt_get_state", scope=self.scope, limit=50, cursor=cursor
            )
            items.extend(r for r in page["rows"] if r["kind"] == "statistics")
            cursor = page["next_cursor"]
            if not cursor:
                break
        pieces = {r["path"]: r["value"] for r in items}
        self.assertEqual(
            [pieces[f"/value/Systems/{i}"] for i in range(2400)], list(range(2400))
        )
        self.assertEqual(len(items), len(pieces))
        original = self.module.store.db.execute(
            "SELECT count(*) FROM observations"
        ).fetchone()[0]
        with journal_path.open("rb") as f:
            raw = f.read()
        result = await asyncio.to_thread(
            verify_copy, self.module.store.path, journal_path.parent
        )
        self.assertTrue(result["replay_equal"])
        self.assertEqual(result["observations"], original)
        self.assertEqual(journal_path.read_bytes(), raw)

    async def test_v3_migration_and_late_import(self):
        folder = self.path / "previous"
        folder.mkdir()
        ident, migrations = SCHEMAS["edgpt"]
        with patch.dict(SCHEMAS, edgpt=(ident, migrations[:3])):
            old = Store(folder, "edgpt")
            try:
                fake = SimpleNamespace(
                    store=old, source=None, game=type(self.module.game)(old)
                )
                load(fake, folder / "logs")
            finally:
                old.close()
        database = folder / "edgpt.sqlite"
        original = database.read_bytes()
        result = await asyncio.to_thread(
            verify_copy, database, folder / "logs"
        )
        self.assertEqual((result["original_schema"], result["copy_schema"]), (3, len(migrations)))
        self.assertEqual(database.read_bytes(), original)
        self.assertTrue(result["replay_equal"])
        self.assertEqual(result["duplicate_positions"], 0)
        directory = self.module.source.parent
        shutil.copy(directory / "Journal.test.log", directory / "Journal.copy.log")
        collector = Collector(self.module.store, directory)

        def advance_import():
            while collector.tick(0):
                pass
            while self.module.store.run(advance):
                pass

        before = await self.call("edgpt_get_ledger", scope=self.scope)
        advance_import()
        self.assertEqual(
            before["rows"],
            (await self.call("edgpt_get_ledger", scope=self.scope))["rows"],
        )
        (directory / "Journal.late.log").write_text(
            journal(LOGIN + [("RepairAll", {"Cost": 90})], start=-100), encoding="utf8"
        )
        advance_import()
        self.assertEqual(
            before["rows"],
            (await self.call("edgpt_get_ledger", scope=self.scope))["rows"],
        )
        self.assertTrue(verify_copy(self.module.store.path, directory)["replay_equal"])

    async def test_saved_reports_and_period_evidence(self):
        before = await self.prepare("snapshot", "before")
        path = self.module.source.parent / "Journal.test.log"
        with path.open("a", encoding="utf8") as f:
            f.write(journal([("RepairAll", {"Cost": 10})], 20))
        collector = Collector(self.module.store, path.parent)
        while collector.tick(0):
            pass
        while self.module.store.run(advance):
            pass
        after = await self.prepare("snapshot", "after")
        self.assertEqual(after, await self.prepare("snapshot", "after"))
        changes = await self.call(
            "edgpt_compare_states", scope=self.scope, before=before, after=after
        )
        balance = next(r for r in changes["rows"] if r["kind"] == "balance")
        self.assertEqual(balance["value"]["after"]["value"], 10665)
        self.assertEqual(balance["value"]["before"]["value"], 10675)
        period = await self.prepare(
            "period", "period", start="2026-08-05T00:00:00Z", end="2026-08-06T00:00:00Z"
        )
        report = await self.call("edgpt_get_report", scope=self.scope, report_id=period)
        self.assertEqual(report["rows"][0]["value"]["known_net_credits"], 665)
        amounts = [
            r["value"]["data"]["amount_cr"]
            for r in report["rows"]
            if r["kind"] == "transaction"
        ]
        self.assertEqual(sum(a for a in amounts if a is not None), 665)
        self.assertTrue(all(r["provenance"] for r in report["rows"]))
        rebuild(self.module.store)
        again = await self.call("edgpt_get_report", scope=self.scope, report_id=period)
        self.assertEqual(again["rows"], report["rows"])
        await self.error(
            "invalid_argument",
            "edgpt_prepare_report",
            idempotency_key="bad",
            kind="period",
            scope=self.scope,
            start="2026-02-02",
            end="2026-03-02",
        )

    async def test_private_cockpit_and_notebook_coexist_with_public_queries(self):
        from pydantic import TypeAdapter
        from marvin.core.ipc import Command
        from marvin.runtime import Management

        self.module.state = "running"
        token = "a" * 64
        manager = SimpleNamespace(
            registry=self.registry, windows=SimpleNamespace(panel_token=token, is_alive=lambda: True)
        )
        commands = TypeAdapter(Command)
        state = await self.call("edgpt_get_state")
        for name in ("edgpt_cockpit", "edgpt_notebook"):
            with self.subTest(command=name):
                self.assertNotIn(name, {tool.name for tool in await self.gateway.list_tools()})
                cmd = commands.validate_python({"op": name, "panel_token": "b" * 64})
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await Management.dispatch(manager, cmd)
                data = await Management.dispatch(manager, cmd.model_copy(update={"panel_token": token}))
                if name == "edgpt_cockpit":
                    self.assertTrue(data["context"])
                    self.assertEqual(data["revision"], state["revision"])
                else:
                    self.assertEqual(data["entries"], [])

    async def test_notebook_permissions_revisions_confirmation_and_backup(self):
        record = {
            "category": "farming_site",
            "title": "Iron field",
            "system": "Sol",
            "body": "A1",
            "materials": ["Iron"],
            "source": {"kind": "external", "url": "https://example.org/field"},
            "verification": "externally_reported",
        }

        async def save(key, **extras):
            return await self.call(
                "edgpt_save_knowledge", record=record, idempotency_key=key, **extras
            )

        initial = await save("save")
        identifier = initial["ids"][0]
        self.assertEqual(initial, await save("save"))
        self.assertEqual((await save("ambiguous"))["status"], "candidates")
        search = await self.call(
            "edgpt_search_knowledge", material="IRON", system="sol"
        )
        self.assertEqual(search["entries"][0]["id"], identifier)
        upd = {
            "entry_id": identifier,
            "expected_revision": 1,
            "record": {**record, "notes": "Updated"},
            "idempotency_key": "update",
        }
        await self.call("edgpt_update_knowledge", **upd)
        await self.error(
            "conflict", "edgpt_update_knowledge", **{**upd, "idempotency_key": "stale"}
        )
        archive = {
            "entry_id": identifier,
            "expected_revision": 2,
            "idempotency_key": "archive",
        }

        def deny(*args):
            raise ValueError("permission_denied")

        self.window.call = deny
        await self.error("permission_denied", "edgpt_delete_knowledge", **archive)
        seen = []
        self.window.call = lambda *args: seen.append(args) or True
        receipt = await self.call("edgpt_delete_knowledge", **archive)
        self.assertEqual(receipt["revision"], 3)
        self.assertEqual(
            seen[0][2], {"title": "Iron field", "entry_id": identifier, "revision": "2"}
        )
        self.assertEqual(receipt, await self.call("edgpt_delete_knowledge", **archive))
        self.assertEqual(len(seen), 1)
        rebuild(self.module.store)
        self.assertFalse((await self.call("edgpt_list_knowledge"))["entries"])
        self.assertEqual(
            (await self.call("edgpt_list_knowledge", archived=True))["entries"][0][
                "id"
            ],
            identifier,
        )
        await self.call(
            "edgpt_update_knowledge",
            **{**upd, "idempotency_key": "restore", "expected_revision": 3},
        )
        self.assertEqual(
            self.module.store.db.execute(
                "SELECT count(*) FROM knowledge_history"
            ).fetchone()[0],
            4,
        )
        backup = self.path / "snapshot"
        self.module.store.backup(backup / "edgpt.sqlite")
        other = Store(backup, "edgpt")
        try:
            self.assertEqual(
                other.db.execute(
                    "SELECT revision,archived FROM knowledge_entries"
                ).fetchone()[:],
                (4, 0),
            )
        finally:
            other.close()
        self.access.configure({"edgpt_game"})
        await self.error("permission_denied", "edgpt_list_knowledge")


class QueryWire(WireHarness):
    runtime_jobs = True

    async def test_engineering_plan_wire_consent_and_retry(self):
        from test_edgpt_engineering import scenario
        from marvin.edgpt.engineering.tools import WRITE_GRANT

        module = self.registry.modules["edgpt"]
        with patch("test_edgpt_queries.EVENTS", scenario()):
            load(module, self.profile / "game")
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game", WRITE_GRANT})
        async with self.connect() as client:
            tools = {t.name:t for t in (await client.list_tools()).tools}
            async def read(name, args):
                Draft202012Validator(tools[name].inputSchema).validate(args)
                response = await client.call_tool(name,args)
                self.assertFalse(response.isError,response.content)
                return response.structuredContent["data"]
            options = await read("edgpt_get_engineering_options", {"ship_id":"42", "slot_id":"FrameShiftDrive"})
            option = next(row for row in options["options"] if row["blueprint_id"] == "FSD_LongRange")
            args = {"idempotency_key":"wire-test","change":{"op":"create", "title":"Тестовый план",
                    "ship_id":"42", "targets":[{"slot_id":options["slot_id"],"expected_module_symbol":options["module_symbol"],
                    "snapshot_id":options["snapshot_id"],"blueprint_id":option["blueprint_id"],"grade":5,
                    "experimental_effect_id":"special_fsd_heavy"}], "catalog_version":options["catalog_version"]}}
            name = "edgpt_change_engineering_plan"
            with patch.object(self.window, "call", side_effect=ValueError("permission_denied")):
                refused = await client.call_tool(name,args)
                self.assertTrue(refused.isError)
            self.assertEqual((await read("edgpt_list_engineering_plans",{}))["plans"],[])
            with patch.object(self.window, "call", return_value=True) as consent:
                receipt = await read(name,args)
                self.assertEqual(await read(name,args),receipt)
                consent.assert_called_once()
                self.assertIn("Увеличенная дальность РСД G5", consent.call_args.args[2]["details"])
            detail = await read("edgpt_get_engineering_plan",{"plan_id":receipt["plan_id"],"section":"materials"})
            self.assertEqual(detail["needed"],24)
            self.access.configure({WRITE_GRANT})
            self.assertTrue((await client.call_tool(name,args)).isError)

    async def test_six_targets_low_rank_and_session_retry(self):
        from marvin.edgpt.engineering.tools import WRITE_GRANT
        from marvin.edgpt.engineering.budget import catalog
        from test_edgpt_continuity import HEADER, COMMANDER, LOAD, LOOK, SLOTS, BP, EFFECT, NEMO

        module = self.registry.modules["edgpt"]
        folder = self.profile / "game"
        events = [HEADER, COMMANDER, LOAD, LOOK, ("EngineerProgress", dict(Engineers=[NEMO])),
                  ("Materials", dict(Raw=[], Encoded=[], Manufactured=[]))]
        with patch("test_edgpt_queries.EVENTS", events):
            load(module, folder)
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game", WRITE_GRANT})
        name = "edgpt_change_engineering_plan"
        args = dict(idempotency_key="six-create", change=dict(
            op="create", title="Тест G5", ship_id="15", catalog_version=catalog()["version"],
            targets=[dict(slot_id=m["Slot"], expected_module_symbol=m["Item"], blueprint_id=BP,
                          grade=5, experimental_effect_id=EFFECT) for m in SLOTS]))
        async with self.connect() as client:
            async def tool(name, args):
                response = await client.call_tool(name, args)
                self.assertFalse(response.isError, response.content)
                return response.structuredContent["data"]

            with patch.object(self.window, "call", side_effect=ValueError("source_unavailable")):
                failure = await client.call_tool(name, args)
                self.assertEqual(failure.structuredContent["code"], "engineering_consent_unavailable")
            self.assertFalse(module.engineering.listing()["plans"])
            with patch.object(self.window, "call", return_value=True) as consent:
                create = await tool(name, args)
                pid = create["plan_id"]
                activate = dict(idempotency_key="six-activate", change=dict(
                    op="activate", plan_id=pid, expected_revision=1))
                active = await tool(name, activate)
                self.assertFalse(active["exact"])
                self.assertTrue(active["reserve_held"])
                self.assertIsNone(active["deficit"])
                self.assertGreater(active["needed"], 66)
                await tool(name, dict(idempotency_key="six-focus", change=dict(
                    op="select", plan_id=pid, expected_revision=2, expected_focus_revision=0)))
                with (folder / "Journal.test.log").open("a", encoding="utf-8") as f:
                    f.write(journal([("Shutdown", {})], 30))
                (folder / "Journal.next.log").write_text(journal([HEADER, COMMANDER, LOAD, LOOK], 40))
                collector = Collector(module.store, folder)
                while collector.tick(0):
                    pass
                while module.store.run(advance):
                    pass
                self.assertEqual(await tool(name, args), create)
                self.assertEqual(await tool(name, activate), active)
                self.assertEqual(consent.call_count, 3)
                listing = await tool("edgpt_list_engineering_plans", {})
                self.assertEqual(listing["focused_plan_id"], pid)
                self.assertEqual([p["revision"] for p in listing["plans"]], [3])
                detail = await tool("edgpt_get_engineering_plan", dict(plan_id=pid, section="progress"))
                self.assertEqual(len(detail["progress"]), 6)
                self.assertTrue(all(row["plannable"] and not row["complete"] for row in detail["progress"]))

    async def test_engineering_reserve_matches_command_after_craft(self):
        from marvin.core.ipc import EngineeringRequest
        from marvin.edgpt.engineering import command
        from marvin.edgpt.engineering.tools import WRITE_GRANT
        from test_edgpt_engineering import competing_ship_events, fsd_craft, scenario

        module = self.registry.modules["edgpt"]
        folder = self.profile / "game"
        with patch("test_edgpt_queries.EVENTS", [*scenario(), *competing_ship_events()]):
            load(module, folder)
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game", WRITE_GRANT})
        async with self.connect() as client:
            async def tool(name, args):
                response = await client.call_tool(name, args)
                self.assertFalse(response.isError, response.content)
                return response.structuredContent["data"]

            for ship in ("42", "43"):
                opts = await tool("edgpt_get_engineering_options", {"ship_id": ship, "slot_id": "FrameShiftDrive"})
                target = dict(slot_id=opts["slot_id"], expected_module_symbol=opts["module_symbol"],
                              snapshot_id=opts["snapshot_id"], blueprint_id="FSD_LongRange", grade=5,
                              experimental_effect_id="special_fsd_heavy")
                with patch.object(self.window, "call", return_value=True):
                    receipt = await tool("edgpt_change_engineering_plan", {
                        "idempotency_key": "wire-reserve-" + ship,
                        "change": dict(op="create", title=ship, ship_id=ship, targets=[target],
                                       catalog_version=opts["catalog_version"], activate=True)})
            args = {"plan_id": receipt["plan_id"], "section": "materials"}
            async def check(expected):
                wire = await tool("edgpt_get_engineering_plan", args)
                req = EngineeringRequest(op="edgpt_engineering", panel_token="0"*64, action="detail", **args)
                native = command.run(module.engineering, req, lambda: None)
                self.assertEqual(native["materials"], wire["materials"])
                self.assertEqual(native["deficit"], wire["deficit"])
                row = next(r for r in wire["materials"] if r["material_id"]=="hyperspacetrajectories")
                self.assertEqual(expected, (row["stock"], row["other_reserve"], row["available"], row["deficit"]))

            await check((7, 5, 2, 3))
            with (folder / "Journal.test.log").open("a", encoding="utf-8") as file:
                file.write(journal([fsd_craft(4, q) for q in (.25, .5, .75, 1.0)], 40))
            collector = Collector(module.store, folder)
            while collector.tick(0):
                pass
            while module.store.run(advance):
                pass
            await check((3, 1, 2, 3))

    async def test_station_search_consent_and_legacy_grant(self):
        import httpx
        from test_edgpt_stations import response

        module = self.registry.modules["edgpt"]
        scope = load(module, self.profile / "game")["scope"]
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game"})
        name = "edgpt_search_galaxy"
        calls = []

        def serve(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200, json=response())

        module.galaxy.spansh.transport = httpx.MockTransport(serve)
        async with self.connect() as session:
            tool = next(t for t in (await session.list_tools()).tools if t.name == name)
            args = {"kind":"station", "scope":scope, "origin":"Sol", "station":{"trader":"raw"}}
            Draft202012Validator(tool.inputSchema).validate(args)
            for mode in ("off", "command", "mcp"):
                module.galaxy.configure(mode)
                answer = await session.call_tool(name, args)
                self.assertFalse(answer.isError, answer.content)
                Draft202012Validator(tool.outputSchema).validate(answer.structuredContent)
                data = answer.structuredContent["data"]
                self.assertEqual(data["ship_pad"], "M")
                self.assertEqual(data["source"], "Spansh" if mode == "mcp" else "Journal")
                self.assertEqual(len(calls), int(mode == "mcp"))
            self.assertEqual(data["items"][0]["trader"], "raw")
            # E1 declares additionalProperties=false, including for nullable keys.
            self.assertNotIn("matched_module", data["items"][0])
            self.assertNotIn("outfitting_updated_at", data["items"][0])
            self.assertNotIn(scope, json.dumps(calls))
            self.access.configure(set())
            denied = await session.call_tool(name, args)
            self.assertTrue(denied.isError)
            self.assertEqual(json.loads(denied.content[0].text)["code"], "permission_denied")
            self.access.configure({"edgpt_game"})
            restored = await session.call_tool(name, args)
            self.assertEqual(restored.structuredContent["data"]["provider"], "disabled")
            self.assertEqual(len(calls), 1)

    async def test_atlas_and_shipyard_wire(self):
        import httpx
        from test_edgpt_stations import response, SOL
        module = self.registry.modules["edgpt"]
        scope = load(module,self.profile/"game")["scope"]
        self.access.module("edgpt",True)
        self.access.configure({"edgpt_game"})
        name = "edgpt_search_galaxy"
        calls = []
        def serve(req):
            calls.append(req)
            module.galaxy.spansh.next_call = 0
            if req.url.path.endswith("/"+str(SOL)):
                data = {"record":dict(id64=SOL,name="Sol",body_count=1)}
            elif req.url.path.endswith("/bodies/search"):
                data = dict(count=1,results=[dict(id64=SOL,body_id=0,name="Sol",type="Star",system_id64=SOL)])
            else:
                data = response(ships=[dict(name="Python MkII",symbol="Python_NX")])
            return httpx.Response(200,json=data)
        module.galaxy.spansh.transport = httpx.MockTransport(serve)
        chart = dict(kind="system",scope=scope,system=dict(system_address=str(SOL),body_type="star",body_id="0"))
        yard = dict(kind="station",scope=scope,origin="Sol",station=dict(ship="Python Mk II"))
        async with self.connect() as client:
            tool = next(t for t in (await client.list_tools()).tools if t.name==name)
            for consent in ("command","mcp"):
                module.galaxy.configure(consent)
                for query in (chart,yard):
                    Draft202012Validator(tool.inputSchema).validate(query)
                    answer = await client.call_tool(name,query)
                    self.assertFalse(answer.isError,answer.content)
                    Draft202012Validator(tool.outputSchema).validate(answer.structuredContent)
                    page=answer.structuredContent["data"]
                    if consent=="command":
                        self.assertEqual(page["source"],"Journal")
                        self.assertFalse(calls)
                    elif query==chart:
                        self.assertEqual(page["items"][0]["body_id"],"0")
                    else:
                        self.assertEqual(page["items"][0]["matched_ship"]["ed_symbol"],"Python_NX")
                        self.assertEqual(page["items"][0]["eligibility"],"unverified")
            self.assertEqual(len(calls),3)
            self.assertTrue((await client.call_tool(name,dict(chart,station=yard["station"]))).isError)
            self.access.configure(set())
            for query in (chart,yard):
                self.assertTrue((await client.call_tool(name,query)).isError)
            self.assertEqual(len(calls),3)

    async def test_guidance_wire_requires_live_result_and_both_grants(self):
        import httpx
        from datetime import UTC, datetime
        from test_edgpt_stations import OFFER, SCO, response, ipc

        module = self.registry.modules["edgpt"]
        load(module, self.profile / "game")
        module.state, module.game_running, module.available = "running", True, True
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game"})
        module.galaxy.configure("mcp")
        stamp = datetime.now(UTC).isoformat()
        payload = response(modules=[OFFER], outfitting_updated_at=stamp)
        payload["results"].append(dict(payload["results"][0], market_id=222, name="Second Port"))
        module.galaxy.spansh.transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
        async with self.connect() as session:
            catalog = {t.name:t for t in (await session.list_tools()).tools}

            async def call(name, error=None, **kwargs):
                tool = "edgpt_" + name
                result = await session.call_tool(tool, kwargs)
                if error:
                    self.assertTrue(result.isError)
                    self.assertEqual(json.loads(result.content[0].text)["code"], error)
                    return
                self.assertFalse(result.isError, result.content)
                Draft202012Validator(catalog[tool].outputSchema).validate(result.structuredContent)
                return result.structuredContent["data"]

            self.assertTrue(catalog["edgpt_get_guidance"].annotations.readOnlyHint)
            self.assertFalse(catalog["edgpt_set_guidance"].annotations.readOnlyHint)
            query = dict(kind="station", origin="Sol", station={"trader":"raw","module":SCO})
            Draft202012Validator(catalog["edgpt_search_galaxy"].inputSchema).validate(query)
            found = await call("search_galaxy", **query)
            self.assertEqual(found["items"][0]["matched_module"], dict(SCO, ed_symbol=OFFER["ed_symbol"]))
            self.assertEqual(found["items"][0]["outfitting_updated_at"], stamp)
            args = dict(search_revision=found["revision"], **{k:found["items"][0][k] for k in ("system_address","market_id")})
            await call("set_guidance", "permission_denied", **args)
            self.access.set_policy("edgpt_guidance", "session")
            await call("set_guidance", "stale_target", **dict(args, market_id="777"))
            await call("set_guidance", "stale_target", **dict(args, system_address="888"))
            first = await call("set_guidance", **args)
            key = first["target"]["target_id"]
            self.assertEqual(first["status"], "awaiting_route")
            self.assertEqual(first["target"]["clipboard"], "pending")
            self.assertEqual((await call("set_guidance", **args))["target"], first["target"])
            self.assertEqual((await call("get_guidance"))["target"], first["target"])
            await module.galaxy.command(ipc("clipboard", target_id=key, copied=True))
            duplicate = await call("set_guidance", **args)
            self.assertEqual(duplicate["target"], dict(first["target"], clipboard="copied"))
            other = dict(args, market_id=found["items"][1]["market_id"])
            await call("set_guidance", "conflict", **other)
            new = await call("set_guidance", expected_target_id=key, **other)
            await call("cancel_guidance", "conflict", target_id=key)
            await module.galaxy.command(ipc("release", target_id=new["target"]["target_id"]))
            self.assertIsNone((await call("get_guidance"))["target"])
            await call("set_guidance", "stale_target", **other)
            refreshed = await call("search_galaxy", **query)
            current = await call("set_guidance", **dict(args, search_revision=refreshed["revision"]))
            key = current["target"]["target_id"]
            replacement = dict(other, search_revision=refreshed["revision"], expected_target_id=key)

            # A policy change while EDGPT reads the Journal must disarm the original request.
            def revoke_during(read):
                def interrupted(*args, **kwargs):
                    value = read(*args, **kwargs)
                    self.access.set_policy("edgpt_guidance", "denied")
                    self.access.set_policy("edgpt_guidance", "session")
                    return value
                return interrupted

            with patch.object(module.galaxy, "read", revoke_during(module.galaxy.read)):
                await call("set_guidance", "permission_denied", **replacement)
            guidance = module.galaxy.guidance
            with patch.object(guidance, "flight", revoke_during(guidance.flight)):
                await call("cancel_guidance", "permission_denied", target_id=key)
            self.access.set_policy("edgpt_guidance", "denied")
            await call("set_guidance", "permission_denied", **replacement)
            await call("cancel_guidance", "permission_denied", target_id=key)
            self.assertEqual((await call("get_guidance"))["target"], current["target"])
            self.access.configure({"edgpt_guidance"})
            await call("cancel_guidance", "permission_denied", target_id=key)
            self.access.configure({"edgpt_game","edgpt_guidance"})
            self.assertIsNone((await call("cancel_guidance", target_id=key))["target"])
            self.assertIsNone((await call("cancel_guidance", target_id=key))["target"])

    async def test_discovered_contracts_and_legacy_results(self):
        module = self.registry.modules["edgpt"]
        data = load(module, self.profile / "game")
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game", "edgpt_knowledge"})
        fixtures = Path(__file__).parent.parent / "docs/integration/edgpt-tools.json"
        async with self.connect() as session:
            catalog = {t.name: t for t in (await session.list_tools()).tools}
            for name, old in json.loads(fixtures.read_text()).items():
                schema = catalog[name].inputSchema
                self.assertEqual(
                    set(schema["properties"]), set(old["inputSchema"]["properties"])
                )
                self.assertIsNone(catalog[name].outputSchema)
            for name in SECTION_TOOLS.values():
                tool = catalog[name]
                Draft202012Validator(tool.inputSchema).validate(
                    {"scope": data["scope"]}
                )
                reply = await session.call_tool(name, {"scope": data["scope"]})
                self.assertFalse(reply.isError, reply.content)
                Draft202012Validator(tool.outputSchema).validate(
                    reply.structuredContent
                )
            events = await session.call_tool("get_recent_events", {"count": 2})
            self.assertEqual(
                [json.loads(r.text)["event"] for r in events.content],
                ["RedeemVoucher", "RepairAll"],
            )
            state = json.loads(
                (await session.call_tool("get_elite_state", {})).content[0].text
            )
            self.assertEqual(state["location_event"]["SystemAddress"], str(BIG))
            self.assertEqual(
                state["history_summary"]["events_indexed"], len(EVENTS) - 1
            )
            status = json.loads(
                (await session.call_tool("get_status", {})).content[0].text
            )
            self.assertEqual(status["Flags"], 4)

    async def test_history_continuation_over_streamable_http(self):
        module = self.registry.modules["edgpt"]
        folder = self.profile / "game"
        scope = load(module, folder)["scope"]
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game"})
        collector = Collector(module.store, folder)
        async with self.connect() as session:

            async def history(**args):
                response = await session.call_tool(
                    "edgpt_get_history", {"scope": scope, **args}
                )
                self.assertFalse(response.isError, response.content)
                return response.structuredContent["data"]

            initial = await history(limit=50)
            page = await history(limit=2)
            observed = page["rows"].copy()
            for step in range(len(initial["rows"])):
                if not page["next_cursor"]:
                    break
                with (folder / "Journal.test.log").open("a", encoding="utf-8") as out:
                    out.write(journal([("RepairAll", {"Cost": 1})], 100 + step))
                while collector.tick(0):
                    pass
                while module.store.run(advance):
                    pass
                page = await history(limit=2, cursor=page["next_cursor"])
                observed.extend(page["rows"])
            self.assertIsNone(page["next_cursor"])
            self.assertEqual(observed, initial["rows"])
            self.assertGreater((await history(limit=1))["revision"], page["revision"])
