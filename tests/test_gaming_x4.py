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
