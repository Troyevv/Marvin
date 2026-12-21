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
