"""Real Gaming/Operations and MCP transport with a synthetic substitute for the Windows game."""

import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jsonschema import Draft7Validator

from test_gaming_platform import Profile, command
from test_probe import WireHarness
from marvin.core.operations import GamingStep, canonical
from marvin.gaming.protocol.stellaris import Command
from marvin.gaming.protocol.live_tools import Query, History, execute
from marvin.gaming.stellaris_live import Bridge, CATALOG, validate
from marvin.gaming.stellaris_live.pipe import Pipe


class Game:
    identity = (55, 123)
    pid = 55
    date = "2240.02.01"
    paused = False
    fail = False
    capital = 12

    def __init__(self):
        self.orders = []
        self.responses = {}
        self.pending = []
        self.energy = 90

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def call(self, method, **params):
        if method in self.responses:
            return self.responses[method]
        if method == "get_status":
            return dict(in_game=True, screen="in_game", is_paused=self.paused, speed=2,
                        date=dict(formatted=self.date), pending_events=self.pending, resources={
                            "energy": dict(stockpile=self.energy, net=-3, expense=8, income=5)})
        if method == "get_galaxy_overview":
            return dict(player=dict(country_id=0, capital_system_id=self.capital, capital_system="Sol"))
        if method == "get_sectors":
            return dict(sectors=[dict(colonies=[dict(planet_id=7,colony_id=3)])])
        if method == "get_planet_jobs":
            return dict(jobs=[dict(name="researcher", count=3)])
        if method == "get_contacts":
            return dict(empires=[dict(country_id=3, has_communications=True)], first_contacts=[dict(name="Secret")])
        if method == "get_galaxy_map":
            return dict(rows=[[1, "Sol", 1, 2, 0, 4], [2, "Secret", 1, 3, 5, 0]],
                        owners={"5":"Secret"}, hyperlanes=[[1, 2, 3]])
        if method == "get_research_state":
            return [dict(name="x"*300, index=i) for i in range(120)]
        self.orders.append((method, params))
        if self.fail:
            raise TimeoutError
        if method == "set_paused":
            self.paused = params["paused"]
        return {"success":True}


class Install(Profile):
    def setUp(self):
        super().setUp()
        from marvin.gaming.stellaris_live import install
        self.registry.stellaris = Bridge(self.registry)
        self.deploy = install.Deployment()
        self.game = self.root/"Игра 4.6.2"
        self.game.mkdir()
        self.exe = self.game/"stellaris.exe"
        self.exe.write_bytes(b"MZ" + bytes(58) + (64).to_bytes(4,"little") + b"PE\0\0\x64\x86\x01\0" +
                             install.BUILD.to_bytes(4,"little"))
        (self.game/"launcher-settings.json").write_text('{"exePath":"./stellaris.exe"}')
        self.enterContext(patch.object(install.discovery, "known_folder", side_effect=lambda name: self.root/name))
        self.enterContext(patch.object(install.discovery, "libraries", return_value=[]))
        self.running = self.enterContext(patch.object(install.psutil, "process_iter", return_value=[]))
        self.host = SimpleNamespace(manual={"stellaris":self.game}, connections=self.registry,
                                    authorize=Mock(return_value=4), stellaris=self.deploy)
        self.kit = self.deploy.location()/"kit"

    def change(self, verb):
        from marvin.gaming.panel import command as panel_command
        return panel_command(self.host, command("stellaris_"+verb, game_id="stellaris", folder=str(self.game)))

    def test_owner_lifecycle(self):
        self.assertTrue(self.deploy.panel(self.host)["ready"])
        sid = self.change("install")["source_id"]
        self.assertEqual(self.change("install")["source_id"], sid)
        self.assertTrue(self.deploy.panel(self.host)["installed"])
        self.assertFalse(self.registry.items[sid].permit.external)
        self.assertFalse(self.registry.items[sid].permit.effects)
        self.assertFalse(list(self.kit.rglob("*.js")))
        docs = self.root/"Documents"/"Paradox Interactive"/"Stellaris"
        docs.mkdir(parents=True)
        load = docs/"dlc_load.json"
        original = b'{"enabled_mods":["mod/b.mod","mod/a.mod"],"disabled_dlcs":["dlc/x"]}'
        load.write_bytes(original)
        with patch("marvin.gaming.stellaris_live.install.subprocess.Popen") as launch:
            self.assertEqual(self.change("launch")["source_id"], sid)
            launch.assert_called_once()
            args = launch.call_args
            self.assertEqual(args.args[0], [str(self.kit/"stl.exe"), "--game", str(self.game), "launch", "--no-notice"])
            env = args.kwargs["env"]
            self.assertEqual(env["STL_PLUGINS_DIR"], str(self.kit/"plugins"))
            settings = self.deploy.location()/"state"/"stellaris-launcher"/"playsets.json"
            play = json.loads(settings.read_text())["playsets"][0]
            self.assertEqual(play["plugins"], [dict(id="stellaris-mcp", enabled=True)])
            self.assertEqual([m["id"] for m in play["mods"]], ["mod/b.mod", "mod/a.mod"])
            self.assertNotIn("disabled_dlcs", play)
            launch.return_value.poll.return_value = None
            self.assertIn("error", self.change("remove"))
            launch.return_value.poll.return_value = launch.return_value.returncode = 0
        self.exe.write_bytes(b"new build")
        self.assertFalse(self.deploy.panel(self.host)["ready"])
        self.assertIn("error", self.change("launch"))
        (self.kit/"personal.txt").write_text("private")
        self.assertEqual(self.change("remove"), {})
        self.assertFalse(self.kit.exists())
        self.assertEqual(len(list(self.deploy.location().rglob("personal.txt"))), 1)
        self.assertFalse(list(self.deploy.location().rglob("*.dll")))
        self.assertFalse(list(self.deploy.location().rglob("*.exe")))
        self.assertIn(sid, self.registry.items)
        self.assertEqual(load.read_bytes(), original)

    def test_conflicts_and_closed_game(self):
        self.running.return_value = [SimpleNamespace(info=dict(name="Stellaris.exe"))]
        self.assertIn("error", self.change("install"))
        self.assertFalse(self.kit.exists())
        self.running.return_value = []
        self.change("install")
        dll = self.kit/"plugins"/"stellaris-mcp"/"stellaris_bridge.dll"
        dll.write_bytes(b"foreign")
        for verb in ("launch", "install", "remove"):
            self.assertIn("error", self.change(verb))
        self.assertEqual(dll.read_bytes(), b"foreign")

    @unittest.skipUnless(os.name == "nt", "Windows CLI")
    def test_bundled_cli_version(self):
        import subprocess
        self.change("install")
        result = subprocess.run([self.kit/"stl.exe", "--version"], check=True, stdout=subprocess.PIPE,
                                cwd=self.kit, timeout=10)
        self.assertIn(b"0.1.17", result.stdout)
        # Ask stl itself to validate the real package. Never start the game on CI.
        (self.game/"launcher-settings.json").write_text(json.dumps({"gameDataPath":str(self.root/"Data")}))
        with patch("marvin.gaming.stellaris_live.install.subprocess.Popen") as launch:
            self.assertIn("source_id", self.change("launch"))
            args = launch.call_args
        check = subprocess.run([*args.args[0], "--dry-run"], cwd=self.kit, env=args.kwargs["env"],
                               check=True, stdout=subprocess.PIPE, timeout=15)
        self.assertIn(b"would load stellaris-mcp", check.stdout)


class Transport(unittest.TestCase):
    def test_fragmented_utf8_and_bad_correlation(self):
        pipe = Pipe()
        chunks = [None, b'{"jsonrpc":"2.0","id":1,"result":{"name":"\xd0', b'\x90"}}\n']
        pipe.transfer = Mock(side_effect=chunks)
        self.assertEqual(pipe.call("get_status"), {"name":"А"})
        frame = pipe.transfer.call_args_list[0].args[0]
        self.assertTrue(frame.endswith(b"\n"))
        self.assertEqual(json.loads(frame)["method"], "get_status")
        pipe.transfer = Mock(side_effect=[None, b'{"jsonrpc":"2.0","id":1,"result":{}}\n'])
        with self.assertRaises(ValueError):
            pipe.call("get_status")

    @unittest.skipUnless(os.name == "nt", "Windows named pipe")
    def test_windows_byte_pipe(self):
        import _winapi as win
        from concurrent.futures import ThreadPoolExecutor
        from multiprocessing.connection import arbitrary_address
        from marvin.gaming.stellaris_live import pipe

        address = arbitrary_address("AF_PIPE")
        server = win.CreateNamedPipe(address, win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_OVERLAPPED,
                                     0, 1, 65536, 65536, 0, win.NULL)
        self.addCleanup(win.CloseHandle, server)
        self.enterContext(patch.object(pipe, "PIPE", address))
        self.enterContext(patch.object(pipe.psutil.Process, "exe", return_value="stellaris.exe"))
        self.enterContext(patch.object(pipe, "check_build"))
        pending = win.ConnectNamedPipe(server, overlapped=True)
        with Pipe() as client:
            self.assertEqual(client.pid, os.getpid())
            pending.GetOverlappedResult(True)
            with ThreadPoolExecutor(1) as pool:
                reply = pool.submit(client.call, "get_attention")
                request, _ = win.ReadFile(server, 4096, overlapped=True)
                self.assertEqual(win.WaitForSingleObject(request.event, 3000), win.WAIT_OBJECT_0)
                request.GetOverlappedResult(True)
                self.assertEqual(json.loads(request.getbuffer())["method"], "get_attention")
                raw = b'{"jsonrpc":"2.0","id":1,"result":{"paused":true}}\n'
                write, _ = win.WriteFile(server, raw, overlapped=True)
                write.GetOverlappedResult(True)
                self.assertEqual(reply.result(timeout=4), {"paused": True})

    def test_catalogue(self):
        self.assertEqual(len(CATALOG), 126)
        self.assertEqual(sum(v["kind"] == "read" for v in CATALOG.values()), 50)
        for key, entry in CATALOG.items():
            Draft7Validator.check_schema(entry["schema"])
            with self.assertRaises(ValueError):
                validate(key, {}, "action" if entry["kind"] == "read" else "read")
        for name, args in [("set_speed", {"speed":5}), ("get_species", {"mode":"galaxy"}),
                           ("get_situation_log", {"player_only":False}), ("get_status", {"extra":0})]:
            with self.assertRaises(ValueError):
                validate(name, args, CATALOG[name]["kind"])


class Stream(Profile):
    def setUp(self):
        super().setUp()
        self.game = Game()
        self.bridge = self.registry.stellaris = Bridge(self.registry, lambda: self.game)
        self.item = self.grant(self.bind("stellaris_live"))
        self.collect()

    def collect(self):
        changed = self.bridge.collect(self.item, self.access.generation("gaming_read"))
        self.registry.health[self.item.id] = "ready"
        return changed

    def query(self, method, params=None, cursor=None):
        return execute(self.registry, Query(source_id=self.item.id, stellaris={
            "method":method, "params":params or {}}, cursor=cursor), delivery=False)

    def test_perspective_and_session(self):
        self.assertFalse(self.collect())
        self.assertNotIn("Secret", str(self.query("get_contacts")))
        self.assertNotIn("Secret", str(self.query("get_galaxy_map")))
        self.assertIn("researcher", str(self.query("get_planet_jobs", {"planet_id":7})))
        for method, params in [("get_planet_jobs", {"planet_id":8}), ("set_paused", {"paused":True}),
                               ("run_console", {}), ("get_system", {"system_id":2})]:
            with self.assertRaises(ValueError):
                self.query(method, params)
        self.assertEqual(self.game.orders, [])
        self.assertIsNone(self.bridge.assistant(54, None))
        _, info, guard = self.bridge.assistant(55, None)
        self.assertIn("marvin_gaming_query_state", info["tools"])
        page = self.query("get_research_state")
        self.assertTrue(page.next_cursor)
        again = self.query("get_research_state", cursor=page.next_cursor)
        self.assertEqual(again.detail.observed, page.detail.observed)
        self.assertEqual(again.detail.offset, len(page.detail.parts))
        self.game.date = "2200.01.01"
        self.assertTrue(self.collect())
        with self.assertRaises(ValueError):
            guard()
        with self.assertRaisesRegex(ValueError, "cursor_expired"):
            self.query("get_research_state", cursor=page.next_cursor)
        history = execute(self.registry, History(source_id=self.item.id), delivery=False)
        self.assertEqual(len({record.session for record in history.items}), 2)
        self.grant(self.item, "external", False)
        with self.assertRaises(ValueError):
            self.query("get_status")


    def prepare(self, name, params):
        step = Command(effect="stellaris_command", subject=name, arguments={"params": params})
        self.bridge.validate(step)
        draft = GamingStep(effect=step.effect, subject=name, description=name,
                           arguments_json=canonical(step.model_dump()))
        saved = self.bridge.intent(self.item, self.bridge.point, step, draft)
        return SimpleNamespace(steps=(saved,)), step

    def test_contextual_replacement_is_never_dispatched(self):
        self.game.pending = [{"kind":"event", "window_id":10}]
        for method, params, rpc, before, after in [
            ("cancel_research", {"area":0}, "get_research_state", research("tech_a"), research("tech_b")),
            ("select_research", {"area":"physics", "tech_key":"tech_c"}, "get_research_state",
                research("tech_a"), research("tech_b")),
            ("open_notification", {"index":0}, "get_notifications", notice("Mars"), notice("Earth")),
            ("open_notification", {"index":0}, "get_notifications", notice("Mars"), []),
            ("open_alert", {"alert_id":4}, "get_alerts", alert("A"), alert("B")),
            ("resolve_event", {"window_id":10, "option_index":1}, "get_active_events",
                event("first"), event("second")),
            ("resolve_event", {"window_id":10, "option_index":1}, "get_active_events",
                event("first"), event("first", "Attack")),
            ("launch_council_agenda", {}, "get_government", agenda("a"), agenda("b")),
            ("set_council_agenda", {"agenda_key":"c"}, "get_government", agenda("a"), agenda("b")),
            ("set_monthly_trade", {"order_id":1, "cancel":True}, "get_market", trade("food"), trade("alloys")),
            ("cancel_terraforming", {"planet_id":7}, "get_terraforming_options", terra("ocean"), terra("hive")),
            ("start_terraforming", {"planet_id":7,"link_index":3}, "get_terraforming_options",
                terra("ocean"), terra("hive")),
            ("set_district_zone", {"planet_id":7,"district_id":5,"slot":0,"zone_key":"new"},
                "get_available_district_zones", district(9), district(11)),
            ("build_building", {"planet_id":7, "building_key":"lab"}, "get_buildable_buildings",
                buildings(1), buildings(2)),
            ("clear_blocker", {"planet_id":7, "deposit_key":"rock"}, "get_clearable_blockers",
                blockers(1), blockers(2)),
            ("embark_all_armies", {"planet_id":7}, "get_planet_armies", armies(1), armies(2)),
            ("research_anomalies", {"fleet_id":4,"system_id":7}, "get_system", anomalies(1), anomalies(2)),
            ("cancel_fleet_orders", {"fleet_ids":[5]}, "get_military_fleets", fleet("Mars"), fleet("Earth")),
            ("collect_data", {"fleet_id":4,"system_id":7}, "get_system",
                dict(special_projects=[dict(id=3,kind="a")]), dict(special_projects=[dict(id=4,kind="a")])),
            ("assign_leader", {"leader_id":7,"slot":"council","target_id":3}, "get_government",
                council(1), council(2)),
            ("apply_species_template", {"template_species_id":7}, "get_species_modification_info",
                species("one"), species("two")),
            ("upgrade_building", {"planet_id":7,"building_id":2}, "get_planet_details",
                building("a"), building("b")),
            ("reinforce_fleet", {"fleet_id":5}, "get_fleets", template(9), template(11)),
            ("upgrade_fleet", {"fleet_id":5}, "get_fleets", template(9), template(11)),
            ("build_ship", {"system_id":2,"design_id":5}, "get_buildable_ships", yard(6), yard(7)),
            ("delete_ship_design", {"design_id":5}, "get_ship_designs", designs("A"), designs("B")),
        ]:
            with self.subTest(method=method):
                self.game.responses[rpc] = before
                plan, step = self.prepare(method, params)
                self.assertTrue(plan.steps[0].summary)
                self.game.responses[rpc] = after
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    self.bridge.apply(self.item, plan, step, lambda: None)
                self.assertEqual(self.game.orders, [])

    def test_missing_and_duplicate_targets_cannot_be_prepared(self):
        for rows in [[], notice("A") + notice("B")]:
            self.game.responses["get_notifications"] = rows
            with self.assertRaisesRegex(ValueError, "stale_target"):
                self.prepare("open_notification", {"index":0})
        self.game.responses["get_research_state"] = research(None)
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.prepare("cancel_research", {"area":"physics"})
        self.assertEqual(self.game.orders, [])

    def test_pins_implicit_build_zone_and_ignores_progress(self):
        zones = self.game.responses["get_buildable_buildings"] = buildings(9)
        plan, step = self.prepare("build_building", {"planet_id":7,"building_key":"lab"})
        zones["zones"].append({"zone_id":11,"zone":"other","can_build":True})
        self.bridge.apply(self.item, plan, step, lambda: None)
        self.assertEqual(self.game.orders[0][1]["slot_index"], 9)
        self.assertNotIn("slot_index", step.arguments.params)
        gov = self.game.responses["get_government"] = agenda("abc")
        plan, step = self.prepare("launch_council_agenda", {})
        gov["agenda"]["progress"] = 95
        self.game.date = "2240.02.02"
        self.assertTrue(self.collect())
        self.bridge.apply(self.item, plan, step, lambda: None)
        self.assertEqual(self.game.orders[1], ("launch_council_agenda", {}))


def research(key):
    return dict(physics=dict(current=dict(is_researching=bool(key), key=key), candidates=[dict(key="tech_c")]))


def notice(param):
    return [dict(index=0, type="battle", title_key="report", param=param, can_click=True)]


def alert(title):
    return [dict(alert_id=4, type="idle", title=title, description="", tooltip="")]


def event(key, text="Agree"):
    return [dict(window_id=10, title="Treaty", event_key=key, description="Details",
                 options=[dict(index=1, text=text, is_valid=True)])]


def agenda(key):
    return dict(agenda=dict(key=key, progress=50))


def trade(resource):
    return dict(monthly_trades=[dict(order_id=1, resource=resource, action="buy", amount=10, max_unit_price=0)])


def terra(key):
    return dict(current_planet_class="arid", is_terraforming=True, current_process=dict(target_planet_class=key),
                options=[dict(link_index=3, target_planet_class=key)])


def district(zone):
    return dict(districts=[dict(district_id=5, district_type="city", slots=[dict(slot=0, zone_id=zone, zone="old")])])


def buildings(zone):
    return dict(zones=[dict(zone_id=zone, zone="city", can_build=True)])


def blockers(rock):
    return dict(blockers=[dict(deposit_id=rock, key="rock")])


def armies(army):
    return dict(stationed_armies=[dict(army_id=army, is_defense=False)])


def anomalies(planet):
    return dict(intel=4, planets=[dict(id=planet, anomaly=dict(key="anomaly"))])


def fleet(order):
    return dict(fleets=[dict(fleet_id=5, status=order)])


def council(leader):
    return dict(council_seats=[dict(position_id=3, position_key="science", leader=dict(id=leader))])


def species(trait):
    return dict(species_id=7, key="human", base_species_id=1, current_traits=[dict(key=trait)])


def building(key):
    return dict(districts=[dict(zones=[dict(buildings=[dict(id=2,key=key)])])])


def template(design):
    return dict(fleets=[dict(fleet_id=5, template_id=1, designs=[dict(design_id=design, target_quota=10)])])


def yard(base):
    return dict(starbase_id=base, queue_id=7, buildable=[dict(design_id=5,name="A",ship_size="science")])


def designs(name):
    return dict(designs=[dict(design_id=5, name=name)])


class StellarisWire(WireHarness):
    runtime_jobs = True

    async def asyncSetUp(self):
        import test_probe
        create = test_probe.create_server

        def capture(*args, **kwargs):
            self.gateway = create(*args, **kwargs)
            return self.gateway

        with patch.object(test_probe, "create_server", capture):
            await super().asyncSetUp()

    async def test_sol_and_dot_scoped_proposals(self):
        from marvin.desktop.assistant import Turn

        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        registry = self.registry.modules["gaming"].connections
        game = Game()
        registry.stellaris.connect = lambda: game
        sid = registry.configure(command("connect", adapter="stellaris_live"))["source_id"]
        owner = SimpleNamespace(modules=self.registry.modules, gateway=self.gateway, desktop=Mock())
        bound = SimpleNamespace(source_id="a"*32, window=SimpleNamespace(process="stellaris.exe", pid=55))

        async def turn_for(route):
            cmd = SimpleNamespace(route=route, generation="b"*32, panel_token="c"*64, question="Pause")
            turn = Turn(owner, cmd, bound, 1, None)
            turn.require_available = Mock()  # No desktop, account or external Dot receiver here.
            turn.game_id, turn.source, turn.tools = await asyncio.to_thread(turn.read_source)
            turn.sent = True
            return turn

        async def permit(right):
            registry.configure(command("permit", source_id=sid, right=right, enabled=True))
            async with asyncio.timeout(8):
                while registry.health.get(sid) != "ready":
                    await asyncio.sleep(.05)

        await permit("external")
        prepare = "marvin_gaming_prepare_action"
        self.assertNotIn(prepare, (await turn_for("codex")).tools)
        await permit("stellaris_command")
        async with self.connect() as peer:
            for route in ("codex","dot"):
                turn = await turn_for(route)
                self.assertIn(prepare, turn.tools)
                self.assertNotIn("marvin_gaming_request_refresh", turn.tools)
                scope = turn.source[1]["scope"]

                async def call(name, **args):
                    tool = "marvin_gaming_" + name
                    if route == "codex":
                        return json.loads(await turn.query(tool, args))["data"]
                    result = await peer.call_tool(tool, dict(source_id=sid, stream="main", scope=scope, **args))
                    self.assertFalse(result.isError, result.content)
                    return result.structuredContent["data"]

                catalog = await call("query_state", stellaris={"method":"catalog"})
                self.assertIn("build_ship", str(catalog["detail"]))
                listed = await call("list_actions")
                proposal = await call("prepare_action", effect="stellaris_command", subject="set_paused",
                    idempotency_key=route, view_revision=listed["origin"]["view_revision"],
                    arguments=dict(params=dict(paused=True)))
                self.assertEqual(proposal["state"], "awaiting_approval")
                self.assertEqual(game.orders, [] if route=="codex" else [("set_paused", {"paused":True})])
                oid = proposal["operation_id"]
                self.ops.decide(oid, proposal["digest"], True)
                self.jobs.wake.set()
                async with asyncio.timeout(8):
                    while self.ops.get(oid).state in ("approved", "running"):
                        await asyncio.sleep(.05)
                self.assertEqual((await call("get_action", operation_id=oid))["receipt"]["status"], "applied")
                registry.stellaris.scopes.pop(scope)
                stale = await peer.call_tool("marvin_gaming_list_actions", dict(source_id=sid, stream="main", scope=scope))
                self.assertTrue(stale.isError)
                if route == "codex":
                    async with asyncio.timeout(8):
                        while registry.stellaris.point.view_revision == listed["origin"]["view_revision"]:
                            await asyncio.sleep(.05)
        self.assertEqual(len(game.orders), 2)
        self.access.set_grant("operations", False)
        self.assertNotIn(prepare, (await turn_for("codex")).tools)

    async def test_mcp_operations(self):
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        registry = self.registry.modules["gaming"].connections
        game = Game()
        registry.stellaris.connect = lambda: game
        sid = registry.configure(command("connect", adapter="stellaris_live"))["source_id"]
        for right in ("external", "stellaris_command"):
            registry.configure(command("permit", source_id=sid, right=right, enabled=True))
        async with asyncio.timeout(8):
            while registry.health.get(sid) != "ready":
                await asyncio.sleep(.05)
        async with self.connect() as peer:
            async def call(tool, **kw):
                result = await peer.call_tool("marvin_gaming_"+tool, dict(source_id=sid, **kw))
                self.assertFalse(result.isError, result.content)
                return result.structuredContent["data"]

            page = await call("query_state", stellaris={"method":"catalog"})
            self.assertIn("build_ship", str(page["detail"]))
            self.assertIn("paused", str(await call("query_state", stellaris={
                "method":"describe", "params":{"name":"set_paused"}})))
            self.assertIn("researcher", str(await call("query_state", stellaris={
                "method":"get_planet_jobs", "params":{"planet_id":7}})))
            state = await call("query_state", schema_id="stellaris.balance.v1")
            self.assertEqual(state["items"][0]["data"]["net"], -3)
            for i, subject in enumerate(("cancel_research", "open_notification", "cancel_research")):
                game.responses.update(get_research_state=research("tech_a"), get_notifications=notice("Mars"))
                params = {"index":0} if i == 1 else {"area":"physics"}
                listed = await call("list_actions")
                args = dict(effect="stellaris_command", subject=subject, idempotency_key="context"+str(i),
                            view_revision=listed["origin"]["view_revision"], arguments={"params":params})
                plan = await call("prepare_action", **args)
                oid = plan["operation_id"]
                self.assertIn("Mars" if i == 1 else "tech_a", self.ops.get(oid).plan.steps[0].summary)
                if i < 2:
                    game.responses.update(get_research_state=research("tech_b"), get_notifications=notice("Earth"))
                    self.assertEqual(plan, await call("prepare_action", **args))
                else:
                    game.date = "2240.02.02"
                    game.energy = 999
                    game.responses["get_research_state"]["physics"]["current"]["progress"] = 80
                    game.responses["get_research_state"]["society"] = {"current": {"key":"tech_x"}}
                    async with asyncio.timeout(8):
                        while registry.stellaris.point.view_revision == args["view_revision"]:
                            await asyncio.sleep(.05)
                self.ops.decide(oid, plan["digest"], True)
                self.jobs.wake.set()
                async with asyncio.timeout(8):
                    while self.ops.get(oid).state in ("approved", "running"):
                        await asyncio.sleep(.05)
                result = await call("get_action", operation_id=oid)
                if i < 2:
                    self.assertEqual(result["error"], "stale_target", result)
                    self.assertEqual(game.orders, [])
                else:
                    self.assertEqual(result["state"], "succeeded", result)
                    self.assertEqual(result["receipt"]["status"], "accepted")
                    self.assertEqual(game.orders, [(subject, params)])
            game.orders.clear()
            for i, decision in enumerate(("deny", "approve", "timeout", "reload")):
                listed = await call("list_actions")
                args = dict(effect="stellaris_command", subject="set_paused", idempotency_key="test"+str(i),
                            view_revision=listed["origin"]["view_revision"], arguments={"params":{"paused":True}})
                plan = await call("prepare_action", **args)
                self.assertEqual(plan, await call("prepare_action", **args))
                oid = plan["operation_id"]
                game.fail = decision == "timeout"
                if decision == "reload":
                    game.capital += 1
                self.ops.decide(oid, plan["digest"], decision != "deny")
                self.jobs.wake.set()
                async with asyncio.timeout(8):
                    while self.ops.get(oid).state in ("approved", "running"):
                        await asyncio.sleep(.05)
                result = await call("get_action", operation_id=oid)
                expected = dict(deny="cancelled", approve="succeeded", timeout="needs_review", reload="failed")
                self.assertEqual(result["state"], expected[decision], result)
                if decision == "approve":
                    self.assertEqual(result["receipt"]["status"], "applied")
                    # Wait for the collector to publish this change before selecting the next revision.
                    async with asyncio.timeout(8):
                        while registry.stellaris.point.view_revision == args["view_revision"]:
                            await asyncio.sleep(.05)
                    clock = await call("query_state", subject="clock")
                    self.assertTrue(clock["items"][0]["data"]["paused"])
            self.assertEqual(game.orders, [("set_paused", {"paused":True})]*2)
