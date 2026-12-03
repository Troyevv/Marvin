import sqlite3
import unittest
from datetime import UTC, datetime, timedelta

from marvin.core.contract import Catalog, Manifest, Permission
from marvin.core.observations import (
    EventKind, Facts, Observation, OUTBOX_SCHEMA, Receipt, WATERMARK_SCHEMA,
    advance, drain_outbox, enqueue,
)


class Memory:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(OUTBOX_SCHEMA)
        self.db.execute(WATERMARK_SCHEMA)

    def run(self, fn):
        with self.db:
            return fn(self.db)


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.store = Memory()
        self.addCleanup(self.store.db.close)
        now = datetime.now(UTC)
        self.obs = Observation(schema_version=1, source_event_id="live.1", kind="steam.session",
                               subject_id="subject", observed_at=now, expires_at=now+timedelta(hours=1),
                               position=1, transition="entered", historical=False, facts={})
        kind = EventKind("steam.session", "games", "steam_read", ("entered", "cleared"), Facts)
        self.catalog = Catalog([Manifest("steam", 1, permissions=(Permission("steam_read","Read","read"),),
                                         event_kinds=(kind,))])

    def test_provider_transaction_and_crash_after_receipt(self):
        db = self.store.db
        db.execute("CREATE TABLE domain (position INTEGER)")
        with self.assertRaises(RuntimeError), db:
            db.execute("INSERT INTO domain VALUES (1)")
            enqueue(db, self.obs)
            raise RuntimeError()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM observation_outbox").fetchone()[0], 0)
        with db:
            db.execute("INSERT INTO domain VALUES (1)")
            enqueue(db, self.obs)
        seen = set()
        def consumer(owner, kind, obs):
            if obs.source_event_id not in seen:
                seen.add(obs.source_event_id)
                raise RuntimeError("lost acknowledgement")
            return Receipt(status="duplicate", event_id="a"*32)
        sink = self.catalog.events.bind("steam", consumer)
        with self.assertRaises(RuntimeError):
            drain_outbox(self.store, sink)
        self.assertEqual(drain_outbox(self.store, sink), 1)
        self.assertEqual(drain_outbox(self.store, sink), 0)

    def test_out_of_order_tombstone_and_reimport(self):
        db = self.store.db
        with db:
            db.execute("BEGIN")
            self.assertTrue(advance(db, "steam", self.obs.model_copy(update={"transition":"cleared","position":3})))
            self.assertFalse(advance(db, "steam", self.obs))
            self.assertFalse(advance(db, "steam", self.obs.model_copy(update={"historical":True,"position":4})))
            self.assertFalse(advance(db, "steam", self.obs.model_copy(update={"position":4})))

    def test_extension_validation(self):
        self.assertTrue(self.catalog.fingerprint)
        for owner, obs in (("system", self.obs), ("steam", self.obs.model_copy(update={"facts":{"raw":"private"}})),
                           ("steam", self.obs.model_copy(update={"transition":"point"}))):
            with self.assertRaisesRegex(ValueError, "invalid_event"):
                self.catalog.events.bind(owner, lambda *_: self.fail())(obs)
        self.assertEqual(Observation.model_validate_json(self.obs.canonical()), self.obs)
