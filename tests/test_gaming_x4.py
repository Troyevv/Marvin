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

    def test_verified_receipt_independent_of_next_sample(self):
        from unittest.mock import patch
        original = self.peer.call
        def call(op, args, session):
            if op == "sample" and self.peer.writes:
                raise TimeoutError
            return original(op,args,session)
        with patch.object(self.peer,"call",side_effect=call):
            result = self.prod.request("action", self.req)
            self.assertEqual((result.status,result.evidence),("applied","310"))
            with self.assertRaises(TimeoutError):
                self.prod.sample()
        self.assertEqual(Producer(*self.args).request("receipt", self.req),result)
        self.assertEqual(self.peer.writes,1)

    def test_unknown_proof_cannot_be_retried(self):
        self.peer.result = "unknown"
        self.assertEqual(self.prod.request("action",self.req).status,"unknown")
        self.peer.result = "applied"
        self.assertEqual(Producer(*self.args).request("action",self.req).status,"unknown")
        self.assertEqual(self.peer.writes,1)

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


class ManagedRoutes(unittest.TestCase):
    def setUp(self):
        from marvin.gaming.x4_live.deliveries import Delivery, Route
        self.jobs = [
            Delivery(route=Route(station_id="10", destination_station_id=str(i), ship_ids=["41","42"],
                                 ware_id="ore", target_stock=12, keep=2),
                     source="fixture", permit="permit", session="game", branch="run", campaign="c", epoch=1,
                     priority=0, names={"41":"A","42":"B","10":"Donor",str(i):"HQ","ore":"Ore"})
            for i in range(11, 20)]
        self.job = self.jobs[0]

    def rows(self, ship="41", cargo=0, inventory=20, target=0):
        hold = dict(transport="solid", free_m3=16)
        rows = [dict(schema_id="x4.ship.v1", ship_id=ship, owned=True, pilot=True, occupied=False,
                     docking=[dict(station_id=i, possible=True) for i in ("10","11")], storage=[hold])]
        for key, quantity in ((ship,cargo), ("10",inventory), ("11",target)):
            if key != ship:
                rows.append(dict(schema_id="x4.station.v1", station_id=key, owned=True, storage=[hold]))
            rows.append(dict(schema_id="x4.cargo.v1" if key == ship else "x4.station_stock.v1", container_id=key,
                             ware_id="ore", quantity=quantity, reserved=0, transport="solid", volume_m3=2))
        rows.append(dict(schema_id="x4.trade_offer.v1", exchange=True, available=True, ship_id=ship,
                         station_id="11" if cargo else "10", side="sell" if cargo else "buy",
                         ware_id="ore", quantity=20, transport="solid", volume_m3=2))
        return rows

    def pickup(self):
        from marvin.gaming.x4_live.deliveries import Journey, propose
        leg = propose(self.jobs, self.job, "41", self.rows())
        self.job.trips["41"] = Journey(leg=leg, stage="loading", operation="a"*32, order="111",
                                       cargo=0, station=20, volume=2, transport="solid")
        return leg.arguments.quantity

    def test_priority_queue_paging_and_restart(self):
        from types import SimpleNamespace
        from marvin.gaming.x4_live.delivery_view import board
        from marvin.gaming.x4_live.dispatch import Dispatch
        with tempfile.TemporaryDirectory() as folder:
            manager = SimpleNamespace(deploy=SimpleNamespace(path=Path(folder)/"test.json"))
            worker = Dispatch(manager)
            worker.jobs = self.jobs
            self.jobs[-1].priority = 2
            self.assertIs(worker.select(10)[0], self.jobs[-1])
            self.assertEqual(board(self.jobs, {"deliveries":1}, "", "")["counts"], [0,9,0,0])
            self.assertEqual(len(board(self.jobs, {"deliveries":1,"delivery_page":1}, "", "")["items"]), 3)
            self.jobs[-1].state = "paused"
            self.assertIs(worker.select(11)[0], self.job)
            worker.save()
            restored = Dispatch(manager)
            self.assertEqual(len(restored.jobs),9)
            self.assertIsNone(restored.select(15))
            self.assertTrue(all(j.state == "paused" and j.recovering for j in restored.jobs))

    def test_delivery_history_pages_and_atomic_upgrade(self):
        import json
        from unittest.mock import patch
        from marvin.gaming.x4_live import delivery_store as store
        from marvin.gaming.x4_live.delivery_view import board
        from marvin.gaming.x4_live.dispatch import Dispatch
        from types import SimpleNamespace
        self.pickup()
        self.job.delivered = 42
        with tempfile.TemporaryDirectory() as folder:
            manager = SimpleNamespace(deploy=SimpleNamespace(path=Path(folder)/"test.json"))
            path = Dispatch(manager).path
            original = json.dumps(dict(version=1, jobs=[self.job.model_dump(exclude={
                "archives","recovering","intent"})])).encode()
            path.write_bytes(original)
            worker = Dispatch(manager)
            self.assertEqual(path.with_suffix(".v1.bak").read_bytes(),original)
            job, = worker.jobs
            for index in range(153):
                job.record(str(index), job.trips["41"])
            worker.save()
            self.assertLessEqual(len(job.history),64)
            restored, = Dispatch(manager).jobs
            self.assertEqual(restored.delivered,42)
            found = []
            for offset in range(0,153,store.PAGE):
                data = board([restored],dict(delivery_id=job.id,history_offset=offset),"","",path)
                card, = data["items"]
                self.assertEqual(card["total"],153)
                for entry in card["history"]:
                    self.assertEqual(entry["order"], "111")
                    self.assertEqual(entry["operation"], "a"*32)
                    found.append(int(entry["text"].splitlines()[0]))
            self.assertEqual(found,list(reversed(range(153))))
            job.delivered = 99
            with patch("marvin.core.config.os.replace",side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    worker.save()
            self.assertTrue(worker.failure)
            self.assertEqual(Dispatch(manager).jobs[0].delivered,42)
            path.write_bytes(b'{"version":2,"jobs":')
            broken = Dispatch(manager)
            self.assertTrue(broken.failure)
            self.assertEqual(path.read_bytes(),b'{"version":2,"jobs":')

    def test_recovery_refuses_ambiguous_orders(self):
        from marvin.gaming.x4_live.recovery import verify
        self.pickup()
        for bad in ("wrong_id", "wrong_kind", "unmarked", "missing_stock", "foreign_delta", "wrong_code"):
            job = self.job.model_copy(deep=True)
            rows = self.rows()
            order = dict(schema_id="x4.ship_order.v1",ship_id="41",order_id="111",
                         order="Trade", state="running", index=1, marvin=True)
            if bad == "wrong_id":
                order["order_id"] = "999"
            elif bad == "wrong_kind":
                order["order"] = "MoveWait"
            elif bad == "unmarked":
                order["marvin"] = False
            elif bad == "missing_stock":
                rows = self.rows(cargo=8,inventory=20)
                verify(job,"41",rows)
                self.assertEqual(job.state,"review",bad)
                continue
            elif bad == "foreign_delta":
                rows = self.rows(cargo=8, inventory=12)
                order["order_id"] = "222"
            else:
                rows[0]["code"] = "AAA-111"
            verify(job,"41",rows+[order])
            self.assertEqual(job.state,"review",bad)
            self.assertEqual(job.delivered,0)

    def test_shared_hold_and_changing_need(self):
        from marvin.gaming.x4_live.deliveries import propose
        self.assertEqual(self.pickup(), 8)
        self.assertIsNone(propose(self.jobs, self.job, "42", self.rows("42")))
        self.assertEqual(self.job.problems["42"], "warehouse")
        self.job.observe("41", self.rows(cargo=8,inventory=12))
        self.assertEqual(self.job.trips["41"].stage, "aboard")
        self.assertIsNone(propose(self.jobs, self.job, "42", self.rows("42",inventory=12)))
        self.assertEqual(self.job.problems["42"], "capacity")
        rows = self.rows("42", inventory=12)
        for row in rows:
            if row.get("station_id") == "11" and "storage" in row:
                row["storage"] = [dict(transport="solid",free_m3=50)]
        self.assertEqual(propose(self.jobs, self.job, "42", rows).arguments.quantity, 4)
        self.assertEqual(propose(self.jobs, self.job, "41", self.rows(cargo=8, inventory=12, target=10)).arguments.quantity, 2)
        self.assertIsNone(propose(self.jobs, self.job, "41", self.rows(cargo=8, inventory=12, target=12)))
        self.assertEqual(self.job.state,"completed")
        self.assertEqual(self.job.delivered,0)

    def test_unknown_delta_stops_without_retry(self):
        from marvin.gaming.x4_live.dispatch import Dispatch
        from types import SimpleNamespace
        self.pickup()
        for _ in range(3):
            self.job.observe("41", self.rows(cargo=8,inventory=20))
        self.assertEqual(self.job.state,"review")
        self.assertIsNone(Dispatch.select(SimpleNamespace(jobs=[self.job]), 100))
        self.assertEqual(self.job.delivered,0)

    def test_receipt_recovery_is_read_only(self):
        from threading import RLock
        from types import SimpleNamespace
        from unittest.mock import Mock
        from marvin.core.operations import GamingPlan, GamingStep
        from marvin.gaming.protocol.actions import Lookup, describe
        from marvin.gaming.x4_live.dispatch import Dispatch
        self.pickup()
        trip = self.job.trips["41"]
        trip.order, trip.stage = None, "sending"
        worker = Dispatch.__new__(Dispatch)
        worker.lock, worker.manager, worker.save, worker.due = RLock(), Mock(), Mock(), {}
        worker.poll = {}
        actions = worker.manager.service.connections.actions
        step = GamingStep(effect=trip.leg.effect, subject="41", description=describe(trip.leg),
                          arguments_json=trip.leg.model_dump_json())
        actions.ops.get.return_value = SimpleNamespace(state="succeeded", plan=Mock(
            spec=GamingPlan, profile=actions.ops.profile, game="x4", source_id=self.job.source, stream="control",
            campaign=self.job.campaign, idempotency_key="supply_test", steps=(step,)))
        actions.request.side_effect = [SimpleNamespace(receipt=None), SimpleNamespace(
            receipt=SimpleNamespace(status="applied", evidence="115"), effect=trip.leg)]
        for expected in ("sending", "loading"):
            worker.reconcile(SimpleNamespace(source=self.job.source), self.job, "41", trip)
            self.assertEqual(trip.stage, expected)
        self.assertEqual((trip.order, trip.missing), ("115", 0))
        for call in actions.request.call_args_list:
            self.assertIsInstance(call.args[1], Lookup)

    def test_native_transit_and_unloading(self):
        from marvin.gaming.x4_live.deliveries import Journey, propose
        leg = propose(self.jobs, self.job, "41", self.rows(cargo=8))
        self.job.trips["41"] = Journey(leg=leg, stage="transit", operation="a"*32, order="111",
                                       cargo=8, station=0, volume=2, transport="solid")
        for docked, stage in ((True, "transit"), (False, "transit"), (True, "unloading")):
            rows = self.rows(cargo=8)
            rows[0]["docked"] = docked
            rows.append(dict(schema_id="x4.ship_order.v1", ship_id="41", order_id="111", index=1))
            self.job.observe("41", rows)
            self.assertEqual(self.job.trips["41"].stage,stage)
            self.assertEqual(self.job.delivered,0)


class Telemetry(unittest.TestCase):
    def test_supply_prefers_onboard_and_shares_space_between_wares(self):
        from marvin.gaming.protocol.x4 import SupplyGoal
        from marvin.gaming.x4_live.supply import Allocation
        allocation = Allocation()
        goal = SupplyGoal(station_id="3", destination_station_id="2", ship_ids=["4", "5", "6"],
                          ware_id="ore", target_stock=10)

        def loaded(key, ware):
            return [dict(schema_id="x4.ship.v1", ship_id=key, owned=True, pilot=True, occupied=False,
                         docking=[dict(station_id="2", possible=True)]),
                    dict(schema_id="x4.station.v1", station_id="2", owned=True,
                         storage=[dict(transport="solid", free_m3=22)]),
                    dict(schema_id="x4.station.v1", station_id="3", owned=True),
                    dict(schema_id="x4.cargo.v1", container_id=key, ware_id=ware, quantity=12, reserved=1),
                    dict(schema_id="x4.trade_offer.v1", exchange=True, ship_id=key, station_id="2",
                         ware_id=ware, quantity=11, side="sell", available=True, volume_m3=2, transport="solid")]

        observations = {key:loaded(key, "ore") for key in goal.ship_ids}
        observations["4"].pop(3)
        observations["5"].append(dict(schema_id="x4.ship_order.v1", ship_id="5"))
        busy, delivery, empty = allocation.plan(goal, observations, 0).candidates
        self.assertEqual((busy.reason, empty.reason), ("busy", "covered"))
        self.assertEqual(delivery.next_leg.arguments.from_id, "6")
        self.assertEqual(delivery.next_leg.arguments.to_id, "2")
        other = goal.model_copy(update=dict(ware_id="silicon", ship_ids=["4"]))
        self.assertEqual(allocation.plan(other, {"4":loaded("4", "silicon")}, 0).unallocated, 9)

    def test_supply_estimate_is_bounded_and_only_for_own_exchange(self):
        from marvin.gaming.x4_live.overview import compact
        ship = Peer().call("sample", {}, Peer.session)["control"][0]
        ship["docking"].append(dict(station_id="3", possible=True))
        site = dict(schema_id="x4.station.v1", station_id="2", name="Штаб", owned=True,
                    storage=[dict(transport="solid", capacity_m3=90, free_m3=40)])
        module = dict(schema_id="x4.production_module.v1", station_id="2", module_id="11", name="Исследования",
                      cause="resources", state="waitingforresources", inputs=[dict(ware_id="ore",quantity=20,available=4)])
        donor = dict(schema_id="x4.station_stock.v1", container_id="3", ware_id="ore", quantity=8, reserved=3)
        offer = dict(schema_id="x4.trade_offer.v1", exchange=True, station_id="3", ship_id=ship["ship_id"],
                     ware_id="ore", side="buy", volume_m3=2, transport="solid", quantity=12, available=True, name="Склад")
        rows = [ship, site, site | dict(station_id="3", name="Склад"), module, donor, offer]

        def note():
            view = compact(rows, {ship["ship_id"]:ship}, True)
            return view["issues"][0]["note"] + "".join(card["note"] for card in view["supply"])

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
    def test_two_station_supply_scope(self):
        from marvin.gaming.protocol.x4 import DetailQuery, Ship, Station, Quote, Stockpile
        from marvin.gaming.x4_live.inspection import validate
        query = DetailQuery(kind="detail", ship_id="1", station_id="2", destination_station_id="3", ware_id="ore")
        self.assertEqual(query.selection("control"),dict(addressed=True, ships=["1"],stations=["2","3"],ware="ore"))
        vessel = Ship(schema_id="x4.ship.v1",ship_id="1",pilot=True,owned=True,name="Транспорт",
                      docking=[dict(station_id=i,possible=True) for i in ("2","3")])
        sites = [Station(schema_id="x4.station.v1",name="Склад",owned=True,station_id=i) for i in ("2","3")]
        offers = [Quote(schema_id="x4.trade_offer.v1",offer_id=i,ship_id="1",station_id=i,transport="solid",
                  name="Склад",side=side,exchange=True,ware_id="ore",quantity=5,volume_m3=2,unit_price=None,
                  available=True) for i,side in (("2","buy"),("3","sell"))]
        stock = Stockpile(schema_id="x4.station_stock.v1", container_id="2", ware_id="ore", quantity=8,
                          reserved=0, volume_m3=2, transport="solid", sell_rule=-1)
        validate(query,"control",[vessel,stock,*sites,*offers])
        validate(query,"economy",offers)
        for override in (dict(destination_station_id="2"),dict(ware_id=None),dict(ship_id=None)):
            with self.assertRaises(ValueError):
                query.model_copy(update=override).selection("control")
        for stream in ("fleet","stations"):
            with self.assertRaises(ValueError):
                query.selection(stream)
        for rows in ([vessel,sites[0]], [vessel,*sites,offers[0].model_copy(update=dict(station_id="5"))]):
            with self.assertRaisesRegex(ValueError,"x4_incomplete"):
                validate(query,"control",rows)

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
                 state="setup", marvin=True, cancelable=True, index=2),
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
                    "x4_cancel_pending_order":(5,"cancelable",False), "x4_set_trade_rule":(3,"sell_rule",2),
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

    def manager(self):
        from unittest.mock import Mock
        from marvin.gaming.x4_live.runtime import Manager
        host = Mock()
        host.repo.directory = self.deployment.profile
        host.connections.items = {}
        return Manager(host)

    def test_badge_checks_disk_even_without_collection(self):
        from marvin.gaming.x4_live.install import write_json
        self.change()
        manager = self.manager()
        state = self.deployment.read()
        self.assertTrue(manager.panel()["verified"])
        for path in (self.game/"MarvinX4.dll", self.mod/"MarvinX4.dll", self.mod/"content.xml",
                     self.mod/"ui/game.lua", self.mod/"ui/pair.lua"):
            data = path.read_bytes()
            path.unlink()
            self.assertFalse(manager.panel()["verified"])
            path.write_bytes(data+b" ")
            self.assertFalse(manager.panel()["verified"])
            path.write_bytes(data)
        write_json(self.deployment.path, dict(state, version="1.1.2"))
        self.assertFalse(manager.panel()["verified"])
        write_json(self.deployment.path, state)
        self.assertTrue(manager.panel()["verified"])
        self.assertEqual(self.deployment.read(), state)

    def test_other_executable_is_not_waiting_for_start(self):
        from unittest.mock import Mock, patch
        self.change()
        manager = self.manager()
        other = self.game.parent/"Other X4"/"X4.exe"
        other.parent.mkdir()
        other.touch()
        process = Mock(info={"name":"X4.exe"}, pid=42)
        process.exe.return_value = str(other)
        with patch("marvin.gaming.x4_live.runtime.psutil.process_iter", return_value=[process]):
            info = manager.panel()
            self.assertEqual(info["otherGame"], str(other))
            self.assertFalse(info["live"])
            self.assertFalse(info["verified"])
            self.assertEqual(info["root"], str(self.game))
            process.exe.return_value = str(self.game/"X4.exe")
            self.assertTrue(manager.panel()["verified"])
            self.assertEqual(manager.panel()["otherGame"], "")

    def test_missing_kit_requires_explicit_install_and_preserves_profile(self):
        import shutil
        self.change()
        manager = self.manager()
        shutil.rmtree(self.mod)
        self.assertFalse(manager.panel()["missing"])
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.change()
        (self.game/"MarvinX4.dll").unlink()
        self.assertTrue(manager.panel()["missing"])
        self.assertFalse(manager.panel()["verified"])
        (self.deployment.profile/".pr-testing").touch()
        with self.assertRaisesRegex(ValueError, "x4_conflict"):
            self.manager().deploy.change(self.game, "install", lambda: None)
        self.change()
        self.assertTrue(manager.panel()["verified"])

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

    async def setup_peer(self, game, effect, streams=None):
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

        sid = command("connect", adapter="x4_live", producer="marvin_x4", streams=streams or ["control"],
                      game_id="x4", folder=f"http://127.0.0.1:{host.server_port}")["source_id"]
        selector = dict(source_id=sid,stream="control")
        for right in ("external",effect):
            command("permit",**selector,right=right,enabled=True)
        async with asyncio.timeout(8):
            while registry.health.get(sid) != "ready":
                await asyncio.sleep(.05)
        return command, registry, selector

    async def hauler(self):
        from marvin.core.ipc import GamingRequest

        class Hauler(Peer):
            delivered = False
            loaded = False
            waiting = False

            def call(self, op, args, session):
                if op == "action":
                    assert args["effect"]["arguments"] == dict(from_id="41" if self.loaded else "10",
                        to_id="11" if self.loaded else "41", ware_id="ore", quantity=8)
                    self.waiting = True
                    return super().call(op, args, session)
                if op == "verify":
                    return dict(status="applied", evidence=str(300+self.writes))
                data = super().call(op, args, session)
                if args.get("inspect") == "stations":
                    data["details"] = [
                        dict(schema_id="x4.station.v1", station_id="11", name="S", owned=True),
                        dict(schema_id="x4.production_module.v1", station_id="11", module_id="99",
                             name="Forge", paused=False, state="waitingforresources", cause="resources",
                             inputs=[dict(ware_id="ore", quantity=12, available=9)], products=[])]
                if not args.get("target"):
                    return data
                hold = dict(transport="solid", capacity_m3=100, free_m3=50)
                rows = [dict(schema_id="x4.ship.v1", ship_id="41", name="M", pilot=True, owned=True, occupied=False,
                             storage=[hold], docking=[dict(station_id=i, possible=True) for i in ("10","11")])]
                for key, amount in (("10", 2 if self.loaded else 10), ("11", 8 if self.delivered else 0),
                                    ("41", 8 if self.loaded and not self.delivered else 0)):
                    if key != "41":
                        rows.append(dict(schema_id="x4.station.v1", station_id=key, name="S", owned=True, storage=[hold]))
                    rows.append(dict(schema_id="x4.cargo.v1" if key == "41" else "x4.station_stock.v1",
                        container_id=key, ware_id="ore", quantity=amount, reserved=0, volume_m3=2, transport="solid"))
                rows.append(dict(schema_id="x4.trade_offer.v1", offer_id="400", exchange=True, available=True,
                                 station_id="11" if self.loaded else "10", ship_id="41", name="S",
                                 side="sell" if self.loaded else "buy", ware_id="ore",
                                 quantity=30, transport="solid", volume_m3=2, unit_price=None))
                if self.waiting:
                    rows.append(dict(schema_id="x4.ship_order.v1", ship_id="41", order_id=str(300+self.writes),
                                     order="Trade", state="running", index=1, marvin=True))
                data["control"].extend(rows)
                data["targeted"] = True
                if args.get("inspect") == "control":
                    data["details"] = rows
                return data

        game = Hauler()
        configure, reg, selector = await self.setup_peer(game, "x4_queue_transfer", ["control","fleet","stations","economy"])
        point = reg.x4_points[selector["source_id"]]
        def catalog():
            for kind, keys in (("ships", ["41"]), ("stations", ["10","11"]), ("ware", ["ore"])):
                reg.x4.directory.accept(dict(session=point.session,epoch=point.stream_epoch,
                    directory=dict(kind=kind,items=[dict(key=k,name="X"+k) for k in keys],start=0,total=len(keys))))
        catalog()
        command = GamingRequest(op="gaming", panel_token="1"*64, game_id="x4", action="x4_delivery",
                                snapshot_id=point.session, condition=dict(verb="create", station_id="10",
                                destination_station_id="11", ware_id="ore", ships="41", target_stock=8, keep=2))
        return game, configure, reg, selector, catalog, command

    async def test_x4_supply_turn_tools(self):
        import asyncio
        import json
        from unittest.mock import Mock, patch
        from marvin.desktop.assistant import Turn
        from marvin.mcp.gateway import Gateway
        from marvin.mcp.probe import Probe
        from marvin.gaming.tools import register_live
        game, configure, reg, selector, catalog, command = await self.hauler()
        manager = reg.x4
        manager.service.dispatcher.cancel()
        await asyncio.gather(manager.service.dispatcher, return_exceptions=True)
        self.enterContext(patch.object(manager,"child",Mock(poll=lambda:None)))
        self.enterContext(patch.object(manager,"pid",4321))
        for stream in ("fleet","stations","economy"):
            configure("permit",source_id=selector["source_id"],stream=stream,right="external",enabled=True)
        async with asyncio.timeout(8):
            while any(reg.health.get(item.id) != "ready" for item in manager.bindings()):
                await asyncio.sleep(.05)
        gateway = Gateway("Test",probe=Probe(self.fixture,self.window,self.access))
        register_live(gateway, manager.service)
        self.assertIsNone(gateway.x4_dispatch_spec("marvin_gaming_prepare_action"))
        self.assertIsNone(gateway.read_tool_spec("marvin_gaming_x4_create_delivery","gaming_read"))
        catalog()
        for route in ("codex","dot"):
            turn = Mock(game_id="x4",route=route,sent=True,answered=False,tool_calls=0,details="")
            turn.bound.window.process, turn.bound.window.pid = "X4.exe", 4321
            turn.owner.modules = {"gaming":manager.service}
            turn.owner.gateway = gateway
            _,turn.source,turn.tools = Turn.read_source(turn)
            self.assertEqual(set(turn.tools), {"marvin_gaming_query_state","marvin_gaming_query_history",
                "marvin_gaming_x4_deliveries","marvin_gaming_x4_create_delivery","marvin_gaming_x4_manage_delivery"})
            info = turn.source[1]
            if route == "codex":
                with self.assertRaisesRegex(ValueError,"permission_denied"):
                    await Turn.query(turn,"marvin_gaming_x4_deliveries",{"source_id":"alien"})
                response = await Turn.query(turn,"marvin_gaming_x4_create_delivery",dict(idempotency_key="sol",
                    route=dict(station_id="10",destination_station_id="11",ship_ids=["41"],ware_id="ore",target_stock=8)))
                job_id = json.loads(response)["data"]["items"][0]["delivery_id"]
            async with self.connect() as peer:
                query = dict(source_id=info["source_id"],scope=info["scope"],delivery_id=job_id)
                result = await peer.call_tool("marvin_gaming_x4_deliveries",query)
                self.assertFalse(result.isError, result.content)
                row = result.structuredContent["data"]["items"][0]
                self.assertEqual(row["delivery_id"],job_id)
                if route == "dot":
                    result = await peer.call_tool("marvin_gaming_x4_manage_delivery",dict(**query,
                        action="pause",session=info["session"],version=row["version"]))
                    self.assertFalse(result.isError,result.content)
                turn.answered = True
                self.assertTrue((await peer.call_tool("marvin_gaming_x4_deliveries",query)).isError)
        self.assertEqual((manager.dispatch.jobs[0].state,game.writes),("paused",0))

    async def test_addressed_factory_pages_and_partial_sections(self):
        import asyncio
        class Factories(Peer):
            def call(self,op,args,session):
                data = super().call(op,args,session)
                if args.get("inspect") == "stations":
                    selection = args["read"]
                    assert "ships" not in selection
                    key, = selection["stations"]
                    if key not in ("20","30"):
                        return data
                    data["details"] = [dict(schema_id="x4.station.v1",name="Factory",owned=True,
                                              station_id=key,code="TOS-444" if key=="20" else "BZY-999")]
                    if not selection.get("module_offset"):
                        data["issues"] = ["more_modules","recipe"]
                    else:
                        data["details"].append(dict(schema_id="x4.production_module.v1", station_id=key,
                            module_id="52", ordinal=5, name="Lab", paused=False, state="waitingforresources",
                            cause="resources", products=[],inputs=[dict(ware_id="chips",quantity=20,available=0,shortfall=20)]))
                return data
        game = Factories()
        configure, reg, selector = await self.setup_peer(game,"x4_queue_transfer",["control","stations"])
        selector["stream"]="stations"
        configure("permit",**selector,right="external",enabled=True)
        async with asyncio.timeout(8):
            while reg.health.get(reg.resolve(selector["source_id"],"stations").id) != "ready":
                await asyncio.sleep(.05)
        async with self.connect() as peer:
            for key in ("20","30"):
                for offset in (0,4):
                    result = await peer.call_tool("marvin_gaming_query_state",dict(**selector,
                        x4=dict(kind="detail",station_id=key,module_offset=offset)))
                    self.assertFalse(result.isError,result.content)
                    data = result.structuredContent["data"]
                    self.assertEqual(data["x4_details"][0]["station_id"],key)
                    if offset:
                        self.assertEqual(data["x4_details"][1]["inputs"][0]["shortfall"],20)
                    else:
                        self.assertIn("recipe",result.structuredContent["meta"]["limitations"])
                        self.assertIn("more_modules",data["x4_issues"])
        self.assertEqual(game.writes,0)

    async def test_unfinished_station_detail_and_read_only_control(self):
        import asyncio

        class Site(Peer):
            def call(self,op,args,session):
                data = super().call(op,args,session)
                if not args.get("inspect"):
                    return data
                control = args["inspect"] == "control"
                key, = args["target" if control else "read"]["stations"]
                data["details"] = [dict(schema_id="x4.station.v1",name="Factory",owned=key!="40",
                                        station_id=key,code="TOS-444" if key=="20" else "BZY-999")]
                data["construction"] = dict(hull_percent=13 if key=="20" else 15,has_manager=False,
                    budget_credits=175666,storage_id="18446744073709551614",current_progress_percent=31.5,
                    blockers=["resources"],materials=[dict(ware_id="hullparts",required=12,stored=0,
                                                           incoming=3,shortfall=12)])
                if key=="50":
                    data["construction"]["hull_percent"] = 120
                data["issues"] = ["inventory","production"]
                if control:
                    data["issues"].append("read_only")
                return data

        game = Site()
        configure, reg, selector = await self.setup_peer(game,"x4_queue_dock",["control","stations"])
        stations = dict(selector,stream="stations")
        configure("permit",**stations,right="external",enabled=True)
        async with asyncio.timeout(8):
            while reg.health.get(reg.resolve(selector["source_id"],"stations").id) != "ready":
                await asyncio.sleep(.05)
        async with self.connect() as peer:
            async def read(stream,key,fail=False,**kw):
                result = await peer.call_tool("marvin_gaming_query_state",dict(**stream,
                    x4=dict(kind="detail",station_id=key,**kw)))
                self.assertEqual(result.isError,fail,result.content)
                if not fail:
                    return result.structuredContent["data"]

            for key, hull in (("20",13),("30",15)):
                data = await read(stations,key)
                build = data["x4_details"][0]["construction"]
                self.assertEqual((build["hull_percent"],build["budget_credits"],build["has_manager"]),
                                 (hull,175666,False))
                self.assertEqual(build["materials"][0]["shortfall"],12)
                data = await read(selector,key)
                self.assertIn("read_only",data["x4_issues"])
                self.assertNotIn("construction",data["x4_details"][0])
                self.assertFalse(data["origin"]["complete"])
                self.assertFalse(data["origin"]["actions"])
                self.assertIsNone(data["origin"].get("view_revision"))
            await read(selector,"20",True,ship_id="3")
            await read(stations,"40",True)
            data = await read(stations,"50")
            self.assertIn("construction",data["x4_issues"])
            self.assertEqual(data["x4_details"][0]["station_id"],"50")
        self.assertEqual(game.writes,0)

    async def test_mcp_delivery_lifecycle(self):
        import asyncio
        from marvin.gaming.x4_live.dispatch import Dispatch
        game, configure, reg, selector, catalog, command = await self.hauler()
        service = reg.x4.service
        service.dispatcher.cancel()
        await asyncio.gather(service.dispatcher, return_exceptions=True)
        worker = reg.x4.dispatch
        sid = selector["source_id"]
        route = dict(station_id="10", destination_station_id="11", ship_ids=["41"],
                     ware_id="ore", target_stock=8, keep=2)
        create = dict(session=command.snapshot_id, route=route, idempotency_key="test_ore", priority=2)
        def share(name, value):
            configure("permit",source_id=sid,stream=name,right="external",enabled=value)

        async with self.connect() as peer:
            async def call(name="deliveries", fail=False, **kw):
                result = await peer.call_tool("marvin_gaming_x4_"+name,dict(source_id=sid,**kw))
                self.assertEqual(result.isError, fail, result.content)
                if not fail:
                    return result.structuredContent["data"]

            tools = {t.name.removeprefix("marvin_gaming_x4_"):t for t in (await peer.list_tools()).tools
                     if t.name.startswith("marvin_gaming_x4_")}
            self.assertEqual({name:tool.annotations.readOnlyHint for name,tool in tools.items()},
                             dict(deliveries=True,create_delivery=False,manage_delivery=False))
            await call("create_delivery",True,**create)
            self.assertFalse(worker.jobs)
            for stream in ("stations","fleet","economy"):
                share(stream,True)
            async with asyncio.timeout(8):
                while any(reg.health.get(item.id) != "ready" for item in reg.x4.bindings()):
                    await asyncio.sleep(.05)
            catalog()
            await call("create_delivery",True,**dict(create,session="wrong"))
            await call("create_delivery",True,**dict(create,scope="expired"))
            await call("create_delivery",True,**dict(create,approve=True))
            self.assertFalse(worker.jobs)
            job, = (await call("create_delivery",**create))["items"]
            key = job["delivery_id"]
            self.assertEqual(job["priority"], 2)
            self.assertEqual((await call("create_delivery",**create))["items"], [job])
            await call("create_delivery",True,**dict(create,priority=0))
            self.assertEqual(len(worker.jobs), 1)
            self.assertEqual((await call())["items"],[job])
            self.assertEqual(game.writes,0)

            async def change(action, item, fail=False):
                return await call("manage_delivery",fail,delivery_id=key,version=item["version"],
                                  session=command.snapshot_id,action=action)

            await asyncio.to_thread(worker.step)
            view = await call(delivery_id=key)
            self.assertEqual(view["stages"][0]["phase"],"approval")
            self.assertEqual(view["stages"][0]["transfer"]["arguments"]["quantity"],8)
            oid = view["stages"][0]["operation_id"]
            self.assertEqual(self.ops.get(oid).state, "awaiting_approval")
            await change("stop",job,True)
            worker.jobs[0].current = 1  # Unrelated stock updates must not prevent withdrawal.
            paused, = (await change("pause",view["items"][0]))["items"]
            self.assertEqual((self.ops.get(oid).state,paused["state"],game.writes),("cancelled","paused",0))
            await change("resume",view["items"][0],True)
            await change("resume",paused)
            await asyncio.to_thread(worker.step)
            view = await call(delivery_id=key)
            new = view["stages"][0]["operation_id"]
            self.assertNotEqual(new,oid)
            self.assertEqual(view["history"][0]["operation_id"],new)
            self.assertEqual(reg.x4.dispatch.jobs[0].id,key)
            # Only a local decision, never the queue API, may authorize a game write.
            self.ops.decide(new,self.ops.get(new).digest,True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(new).state in ("approved","running"):
                    await asyncio.sleep(.05)
            await asyncio.to_thread(worker.step)
            view = await call(delivery_id=key)
            self.assertEqual((view["stages"][0]["phase"],game.writes),("loading",1))
            self.assertEqual(view["history"][0]["order_id"],"301")
            game.loaded, game.waiting = True, False
            await asyncio.to_thread(worker.step)
            self.assertEqual((await call(delivery_id=key))["stages"][0]["phase"],"aboard")
            worker.due.clear()
            await asyncio.to_thread(worker.step)
            view = await call(delivery_id=key)
            self.assertEqual(view["stages"][0]["transfer"]["arguments"]["to_id"],"11")
            await change("stop",view["items"][0])
            self.assertEqual(game.writes,1)
            self.assertFalse((await call())["items"])
            reg.x4.dispatch = Dispatch(reg.x4)
            self.assertEqual((await call(status="closed"))["items"][0]["delivery_id"],key)
            self.assertEqual((await call("create_delivery",**create))["items"][0]["state"],"stopped")
            self.assertEqual(len(reg.x4.dispatch.jobs),1)
            share("stations",False)
            await call(fail=True,delivery_id=key)
            await call("create_delivery",True,**create)

    async def test_dispatch_restart_rebind_and_withdraw(self):
        import asyncio
        from marvin.gaming.x4_live.dispatch import Dispatch
        from marvin.gaming.x4_live.deliveries import Intent
        from marvin.gaming.x4_live.delivery_store import commit

        game, _, reg, selector, _, command = await self.hauler()
        service = reg.x4.service
        # Drive one worker turn at a time with real signed probes and real Operations.
        service.dispatcher.cancel()
        await asyncio.gather(service.dispatcher, return_exceptions=True)
        worker = reg.x4.dispatch
        reg.x4.command(command)
        await asyncio.to_thread(worker.step)
        job, = worker.jobs
        trip = job.trips["41"]
        self.assertEqual(self.ops.get(trip.operation).state, "awaiting_approval")

        # Crash after Operations committed, before the second ledger write.
        job.intent = Intent(**trip.model_dump(include=set(Intent.model_fields)))
        job.trips.clear()
        commit(worker.path, [job])
        self.ops.recover()
        worker = reg.x4.dispatch = Dispatch(reg.x4)
        job, = worker.jobs
        self.assertTrue(job.recovering)
        self.assertIsNone(worker.select(time.monotonic()))
        def control(verb):
            reg.x4.command(command.model_copy(update={"condition":{"verb":verb},
                           "snapshot_id":job.session, "view_id":job.id}))
        with self.assertRaisesRegex(ValueError, "x4_session"):
            control("resume")
        await asyncio.to_thread(worker.step)
        self.assertEqual(self.ops.get(trip.operation).state, "needs_review")
        self.assertFalse(job.recovering)
        self.assertEqual(job.state, "paused")
        self.assertFalse(job.trips)
        self.assertEqual(game.writes, 0)
        control("resume")
        await asyncio.to_thread(worker.step)
        pickup = job.trips["41"]
        self.assertNotEqual(pickup.operation, trip.operation)
        op = self.ops.get(pickup.operation)
        self.ops.decide(pickup.operation, op.digest, True)
        self.jobs.wake.set()
        async with asyncio.timeout(8):
            while self.ops.get(pickup.operation).state in ("approved", "running"):
                await asyncio.sleep(.05)
        await asyncio.to_thread(worker.step)
        self.assertEqual(pickup.stage, "loading")
        self.assertEqual(game.writes, 1)
        # X4 finishes loading while the bridge is offline. Never issue another pickup.
        game.loaded, game.waiting = True, False
        worker.disconnect("source_unavailable")
        worker = reg.x4.dispatch = Dispatch(reg.x4)
        job, = worker.jobs
        await asyncio.to_thread(worker.step)
        self.assertEqual(job.trips["41"].stage, "aboard")
        self.assertEqual((job.state,job.current,game.writes), ("paused",0,1))
        control("resume")
        await asyncio.to_thread(worker.step)
        unload = job.trips["41"]
        self.assertEqual((unload.stage,unload.loading), ("approval", False))
        control("pause")
        self.assertEqual(self.ops.get(unload.operation).state, "cancelled")
        self.assertEqual(job.trips["41"].stage, "aboard")
        self.assertEqual(job.state, "paused")
        self.assertEqual(game.writes, 1)
        control("stop")
        self.assertEqual(Dispatch(reg.x4).jobs[0].state, "stopped")

    async def test_dispatch_lost_link(self):
        import asyncio
        from unittest.mock import patch
        game, _, reg, _, _, command = await self.hauler()
        service = reg.x4.service
        service.dispatcher.cancel()
        await asyncio.gather(service.dispatcher, return_exceptions=True)
        worker = reg.x4.dispatch
        reg.x4.command(command)
        job, = worker.jobs
        worker.disconnect("source_unavailable")
        self.assertTrue(job.recovering)
        await asyncio.to_thread(worker.step)
        self.assertEqual((job.recovering, job.state, job.current), (False, "active", 0))
        self.assertFalse(job.trips)
        worker.due.clear()
        # Revocation can race Actions.inspect after prepare_provider has committed.
        original = reg.actions.request
        def lose_access(*args):
            original(*args)
            raise ValueError("permission_denied")
        with patch.object(reg.actions, "request", lose_access):
            await asyncio.to_thread(worker.step)
        trip = job.trips["41"]
        self.assertIsNone(job.intent)
        self.assertTrue(job.recovering)
        self.assertEqual(self.ops.get(trip.operation).state, "awaiting_approval")
        reg.x4.command(command.model_copy(update={"condition":{"verb":"stop"}, "view_id":job.id}))
        self.assertEqual(self.ops.get(trip.operation).state, "cancelled")
        self.assertEqual(game.writes, 0)

    async def test_dispatch_restart_in_doubt(self):
        import asyncio
        from marvin.gaming.x4_live.dispatch import Dispatch
        game, _, reg, _, _, command = await self.hauler()
        service = reg.x4.service
        service.dispatcher.cancel()
        await asyncio.gather(service.dispatcher, return_exceptions=True)
        reg.x4.command(command)
        await asyncio.to_thread(reg.x4.dispatch.step)
        oid = reg.x4.dispatch.jobs[0].trips["41"].operation
        # Crash with a durable intent but no receipt. Even matching inventory is insufficient.
        def interrupted(db):
            db.execute("UPDATE operations SET state='running' WHERE id=?", (oid,))
            db.execute("UPDATE operation_steps SET state='intent' WHERE operation_id=?", (oid,))
        self.ops.core.run(interrupted)
        self.ops.recover()
        self.assertEqual(self.ops.get(oid).steps, ["observed_unknown"])
        game.loaded = True
        worker = reg.x4.dispatch = Dispatch(reg.x4)
        await asyncio.to_thread(worker.step)
        restored, = Dispatch(reg.x4).jobs
        self.assertEqual((restored.state, restored.delivered, game.writes), ("review", 0, 0))
        self.assertEqual(restored.history[0].operation, oid)
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            reg.x4.command(command.model_copy(update={"condition":{"verb":"resume"}, "view_id":restored.id}))
        self.assertIsNone(worker.select(time.monotonic()))

    async def test_dispatch_world_boundary(self):
        import asyncio
        game, _, reg, selector, _, command = await self.hauler()
        service = reg.x4.service
        service.dispatcher.cancel()
        await asyncio.gather(service.dispatcher, return_exceptions=True)
        reg.x4.command(command)
        worker = reg.x4.dispatch
        job, = worker.jobs
        job.delivered = 17
        old = reg.x4_points[selector["source_id"]]
        other = old.model_copy(update={"campaign":"other","branch":"other","session":"other",
                                       "stream_epoch":old.stream_epoch+1})
        reg.x4_points[selector["source_id"]] = other
        worker.step()
        self.assertTrue(job.recovering)
        self.assertEqual(job.campaign, "first")
        self.assertFalse(job.trips)
        game.session = "d"*32
        reg.x4_points[selector["source_id"]] = old
        async with asyncio.timeout(8):
            while reg.x4_points[selector["source_id"]].session != game.session:
                await asyncio.sleep(.05)
        await asyncio.to_thread(worker.step)
        self.assertEqual((job.state,job.session,job.delivered),("paused",game.session,17))
        self.assertFalse(job.recovering)
        self.assertEqual(game.writes, 0)

    async def test_managed_delivery_confirm_each_leg(self):
        import asyncio
        game, configure, reg, selector, catalog, command = await self.hauler()
        dispatch = reg.x4.dispatch
        reg.x4.command(command)
        job, = dispatch.jobs
        with self.assertRaisesRegex(ValueError, "x4_duplicate"):
            reg.x4.command(command)

        async def until(predicate):
            async with asyncio.timeout(18):
                while not predicate():
                    self.assertEqual((dispatch.failure, job.state), ("","active"), job)
                    await asyncio.sleep(.05)

        seen = []
        for i, stage in enumerate(("loading","transit")):
            await until(lambda: "41" in job.trips and job.trips["41"].stage == "approval")
            trip = job.trips["41"]
            self.assertNotIn(trip.operation, seen)
            seen.append(trip.operation)
            self.assertEqual(game.writes, i)
            op = self.ops.get(trip.operation)
            self.assertEqual(op.state, "awaiting_approval")
            self.ops.decide(trip.operation, op.digest, True)
            self.jobs.wake.set()
            await until(lambda: trip.stage == stage)
            self.assertEqual(trip.order, str(301+i))
            self.assertEqual(job.delivered, 0)
            game.loaded = True
            game.delivered = bool(i)
            game.waiting = False
        await until(lambda: job.state == "completed")
        self.assertEqual((job.delivered, job.current, game.writes), (8, 8, 2))
        self.assertTrue(dispatch.path.exists())
        batch = command.model_copy(update={"condition":dict(command.condition, module_id="99")})
        with self.assertRaisesRegex(ValueError, "x4_station_access"):
            reg.x4.command(batch)
        configure("permit",source_id=selector["source_id"],stream="stations",right="external",enabled=True)
        async with asyncio.timeout(8):
            while reg.resolve(selector["source_id"],"stations").id not in reg.x4_points:
                await asyncio.sleep(.05)
        game.loaded = game.delivered = False
        catalog()
        reg.x4.command(batch)
        job = dispatch.jobs[-1]
        await until(lambda: bool(job.trips))
        trip = job.trips["41"]
        self.assertEqual(trip.amount, 3)
        op = self.ops.get(trip.operation)
        self.ops.decide(trip.operation, op.digest, False)
        await until(lambda: job.state == "blocked")
        self.assertEqual(job.reason, "denied")
        self.assertFalse(job.trips)
        self.assertEqual(game.writes, 2)

    async def test_supply_priority_over_signed_probes(self):
        class Network(Peer):
            delivered = 0

            def call(self, op, args, session):
                assert op == "sample"
                data = super().call(op, args, session)
                target = args.get("target")
                if not target:
                    return data
                ship, = target["ships"]
                donor, dest = target["stations"]
                hold = dict(transport="solid", capacity_m3=100, free_m3=22)
                rows = [dict(schema_id="x4.ship.v1", ship_id=ship, name="M", pilot=True, owned=True, occupied=False,
                             storage=[hold], docking=[dict(station_id=i, possible=True) for i in (donor, dest)])]
                for site, count in ((donor, 24), (dest, self.delivered)):
                    rows.append(dict(schema_id="x4.station.v1", station_id=site, name="S", owned=True, storage=[hold]))
                    rows.append(dict(schema_id="x4.station_stock.v1", container_id=site, ware_id="ore",
                                     quantity=count, transport="solid", reserved=3, volume_m3=2))
                rows.append(dict(schema_id="x4.trade_offer.v1", offer_id="400", exchange=True, available=True,
                                 station_id=donor, ship_id=ship, name="S", side="buy", ware_id="ore",
                                 quantity=30, transport="solid", volume_m3=2, unit_price=None))
                data["control"].extend(rows)
                data.update(targeted=True, details=rows)
                return data

        game = Network()
        command, reg, selector = await self.setup_peer(game, "x4_queue_transfer")
        goal = dict(station_id="10", destination_station_id="11", ship_ids=["41"], ware_id="ore",
                    target_stock=16, keep=5)
        other = dict(goal, destination_station_id="12", ship_ids=["41", "42"])
        async with self.connect() as peer:
            async def plan(*goals):
                return await peer.call_tool("marvin_gaming_query_state",
                                            dict(**selector, x4=dict(kind="supply", goals=list(goals))))

            self.assertTrue((await plan(goal, goal)).isError)
            self.assertTrue((await plan(goal, dict(other, ship_ids=["41", "42", "43", "44"]))).isError)
            reply = await plan(goal, other)
            self.assertFalse(reply.isError, reply.content)
            self.assertIsNone(reply.structuredContent["data"]["origin"]["view_revision"])
            first, second = reply.structuredContent["data"]["x4_supply"]
            self.assertEqual(first["unallocated"], 5)
            self.assertEqual(second["candidates"][0]["reason"], "allocated")
            leg = second["candidates"][1]["next_leg"]
            self.assertEqual(leg["arguments"], dict(from_id="10", to_id="42", ware_id="ore", quantity=5))
            game.delivered = 16
            refreshed = await plan(goal)
            self.assertEqual(refreshed.structuredContent["data"]["x4_supply"][0]["candidates"][0]["reason"], "covered")
            command("permit", **selector, right="external", enabled=False)
            self.assertTrue((await plan(goal)).isError)
        self.assertEqual(game.writes, 0)

    async def test_property_to_confirmed_docking(self):
        import asyncio

        class Empire(Peer):
            def call(self, op, args, session):
                data = super().call(op, args, session)
                if op != "sample":
                    if op == "action":
                        assert args["effect"]["subject"] == "77"
                    return data
                ship = dict(schema_id="x4.ship.v1", ship_id="77", name="Меркурий", code="AAA-077",
                            ship_class="ship_m", purpose="trade", owned=True, pilot=True)
                station = dict(schema_id="x4.station.v1", name="Склад", station_id="78", owned=True)
                if args.get("read") == dict(addressed=True, ships=["77"]):
                    data["details"] = [ship]
                if args.get("read") == dict(addressed=True, stations=["78"]):
                    data["details"] = [station]
                if args.get("target") == dict(addressed=True, ships=["77"], stations=["78"]):
                    ship.update(docking=[dict(station_id="78", possible=True)], occupied=False, dock_selectable=True)
                    data["targeted"] = True
                    data["control"].extend([ship,station])
                    if args.get("inspect") == "control":
                        data["details"] = [ship,station]
                return data

        game = Empire()
        command, reg, selector = await self.setup_peer(game,"x4_queue_dock",["control","fleet","stations"])
        sid = selector["source_id"]
        for stream in ("fleet","stations"):
            command("permit",source_id=sid,stream=stream,right="external",enabled=True)
        async with asyncio.timeout(8):
            while any(reg.health.get(item.id) != "ready" for item in reg.items.values() if item.source == sid):
                await asyncio.sleep(.05)
        point = reg.x4_points[sid]
        ships = [dict(key="12",name="Асгард",fleet="Эскорт",lead=True,ship_class="ship_xl"),
                 dict(key="22",name="Син",fleet="Эскорт",lead=True,ship_class="ship_l"),
                 dict(key="77",name="Меркурий",code="AAA-077",sector="Край",fleet="Эскорт",
                      commander="12",ship_class="ship_m",purpose="trade")]
        for kind, rows in (("ships", ships), ("stations",[dict(key=str(i),name="Склад") for i in (2,4,78)])):
            reg.x4.directory.accept(dict(session=point.session,epoch=point.stream_epoch,
                directory=dict(kind=kind,items=rows,start=0,total=len(rows))))
        async with self.connect() as peer:
            async def call(name="query_state", stream="fleet", **kw):
                result = await peer.call_tool("marvin_gaming_"+name,dict(source_id=sid,stream=stream,**kw))
                self.assertFalse(result.isError, result.content)
                return result.structuredContent["data"]

            page = await call(x4=dict(kind="ships"),limit=2)
            self.assertTrue(page["x4_catalog"]["complete"])
            self.assertEqual(page["x4_catalog"]["expected"],3)
            tail = await call(x4=dict(kind="ships"),limit=2,cursor=page["next_cursor"])
            self.assertEqual(tail["x4_catalog"]["entries"][0]["ship_id"],"77")
            fleets = (await call(x4=dict(kind="fleets")))["x4_catalog"]["entries"]
            self.assertEqual([(r["fleet_id"],r["members"]) for r in fleets],[("12",2),("22",1)])
            result = await call(x4=dict(kind="ships",search="мер 077",sector="Край",purpose="trade",
                                        ship_class="ship_m",fleet_id="12"))
            transport, = result["x4_catalog"]["entries"]
            detail = dict(kind="detail", ship_id=transport["ship_id"])
            vessel, = (await call(x4=detail))["x4_details"]
            self.assertEqual(vessel["ship_class"],"ship_m")
            stations = await call(stream="stations", x4=dict(kind="stations"))
            dest = stations["x4_catalog"]["entries"][2]["station_id"]
            station, = (await call(stream="stations",x4=dict(kind="detail",station_id=dest)))["x4_details"]
            self.assertEqual(station["station_id"],"78")
            pair = dict(detail,station_id=dest)
            view = await call(stream="control",x4=pair)
            self.assertTrue(view["x4_details"][0]["docking"][0]["possible"])
            self.assertEqual(len((await call())["items"]),1)
            plan = await call("prepare_action",stream="control",effect="x4_queue_dock",subject=vessel["ship_id"],
                              arguments=dict(station_id=dest),view_revision=view["origin"]["view_revision"],
                              idempotency_key="other-ship")
            oid = plan["operation_id"]
            self.assertIn("AAA-077",self.ops.get(oid).plan.steps[0].summary)
            busy = await peer.call_tool("marvin_gaming_query_state",dict(**selector,x4=pair))
            self.assertIn("busy",busy.content[0].text)
            self.assertEqual(game.writes,0)
            self.ops.decide(oid,plan["digest"],True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(oid).state in ("approved","running"):
                    await asyncio.sleep(.05)
            result = await call("get_action",stream="control",operation_id=oid)
            self.assertEqual(result["state"],"succeeded",result)
            self.assertEqual(result["receipt"]["evidence"],"310")
            self.assertEqual(game.writes,1)
            for x4 in (dict(kind="stations"), pair, dict(kind="detail",ship_id=str(2**64))):
                bad = await peer.call_tool("marvin_gaming_query_state",dict(source_id=sid,stream="fleet",x4=x4))
                self.assertTrue(bad.isError)
            command("permit",source_id=sid,stream="fleet",right="local",enabled=False)
            for x4 in (detail,dict(kind="ships")):
                denied = await peer.call_tool("marvin_gaming_query_state",dict(source_id=sid,stream="fleet",x4=x4))
                self.assertIn("permission_denied",denied.content[0].text)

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
    def test_fleet_roots_without_fleet_unit_flag(self):
        from marvin.gaming.x4_live.directory import fleets
        rows = {str(i):dict(lead=False, fleet="Флот 2" if i <= 3 else "Флот 4" if i <= 5 else "",
                commander={2:"1",3:"2",5:"4",6:"999"}.get(i,"")) for i in range(1,24)}
        leaders, counts, hints, names, complete = fleets(rows)
        self.assertEqual((names,counts),({"1":"Флот 2", "4":"Флот 4"},{"1":3,"4":2}))
        self.assertEqual(leaders["3"], "1")
        self.assertIsNone(leaders["6"])  # station, not a fleet
        self.assertTrue(complete)
        self.assertFalse(hints)
        rows["1"]["commander"] = "2"
        rows["7"]["fleet"] = "Флот 7"
        leaders, counts, hints, names, complete = fleets(rows)
        self.assertFalse(complete)
        self.assertEqual(counts, {"4":2})
        self.assertEqual(set(hints.values()), {"Флот 2", "Флот 7"})
        self.assertIsNone(leaders["7"])

    def test_rotating_catalog(self):
        from threading import RLock
        from types import SimpleNamespace
        from marvin.gaming.protocol.live_tools import StateQuery
        from marvin.gaming.x4_live.directory import Directory
        directory = Directory()
        reg = SimpleNamespace(lock=RLock(),cursors={})
        item = SimpleNamespace(epoch="binding",target=SimpleNamespace(stream="fleet"))
        point = SimpleNamespace(session="a",stream_epoch=7,world=lambda:("world","branch","a"))
        def page(**kwargs):
            query = StateQuery(source_id="source",stream="fleet",limit=1,**kwargs)
            return directory.catalog(reg,item,point,query,8)
        def accept(start, total, expected, epoch=7):
            rows = [dict(key=str(i+1),name="Эскорт",lead=i==0,commander=str(i) if i else None)
                    for i in range(start,min(start+24,total))]
            directory.accept(dict(session="a",epoch=epoch,directory=dict(kind="ships",items=rows,
                                  start=start,total=total,expected=expected)))
        accept(0,25,25)
        first, cursor = page(x4=dict(kind="ships"))
        self.assertFalse(first.complete)
        accept(24,25,25)
        second, _ = page(x4=dict(kind="ships"),cursor=cursor)
        self.assertTrue(second.complete)
        self.assertEqual(second.entries[0].ship_id,"2")
        self.assertEqual(page(x4=dict(kind="fleets"))[0].entries[0].members,25)
        with self.assertRaisesRegex(ValueError,"cursor_expired"):
            page(x4=dict(kind="ships",search="Эскорт"),cursor=cursor)
        accept(0,22,30)
        self.assertFalse(page(x4=dict(kind="ships"))[0].complete)
        accept(0,1,1,epoch=8)
        with self.assertRaisesRegex(ValueError,"source_unavailable"):
            page(x4=dict(kind="ships"))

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
        from marvin.gaming.protocol.live_tools import Query, History, StateQuery, execute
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
        manager.directory.accept(dict(session=point.session,epoch=point.stream_epoch,directory=dict(
            kind="ships",start=0,total=2,items=[dict(key="1",name="Лидер",fleet="Флот 2"),
                                               dict(key="2",name="Транспорт",commander="1")])))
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
            fleets = StateQuery(**query.model_dump(),x4=dict(kind="fleets"))
            self.assertEqual(execute(reg, fleets, delivery=False).x4_catalog.entries[0].members,2)
            with self.assertRaises(ValueError):
                execute(reg, History(**query.model_dump(),branch="alien"), delivery=False)
            reg.x4_points[item.id] = point.model_copy(update=dict(session="next"))
            with self.assertRaises(ValueError):
                check()
            with self.assertRaises(ValueError):
                execute(reg, fleets, delivery=False)
            reg.x4_points[item.id] = point
            turn.answered = True
            with self.assertRaises(ValueError):
                execute(reg, fleets, delivery=False)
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
