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
    possible = True
    refusal = None

    def require_ready(self):
        pass

    def call(self, op, args, session):
        assert self.session == session
        if op == "sample":
            ship = dict(schema_id="x4.ship.v1", name="Корабль", ship_id="18446744073709551614",
                        owned=True, pilot=True, code="KPK-189", ship_class="ship_l",
                        dock_selectable=True, occupied=False, docking=[dict(station_id="2", possible=self.possible)],
                        storage=[dict(transport="solid", capacity_m3=50, free_m3=20)])
            station = dict(schema_id="x4.station.v1", name="Штаб", station_id="2", owned=True)
            return dict(campaign="first", control=[ship, station], fleet=[ship], stations=[station], economy=[])
        if op == "action":
            self.writes += 1
            if self.refusal:
                return dict(status="rejected", evidence=self.refusal)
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

    def test_disconnected_before_dispatch(self):
        from unittest.mock import patch
        with patch.object(self.peer, "require_ready", side_effect=TimeoutError):
            receipt = self.prod.request("action", self.req)
        self.assertEqual((receipt.status, receipt.evidence), ("rejected", "x4_disconnected"))
        self.assertEqual(self.prod.request("action", self.req), receipt)
        self.assertFalse(self.peer.writes)

    def test_pair_changed_and_returned(self):
        self.peer.possible = False
        self.prod.observed = 0
        self.assertEqual(self.prod.request("action", self.req).evidence, "x4_dock_blocked")
        self.peer.possible = True
        self.prod.observed = 0
        self.req.operation_id = "d"*32
        self.assertEqual(self.prod.request("action", self.req).evidence, "stale_target")
        self.assertFalse(self.peer.writes)

    def test_unknown_game_text_is_not_evidence(self):
        self.peer.refusal = "unexpected_text"
        self.assertEqual(self.prod.request("action", self.req).evidence, "x4_refused")
        self.assertEqual(self.prod.request("action", self.req).status, "rejected")
        self.assertEqual(self.peer.writes, 1)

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
    def test_supply_estimate_is_bounded_and_only_for_own_exchange(self):
        from marvin.gaming.x4_live.overview import compact
        ship = Peer().call("sample", {}, Peer.session)["control"][0]
        ship["docking"].append(dict(station_id="3", possible=True))
        site = dict(schema_id="x4.station.v1", station_id="2", name="Штаб", owned=True)
        module = dict(schema_id="x4.production_module.v1", station_id="2", module_id="11", name="Исследования",
                      cause="resources", state="waitingforresources", inputs=[dict(ware_id="ore",quantity=20,available=4)])
        donor = dict(schema_id="x4.station_stock.v1", container_id="3", ware_id="ore", quantity=8, reserved=3)
        offer = dict(schema_id="x4.trade_offer.v1", exchange=True, station_id="3", ship_id=ship["ship_id"],
                     ware_id="ore", side="buy", volume_m3=2, transport="solid", quantity=12, available=True, name="Склад")
        rows = [ship, site, site | dict(station_id="3", name="Склад"), module, donor, offer]

        def note():
            return compact(rows, {ship["ship_id"]:ship}, True)["issues"][0]["note"]

        self.assertIn("не хватает 16", note())
        self.assertIn("Погрузка до 5", note())
        ship["storage"][0]["free_m3"] = 5
        self.assertIn("Погрузка до 2", note())
        for obj, field, value in ((site, "owned", False), (offer, "exchange", False), (donor, "reserved", None),
                                  (ship["docking"][0], "possible", False), (offer, "transport", "liquid")):
            old, obj[field] = obj[field], value
            self.assertNotIn("Погрузка", note())
            obj[field] = old
        module["inputs"][0]["available"] = None
        self.assertIn("остаток неизвестен", note())
        self.assertNotIn("Погрузка", note())

    def test_distinct_transfer_evidence(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            prod = Producer(Peer(), Path(folder)/"journal", {}, ["x4_queue_transfer","x4_queue_trade"])
            prod.sample()
            self.assertEqual(prod.actions("control"), ["x4_queue_transfer"])
            event = prod.feeds["economy"].event = Mock(return_value=True)
            for side, delta, expected in (("buy",(2,-2),"loaded"), ("sell",(-2,2),"delivered"),
                                           ("sell",(0,0),"unconfirmed"),("sell",(-2,1),"unconfirmed")):
                record = dict(ship_id="1",station_id="2",ware_id="ore",stage="reserved",quantity=2,side=side)
                prod.pending["42"] = record,(4,8)
                prod.track()
                prod.feeds["control"].rows = {k:dict(container_id=k,ware_id="ore",quantity=n)
                                              for k,n in (("1",4+delta[0]),("2",8+delta[1]))}
                prod.track()
                self.assertEqual(event.call_args.args[0]["stage"], expected)
                self.assertFalse(prod.pending)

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
            if effect.effect != "x4_queue_trade":
                from marvin.gaming.x4_live.producer import Feed
                feed = Feed()
                scope = dict(version=1, game="x4", producer="marvin_x4", stream="control",
                             campaign="world", branch="branch", session="one", stream_epoch=1)
                other = data[0] | dict(ship_id="13")
                feed.observe(data+[other], scope, True)
                feed.observe(data+[other | dict(pilot=False)], scope, True)
                self.assertTrue(feed.matches(1, effect), effect)
                altered = [d.copy() for d in data]
                index, field, value = {
                    "x4_queue_dock":(1,"owned",False), "x4_queue_move":(1,"sector_id","7"),
                    "x4_assign_commander":(0,"commander_id","2"), "x4_queue_transfer":(3,"reserved",5),
                    "x4_cancel_pending_order":(5,"index",1), "x4_set_trade_rule":(3,"sell_rule",2),
                    "x4_set_production_paused":(4,"paused",True),
                }[effect.effect]
                altered[index][field] = value
                feed.observe(altered+[other], scope, True)
                self.assertFalse(feed.matches(1, effect), effect)
                feed.observe(data+[other], scope, True)
                self.assertFalse(feed.matches(1, effect), effect)
                self.assertFalse(feed.matches(99, effect))
                feed.observe(data+[other], scope, False)
                self.assertFalse(feed.matches(4, effect))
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

    def test_cloned_profile_cannot_change_stable_install(self):
        from unittest.mock import Mock, patch
        from marvin.core.ipc import GamingRequest
        from marvin.gaming.x4_live.runtime import Manager
        self.change()
        stable = self.deployment.read()
        profile = self.deployment.profile
        (profile/".pr-testing").touch()
        host = Mock()
        host.repo.directory = profile
        items = host.connections.items = {"stable": Mock(adapter="x4_live", id="stable", source="stable"),
                                          "other": Mock(adapter="other", id="other")}
        manager = Manager(host)
        self.assertTrue(manager.testing)
        self.assertFalse(manager.bindings())
        self.assertEqual(list(items), ["other"])
        self.assertFalse(manager.deploy.read())
        with self.assertRaisesRegex(ValueError, "x4_conflict"):
            manager.deploy.change(self.game, "recover", lambda: None)
        with self.assertRaisesRegex(ValueError, "x4_conflict"):
            manager.deploy.change(self.game, "install", lambda: None)
        second = self.game.parents[1]/"test"/"common"/"Тест X4"
        second.mkdir(parents=True)
        for name in ("X4.exe","lua51_64.dll"):
            (second/name).touch()
        (second.parents[1]/"appmanifest_392160.acf").write_bytes(
            (self.game.parents[1]/"appmanifest_392160.acf").read_bytes())
        cmd = GamingRequest(op="gaming", panel_token="1"*64, action="x4_install", game_id="x4", folder=str(second))
        host.connections.configure.return_value = {"source_id":"new"}
        with patch("marvin.gaming.x4_live.runtime.choices", return_value=[str(second)]):
            manager.command(cmd)
        items.update(stable=Mock(adapter="x4_live", id="stable", source="stable"),
                     new=Mock(adapter="x4_live", id="new", source="new"))
        manager = Manager(host)
        self.assertEqual([i.source for i in manager.bindings()], ["new"])
        manager.deploy.change(second, "install", lambda: None)
        self.assertEqual(manager.deploy.read()["test_source"], "new")
        manager.deploy.change(second, "remove", lambda: None)
        self.assertEqual(self.deployment.read(), stable)
        self.deployment.verify(self.game, stable)

    def test_explicit_recovery_rotates_pair_even_on_rollback(self):
        self.change()
        old = self.deployment.read()
        self.deployment.path.unlink()
        with self.assertRaisesRegex(ValueError, "x4_conflict"):
            self.change()
        self.change("recover")
        fresh = self.deployment.read()
        self.assertNotEqual(fresh["hashes"], old["hashes"])
        self.assertEqual(fresh["focus"], {})
        self.change("rollback")
        back = self.deployment.read()
        self.assertNotEqual(back["hashes"], old["hashes"])
        self.deployment.verify(self.game, back)
        self.change("remove")

    def test_untracked_files_are_not_overwritten(self):
        self.change()
        self.deployment.path.unlink()
        for name in ("ui/game.lua", "ui/pair.lua", "MarvinX4.dll", None):
            path = self.mod/name if name else self.game/"MarvinX4.dll"
            data = path.read_bytes()
            path.write_bytes(data+b" ")
            with self.assertRaisesRegex(ValueError, "x4_conflict"):
                self.change("recover")
            self.assertEqual(path.read_bytes(), data+b" ")
            self.assertFalse(self.deployment.read())
            path.write_bytes(data)

    def test_interrupted_recovery_restores_unmanaged_pair(self):
        from unittest.mock import patch
        self.change()
        before = self.deployment.read()
        self.deployment.path.unlink()
        with patch.object(Path, "rename", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.change("recover")
        self.assertTrue(self.deployment.tx.exists())
        self.change("repair")
        self.assertFalse(self.deployment.read())
        self.deployment.verify(self.game, before)
        self.assertFalse(list(self.game.glob(".marvin-x4-*")))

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


class Headquarters(Peer):
    quantity = 10
    stopped = False

    def call(self, op, args, session):
        result = super().call(op, args, session)
        if op == "sample":
            result["stations"][0].update(code="KBM-359", sector="Край еретиков")
            result["control"].extend([
                dict(schema_id="x4.production_module.v1", station_id="2", module_id="209813",
                     paused=self.stopped, state="producing", cause="unknown", ordinal=1,
                     name="Энергоэлементы", products=[], inputs=[]),
                dict(schema_id="x4.station_stock.v1", container_id="2", ware_id="ore",
                     quantity=self.quantity, reserved=0, volume_m3=2, transport="solid"),
            ])
            result["fleet"][0]["docked"] = self.quantity % 2 == 0
        return result


class X4Gateway(WireHarness):
    runtime_jobs = True

    async def setup_peer(self, game, effect):
        import asyncio
        from collections import deque
        from http.server import HTTPServer
        import threading
        from unittest.mock import patch
        from marvin.core.ipc import GamingRequest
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
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"receipts"
        host.producer = Producer(game, path, {}, [effect])
        if isinstance(game, Headquarters):
            for i in range(10):
                game.quantity = i
                host.producer.observed = 0
                host.producer.sample()
            # First read will re-anchor revision 11 after ten samples.
        threading.Thread(target=host.serve_forever, daemon=True).start()
        self.addCleanup(host.shutdown)
        for method, result in (("sync", None), ("key", host.secret), ("allowed", [effect])):
            self.enterContext(patch.object(manager,method,return_value=result))

        def command(verb, **kw):
            return registry.configure(GamingRequest(op="gaming",panel_token="1"*64,action=verb,**kw))

        sid = command("connect", adapter="x4_live", producer="marvin_x4", streams=["control"],
                      game_id="x4", folder=f"http://127.0.0.1:{host.server_port}")["source_id"]
        selector = dict(source_id=sid,stream="control")
        for right in ("external",effect):
            command("permit",**selector,right=right,enabled=True)
        async with asyncio.timeout(8):
            while registry.health.get(sid) != "ready":
                await asyncio.sleep(.05)
        return command, registry, selector

    async def test_dock_preflight_and_signed_refusal(self):
        import asyncio
        game = Peer()
        game.possible = False
        _, registry, selector = await self.setup_peer(game, "x4_queue_dock")
        async with self.connect() as peer:
            async def prepare(key):
                reply = await peer.call_tool("marvin_gaming_query_state", selector)
                view = reply.structuredContent["data"]["origin"]["view_revision"]
                return await peer.call_tool("marvin_gaming_prepare_action", dict(**selector, effect="x4_queue_dock",
                    subject="18446744073709551614", arguments={"station_id":"2"}, idempotency_key=key,
                    view_revision=view))
            blocked = await prepare("blocked")
            self.assertIn("x4_dock_blocked", blocked.content[0].text)
            self.assertFalse(game.writes)
            game.possible = True
            game.refusal = "x4_order_locked"
            async with asyncio.timeout(10):
                while True:
                    state = await peer.call_tool("marvin_gaming_query_state", selector)
                    if '"possible":true' in state.content[0].text.replace(" ", ""):
                        break
                    await asyncio.sleep(.2)
            result = await prepare("allowed")
            plan = result.structuredContent["data"]
            oid = plan["operation_id"]
            self.assertIn("KPK-189", self.ops.get(oid).plan.steps[0].summary)
            self.ops.decide(oid,plan["digest"],True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(oid).state in ("approved","running"):
                    await asyncio.sleep(.05)
            op = await peer.call_tool("marvin_gaming_get_action", dict(**selector, operation_id=oid))
            self.assertEqual(op.structuredContent["data"]["error"], "x4_order_locked")
            self.assertEqual(game.writes, 1)

    async def test_authorized_docking_and_scope(self):
        import asyncio
        from marvin.gaming.protocol.live_tools import Query, execute
        game = Peer()
        command, registry, selector = await self.setup_peer(game, "x4_queue_dock")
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


    async def test_pause_keeps_approval_11_to_14(self):
        import asyncio
        from marvin.gaming.protocol.stream import current
        from marvin.gaming.x4_live.overview import recent
        game = Headquarters()
        effect = "x4_set_production_paused"
        command, reg, selector = await self.setup_peer(game, effect)
        item = reg.resolve(selector["source_id"], "control")
        async with self.connect() as peer:
            async def call(name, **args):
                reply = await peer.call_tool("marvin_gaming_"+name, selector | args)
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent["data"]

            async def revision(number):
                async with asyncio.timeout(6):
                    while current(reg, item).revision < number:
                        await asyncio.sleep(.05)
                self.assertEqual(current(reg, item).revision, number)

            await revision(11)
            intent = dict(effect=effect, subject="209813", arguments=dict(paused=True),
                          idempotency_key="pause", view_revision=current(reg, item).view_revision)
            plan = await call("prepare_action", **intent)
            oid = plan["operation_id"]
            for number in (12,13,14):
                game.quantity += 1
                await revision(number)
                pending = self.ops.pending()
                self.assertEqual(pending["digest"], plan["digest"])
                self.assertIn("KBM-359", pending["plan"]["steps"][0]["summary"])
            self.assertEqual(game.writes, 0)
            self.ops.decide(oid, plan["digest"], True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(oid).state in ("approved","running"):
                    await asyncio.sleep(.05)
            result = await call("get_action", operation_id=oid)
            self.assertEqual(result["state"], "succeeded", result)
            self.assertEqual((await call("prepare_action", **intent))["operation_id"], oid)
            self.assertEqual(game.writes, 1)
            intent.update(idempotency_key="changed", view_revision=current(reg, item).view_revision)
            changed = await call("prepare_action", **intent)
            game.stopped = True
            await revision(15)
            self.assertIsNone(self.ops.pending())
            rejected = self.ops.get(changed["operation_id"])
            self.assertEqual((rejected.state, rejected.error), ("cancelled","stale_target"))
            history = recent(self.registry.modules["gaming"], item.source)
            self.assertEqual([x["state"] for x in history], ["cancelled", "succeeded"])
            self.assertEqual(game.writes, 1)
            game.stopped = False
            await revision(16)
            intent.update(idempotency_key="race", view_revision=current(reg, item).view_revision)
            race = await call("prepare_action", **intent)
            game.stopped = True
            await revision(17)
            self.ops.decide(race["operation_id"], race["digest"], True)
            details = self.ops.local_details(race["operation_id"])
            self.assertEqual(details["error"], "stale_target")
            self.assertFalse(details["denied"])
            self.assertEqual(game.writes, 1)


class Picker(unittest.TestCase):
    def test_scoped_pages(self):
        from marvin.gaming.x4_live.directory import Directory
        directory = Directory()
        for start in range(0, 1800, 24):
            rows = [dict(key=str(i+1), name="Меркурий", code=f"RBT-{i:04}", sector="Край еретиков",
                         fleet="Снабжение" if i%2 else "") for i in range(start,start+24)]
            directory.accept(dict(session="a", epoch=1, directory=dict(kind="ships",items=rows,start=start,total=1800)))
        page = directory.search("fleet","край снабж",2,{"fleet"},"a")
        self.assertEqual((page["count"],len(page["items"]),page["more"]), (900,12,True))
        self.assertEqual(directory.search("ships","rbt-1799",0,{"fleet"},"a")["items"][0]["key"], "1800")
        self.assertFalse(directory.search("ships","",0,{"stations"},"a"))
        self.assertFalse(directory.search("ships","",0,{"fleet"},"b"))
        directory.accept(dict(session="a",epoch=2))
        self.assertEqual(directory.search("ships","",0,{"fleet"},"a")["count"], 0)

    def test_steam_single_manifest(self):
        from unittest.mock import patch
        from marvin.gaming.x4_live.runtime import choices
        library = Path(self.enterContext(tempfile.TemporaryDirectory()))
        apps = library/"steamapps"
        (apps/"common/X4 Foundations").mkdir(parents=True)
        (apps/"common/X4 Foundations/X4.exe").touch()
        (apps/"appmanifest_392160.acf").write_text('"appid" "392160" "StateFlags" "4" "installdir" "X4 Foundations"')
        (apps/"appmanifest_11.acf").write_bytes(b"\xff")
        with patch("marvin.gaming.discovery.libraries",return_value=[library]):
            self.assertEqual(choices({}), [str((apps/"common/X4 Foundations").resolve())])


class Overview(WireHarness):
    runtime_jobs = True

    async def test_assistant_read_scopes_and_world_change(self):
        from unittest.mock import Mock, patch
        from marvin.core.ipc import GamingRequest
        from marvin.core.models import now
        from marvin.desktop.assistant import Turn
        from marvin.gaming.protocol.live_tools import Query, History, execute
        from marvin.gaming.protocol.stream import ingest, current
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        module = self.registry.modules["gaming"]
        manager, reg = module.x4, module.connections
        self.enterContext(patch.object(manager, "sync"))
        self.enterContext(patch.object(manager, "child", Mock(poll=lambda:None)))
        self.enterContext(patch.object(manager, "pid", 123))
        cmd = GamingRequest(op="gaming", panel_token="1"*64, action="connect", game_id="x4",
                            adapter="x4_live", producer="marvin_x4", streams=["fleet"],
                            folder="http://127.0.0.1:48766")
        source = reg.configure(cmd)["source_id"]
        grant = cmd.model_copy(update=dict(action="x4_access", source_id=source, right="external", enabled=True))
        self.assertIsNone(manager.assistant(123))
        reg.configure(grant)
        item, = manager.bindings()
        producer = Producer(Peer(), module.repo.directory/"receipts", {}, [])
        producer.sample()
        ingest(reg, item, reg.authorize(item, "collect"), producer.feeds["fleet"].last)
        reg.health[item.id], reg.confirmed[item.id] = "ready", now()
        point = reg.x4_points[item.id] = current(reg, item)
        self.assertIsNone(manager.assistant(124))
        for route in ("codex", "dot"):
            turn = Mock(game_id="x4", route=route, sent=True, answered=False)
            turn.bound.window.process, turn.bound.window.pid = "X4.exe", 123
            turn.owner.modules = {"gaming": module}
            turn.owner.gateway.read_tool_spec.return_value = {"readOnly":True}
            _, (_, info, check), tools = Turn.read_source(turn)
            self.assertEqual(set(tools), {"marvin_gaming_query_state","marvin_gaming_query_history"})
            self.assertEqual(info["session"], point.session)
            query = Query(source_id=source, stream="fleet", scope=info["scope"])
            self.assertTrue(execute(reg, query, delivery=False).items)
            with self.assertRaises(ValueError):
                execute(reg, History(**query.model_dump(),branch="alien"), delivery=False)
            reg.x4_points[item.id] = point.model_copy(update=dict(session="next"))
            with self.assertRaises(ValueError):
                check()
            reg.x4_points[item.id] = point
            turn.answered = True
            with self.assertRaises(ValueError):
                execute(reg, query, delivery=False)
            manager.scopes.pop(info["scope"])
        reg.configure(grant.model_copy(update=dict(enabled=False)))
        with self.assertRaises(ValueError):
            check()

    async def test_store_to_owner_and_revocation(self):
        from unittest.mock import Mock, patch
        from marvin.core.ipc import GamingRequest
        from marvin.core.models import now
        from marvin.gaming.protocol.stream import ingest
        from marvin.gaming.protocol.x4 import STREAMS
        from marvin.gaming.x4_live.overview import overview
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        module = self.registry.modules["gaming"]
        manager = module.x4
        reg = module.connections
        cmd = GamingRequest(op="gaming", panel_token="1"*64, action="connect", game_id="x4",
                            adapter="x4_live", producer="marvin_x4", streams=list(STREAMS),
                            folder="http://127.0.0.1:48766")
        reg.configure(cmd)
        game = Headquarters()
        game.status = lambda: dict(connected=True, ticking=True, savegame_loaded=True)
        producer = Producer(game, module.repo.directory/"receipts", {}, [])
        producer.send = manager.directory.accept
        producer.sample()
        for item in manager.bindings():
            ingest(reg, item, reg.authorize(item, "collect"), producer.feeds[item.target.stream].last)
            reg.health[item.id] = "ready"
            reg.confirmed[item.id] = now()
        read = cmd.model_copy(update=dict(action="read", condition={"picker":"ships"}))
        state = dict(enabled=True, version="1.1.0", root="demo")
        with (patch.object(manager, "child", Mock(poll=lambda:None)), patch.object(manager, "pid", 123),
              patch("marvin.gaming.x4_live.overview.build_id", return_value="27093066")):
            data = overview(manager, state, read)
            self.assertTrue(data["live"])
            self.assertEqual(data["selected"]["ships"], ["18446744073709551614"])
            self.assertIn("KBM-359", data["stations"][0]["detail"])
            self.assertTrue(data["changes"])
            self.assertIn("Стыковка · Штаб KBM-359", data["ships"][0]["note"])
            manager.directory.updated -= 6
            offline = overview(manager, state, read)
            self.assertFalse(offline["live"])
            self.assertFalse(offline["directory"])
            self.assertTrue(offline["ships"])
            self.assertNotIn("Стыковка ·", offline["ships"][0]["note"])
            reg.configure(cmd.model_copy(update=dict(action="x4_access", source_id=data["source"],
                                                     right="local", enabled=False)))
            revoked = overview(manager, state, read)
            for key in ("ships", "stations", "history", "selected", "directory", "changes"):
                self.assertFalse(revoked[key], key)
