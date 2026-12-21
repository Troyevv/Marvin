"""X4 deterministic peer, never uses an installed game or a live profile."""
from pathlib import Path
import tempfile
import time
import unittest

from marvin.gaming.protocol.collect import ActionRequest
from marvin.gaming.x4_live.producer import Producer


class Peer:
    paused = False
    session = "a" * 32
    writes = 0
    result = "applied"

    def require_ready(self):
        pass

    def call(self, op, args, session):
        assert self.session == session
        if op == "sample":
            ship = dict(schema_id="x4.ship.v1", name="Корабль", ship_id="18446744073709551614",
                        owned=True, pilot=True)
            station = dict(schema_id="x4.station.v1", name="Штаб", station_id="2", owned=True)
            return dict(campaign="first", control=[ship, station], fleet=[ship], stations=[station], economy=[])
        if op == "action":
            self.writes += 1
            if self.result == "lost":
                raise TimeoutError
            return dict(status="accepted")
        assert op == "verify"
        return dict(status=self.result, evidence="310")


class X4Peer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.peer = Peer()
        self.args = (self.peer, Path(folder.name)/"receipts.json", {}, ["x4_queue_dock"])
        self.prod = Producer(*self.args)
        self.prod.sample()
        self.req = ActionRequest(version=1, producer="marvin_x4", game="x4", stream="control",
            nonce="a"*32, operation_id="b"*32, digest="c"*64, expires=int(time.time())+15,
            epoch=self.prod.epoch, session=self.peer.session, branch=self.peer.session, campaign="first",
            revision=1, effect=dict(effect="x4_queue_dock", subject="18446744073709551614",
                                    arguments=dict(station_id="2")))

    def test_receipt_survives_restart(self):
        self.assertEqual(self.prod.request("action", self.req).status, "applied")
        for route in ("action", "receipt"):
            self.assertEqual(Producer(*self.args).request(route, self.req).status, "applied")
        self.assertEqual(self.peer.writes, 1)

    def test_lost_reply_is_not_replayed(self):
        self.peer.result = "lost"
        with self.assertRaises(TimeoutError):
            self.prod.request("action", self.req)
        self.assertEqual(Producer(*self.args).request("action", self.req).status, "unknown")
        self.assertEqual(self.peer.writes, 1)

    def test_pause_reload_expiry(self):
        self.peer.paused = True
        self.assertEqual(self.prod.request("action", self.req).status, "rejected")
        self.peer.paused = False
        self.req.operation_id, self.req.expires = "d"*32, 0
        self.assertEqual(self.prod.request("action", self.req).status, "rejected")
        self.req.operation_id, self.req.expires = "e"*32, int(time.time())+15
        self.peer.session = "f"*32
        self.assertEqual(self.prod.request("action", self.req).status, "rejected")
        self.assertFalse(self.peer.writes)


class Telemetry(unittest.TestCase):
    def test_lua_nil_fields(self):
        # Actual Lua JSON encoding omits nil keys, e.g. for an internal transfer.
        from marvin.gaming.x4_live.producer import Feed
        feed = Feed()
        scope = dict(version=1, game="x4", producer="marvin_x4", stream="economy",
                     campaign="world", branch="branch", session="one", stream_epoch=1)
        quote = dict(schema_id="x4.trade_offer.v1", offer_id="77", station_id="2", ship_id="1",
                     name="Штаб", exchange=True, side="buy", ware_id="ore", quantity=6,
                     volume_m3=2, transport="solid", available=True)
        ambient = dict(schema_id="x4.ambient.v1", game_seconds=0, paused=False, frame_ms=1234,
                       ships=1, stations=1, incomplete=False)
        feed.observe([quote.copy(), ambient.copy()], scope, False)
        data = [rec.data for rec in feed.last.records]
        self.assertIsNone(data[0].unit_price)
        self.assertIsNone(data[1].balance)
        feed.observe([quote | dict(unit_price=0), ambient | dict(balance=0)], scope, False)
        self.assertEqual(feed.last.records[0].data.unit_price, 0)
        self.assertEqual(feed.last.records[1].data.balance, 0)

    def test_scope_and_delta(self):
        from marvin.gaming.x4_live.producer import Feed
        feed = Feed()
        scope = dict(version=1, game="x4", producer="marvin_x4", stream="stations",
                     campaign="world", branch="branch", session="one", stream_epoch=1)
        rows = [dict(schema_id="x4.station_stock.v1", container_id="234", ware_id=f"ware{i}",
                     quantity=i, reserved=None, volume_m3=3, transport="solid") for i in range(120)]
        feed.observe(rows, scope, False)
        self.assertEqual(len(feed.read(None, True).records), 120)
        feed.observe(rows, scope, False)
        self.assertEqual(feed.read(120, False).records, [])
        rows[1] = rows[1] | dict(quantity=0)
        feed.observe(rows, scope, False)
        self.assertEqual(feed.position, 121)
        self.assertIsNone(feed.last.records[0].data.reserved)
        self.assertEqual(feed.last.records[0].data.quantity, 0)
        feed.observe(rows[1:], scope, False)
        self.assertTrue(feed.last.snapshot)
        self.assertFalse(feed.last.complete)
        with self.assertRaises(ValueError):
            feed.observe(rows + rows[:1], scope, False)


class Plans(unittest.TestCase):
    def test_closed_contracts_and_limits(self):
        from marvin.gaming.protocol.domain import EFFECT, Entity
        from marvin.gaming.protocol.x4 import validate_effect
        from marvin.gaming.x4_live.producer import key
        from marvin.gaming.protocol.actions import Prepare
        import json
        ship = "18446744073709551614"
        data = Peer().call("sample", {}, Peer.session)["control"] + [
            dict(schema_id="x4.rule.v1", rule_id=2, name="Свои"),
            dict(schema_id="x4.station_stock.v1", container_id="2", ware_id="ore", quantity=8,
                 reserved=0, volume_m3=2, transport="solid", sell_rule=0),
            dict(schema_id="x4.production_module.v1", station_id="2", module_id="11", name="Модуль",
                 paused=False, state="waitingforresources", cause="resources", products=[], inputs=[]),
            dict(schema_id="x4.ship_order.v1", order_id="22", ship_id=ship, order="DockAndWait",
                 state="setup", marvin=True, index=2),
        ]
        data[1]["sector_id"] = "5"
        for exchange in [True, False]:
            data.append(dict(schema_id="x4.trade_offer.v1", offer_id="31" if exchange else "32",
                station_id="2", ship_id=ship, name="Штаб", exchange=exchange, side="buy", ware_id="ore",
                quantity=5, unit_price=150, volume_m3=2, transport="solid", available=True))
        rows = [Entity(kind="entity",version=1,position=i,occurred_ms=None,subject=key(d),data=d)
                for i,d in enumerate(data)]
        examples = json.loads((Path(__file__).parents[1]/"docs/integration/Marvin-Gaming/x4-examples.json").read_text())
        self.assertEqual(len(examples), 8)
        for example in examples:
            query = Prepare.model_validate(example)
            effect = EFFECT.validate_python(query.model_dump(include={"effect","subject","arguments"}))
            self.assertTrue(validate_effect(effect, rows))
            with self.assertRaises(ValueError):
                validate_effect(effect, [])
            with self.assertRaises(ValueError):
                Prepare.model_validate(example | {"arguments":example["arguments"] | {"lua":"text"}})
            if effect.effect == "x4_queue_trade":
                with self.assertRaises(ValueError):
                    validate_effect(effect.model_copy(update={"arguments":effect.arguments.model_copy(
                        update={"unit_price_limit":149})}), rows)


class DeploymentCases(unittest.TestCase):
    def setUp(self):
        from marvin.gaming.x4_live.install import Deployment
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.game = base/"common"/"Тест X4"
        self.game.mkdir(parents=True)
        (base/"appmanifest_392160.acf").write_text(
            '"appid" "392160"\n"buildid" "27093066"\n"installdir" "Тест X4"', encoding="utf-8")
        (self.game/"X4.exe").touch()
        (self.game/"lua51_64.dll").touch()
        (base/"profile").mkdir()
        self.deployment = Deployment(base/"profile")
        self.mod = self.game/"extensions/marvin_x4"

    def change(self, verb="install"):
        self.deployment.change(str(self.game), verb, lambda: None)

    def test_change_and_rollback(self):
        self.change()
        original = self.deployment.read()["hashes"]
        self.change()
        self.assertNotEqual(self.deployment.read()["hashes"], original)
        self.change("rollback")
        self.assertEqual(self.deployment.read()["hashes"], original)
        self.change("remove")
        self.assertFalse(self.mod.exists())
        self.assertEqual({p.name for p in self.game.iterdir()}, {"extensions","X4.exe","lua51_64.dll"})

    def test_failed_swap(self):
        from unittest.mock import patch
        self.change()
        before = self.deployment.read()
        rename = Path.rename
        def fail(path, dest):
            if dest == self.mod and path.name != before.get("saved") and not hasattr(self, "failed"):
                self.failed = True
                raise OSError("locked")
            return rename(path, dest)
        with patch.object(Path, "rename", fail), self.assertRaises(OSError):
            self.change()
        self.deployment.verify(self.game, before)
        self.assertFalse(self.deployment.tx.exists())
        self.assertFalse(list(self.game.glob(".marvin-x4-*")))

    def test_foreign_content(self):
        self.mod.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.change()
        self.mod.rmdir()
        self.change()
        foreign = self.mod/"foreign"
        foreign.write_text("owner")
        with self.assertRaises(ValueError):
            self.change("remove")
        self.assertEqual(foreign.read_text(),"owner")


from test_probe import WireHarness


class X4Gateway(WireHarness):
    runtime_jobs = True

    async def test_authorized_docking_and_scope(self):
        import asyncio
        from collections import deque
        from http.server import HTTPServer
        import threading
        from unittest.mock import patch
        from marvin.core.ipc import GamingRequest
        from marvin.gaming.protocol.live_tools import Query, execute
        from marvin.gaming.x4_live.producer import Handler

        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        module = self.registry.modules["gaming"]
        registry, manager = module.connections, module.x4
        host = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(host.server_close)
        host.secret = b"x"*32
        host.seen = deque(maxlen=32)
        game = Peer()
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"receipts"
        host.producer = Producer(game, path, {}, ["x4_queue_dock"])
        threading.Thread(target=host.serve_forever, daemon=True).start()
        self.addCleanup(host.shutdown)
        for method, result in (("sync", None), ("key", host.secret), ("allowed", ["x4_queue_dock"])):
            self.enterContext(patch.object(manager,method,return_value=result))

        def command(verb, **kw):
            return registry.configure(GamingRequest(op="gaming",panel_token="1"*64,action=verb,**kw))

        sid = command("connect", adapter="x4_live", producer="marvin_x4", streams=["control"],
                      game_id="x4", folder=f"http://127.0.0.1:{host.server_port}")["source_id"]
        selector = dict(source_id=sid,stream="control")
        for right in ("external","x4_queue_dock"):
            command("permit",**selector,right=right,enabled=True)
        async with asyncio.timeout(8):
            while registry.health.get(sid) != "ready":
                await asyncio.sleep(.05)
        async with self.connect() as peer:
            async def call(name, **args):
                reply = await peer.call_tool("marvin_gaming_"+name, selector | args)
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent["data"]

            state = await call("query_state")
            self.assertEqual(len(state["items"]),2)
            info = await call("list_actions")
            self.assertEqual(info["origin"]["actions"],["x4_queue_dock"])
            intent = dict(effect="x4_queue_dock",subject="18446744073709551614",arguments={"station_id":"2"},
                          idempotency_key="test",view_revision=state["origin"]["view_revision"])
            plan = await call("prepare_action",**intent)
            self.assertEqual(game.writes,0)
            oid = plan["operation_id"]
            self.ops.decide(oid,plan["digest"],True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(oid).state in ("approved","running"):
                    await asyncio.sleep(.05)
            result = await call("get_action",operation_id=oid)
            self.assertEqual(result["state"],"succeeded",result)
            self.assertEqual(result["receipt"]["evidence"],"310")
            self.assertEqual(game.writes,1)
            with self.assertRaises(ValueError):
                execute(registry,Query(**selector,scope="unknown"),delivery=False)
            command("permit", **selector,right="external",enabled=False)
            with self.assertRaises(ValueError):
                execute(registry,Query(**selector),delivery=False)
