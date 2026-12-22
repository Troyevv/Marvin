"""Real Gaming/Operations and MCP transport with a synthetic substitute for the Windows game."""

import asyncio
import json
import os
import unittest
from unittest.mock import Mock, patch

from jsonschema import Draft7Validator

from test_gaming_platform import Profile, command
from test_probe import WireHarness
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

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def call(self, method, **params):
        if method == "get_status":
            return dict(in_game=True, screen="in_game", is_paused=self.paused, speed=2,
                        date=dict(formatted=self.date), pending_events=[], resources={
                            "energy": dict(stockpile=90, net=-3, expense=8, income=5)})
        if method == "get_galaxy_overview":
            return dict(player=dict(country_id=0, capital_system_id=self.capital, capital_system="Sol"))
        if method == "get_sectors":
            return dict(sectors=[dict(colonies=[dict(planet_id=7)])])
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


class StellarisWire(WireHarness):
    runtime_jobs = True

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
