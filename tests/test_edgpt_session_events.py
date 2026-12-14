"""Real EDGPT collector/projection/outbox and Dot engine; all journals/peers synthetic."""

import asyncio
import base64
import json
import secrets
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import pysqlite3

from marvin.core.catalog import CATALOG
from marvin.core.modules import EventBus
from marvin.core.observations import Receipt
from marvin.core.storage import Outbox, Store
from marvin.edgpt import module as edgpt_module
from marvin.edgpt.descriptor import SCHEMA
from marvin.edgpt.module import EDGPT
from marvin.edgpt.projections import rebuild
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe


class JournalFixture:
    def setup_game(self):
        # The journal and the external process observation belong to the same
        # synthetic session. Exercise the real Windows observe_game/cache path
        # on every host, without changing global os.name or psutil consumers.
        self.process = SimpleNamespace(running=True, started=time.time() - 60)
        self.process_iter = Mock(side_effect=self.processes)
        self.enterContext(patch.object(edgpt_module, "os", SimpleNamespace(name="nt")))
        self.enterContext(patch.object(edgpt_module, "psutil", SimpleNamespace(
            Error=edgpt_module.psutil.Error, process_iter=self.process_iter)))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.logs = self.path / "journal"
        self.logs.mkdir()
        self.core = Store(self.path, "core")
        self.game_store = Store(self.path, "edgpt")
        self.addCleanup(self.core.close)
        self.addCleanup(self.game_store.close)
        self.access = LocalAccess()
        self.access.module("edgpt", True)
        self.access.configure({"edgpt_game"})
        window = Mock(durable_messages=True)
        window.process.is_alive.return_value = True
        self.probe = Probe(None, window, self.access, Outbox(self.core))
        self.file = self.logs / "Journal.01.log"
        self.append(("Fileheader", {"part": 1, "gameversion": "4.4.0.3"}),
                    ("Commander", {"FID": "F-SYNTHETIC"}))
        self.module = self.make_module()
        self.received = []

        def receive(owner, kind, observation):
            self.received.append(observation)
            return Receipt(status="accepted", event_id="a" * 32)
        self.module.publish_observation = CATALOG.events.bind("edgpt", receive)
        self.scan()

    def make_module(self):
        # Keep this entry point compatible with the base revision so the
        # missing production publication is a reproducible failing regression.
        module = EDGPT(self.game_store, EventBus(), self.logs, interval=0)
        module.probe = self.probe
        module.game_running = self.process.running
        module.game.game_started = self.process.started
        module.state = "running"
        return module

    def processes(self, attrs):
        self.assertEqual(attrs, ["name"])
        if not self.process.running:
            return []
        return [SimpleNamespace(info={"name": "EliteDangerous64.exe"},
                                create_time=lambda: self.process.started)]

    def append(self, *events, stamp=None):
        current = stamp or datetime.now(UTC).isoformat()
        with self.file.open("a", encoding="utf-8") as out:
            for kind, data in events:
                out.write(json.dumps({"timestamp": current, "event": kind, **data}) + "\n")

    def login(self, **fields):
        self.append(("LoadGame", {"FID": "F-SYNTHETIC", "Commander": "Synthetic Pilot",
                                   "Ship": "python", "ShipID": 42, **fields}))
        self.scan()

    def scan(self):
        for _ in range(500):
            if not self.module.observe():
                return
        self.fail("collector did not finish its bounded pages")

    def outbox(self):
        return self.game_store.run(lambda db: [dict(row) for row in db.execute(
            "SELECT source_id,status,observation FROM observation_outbox ORDER BY rowid")])


class SessionProducerTests(JournalFixture, unittest.TestCase):
    def setUp(self):
        self.setup_game()

    def test_flight_events_follow_live_projection_without_cockpit(self):
        self.login()
        self.append(("FSDJump", dict(StarSystem="Alpha", FuelLevel=5.0)))
        self.scan()
        self.append(("FSDJump", dict(StarSystem="Beta", FuelLevel=1.5)),
                    ("FSDJump", dict(StarSystem="Gamma", FuelLevel=1.2)),
                    ("HullDamage", dict(PlayerPilot=True, Health=.2, Fighter=False)),
                    ("MissionAccepted", dict(MissionID=123, Name="Mission_Delivery")),
                    ("MissionRedirected", dict(MissionID=123, NewDestinationSystem="Beta")))
        self.scan()
        self.assertEqual([item.kind for item in self.received],
                         ["edgpt.session","edgpt.navigation_risk","edgpt.navigation_risk","edgpt.mission_attention"])
        self.assertEqual(self.received[1].facts["value"], 1.5)
        self.assertEqual(self.received[2].facts["value"], 20)
        subject = self.received[-1].subject_id
        self.module.flight_scope(subject)
        rebuild(self.game_store)
        self.scan()
        self.assertEqual(len(self.received), 4)
        self.append(("Shutdown", {}))
        self.scan()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.module.flight_scope(subject)

    def test_deadline_crossing_and_stale_status_only_once(self):
        self.access.set_grant("edgpt_read", True)
        self.login()
        now = datetime.now(UTC)
        self.append(("MissionAccepted", dict(MissionID=123, Name="Mission_Delivery",
                     Expiry=(now + timedelta(seconds=910)).isoformat())))
        self.scan()
        flight = self.module.flight_events
        flight.last_status = now - timedelta(seconds=175)
        for seconds in (11, 12):
            self.game_store.run(lambda db: flight.observe(self.module, db, now + timedelta(seconds=seconds)))
        self.scan()
        self.assertEqual([item.kind for item in self.received],
                         ["edgpt.session", "edgpt.source_degraded", "edgpt.mission_attention"])
        self.assertEqual(self.received[-1].facts["reason"], "deadline")

    def test_module_publishes_only_fresh_session_once(self):
        self.assertEqual(self.received, [])
        self.login()
        self.assertEqual(len(self.received), 1)
        first = self.received[0]
        self.assertEqual((first.kind, first.transition, first.facts, first.historical),
                         ("edgpt.session", "entered", {}, False))
        self.scan()
        rebuild(self.game_store)
        self.scan()
        self.assertEqual(self.received, [first])
        self.module.collector.close()
        self.module = self.make_module()
        self.module.publish_observation = CATALOG.events.bind("edgpt", lambda *args: self.fail("replayed entry"))
        self.scan()
        self.assertEqual(self.outbox()[0]["status"], "delivered")

    def test_import_and_recovered_live_row_are_not_new_logins(self):
        self.module.collector.close()
        self.append(("LoadGame", {"FID": "F-SYNTHETIC"}),
                    stamp=(datetime.now(UTC) - timedelta(hours=1)).isoformat())
        self.module = self.make_module()
        self.module.publish_observation = CATALOG.events.bind("edgpt", lambda *args: self.fail("historical entry"))
        with patch.object(self.module, "observe_game") as process:
            self.scan()
        self.assertNotIn(call(force=True), process.call_args_list)
        self.assertEqual(self.outbox()[0]["status"], "historical")
        # Simulate committed live projection with a producer crash before its
        # admission transaction. Restart must not turn recovery into a toast.
        self.append(("LoadGame", {"FID": "F-SYNTHETIC"}))
        with patch.object(self.module.session_events, "stage", return_value={"queued": 0, "more": False, "fresh_login": False}):
            self.scan()
        self.module.collector.close()
        self.module = self.make_module()
        self.module.publish_observation = CATALOG.events.bind("edgpt", lambda *args: self.fail("recovered entry"))
        with patch.object(self.module, "observe_game") as process:
            self.scan()
        self.assertNotIn(call(force=True), process.call_args_list)
        self.assertEqual([row["status"] for row in self.outbox()], ["historical", "historical"])

    def test_atomic_cursor_outbox_rollback_and_lost_ack_retry(self):
        from marvin.edgpt.session_events import enqueue
        self.append(("LoadGame", {"FID": "F-SYNTHETIC"}))

        def crash(db, item):
            enqueue(db, item)
            raise RuntimeError("crash before producer commit")
        with patch("marvin.edgpt.session_events.enqueue", side_effect=crash):
            with self.assertRaisesRegex(RuntimeError, "before producer commit"):
                self.scan()
        self.assertEqual(self.outbox(), [])
        accepted = {}

        def receive(owner, kind, item):
            if item.source_event_id not in accepted:
                accepted[item.source_event_id] = item.canonical()
                raise RuntimeError("lost receipt")
            self.assertEqual(accepted[item.source_event_id], item.canonical())
            return Receipt(status="duplicate", event_id="a" * 32)
        self.module.publish_observation = CATALOG.events.bind("edgpt", receive)
        self.scan()
        self.assertEqual(self.outbox()[0]["status"], "pending")
        rebuild(self.game_store)
        self.module.session_events.next_attempt = 0
        self.scan()
        self.assertEqual(len(accepted), 1)
        self.assertEqual(self.outbox()[0]["status"], "delivered")

    def test_closed_before_receiver_ready_retires_pending_start(self):
        self.module.publish_observation = lambda item: (_ for _ in ()).throw(ValueError("unavailable"))
        self.login()
        self.append(("Shutdown", {}))
        cleared = []
        self.module.publish_observation = lambda item: (cleared.append(item) or Receipt(status="accepted", event_id="b" * 32))
        self.scan()
        self.assertEqual([item.transition for item in cleared], ["cleared"])
        self.assertEqual([row["status"] for row in self.outbox()], ["superseded", "delivered"])

    def test_continued_part_keeps_subject_without_second_start(self):
        self.login()
        first = self.received[0]
        self.append(("Continued", {"Part": 2}))
        self.scan()
        self.file = self.logs / "Journal.02.log"
        self.append(("Fileheader", {"part": 2, "gameversion": "4.4.0.3"}),
                    ("Commander", {"FID": "F-SYNTHETIC"}),
                    ("LoadGame", {"FID": "F-SYNTHETIC"}),
                    ("Shutdown", {}))
        self.scan()
        self.assertEqual([item.transition for item in self.received], ["entered", "cleared"])
        closed = self.received[1]
        self.assertEqual(first.subject_id, closed.subject_id)
        self.assertLess(first.position, closed.position)
        rebuild(self.game_store)
        self.scan()
        self.assertEqual(len(self.received), 2)

    def test_orphan_part_and_other_pilot_do_not_resume_previous_start(self):
        self.file = self.logs / "Journal.02.log"
        self.append(("Fileheader", {"part": 2, "gameversion": "4.4.0.3"}),
                    ("LoadGame", {"FID": "F-OTHER"}))
        self.scan()
        self.assertEqual(self.received, [])
        self.assertEqual(self.outbox()[0]["status"], "historical")

    def test_continued_without_repeated_commander_closes_original_subject(self):
        self.login()
        self.append(("Continued", {"Part": 2}))
        self.scan()
        self.file = self.logs / "Journal.02.log"
        self.append(("Fileheader", {"part": 2, "gameversion": "4.4.0.3"}), ("Shutdown", {}))
        self.scan()
        self.assertEqual([item.transition for item in self.received], ["entered", "cleared"])
        self.assertEqual(self.received[0].subject_id, self.received[1].subject_id)

    def test_permission_denial_or_regrant_cannot_revive_old_start(self):
        self.access.set_grant("edgpt_game", False)
        self.login()
        self.assertEqual(self.outbox()[0]["status"], "permission_denied")
        self.access.set_grant("edgpt_game", True)
        self.scan()
        self.assertEqual(self.received, [])
        self.module.publish_observation = lambda item: (_ for _ in ()).throw(ValueError("unavailable"))
        self.login()
        self.access.set_grant("edgpt_game", False)
        self.access.set_grant("edgpt_game", True)
        self.module.publish_observation = lambda item: self.fail("revived old authority")
        self.module.session_events.next_attempt = 0
        self.scan()
        self.assertEqual(self.outbox()[-1]["status"], "revoked")

    def test_live_login_waits_for_confirmed_process_and_expires_without_it(self):
        self.process.running = False
        self.process.started = None
        self.login()
        self.assertEqual(self.received, [])
        self.assertEqual(self.outbox()[0]["status"], "pending")
        self.process.running = True
        self.process.started = time.time() - 60
        self.module.game_checked = 0  # Allow the next periodic process refresh.
        self.module.session_events.next_attempt = 0
        self.scan()
        self.assertEqual(len(self.received), 1)
        # A different, later process cannot authenticate an old LoadGame.
        self.process.started = time.time() + 30
        self.login()
        self.assertEqual(len(self.received), 1)
        self.assertEqual(self.outbox()[-1]["status"], "expired")

    def test_new_file_requires_new_process_and_ignores_a_cached_negative(self):
        self.file = self.logs / "Journal.new.log"
        self.module.game_running = False
        self.module.game.game_started = None
        self.module.game_checked = time.monotonic()
        self.append(("Fileheader", {"part": 1, "gameversion": "4.4.0.3"}),
                    ("LoadGame", {"FID": "F-SYNTHETIC"}))
        # The runtime's real path asks for a fresh process observation after
        # staging this boundary. A cached menu/launcher-only negative is not
        # used as a reason to discard a real LoadGame.
        self.process.started = time.time()
        self.process_iter.reset_mock()
        with patch.object(self.module, "observe_game", wraps=self.module.observe_game) as observe:
            self.scan()
        self.assertIn(call(force=True), observe.call_args_list)
        self.process_iter.assert_called_once_with(["name"])
        self.assertEqual(len(self.received), 1)
        self.assertEqual(self.received[0].transition, "entered")

    def test_denied_source_still_refreshes_local_game_on_fresh_login(self):
        self.access.set_grant("edgpt_game", False)
        self.module.game_running = False
        self.module.game.game_started = None
        self.module.game_checked = time.monotonic()
        self.file = self.logs / "Journal.local-only.log"
        timestamp = datetime.now(UTC).isoformat()
        (self.logs / "Status.json").write_text(json.dumps({
            "timestamp": timestamp, "event": "Status", "Flags": 0, "Flags2": 0,
        }), encoding="utf-8")
        self.append(("Fileheader", {"part": 1, "gameversion": "4.4.0.3"}),
                    ("LoadGame", {"FID": "F-SYNTHETIC", "Ship": "python", "ShipID": 42}),
                    ("Location", {"StarSystem": "Synthetic System", "SystemAddress": 123,
                                  "StarPos": [0, 0, 0]}), stamp=timestamp)
        self.process.started = time.time()
        self.process_iter.reset_mock()
        with patch.object(self.module, "observe_game", wraps=self.module.observe_game) as observe:
            self.scan()
        self.assertEqual(observe.call_args_list.count(call(force=True)), 1)
        self.process_iter.assert_called_once_with(["name"])
        self.assertTrue(self.module.game_running)
        self.assertEqual(self.received, [])
        self.assertEqual([(row["status"], row["observation"]) for row in self.outbox()],
                         [("permission_denied", None)])
        scope = self.module.game.scopes()["sessions"][0]["scope"]
        local = self.module.game.state(scope, "navigation")
        self.assertTrue(local["collector"]["game_running"])
        self.assertTrue(local["collector"]["source_available"])
        location = next(item for item in local["items"] if item.get("key") == "location")
        self.assertEqual(location["freshness"], "observed")
        with self.module.game.read() as (db, control):
            context = self.module.game.scope_context(db, control, scope)
            self.assertTrue(self.module.game.session_live(context, local["collector"]))
        # Regrant, replay and idle collection may not retry this old external
        # event or turn the accepted boundary into repeated process polling.
        self.access.set_grant("edgpt_game", True)
        rebuild(self.game_store)
        with patch.object(self.module, "observe_game", wraps=self.module.observe_game) as observe:
            self.scan()
            self.scan()
        self.assertNotIn(call(force=True), observe.call_args_list)
        self.assertEqual(self.received, [])
        self.assertEqual(self.outbox()[0]["status"], "permission_denied")

    def test_recent_new_file_does_not_reannounce_an_existing_process(self):
        self.file = self.logs / "Journal.recovered.log"
        self.append(("Fileheader", {"part": 1, "gameversion": "4.4.0.3"}),
                    ("LoadGame", {"FID": "F-SYNTHETIC"}))
        self.scan()
        self.assertEqual(self.received, [])
        self.assertEqual(self.outbox()[0]["status"], "expired")

    def test_v4_migration_preserves_archive_and_has_verified_backup(self):
        legacy = self.path / "v4"
        legacy.mkdir()
        archive = self.game_store.run(lambda db: {
            table: [tuple(row) for row in db.execute("SELECT * FROM " + table)]
            for table in ("journal_sources", "generations", "journal_files", "observations")
        })
        with pysqlite3.connect(legacy / "edgpt.sqlite") as db:
            for migration in SCHEMA[1][:4]:
                for statement in migration:
                    db.execute(statement)
            db.execute(f"PRAGMA application_id={SCHEMA[0]}")
            db.execute("PRAGMA user_version=4")
            for table, rows in archive.items():
                for row in rows:
                    db.execute("INSERT INTO " + table + " VALUES(" + ",".join("?" for _ in row) + ")", row)
            db.execute("INSERT INTO replay_cursors VALUES('preserved',1,42)")
        with closing(Store(legacy, "edgpt")) as upgraded:
            self.assertEqual(upgraded.db.execute("PRAGMA user_version").fetchone()[0], len(SCHEMA[1]))
            self.assertEqual(upgraded.db.execute("SELECT seq FROM replay_cursors WHERE consumer='preserved'").fetchone()[0], 42)
            self.assertEqual(upgraded.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 0)
            for table, rows in archive.items():
                self.assertEqual([tuple(row) for row in upgraded.db.execute("SELECT * FROM " + table)], rows)
            upgraded.verify()
        with pysqlite3.connect(legacy / "backups" / "before-v4" / "edgpt.sqlite") as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(backup.execute("SELECT count(*) FROM journal_sources").fetchone()[0], 1)
            self.assertEqual(backup.execute("SELECT raw,prefix_hash FROM observations ORDER BY seq").fetchall(),
                             self.game_store.run(lambda db: [tuple(row) for row in db.execute(
                                 "SELECT raw,prefix_hash FROM observations ORDER BY seq")]))


class SessionDotDeliveryTests(JournalFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from marvin.dot.events import Requests
        from marvin.dot.service import Service
        self.setup_game()
        self.dot_store = Store(self.path, "dot")
        self.addCleanup(self.dot_store.close)
        self.access.module("dot", True)
        self.access.configure({"edgpt_game", "dot_proactive", "dot_events", "dot_notify", "dot_read", "dot_publish"})
        self.requests = Requests(Service(self.dot_store, self.core), self.probe.check,
                                 authority=self.access.grant_identity, generation=self.access.generation)
        self.addAsyncCleanup(self.requests.close)
        self.engine = self.requests.proactive
        self.engine.registry = CATALOG.events
        self.module.publish_observation = CATALOG.events.bind("edgpt", self.engine.receive)

    async def subscribe(self):
        from marvin.dot.proactive import NAME
        self.delivered = []
        def sender(sub, event, key, check):
            check()
            if event.get("type") == "verification":
                return 200, json.dumps({"challenge": event["challenge"]}).encode()
            self.delivered.append(event)
            return 202, b""
        self.engine.sender = sender
        url = "https://receiver.example/session-test"
        pending = asyncio.create_task(self.requests.rpc("events/subscribe", {
            "name": NAME, "delivery": {"mode": "webhook", "url": url,
                                      "secret": "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()}}))
        await asyncio.sleep(0)
        self.engine.approve(url, self.engine.describe().get("proposal_token"))
        await pending
        self.engine.configure({"level": "active", "categories": ["games"], "quiet_start": 0,
                               "quiet_end": 0, "debounce": 0, "interval": 1})

    async def deliver_one(self):
        stop = asyncio.Event()
        task = asyncio.create_task(self.engine.run(stop, None))
        try:
            async with asyncio.timeout(3):
                while not self.delivered:
                    await asyncio.sleep(0.01)
        finally:
            stop.set()
            self.engine.wake.set()
            await task

    async def test_fresh_session_uses_existing_channel_and_rechecks_source_grant(self):
        from marvin.dot.proactive import Correlation, NAME
        await self.subscribe()
        self.login()
        await self.deliver_one()
        self.assertEqual(len(self.delivered), 1)
        event = self.delivered[0]
        self.assertEqual(event["name"], NAME)
        self.assertNotIn("facts", event["data"])
        correlation = Correlation(**{key: event["data"][key] for key in Correlation.model_fields})
        self.assertEqual(self.engine.investigate(correlation)["kind"], "edgpt.session")
        self.scan()
        rebuild(self.game_store)
        self.scan()
        self.assertEqual(self.dot_store.run(lambda db: db.execute("SELECT count(*) FROM significant_events").fetchone()[0]), 1)
        self.access.set_grant("edgpt_game", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.engine.investigate(correlation)

    async def test_scoped_fallback_reads_real_game_pages_then_rejects_closed_session(self):
        from marvin.dot.proactive import Correlation
        from marvin.mcp.probe import create_server
        self.engine.flight_scope = self.module.flight_scope
        server = create_server(self.probe, dot=self.requests.service, requests=self.requests)
        self.module.register_tools(server)
        await self.subscribe()
        self.login()
        await self.deliver_one()
        args = dict(correlation={k: self.delivered[0]["data"][k] for k in Correlation.model_fields},
                    checks=["navigation", "ship", "missions", "source"])
        response = await server.call_tool("dot_investigate_event", args)
        facts = {f["name"]: f["value"] for f in response[1]["facts"]}
        for check in ("navigation", "ship", "missions"):
            self.assertIn(f"checks.{check}.meta.completeness", facts)
        self.assertEqual(facts["checks.source.limitation"], "permission_denied")
        self.access.set_grant("edgpt_read", True)
        result = await server.call_tool("dot_investigate_event", args)
        self.assertIn("checks.source.meta.completeness", {f["name"] for f in result[1]["facts"]})
        self.append(("Shutdown", {}))
        self.scan()
        result = await server.call_tool("dot_investigate_event", args)
        self.assertIn({"name":"checks.ship.status", "value":"partial"}, result[1]["facts"])

    async def test_close_supersedes_waiting_start_without_a_farewell(self):
        await self.subscribe()
        self.login()
        self.append(("Shutdown", {}))
        self.scan()
        states = self.dot_store.run(lambda db: [tuple(row) for row in db.execute(
            "SELECT transition,state FROM significant_events ORDER BY created")])
        self.assertEqual(states, [("entered", "superseded"), ("cleared", "suppressed")])
        self.assertIsNone(self.dot_store.run(self.engine.claim, self.engine.sub))
        self.assertEqual(self.delivered, [])

    async def test_games_policy_and_late_revocation_prevent_delivery(self):
        await self.subscribe()
        self.engine.configure({"categories": ["development"]})
        self.login()
        self.assertEqual(self.dot_store.run(lambda db: db.execute("SELECT state FROM significant_events").fetchone()[0]), "suppressed")
        self.engine.configure({"categories": ["games"]})
        self.scan()
        self.assertIsNone(self.dot_store.run(self.engine.claim, self.engine.sub))
        self.login()
        self.access.set_grant("edgpt_game", False)
        stop = asyncio.Event()
        task = asyncio.create_task(self.engine.run(stop, None))
        try:
            async with asyncio.timeout(3):
                while self.dot_store.run(lambda db: db.execute(
                    "SELECT count(*) FROM significant_events WHERE state='revoked'").fetchone()[0]) == 0:
                    await asyncio.sleep(0.01)
        finally:
            stop.set()
            self.engine.wake.set()
            await task
        self.assertEqual(self.delivered, [])
