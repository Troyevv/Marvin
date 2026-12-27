import asyncio
import base64
import hashlib
import hmac
import json
import os
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from marvin.core.history import History
from marvin.core.modules import ModuleContext
from marvin.core.storage import Outbox, Store
from marvin.dot.contracts import Report
from marvin.dot.events import NAME, Requests, Subscription, post
from marvin.dot.module import build
from marvin.dot.service import Service, append
from marvin.mcp.access import LocalAccess
from marvin.mcp.dot_events import install_events
from marvin.mcp.probe import Probe, create_server


async def approve_rotation(channel, rpc, params, **kwargs):
    operation = asyncio.create_task(rpc("events/subscribe", params, **kwargs))
    async with asyncio.timeout(4):
        while not channel.pending_url and not operation.done():
            await asyncio.sleep(.005)
    if not operation.done():
        view = channel.describe()
        assert view["approval_reason"] == "key_changed"
        channel.approve(channel.pending_url, view.get("indefinite_token") or view["proposal_token"])
    return await operation


class DotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = Store(self.profile, "core")
        self.addCleanup(self.core.close)
        self.store = Store(self.profile, "dot")
        self.addCleanup(lambda: self.store.close())
        self.access = LocalAccess(self.profile)
        self.access.module("dot", True)
        self.window = Mock(durable_messages=True)
        self.window.process.is_alive.return_value = True
        self.window.tunnel.current_transport.side_effect = lambda tag: (
            tag == "test-forwarder"
        )
        self.open_dot()

    def open_dot(self):
        self.probe = Probe(None, self.window, self.access, Outbox(self.core))
        registry = Mock(modules={"system": Mock(state="running")})
        module = build(ModuleContext(stores={"dot": self.store, "core": self.core}, bus=None,
                                     jobs=None, probe=self.probe, route=None, registry=registry))
        self.dot, self.requests = module.service, module.requests
        self.addAsyncCleanup(self.requests.close)
        self.mcp = create_server(self.probe, dot=self.dot, requests=self.requests)

    def authorize(self):
        self.access.configure({"dot_read", "dot_publish", "dot_events", "dot_notify"})
        self.dot.configure({"allowed": ["system"], "quiet_start": 0, "quiet_end": 0})

    async def test_profile_dot_refresh_does_not_send_a_second_desktop_event(self):
        from marvin.core.link import Edition, ReaderCard
        self.access.configure({"dot_events", "dot_read", "dot_briefing_read"})
        self.dot.configure({"allowed": ["system"]})
        channel = self.requests.briefings
        channel.family_mode(True)
        channel.family_profile = "profile"
        channel.family_status = {"subscribed": True, "state": "running"}
        refresh = channel.request(True)
        self.assertTrue(refresh)
        self.assertEqual(refresh, channel.request(True))
        self.assertFalse(channel.snapshot())
        self.assertTrue(channel.boot_checked)
        stamp = time.time()
        channel.family_edition = Edition(briefing_id="one", generated=stamp, valid_until=stamp+60,
            cards=[ReaderCard(category=key,title="Title",text="Text",provenance="Source",severity="info",
                              availability="available") for key in ("devices", "steam", "system")])
        data = dict(self.dot.local_snapshot(), enabled=True)
        channel.project_family(data, None)
        self.assertEqual(data["report"]["briefing_id"], "one")
        self.assertEqual([c["category"] for c in data["report"]["cards"]], ["devices", "system"])
        self.assertEqual(data["generation"]["state"],"waiting")
        channel.family_mode(False)
        self.assertIsNone(channel.family_edition)
        self.assertIsNone(channel.family_request)

    async def test_server_and_steam_share_context_and_edition(self):
        from marvin.core.server_watch import EditionFacts, Facts
        from marvin.mcp.dependencies import delivery_checks, verify_delivery

        self.access.configure({"dot_read", "dot_publish", "dot_briefing_read"})
        self.dot.configure({"allowed": ["system"], "server_briefing": True, "steam_briefing": True})
        now = datetime.now(UTC)
        facts = EditionFacts(revision="1" * 64, facts=Facts(observed=now.timestamp(), cpu=13.0,
                             readings=[]), stale=False, incidents=[], last_report_title=None)
        steam = Mock(state="running")
        steam.briefing_access.return_value = {"revision": "a" * 64, "sources": ["news"]}
        self.dot.steam_source = lambda: steam
        self.dot.server_source = lambda: facts
        context = await self.call("dot_get_context", include_steam=True)
        self.assertIn("server", context)
        self.assertIn("steam", context)
        cards = [dict(category=source, source_revision=context[source]["revision"], title=source,
                      text="Measured", provenance="test", observed_at=now.isoformat(),
                      rich_response={"version": 1, "blocks": [{"type": "heading", "level": 2, "text": source}]})
                 for source in ("steam", "server")]
        report = dict(version=1, briefing_id="both", generated_at=now.isoformat(), timezone="UTC",
                      valid_until=(now + timedelta(hours=1)).isoformat(), cards=cards)
        receipt = await self.call("dot_publish_briefing", report=report)
        self.assertEqual(receipt["briefing_id"], "both")
        latest = await self.call("dot_get_latest_briefing", include_steam=True)
        self.assertEqual([c["category"] for c in latest["report"]["cards"]], ["steam", "server"])
        shared = await self.mcp.share_edition()
        self.assertEqual(shared.briefing_id, "both")
        self.assertEqual([c.category for c in shared.cards], ["steam", "server"])
        self.assertNotIn("source_revision", shared.model_dump_json())
        for name in ("dot_get_context", "dot_get_latest_briefing"):
            with delivery_checks() as checks:
                result = await self.call(name, include_steam=True)
                self.assertNotIn("code", result)
                self.assertEqual(len(checks), 1)
                await verify_delivery(checks)
                facts.revision = "2" * 64
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await verify_delivery(checks)
                facts.revision = "1" * 64
                steam.briefing_access.return_value["revision"] = "b" * 64
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await verify_delivery(checks)
                steam.briefing_access.return_value["revision"] = "a" * 64
        self.assertNotIn("steam", await self.call("dot_get_context", include_steam=False))

    async def test_profile_reader_respects_local_categories_and_grants(self):
        self.access.configure({"dot_read", "dot_publish", "dot_briefing_read"})
        self.dot.configure({"allowed": ["system", "tasks"], "categories": ["system"]})
        now = datetime.now(UTC)
        report = Report(version=1, briefing_id="morning", generated_at=now, valid_until=now + timedelta(hours=2),
                        timezone="UTC", cards=[dict(title=name, text="Measured", category=name, provenance="local",
                                                   observed_at=now) for name in ("system", "tasks")])
        self.dot.publish(report, lambda: None)
        edition = await self.mcp.share_edition()
        self.assertEqual([c.category for c in edition.cards], ["system"])
        self.dot.configure({"allowed": ["tasks"]})
        self.assertIsNone(await self.mcp.share_edition())
        self.access.set_grant("dot_briefing_read", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.mcp.share_edition()

    async def test_server_facts_belong_to_one_edition(self):
        from marvin.core.server_watch import EditionFacts, Facts, Reading

        self.authorize()
        t = datetime.now(UTC)
        self.dot.configure({"server_briefing": True})
        facts = EditionFacts(revision="1" * 64, facts=Facts(observed=t.timestamp(), cpu=13.0,
                             readings=[Reading(target="docker", state="active")]),
                             stale=False, incidents=[], last_report_title=None)
        self.dot.server_source = lambda: facts
        context = await self.call("dot_get_context")
        self.assertEqual(context["server"]["facts"]["cpu"], 13)
        report = Report(version=1, briefing_id="morning", generated_at=t, valid_until=t + timedelta(hours=2),
                        timezone="UTC", cards=[dict(title="System", text="Measured", category="system",
                                                   provenance="local", observed_at=t)])
        self.dot.publish(report, lambda: None)
        facts.facts.cpu = 30
        self.dot.publish(report, lambda: None)
        saved = self.dot.local_snapshot()
        self.assertEqual(len(saved["history"]), 1)
        self.assertEqual([c["category"] for c in saved["report"]["cards"]], ["system", "server"])
        card = saved["report"]["cards"][1]
        self.assertEqual(card["rich_response"]["blocks"][0]["items"][0]["value"], 13)
        card["title"] = "Dot reviewed this server"
        authored = Report.model_validate(dict(report.model_dump(), briefing_id="next", cards=[card]))
        self.dot.publish(authored, lambda: None)
        self.assertEqual(self.dot.local_snapshot()["report"]["cards"][0]["title"], card["title"])
        facts.revision = "2" * 64
        self.assertEqual(self.dot.local_snapshot()["report"]["cards"], [])
        self.assertRaises(ValueError, self.dot.publish, authored, lambda: None)
        self.dot.configure({"server_briefing": False})
        self.assertNotIn("server", await self.call("dot_get_context"))

    def test_server_finding_uses_existing_proposals_and_outbox(self):
        from marvin.core.server_watch import ServerWatch
        from marvin.dot.server_findings import receive, visible

        self.authorize()
        self.access.set_grant("dot_proactive", True)
        engine = self.requests.proactive
        at = time.time() - 180
        event = dict(id="a"*32, group="services", target="docker", phase="reported", observed=at,
                     investigated_at=at+15, first_attempt_at=at+1, delivered_at=at+3)
        finding = dict(title="Service failure", response=dict(version=1, blocks=[dict(type="markdown", text="Evidence")]),
                       received=at+120, incident=event)
        watch = ServerWatch(generation="b"*32, paused=False, subscribed=True, remaining=6, quiet=False,
                            facts=None, history=[event], findings=[finding])
        engine.server_source = lambda: watch
        engine.configure(dict(level="active", categories=["system"], quiet_start=0, quiet_end=0))
        receive(engine)
        self.assertFalse(engine.discoveries.page()["items"])
        engine.configure(dict(sources=["server"]))
        receive(engine)
        receive(engine)
        findings = engine.discoveries.page()["items"]
        self.assertEqual(len(findings), 1)
        did = findings[0]["id"]
        self.assertEqual(engine.discoveries.details(did)["source"], "server")
        self.assertEqual(visible(engine), ["discovery."+did])
        view = engine.snapshot()
        self.assertEqual(view["stats"]["messages"], 1)
        self.assertEqual(view["stats"]["research"], 1)
        self.assertEqual(view["stats"]["new_findings"], 1)
        message = History(self.core).message(notification_categories=visible(engine))
        self.assertEqual(message["discovery_id"], did)
        self.assertEqual(message["rich_response"]["blocks"][0]["text"], "Evidence")
        self.assertRaises(ValueError, engine.discoveries.decide, did, "send")
        engine.discoveries.decide(did, "defer")
        self.assertFalse(visible(engine))
        engine.discoveries.decide(did, "delete")
        receive(engine)
        self.assertFalse(engine.discoveries.page()["items"])

    def test_two_cursors_restart_retention_and_unknown_observation(self):
        self.authorize()
        a = self.dot.test_event()
        b = self.dot.test_event()
        first = self.dot.event_page(0, 1)
        self.assertEqual(first.events[0].event_id, a)
        self.assertTrue(first.has_more)
        self.assertEqual(self.dot.event_page(0, 1), first)
        self.store.close()
        self.store = Store(self.profile, "dot")
        self.dot = Service(self.store, self.core)
        next_page = self.dot.event_page(first.cursor, 5)
        self.assertEqual(next_page.events[0].event_id, b)
        self.store.run(lambda db: db.execute("UPDATE events SET received=1"))
        self.assertTrue(self.dot.event_page(first.cursor, 5).history_gap)

        def save(db):
            for _ in range(2):
                append(
                    db,
                    event_id="unknown",
                    category="system",
                    kind="test",
                    source="probe",
                    severity="warning",
                    observed=None,
                    summary="Test",
                )

        self.store.run(save)
        page = self.dot.event_page(next_page.cursor, 5)
        self.assertGreater(page.cursor, next_page.cursor)
        self.assertEqual([e.freshness for e in page.events], ["unknown"])
        self.dot.configure({"allowed": []})
        self.assertEqual(self.dot.event_page(0, 5).events, [])
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.dot.event_page(0, 5, "system")

    def test_local_threshold_and_rearm_with_dot_off(self):
        self.access.module("dot", False)
        self.dot.configure(
            {"rule": {"threshold": 90, "duration": 10, "hysteresis": 5, "cooldown": 60}}
        )
        t = time.time()
        for seconds, value in [
            (0, 95),
            (2, 89),
            (4, 91),
            (14, 94),
            (18, 88),
            (20, 95),
            (30, 99),
        ]:
            self.dot.sample(value, None, t + seconds)
        history = History(self.core)
        self.assertEqual(history.page(kind="message")["counts"]["message"], 1)
        self.assertEqual(history.message()["origin"], "local_rule")
        for seconds, value in [(45, 80), (55, 92), (65, 92), (76, 91)]:
            self.dot.sample(value, None, t + seconds)
        self.assertEqual(history.page(kind="message")["counts"]["message"], 2)
        self.dot.configure({"monitoring": False})
        self.assertRaises(ValueError, self.dot.test_event)

    async def call(self, name, **args):
        reply = await self.mcp.call_tool(name, args)
        if hasattr(reply, "isError") and reply.isError:
            return reply.structuredContent
        return reply[1] if isinstance(reply, tuple) else reply.structuredContent

    async def test_briefing_receipt_and_contents_select_the_same_visible_edition(self):
        self.access.configure({"dot_read", "dot_publish", "dot_briefing_read"})
        self.dot.configure({"allowed": ["system", "projects"]})
        stamp = datetime.now(UTC) - timedelta(hours=2)

        async def publish(key, minute, categories, *, valid_minutes):
            generated = stamp + timedelta(minutes=minute)
            result = await self.call("dot_publish_briefing", report={
                "version": 1, "briefing_id": key, "timezone": "UTC",
                "generated_at": generated.isoformat(),
                "valid_until": (generated + timedelta(minutes=valid_minutes)).isoformat(),
                "cards": [{"category": category, "title": category, "text": key + "-" + category,
                           "provenance": "test", "observed_at": generated.isoformat()}
                          for category in categories],
            })
            self.assertEqual(result["briefing_id"], key)

        await publish("mixed", 1, ["system", "projects"], valid_minutes=180)
        self.dot.configure({"allowed": ["system"]}, on_restrict=self.access.invalidate_tickets)

        async def assert_view(key, freshness, categories):
            status = await self.call("dot_get_briefing_status")
            content = await self.call("dot_get_latest_briefing")
            self.assertEqual(status["freshness"], freshness)
            self.assertEqual(status["latest"]["briefing_id"], key)
            self.assertEqual(content["report"]["briefing_id"], key)
            self.assertEqual([c["category"] for c in content["report"]["cards"]], categories)
            self.assertNotIn("mixed-projects", json.dumps(content))
            return content["revision"]

        base = await assert_view("mixed", "fresh", ["system"])
        self.dot.configure({"allowed": ["system", "projects"]})
        await publish("old", 0, ["system"], valid_minutes=2)
        self.dot.configure({"allowed": ["system"]}, on_restrict=self.access.invalidate_tickets)
        self.assertEqual(await assert_view("mixed", "fresh", ["system"]), base)
        self.dot.configure({"allowed": ["system", "projects"]})
        await publish("hidden", 2, ["projects"], valid_minutes=4)
        self.dot.configure({"allowed": ["system"]}, on_restrict=self.access.invalidate_tickets)
        self.assertEqual(await assert_view("mixed", "fresh", ["system"]), base)

        self.dot.configure({"allowed": ["projects"]}, on_restrict=self.access.invalidate_tickets)
        await assert_view("hidden", "stale", ["projects"])
        for visibility in (["calendar"], []):
            self.dot.configure({"allowed": visibility}, on_restrict=self.access.invalidate_tickets)
            self.assertEqual(await self.call("dot_get_latest_briefing"), {"revision": None, "report": None})
            self.assertEqual(await self.call("dot_get_briefing_status"), {"latest": None, "freshness": "unknown"})
        # The owner's local archive has independent display preferences and keeps the publications.
        self.assertEqual([r["id"] for r in self.dot.local_snapshot()["history"]], ["hidden", "mixed", "old"])
        self.dot.configure({"monitoring": False}, on_restrict=self.access.invalidate_tickets)
        for tool in ("dot_get_briefing_status", "dot_get_latest_briefing"):
            self.assertEqual((await self.call(tool))["code"], "permission_denied")

    async def test_startup_briefing_waits_for_real_registration_then_correlates_once(self):
        self.authorize()
        self.dot.configure({"frequency": "always", "generation_timeout": 30, "wait_seconds": 0})
        channel = self.requests.briefings
        stopping = asyncio.Event()
        worker = asyncio.create_task(channel.run(lambda: True, stopping))
        try:
            async with asyncio.timeout(5):
                while not channel.snapshot():
                    await asyncio.sleep(.01)
            initial = channel.snapshot()
            self.assertEqual(initial["state"], "waiting_registration")
            self.assertEqual(initial["attempts"], 0)
            self.assertEqual(initial["expires"] - initial["created"], 30)
            # A catalog read cannot deliver a request. Only the receiver can subscribe.
            await self.requests.rpc("events/list", {})
            self.assertEqual(channel.snapshot()["state"], "waiting_registration")
            events, params = await self.register_briefing()
            async with asyncio.timeout(5):
                while channel.snapshot()["state"] != "delivered":
                    await asyncio.sleep(.01)
            self.assertEqual([item["eventId"] for item in events], [initial["id"]])
            self.assertEqual(channel.snapshot()["attempts"], 1)
            await self.requests.rpc("events/subscribe", params)
            self.assertEqual(channel.snapshot()["state"], "delivered")
            payload = events[0]["data"]
            correlation = {k: payload[k] for k in ("request_id", "device_id", "reply_token")}
            self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=correlation))["state"], "running")
            self.assertEqual([item["eventId"] for item in events], [initial["id"]])
        finally:
            stopping.set()
            channel.wake.set()
            await worker

    async def test_typed_catalog_publish_retries_and_notification_policy(self):
        self.authorize()
        catalog = {t.name: t for t in await self.mcp.list_tools()}
        self.assertIn("dot_get_context", catalog)
        self.assertTrue(catalog["dot_get_events"].outputSchema)
        eid = self.dot.test_event()
        t = datetime.now(UTC)
        report = Report(
            version=1,
            briefing_id="morning",
            generated_at=t,
            valid_until=t + timedelta(hours=2),
            timezone="UTC",
            cards=[
                {
                    "title": "RAM",
                    "text": "Measured",
                    "category": "system",
                    "provenance": "local",
                    "observed_at": t,
                    "event_ids": [eid],
                }
            ],
        ).model_dump(mode="json")
        first = await self.call("dot_publish_briefing", report=report)
        self.assertIn("received_at", first)
        self.assertEqual(await self.call("dot_publish_briefing", report=report), first)
        report["cards"][0]["title"] = "changed"
        self.assertEqual(
            (await self.call("dot_publish_briefing", report=report))["code"], "conflict"
        )
        self.assertEqual(
            (await self.call("dot_get_briefing_status"))["freshness"], "fresh"
        )
        msg = {
            "message_id": "retry",
            "title": "Update",
            "source": "local_rule",
            "content_markdown": "Check",
            "notification": {
                "category": "system",
                "expires_at": (t + timedelta(minutes=5)).isoformat(),
            },
        }
        result = await self.call("marvin_show_message", **msg)
        mid = result["data"]["message_id"]
        self.assertTrue(mid.startswith("notify:"))
        self.assertEqual(
            (await self.call("marvin_get_message_status", message_id=mid))["data"][
                "delivery"
            ],
            "queued",
        )
        self.assertEqual(History(self.core).message()["origin"], "remote_notification")
        self.assertEqual(
            (await self.call("marvin_show_message", **msg))["data"], result["data"]
        )
        self.dot.configure({"allowed": []})
        self.assertEqual(
            (await self.call("dot_get_briefing_status"))["freshness"], "unknown"
        )
        self.assertEqual(
            (await self.call("marvin_show_message", **(msg | {"message_id": "new"})))[
                "code"
            ],
            "permission_denied",
        )
        self.access.module("dot", False)
        self.assertNotIn(
            "dot_get_events", [t.name for t in await self.mcp.list_tools()]
        )
        self.assertEqual(
            (await self.call("dot_publish_briefing", report=report))["code"],
            "permission_denied",
        )
        self.assertEqual(len(self.dot.local_snapshot()["history"]), 1)

    def test_history_keeps_latest_deadline_per_independent_series(self):
        self.authorize()
        t = datetime.now(UTC).replace(microsecond=0)
        stamps = [t - timedelta(seconds=n) for n in (271, 213, 152, 92)]
        ids = []
        for i, (at, percent) in enumerate(zip(stamps, (60.9, 59.7, 60.6, 60.7), strict=True)):
            key = f"ram-{i}"
            ids.append(key)
            self.store.run(lambda db: append(db, event_id=key, category="system", kind="memory",
                source="local_monitor", severity="info", observed=at.timestamp(), ttl=120, summary=f"RAM {percent}%"))
        card = dict(category="system", title="RAM", text="Samples", provenance="local",
                    observed_at=stamps[-1], event_ids=ids)
        data = dict(version=1, briefing_id="series", generated_at=t, valid_until=t + timedelta(hours=1),
                    timezone="UTC", cards=[card])
        self.dot.publish(Report.model_validate(data), lambda: None)
        def historical(db):
            saved = json.loads(db.execute("SELECT observation_limits FROM briefings WHERE id='series'").fetchone()[0])
            for item in saved["system"]:
                for key in ("event_id", "source", "kind"):
                    del item[key]
            db.execute("UPDATE briefings SET observation_limits=? WHERE id='series'", (json.dumps(saved),))
        self.store.run(historical)
        expected = stamps[-1].timestamp() + 120
        self.assertEqual(expected - t.timestamp(), 28)
        self.assertEqual(self.dot.local_snapshot("series")["report"]["cards"][0]["source_deadline"], expected)
        self.store.run(lambda db: append(db, event_id="disk", category="system", kind="disk",
            source="local_monitor", severity="info", observed=stamps[0].timestamp(), ttl=60, summary="disk"))
        ids.append("disk")
        self.dot.publish(Report.model_validate(data | {"briefing_id": "independent"}), lambda: None)
        self.store.run(lambda db: db.execute("DELETE FROM events"))
        self.assertEqual(self.dot.local_snapshot("independent")["report"]["cards"][0]["source_deadline"],
                         stamps[0].timestamp() + 60)

    async def test_observation_deadline_survives_retention_and_legacy_replay(self):
        self.authorize()
        t = datetime.now(UTC) - timedelta(minutes=3)
        self.store.run(
            lambda db: append(
                db,
                event_id="ram",
                category="system",
                kind="ram",
                source="local_monitor",
                severity="info",
                observed=t.timestamp(),
                ttl=120,
                summary="Memory sample",
                value=40,
            )
        )
        ev = self.dot.event_page(0, 1).events[0]
        self.assertEqual(ev.freshness, "stale")
        self.assertEqual(ev.valid_until, t + timedelta(seconds=120))
        card = {
            "title": "Memory",
            "text": "Measured",
            "category": "system",
            "provenance": "local",
            "observed_at": t,
            "event_ids": ["ram"],
            "fresh_for_seconds": 3600,
        }
        data = {
            "version": 1,
            "briefing_id": "observed",
            "generated_at": t,
            "valid_until": t + timedelta(hours=1),
            "timezone": "UTC",
            "cards": [card],
        }
        rich = {
            "version": 1,
            "blocks": [{"type": "progress", "label": "RAM", "value": 40}],
        }
        report = Report.model_validate(
            data
            | {
                "cards": [
                    card
                    | {
                        "rich_response": rich,
                        "links": [{"label": "Source", "url": "https://example.org"}],
                    }
                ]
            }
        )
        first = self.dot.publish(report, lambda: None)
        self.store.run(lambda db: db.execute("DELETE FROM events"))
        self.assertEqual(first, self.dot.publish(report, lambda: None))
        entry = self.dot.local_snapshot()["report"]["cards"][0]
        self.assertEqual(entry["source_deadline"], ev.valid_until.timestamp())
        self.assertEqual(
            entry["observations"],
            [
                {
                    "observed": t.timestamp(),
                    "expires": ev.valid_until.timestamp(),
                    "summary": "Memory sample",
                    "event_id": "ram", "source": "local_monitor", "kind": "ram",
                }
            ],
        )
        self.assertEqual(entry["rich_response"], rich)
        self.assertEqual(self.dot.status().freshness, "fresh")
        legacy = Report.model_validate(data)
        raw = legacy.model_dump_json(
            exclude={"cards": {"__all__": {"rich_response", "links"}}}
        )
        self.store.run(
            lambda db: db.execute(
                "UPDATE briefings SET report=?, observation_limits=NULL", (raw,)
            )
        )
        self.assertEqual(first, self.dot.publish(legacy, lambda: None))
        self.assertIsNone(
            self.dot.local_snapshot()["report"]["cards"][0]["source_deadline"]
        )
        for url in (
            "file:///tmp/x",
            "javascript:void(0)",
            "https://user:pass@example.org",
        ):
            with self.assertRaises(ValueError):
                Report.model_validate(
                    data
                    | {"cards": [card | {"links": [{"label": "Link", "url": url}]}]}
                )

    def test_legacy_text_and_source_urls(self):
        from marvin.dot.service import display_links

        card = {
            "text": "See (https://example.org/a_(b)).\nhttps://example.org/source",
            "provenance": "https://example.org/source",
        }
        links = display_links(card)
        self.assertEqual(
            [link["url"] for link in links],
            ["https://example.org/source", "https://example.org/a_(b)"],
        )
        card["text"] = (
            "Source https://name:password@example.org and https://example.org:bad"
        )
        self.assertEqual(display_links(card), links[:1])

    async def test_answer_schema_and_redacted_validation(self):
        self.authorize()
        catalog = {t.name: t for t in await self.mcp.list_tools()}
        schema = catalog["dot_answer_request"].inputSchema
        published = Path(__file__).resolve().parents[1] / "docs/integration/dot-tools.schema.json"
        self.assertEqual(schema, json.loads(published.read_text(encoding="utf-8"))["dot_answer_request"]["input"])
        self.assertFalse({"anyOf", "allOf", "oneOf", "if", "then"} & schema.keys())
        self.assertEqual(schema["type"], "object")
        self.assertNotIn("anyOf", schema)
        self.assertEqual(set(schema["required"]), {"request_id", "device_id", "reply_token"})
        self.assertEqual(set(schema["properties"]), set(schema["required"]) | {"answer", "rich_response"})
        self.assertEqual(schema["properties"]["reply_token"], catalog["dot_acknowledge_request"].inputSchema["properties"]["reply_token"])
        args = dict(request_id="test", device_id="device", reply_token="X" * 43)
        for fields, label in ((args, "answer"), (dict(args, answer="ok", reply_token="private-invalid-token"), "reply_token"),
                              ({"answer": "ok"}, "request_id"), (dict(args, rich_response={"blocks": []}), "rich_response")):
            reply = await self.call("dot_answer_request", **fields)
            self.assertEqual(reply["code"], "invalid_argument")
            self.assertIn(label, reply["message"])
            self.assertNotIn("private-invalid-token", str(reply))
            self.assertNotIn("X" * 43, str(reply))

    async def test_both_leases_restore_and_deliver_only_under_original_grant(self):
        from marvin.dot.generation import BRIEFING
        self.access = LocalAccess(self.profile)
        self.access.module("dot", True)
        self.access.set_policy("dot_events", "always")
        self.probe.access = self.access
        delivered = []
        def receiver(sub, body, event_id, check):
            check()
            if "challenge" in body:
                return 200, json.dumps({"challenge": body["challenge"]}).encode()
            delivered.append(body["name"])
            return 202, b""
        def open_subscriptions():
            instance = Requests(
                self.dot, self.probe.check, receiver,
                authority=self.probe.access.grant_identity, generation=self.probe.access.generation,
            )
            self.addAsyncCleanup(instance.close)
            return instance
        saved = open_subscriptions()
        keys = []
        for channel in (saved, saved.briefings):
            url = "https://example.org/" + channel.name
            params = {"name": channel.name, "delivery": {"mode": "webhook", "url": url,
                      "secret": "whsec_" + base64.b64encode(os.urandom(32)).decode()}}
            pending = asyncio.create_task(channel.rpc("events/subscribe", params))
            async with asyncio.timeout(1):
                while not channel.pending_url:
                    await asyncio.sleep(.01)
            channel.approve(url, channel.describe().get("proposal_token"))
            keys.append((await pending)["id"])
        await saved.close()
        restarted = LocalAccess(self.profile)
        restarted.module("dot", True)
        restarted.restore_policy()
        self.probe.access = restarted
        loaded = open_subscriptions()
        await loaded.submit("post-restart delivery")
        await asyncio.gather(*loaded.jobs)
        loaded.briefings.request(True)
        await loaded.briefings.tick()
        self.assertEqual(delivered, [NAME, BRIEFING])
        self.assertEqual([loaded.sub.id, loaded.briefings.sub.id], keys)
        restarted.configure(set())
        self.assertFalse(loaded.describe()["subscribed"])
        restarted.restore_policy()
        self.assertTrue(loaded.describe()["subscribed"])
        loaded.reset()
        await loaded.close()
        restored = open_subscriptions()
        self.assertFalse(restored.describe()["subscribed"])
        restarted.set_policy("dot_events", "denied")
        restarted.set_policy("dot_events", "always")
        self.assertFalse(restored.briefings.describe()["subscribed"])
        self.assertIsNone(restored.briefings.sub)

    async def test_registration_failures_leave_redacted_receipts(self):
        self.authorize()
        url = "https://example.org/private-callback?private=private-query"
        secret = "whsec_" + base64.b64encode(os.urandom(32)).decode()
        params = {
            "name": NAME,
            "delivery": {"url": url, "mode": "webhook", "secret": secret},
        }
        with self.assertLogs("marvin.dot.events", level="INFO") as logs:
            with (
                patch.object(self.requests, "approval_seconds", 0.03),
                self.assertRaisesRegex(ValueError, "approval_required"),
            ):
                await self.requests.rpc("events/subscribe", params)
            stale = self.requests.describe()["proposal_token"]
            await self.requests.rpc("events/unsubscribe", params)
            with self.assertRaisesRegex(ValueError, "stale_target"):
                self.requests.approve(url, stale)
            with patch.object(self.requests, "approval_seconds", .03), self.assertRaisesRegex(ValueError, "approval_required"):
                await self.requests.rpc("events/subscribe", params)
            self.assertEqual(self.requests.describe()["state"], "waiting_approval")
            self.access.set_grant("dot_events", False)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.requests.approve(url, self.requests.describe().get("proposal_token"))
            self.access.set_grant("dot_events", True)
            with patch.object(self.requests, "approval_seconds", .03), self.assertRaisesRegex(ValueError, "approval_required"):
                await self.requests.rpc("events/subscribe", params)
            self.requests.approve(url, self.requests.describe().get("proposal_token"))
            self.assertEqual(self.requests.describe()["state"], "approved")
            self.requests.sender = lambda *a: (302, b"private-response")
            with self.assertRaisesRegex(ValueError, "challenge_failed"):
                await self.requests.rpc("events/subscribe", params)
            self.assertIsNone(self.requests.sub)
            self.assertEqual(self.requests.describe()["state"], "challenge_failed")
            params["delivery"]["secret"] = "private-malformed-key"
            with self.assertRaisesRegex(ValueError, "invalid_argument"):
                await self.requests.rpc("events/subscribe", params)
        audit = json.dumps(list(self.requests.diagnostics)) + str(logs.output)
        for expected in (
            "approval.requested",
            "approval.granted",
            "challenge.started",
            "challenge.http_status",
            "302",
            "challenge.rejected",
            "invalid.signing_key",
        ):
            self.assertIn(expected, audit)
        for private in (
            url,
            secret,
            "private-query",
            "private-response",
            "private-malformed-key",
            "reply_token",
        ):
            self.assertNotIn(private, audit)

    async def register_briefing(self, endpoint=None):
        from marvin.dot.generation import BRIEFING

        endpoint = endpoint or self.requests
        channel = endpoint.briefings
        url = "https://example.org/briefings"
        params = {
            "name": BRIEFING,
            "delivery": {
                "mode": "webhook",
                "url": url,
                "secret": "whsec_" + base64.b64encode(bytes(range(32))).decode(),
            },
        }
        events = []

        def receiver(sub, body, key, check):
            check()
            if "challenge" in body:
                return 200, json.dumps({"challenge": body["challenge"]}).encode()
            events.append(body)
            return 202, b""

        channel.sender = receiver
        pending = asyncio.create_task(endpoint.rpc("events/subscribe", params))
        async with asyncio.timeout(2):
            while channel.pending_url != url:
                await asyncio.sleep(0.01)
        self.assertNotEqual(endpoint.pending_url, url)
        channel.approve(url, channel.describe().get("proposal_token"))
        await pending
        return events, params

    async def test_existing_receiver_publishes_during_steam_catalog_upgrade(self):
        self.authorize()
        events, _ = await self.register_briefing()
        channel = self.requests.briefings
        receiver = channel.sub.id
        # The same recipient has already received a request under the old catalog.
        channel.request(True)
        await channel.tick()
        data = events[-1]["data"]
        auth = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
        self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=auth))["state"], "running")
        steam = Mock(state="running")
        steam.briefing_access.return_value = {"revision": "a" * 64, "sources": ["news"]}
        self.dot.steam_source = lambda: steam
        self.dot.configure({"steam_briefing": True})
        now = datetime.now(UTC)
        system = dict(category="system", title="Состояние", text="Контрольный результат",
                      observed_at=now.isoformat(), provenance="local_test")
        report = dict(version=1, briefing_id="legacy", generated_at=now.isoformat(), timezone="UTC",
                      valid_until=(now + timedelta(hours=1)).isoformat(), cards=[system])
        async def send(payload, token):
            return await self.call("dot_publish_briefing", report=payload, correlation=token)
        bad = await send(report, dict(auth, reply_token="0" * 64))
        self.assertEqual(bad["code"], "permission_denied")
        self.assertIsNone(self.dot.status(include_steam=False).latest)
        accepted = await send(report, auth)
        self.assertEqual(accepted.get("briefing_id"), "legacy", accepted)
        self.assertEqual(await send(report, auth), accepted)
        self.assertEqual(channel.snapshot()["state"], "published")
        steam.briefing_access.assert_not_called()
        catalog = {tool.name: tool for tool in await self.mcp.list_tools()}
        self.assertIn("include_steam", catalog["dot_get_context"].inputSchema["properties"])
        self.assertIn("steam", catalog["dot_publish_briefing"].inputSchema["properties"]["report"]
                      ["properties"]["cards"]["items"]["properties"]["category"]["enum"])
        channel.request(True)
        await channel.tick()
        self.assertEqual(len(events), 2)
        self.assertEqual(channel.sub.id, receiver)
        token = {k: events[-1]["data"][k] for k in auth}
        self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=token))["state"], "running")
        ctx = (await self.call("dot_get_context", include_steam=True))["steam"]
        card = dict(system, category="steam", source_revision=ctx["revision"],
                    rich_response={"version": 1, "blocks": [{"type": "heading", "level": 2, "text": "Игры"}]})
        updated = dict(report, briefing_id="upgraded", generated_at=datetime.now(UTC).isoformat(), cards=[system, card])
        self.assertEqual((await send(updated, auth))["code"], "conflict")
        result = await send(updated, token)
        self.assertEqual(result.get("briefing_id"), "upgraded", result)
        self.assertEqual(await send(updated, token), result)
        self.assertEqual(channel.snapshot()["state"], "published")
        self.assertEqual(channel.sub.id, receiver)

    async def test_generation_registration_delivery_restart_and_atomic_publication(
        self,
    ):
        from marvin.dot.generation import BRIEFING

        self.authorize()
        names = [
            e["name"] for e in (await self.requests.rpc("events/list", {}))["events"]
        ]
        self.assertEqual(names, [NAME, BRIEFING])
        events, params = await self.register_briefing()
        channel = self.requests.briefings
        rid = await asyncio.to_thread(channel.request)
        self.assertEqual(
            await asyncio.gather(
                *[asyncio.to_thread(channel.request, True) for _ in range(4)]
            ),
            [rid] * 4,
        )
        await channel.tick()
        self.assertEqual(channel.snapshot()["state"], "delivered")
        (event,) = events
        self.assertEqual((event["eventId"], event["name"]), (rid, BRIEFING))
        auth = {k: v for k, v in event["data"].items() if k != "expires_at"}
        # A new runtime resumes the approved leased receiver; an accepted event is never resent.
        resumed = Requests(
            self.dot, self.probe.check,
            authority=self.access.grant_identity, generation=self.access.generation,
        )
        self.addAsyncCleanup(resumed.close)
        resumed.briefings.sender = lambda *_: self.fail("unexpected webhook replay")
        self.assertEqual(resumed.briefings.request(), rid)
        await resumed.briefings.tick()
        self.assertEqual(resumed.briefings.sub.id, channel.sub.id)
        self.assertEqual(resumed.briefings.snapshot()["attempts"], 1)
        self.assertEqual(
            (await self.call("dot_acknowledge_briefing", correlation=auth))["state"],
            "running",
        )
        now = datetime.now(UTC)
        report = {
            "version": 1,
            "briefing_id": "edition",
            "generated_at": now.isoformat(),
            "valid_until": (now + timedelta(hours=1)).isoformat(),
            "timezone": "UTC",
            "cards": [
                {
                    "category": "system",
                    "title": "Состояние",
                    "text": "Контрольный результат",
                    "observed_at": now.isoformat(),
                    "provenance": "local_test",
                    "event_ids": [],
                }
            ],
        }
        bad = await self.call(
            "dot_publish_briefing",
            report=report,
            correlation=auth | {"reply_token": "0" * 64},
        )
        self.assertEqual(bad["code"], "permission_denied")
        self.assertFalse(self.dot.status().latest)
        proactive = report | {"briefing_id": "proactive"}
        await self.call("dot_publish_briefing", report=proactive)
        self.assertEqual(channel.snapshot()["state"], "running")
        self.assertEqual(
            (
                await self.call(
                    "dot_publish_briefing", report=proactive, correlation=auth
                )
            )["code"],
            "conflict",
        )
        # A late publication is still useful; expiry does not invent a fresh observation.
        self.store.run(
            lambda db: db.execute(
                "UPDATE briefing_requests SET expires=0 WHERE id=?", (rid,)
            )
        )
        await channel.tick()
        self.assertEqual(channel.snapshot()["state"], "expired")
        accepted = await self.call(
            "dot_publish_briefing", report=report, correlation=auth
        )
        self.assertEqual(accepted["briefing_id"], "edition")
        self.assertEqual(channel.snapshot()["state"], "late")
        self.assertEqual(channel.notice()["published_id"], "edition")
        channel.noticed(rid)
        self.dot.seen("")
        self.assertIsNone(channel.snapshot()["displayed_at"])
        self.dot.briefing_displayed("proactive")
        self.assertIsNone(channel.snapshot()["displayed_at"])
        self.dot.briefing_displayed("edition")
        displayed = channel.snapshot()["displayed_at"]
        self.assertIsNotNone(displayed)
        self.dot.briefing_displayed("edition")
        self.assertEqual(channel.snapshot()["displayed_at"], displayed)
        self.assertEqual(
            await self.call("dot_publish_briefing", report=report, correlation=auth),
            accepted,
        )
        self.assertFalse(channel.notice())
        self.assertIsNone(channel.request())
        self.dot.configure({"frequency": "always"})
        self.assertIsNone(channel.request())
        self.assertTrue(channel.request(True))
        await self.requests.rpc("events/unsubscribe", params)
        self.assertEqual(channel.snapshot()["state"], "cancelled")
        self.assertFalse(channel.file.path.exists())

    async def test_generation_modes_limits_timeout_and_stable_retries(self):
        self.authorize()
        channel = self.requests.briefings
        for changes in ({"briefing": False}, {"briefing": True, "frequency": "new"}):
            self.dot.configure(changes)
            self.assertIsNone(channel.request())
        self.dot.configure(
            {"frequency": "always", "generation_retries": 1, "generation_timeout": 30}
        )
        rid = channel.request()
        await channel.tick()
        self.assertEqual(channel.snapshot()["attempts"], 0)
        self.assertEqual(
            channel.snapshot()["expires"] - channel.snapshot()["created"], 30
        )
        events, _ = await self.register_briefing()

        def unavailable(sub, body, key, check):
            check()
            events.append(body)
            raise OSError("unavailable")

        channel.sender = unavailable
        await channel.tick()
        # Rotating the webhook signing key must not alter an already issued event.
        verify = self.requests.briefings.sender
        channel.sender = lambda sub, data, key, check: (
            200,
            json.dumps({"challenge": data["challenge"]}).encode(),
        )
        rotated = {
            "name": "marvin.briefing.requested",
            "delivery": {
                "mode": "webhook",
                "url": channel.sub.url,
                "secret": "whsec_" + base64.b64encode(os.urandom(32)).decode(),
            },
        }
        await approve_rotation(channel, self.requests.rpc, rotated)
        channel.sender = verify
        self.assertEqual(channel.snapshot()["state"], "retry")
        self.store.run(lambda db: db.execute("UPDATE briefing_requests SET retry_at=0"))
        await channel.tick()
        await channel.tick()
        self.assertEqual(events[0], events[1])
        self.assertEqual(len(events), 2)
        self.assertEqual(
            (channel.snapshot()["id"], channel.snapshot()["state"]), (rid, "failed")
        )
        self.dot.configure({"frequency": "daily"})
        self.assertIsNone(channel.request())
        self.dot.configure({"frequency": "always"})
        manual = channel.request(True)
        self.assertNotEqual(manual, rid)
        self.store.run(
            lambda db: db.execute(
                "UPDATE briefing_requests SET expires=0 WHERE id=?", (manual,)
            )
        )
        await channel.tick()
        self.assertEqual(channel.snapshot()["state"], "expired")

    async def test_assistant_dot_once_and_only_after_publication(self):
        from unittest.mock import AsyncMock
        from marvin.core.ipc import AssistantCommand
        from marvin.desktop.service import DesktopCapture
        from marvin.desktop.assistant import Assistant
        from marvin.mcp.dependencies import delivery_checks, verify_delivery, delivery_complete
        from test_desktop_capture import fixture, W

        self.access.configure({"desktop_capture", "dot_events"})
        self.window.panel_token = "a"*64
        desktop = self.probe.desktop = DesktopCapture(self.window, self.probe.check)
        desktop.inventory = AsyncMock(return_value=fixture())
        desktop.acquire = AsyncMock()
        assistant = desktop.assistant = Assistant(desktop, {}, self.requests)
        self.addAsyncCleanup(assistant.close)
        self.mcp = create_server(self.probe, dot=self.dot, requests=self.requests)
        self.requests.sub = Subscription("sub", "https://example.org/callback", bytes(32),
                                         self.probe.check("dot_events"), time.time()+300)
        self.enterContext(patch("marvin.desktop.windows.inventory", return_value=(fixture(), {}, {})))
        sent = asyncio.Queue()
        loop = asyncio.get_running_loop()
        def send(sub, body, key, check):
            check()
            loop.call_soon_threadsafe(sent.put_nowait, body["data"])
            return 202, b""
        self.requests.sender = send
        async def command(action, **fields):
            return await assistant.command(AssistantCommand(op="game_assistant", panel_token=self.window.panel_token,
                                                             action=action, route="dot", **fields))

        for index in range(3):
            generation = (await command("open"))["generation"]
            self.assertEqual(desktop.acquire.await_count, index)
            marker = f"png-{index}".encode()
            desktop.acquire.return_value = (marker, [datetime.now(UTC)], {})
            await command("submit", window_id=W, generation=generation, question="Какой маркер?")
            data = await asyncio.wait_for(sent.get(), 3)
            self.assertEqual(set(data), {"device_id","request_id","reply_token","text","target","game_assistant"})
            auth = {k:data[k] for k in ("device_id","request_id","reply_token")}
            args = dict(target=data["target"], dot_request=auth, response_format="with_metadata")
            turn = assistant.turn
            await asyncio.gather(*self.requests.jobs)
            self.assertEqual(turn.stage, "accepted")
            self.assertFalse(desktop.lock.locked())
            async def claim(**fields):
                return await self.mcp.call_tool("desktop_get_screenshot", args | fields)
            self.assertTrue((await claim(target={"kind":"primary"})).isError)
            self.assertTrue((await claim(dot_request=auth | {"reply_token":"a"*43})).isError)
            self.assertTrue((await claim(response_format="image")).isError)
            self.assertEqual((await self.call("dot_answer_request", **auth, answer="early"))["code"], "permission_denied")
            if index == 2:
                await command("cancel", generation=generation)
            else:
                with delivery_checks() as checks:
                    result = await claim()
                self.assertFalse(result.isError, result.structuredContent)
                self.assertEqual(base64.b64decode(result.content[-1].data), marker)
                self.assertEqual(len(result.structuredContent["data"]["game_assistant"]["history"]), index)
                self.assertTrue((await claim()).isError)
                await verify_delivery(checks)
                self.assertFalse(turn.sent)
                delivery_complete(checks)
                self.assertTrue(turn.sent)
                rich = {"version": 1, "blocks": [{"type": "progress", "label": "Запас", "value": 73}]}
                answer = await self.call("dot_answer_request", **auth, rich_response=rich,
                                         **({"answer": "Ответ 0"} if not index else {}))
                self.assertEqual(answer["state"], "answered")
            await asyncio.wait_for(turn.task, 3)
            self.assertIsNone(turn.frame)
            self.assertTrue((await claim()).isError)
            self.assertEqual((await self.call("dot_answer_request", **auth, answer="late"))["code"], "permission_denied")
            self.assertEqual(turn.stage, "done" if index < 2 else "cancelled")
            if index < 2:
                self.assertEqual(turn.view()["rich"], rich)
                self.assertEqual(turn.view()["richOnly"], bool(index))
                self.assertEqual(turn.text, "Ответ 0" if not index else "Запас: 73%")
        self.window.call.assert_not_called()
        self.assertEqual(desktop.acquire.await_count, 3)
        self.assertEqual(self.store.run(lambda db: db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]), 0)

    async def test_async_answer_history_timing_and_durable_delivery(self):
        from marvin.dot.events import Subscription
        from marvin.ui.formatting import dot_response_blocks

        self.authorize()
        sub = Subscription(
            "sub",
            "https://example.org/callback",
            bytes(32),
            self.probe.check("dot_events"),
            time.time() + 300,
        )
        self.requests.sub = sub
        sent = []
        self.requests.sender = lambda _sub, body, _key, check: (
            check(),
            sent.append(body),
            (202, b""),
        )[-1]

        async def submit(question):
            rid = await self.requests.submit(question)
            await asyncio.gather(*self.requests.jobs)
            data = sent[-1]["data"].copy()
            data.pop("text")
            return rid, data

        key, auth = await submit("Исходный вопрос <local>")
        await self.call("dot_acknowledge_request", **auth)
        rich = {
            "version": 1,
            "blocks": [{"type": "progress", "label": "Измерение", "value": 35}],
        }
        first = await self.call(
            "dot_answer_request", **auth, answer="Ответ", rich_response=rich
        )
        self.assertEqual(first["state"], "answered")
        self.assertEqual(
            await self.call(
                "dot_answer_request", **auth, answer="Ответ", rich_response=rich
            ),
            first,
        )
        self.assertEqual(
            (await self.call("dot_answer_request", **auth, answer="Ответ"))["code"],
            "conflict",
        )
        item = self.dot.request_history()["items"][0]
        self.assertTrue(item["in_history"])
        self.assertLessEqual(item["created"], item["delivered_at"])
        self.assertLessEqual(item["delivered_at"], item["started_at"])
        self.assertEqual(
            item["processing_seconds"], item["answered_at"] - item["started_at"]
        )
        history = History(self.core)
        message = history.message("dot:" + key)
        self.assertEqual(
            (message["source"], message["delivery"], message["rich_response"]),
            ("Dot", "queued", rich),
        )
        blocks = dot_response_blocks(
            rich, message["content_markdown"], message["dot_request"]
        )
        self.assertIn("&lt;local&gt;", blocks[1]["html"])
        self.assertEqual(blocks[-1]["type"], "progress")
        history.delivery("dot:" + key, "displayed")
        # Simulate the crash window after the core commit and before the Dot dequeue.
        self.store.run(
            lambda db: db.execute(
                "UPDATE requests SET notice='popup' WHERE id=?", (key,)
            )
        )
        self.dot.flush_request_results()
        self.assertEqual(history.message("dot:" + key)["delivery"], "displayed")
        self.assertEqual(history.page(kind="message")["counts"]["message"], 1)
        self.dot.configure({"auto_show_answers": False, "monitoring": False})
        silent, auth = await submit("Без окна")
        correlated = dict(message_id="presentation-alias",title="Результаты исследования",source="ChatGPT",rich_response=rich)
        denied = await self.call("marvin_show_message", **correlated, dot_request=auth | {"reply_token":"a"*43})
        self.assertEqual(denied["code"],"permission_denied")
        first_receipt = await self.call("marvin_show_message", **correlated, dot_request=auth)
        self.assertEqual(first_receipt["data"]["message_id"],"dot:"+silent)
        await self.call("dot_answer_request", **auth, rich_response=rich)
        self.assertEqual(history.message("dot:" + silent)["delivery"], "stored")
        self.assertEqual(self.requests.proactive.snapshot()["stats"]["research"],2)
        self.assertEqual(self.requests.proactive.snapshot()["reports"][0]["executor_source"],"ChatGPT")
        self.assertIsNone(self.dot.request_history()["items"][0]["processing_seconds"])
        self.assertIsNone(self.dot.request_history()["items"][0]["started_at"])
        timeout, _ = await submit("Истекает")
        self.store.run(
            lambda db: db.execute(
                "UPDATE requests SET expires=0 WHERE id=?", (timeout,)
            )
        )
        self.dot.flush_request_results()
        self.dot.flush_request_results()
        self.assertEqual(
            history.message("dot:" + timeout)["dot_request"]["state"], "expired"
        )
        self.assertIsNone(
            history.message("dot:" + timeout)["dot_request"]["answered_at"]
        )
        self.assertEqual(history.page(kind="message")["counts"]["message"], 3)

    async def test_manual_receipts_preserve_reply_before_http_confirmation(self):
        from dot_receipt_peer import DelayedReceiver

        self.authorize()
        channel = self.requests
        receiver = DelayedReceiver()
        channel.sender = receiver
        await self.subscribe_after_approval(channel, channel, "https://receiver.example/answer")
        rid = await channel.submit("Проверка доставки")
        try:
            data = await asyncio.wait_for(receiver.event, 3)
            correlation = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
            self.assertEqual((await self.call("dot_acknowledge_request", **correlation))["state"], "running")
            self.assertEqual((await self.call("dot_answer_request", **correlation, answer="Принято"))["state"], "answered")
            before = self.dot.request_history()["items"][0]
            self.assertIsNone(before["delivered_at"])
        finally:
            receiver.release.set()
            await asyncio.gather(*channel.jobs)
        row = self.dot.request_history()["items"][0]
        self.assertEqual((row["id"], row["state"]), (rid, "answered"))
        self.assertLessEqual(row["created"], row["first_attempt_at"])
        self.assertLessEqual(row["first_attempt_at"], row["started_at"])
        self.assertLessEqual(row["answered_at"], row["delivered_at"])
        self.assertEqual(row["presentation_receipt"], "queued")

    async def test_manual_delivery_retries_only_until_the_receiver_confirms_work(self):
        from dot_receipt_peer import DelayedReceiver

        self.authorize()
        channel = self.requests
        channel.sender = DelayedReceiver()
        await self.subscribe_after_approval(channel, channel, "https://receiver.example/manual")
        for receipt in ("running", "answered", None):
            with self.subTest(receipt=receipt):
                first = DelayedReceiver()
                attempts = []

                def receive(sub, event, key, check):
                    check()
                    attempts.append(key)
                    if len(attempts) == 1:
                        first(sub, event, key, check)
                        raise ConnectionResetError("first HTTP response lost")
                    return 202, b""

                channel.sender = receive
                rid = await channel.submit("Проверка потери квитанции")
                try:
                    data = await asyncio.wait_for(first.event, 3)
                    auth = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
                    if receipt == "running":
                        self.assertEqual((await self.call("dot_acknowledge_request", **auth))["state"], receipt)
                    elif receipt == "answered":
                        self.assertEqual((await self.call("dot_answer_request", **auth, answer="Готово"))["state"], receipt)
                finally:
                    first.release.set()
                    await asyncio.gather(*channel.jobs)
                row = self.dot.request_history()["items"][0]
                self.assertEqual(row["id"], rid)
                self.assertEqual(row["state"], receipt or "sent")
                self.assertEqual(attempts, [rid] if receipt else [rid, rid])
                self.assertEqual(row["delivered_at"] is not None, receipt is None)

    async def test_manual_retry_rechecks_receiver_ack_after_opening_connection(self):
        from dot_receipt_peer import DelayedReceiver

        self.authorize()
        channel = self.requests
        connecting = DelayedReceiver()
        channel.sender = connecting
        await self.subscribe_after_approval(channel, channel, "https://receiver.example/manual")
        writes = []

        def receive(sub, event, key, check):
            if writes:
                # Simulate the final check in post() after a slow TLS handshake.
                connecting(sub, event, key, check)
            check()
            writes.append(key)
            if len(writes) == 1:
                raise ConnectionResetError("first HTTP response lost")
            return 202, b""

        channel.sender = receive
        rid = await channel.submit("Проверка запоздавшего подтверждения")
        try:
            data = await asyncio.wait_for(connecting.event, 3)
            auth = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
            self.assertEqual((await self.call("dot_acknowledge_request", **auth))["state"], "running")
        finally:
            connecting.release.set()
            await asyncio.gather(*channel.jobs)
        self.assertEqual(writes, [rid])
        row = self.dot.request_history()["items"][0]
        self.assertEqual(row["state"], "running")
        self.assertIsNone(row["delivered_at"])

    async def test_briefing_receipts_preserve_publication_before_http_confirmation(self):
        from dot_receipt_peer import DelayedReceiver

        self.authorize()
        await self.register_briefing()
        channel = self.requests.briefings
        receiver = DelayedReceiver()
        channel.sender = receiver
        rid = channel.request(True)
        job = asyncio.create_task(channel.tick())
        try:
            data = await asyncio.wait_for(receiver.event, 3)
            correlation = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
            self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=correlation))["state"], "running")
            now = datetime.now(UTC)
            report = {"version": 1, "briefing_id": "delayed-http", "timezone": "UTC",
                "generated_at": now.isoformat(), "valid_until": (now + timedelta(hours=1)).isoformat(),
                "cards": [{"category": "system", "title": "Отчёт", "text": "Контрольный результат",
                           "observed_at": now.isoformat(), "provenance": "test"}]}
            self.assertEqual((await self.call("dot_publish_briefing", correlation=correlation, report=report))["briefing_id"], "delayed-http")
            before = channel.snapshot()
            self.assertEqual(before["state"], "published")
            self.assertIsNone(before["delivered_at"])
        finally:
            receiver.release.set()
            await job
        row = channel.snapshot()
        self.assertEqual((row["id"], row["state"]), (rid, "published"))
        self.assertLessEqual(row["first_attempt_at"], row["started_at"])
        self.assertLessEqual(row["started_at"], datetime.fromisoformat(row["published_at"]).timestamp())
        self.assertLessEqual(datetime.fromisoformat(row["published_at"]).timestamp(), row["delivered_at"])
        self.assertIsNone(row["displayed_at"])

    async def test_failed_delivery_has_one_local_notice_without_false_receipts(self):
        from marvin.dot.events import Subscription

        self.authorize()
        self.requests.sub = Subscription(
            "sub",
            "https://example.org",
            bytes(32),
            self.probe.check("dot_events"),
            time.time() + 120,
        )
        self.requests.sender = lambda *args: (403, b"")
        key = await self.requests.submit("Вопрос")
        await asyncio.gather(*self.requests.jobs)
        self.dot.flush_request_results()
        entry = self.dot.request_history()["items"][0]
        self.assertEqual(entry["state"], "failed")
        for field in (
            "delivered_at",
            "started_at",
            "answered_at",
            "elapsed_seconds",
            "processing_seconds",
        ):
            self.assertIsNone(entry[field])
        history = History(self.core)
        self.assertEqual(history.message()["id"], "dot:" + key)
        self.assertEqual(history.page(kind="message")["counts"]["message"], 1)

    async def subscribe_after_approval(self, requests, channel, url):
        params = {"name": channel.name, "ttlMs": 60_000, "delivery": {
            "url": url, "mode": "webhook",
            "secret": "whsec_" + base64.b64encode(bytes(range(32))).decode(),
        }}
        pending = asyncio.create_task(requests.rpc("events/subscribe", params))
        async with asyncio.timeout(2):
            while channel.pending_url != url:
                await asyncio.sleep(0.001)
        channel.approve(url, channel.describe().get("proposal_token"))
        return (await pending)["id"]

    async def test_refresh_rechecks_consent_and_expiry_before_persisting(self):
        self.access.set_policy("dot_events", "always")
        channel = self.requests
        url = "https://example.org/lease"

        def challenge(sub, body, event_id, check):
            check()
            return 200, json.dumps({"challenge": body["challenge"]}).encode()

        channel.sender = challenge
        for transition, error in (("pause", "permission_denied"), ("expire", "approval_required")):
            with self.subTest(transition=transition):
                channel.reset()
                await self.subscribe_after_approval(self.requests, channel, url)
                previous = channel.file.path.read_bytes()
                clock = [time.time()]
                save = channel.file.save

                def change_during_write(sub, **kwargs):
                    save(sub, **kwargs)
                    if transition == "pause":
                        self.access.module("dot", False)
                    else:
                        clock[0] = channel.sub.expires + 1

                refresh = {"name": channel.name, "delivery": {
                    "url": url, "mode": "webhook",
                    "secret": "whsec_" + base64.b64encode(b"n" * 32).decode(),
                }}
                with patch("time.time", side_effect=lambda: clock[0]), patch.object(
                    channel.file, "save", side_effect=change_during_write
                ), self.assertRaisesRegex(ValueError, error):
                    await approve_rotation(channel, channel.rpc, refresh)
                self.assertEqual(channel.file.path.read_bytes(), previous)
                self.access.module("dot", True)

    async def test_upgrade_preserves_only_current_legacy_briefing_correlation(self):
        self.access.set_policy("dot_events", "always")
        identity = self.access.grant_identity("dot_events")
        channel = self.requests.briefings
        url = "https://example.org/legacy"
        signing_key = bytes(range(32))
        receiver = channel.receiver_id(url)
        # A legacy profile has no separate correlation key on disk. Its delivered
        # request was signed with the original key, before upgrading the runtime.
        channel.file.save(Subscription(receiver, url, signing_key, self.access.require("dot_events"),
                                       time.time() + 600, grant_id=identity))
        rid = channel.request(True)
        token = hmac.new(signing_key, ("briefing:" + rid).encode(), hashlib.sha256).hexdigest()
        self.store.run(lambda db: db.execute(
            "UPDATE briefing_requests SET state='delivered', receiver=?, token_hash=?, attempts=1 WHERE id=?",
            (receiver, hashlib.sha256(token.encode()).hexdigest(), rid),
        ))
        correlation = {"request_id": rid, "device_id": channel.device, "reply_token": token}

        async def restart():
            await self.requests.close()
            self.access = LocalAccess(self.profile)
            self.access.module("dot", True)
            self.access.restore_policy()
            self.open_dot()
            return self.requests.briefings

        def challenge(sub, body, event_id, check):
            check()
            return 200, json.dumps({"challenge": body["challenge"]}).encode()

        channel = await restart()
        self.assertTrue(channel.describe()["subscribed"])
        self.assertEqual(channel.sub.grant_id, identity)
        self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=correlation))["state"], "running")
        channel.sender = challenge
        await approve_rotation(channel, channel.rpc, {"name": channel.name, "delivery": {
            "url": url, "mode": "webhook", "secret": "whsec_" + base64.b64encode(b"r" * 32).decode(),
        }})
        channel = await restart()
        self.assertTrue(channel.describe()["subscribed"])
        self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=correlation))["state"], "running")
        self.access.set_policy("dot_events", "denied")
        self.access.set_policy("dot_events", "always")
        channel.sender = challenge
        await self.subscribe_after_approval(self.requests, channel, url)
        self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=correlation))["code"],
                         "permission_denied")

    async def test_temporary_dot_pause_resumes_only_the_current_persistent_receiver(self):
        from marvin.core import ipc
        from marvin.core.modules import EventBus, Registry
        from marvin.runtime import Management

        registry = Registry({"core": self.core, "dot": self.store}, EventBus(),
                            self.access, probe=self.probe)
        module = registry.modules["dot"]
        self.addAsyncCleanup(module.stop)
        self.window.access = self.access
        self.window.panel_token = "d" * 64
        runtime = Management(self.profile, None, self.window, None, registry, None)
        runtime.requests = channel = module.requests

        def receiver(sub, body, event_id, check):
            check()
            return 200, json.dumps({"challenge": body["challenge"]}).encode()

        channel.sender = receiver
        await runtime.handle(ipc.ModuleRequest(op="module", name="dot", running=True))
        self.access.set_policy("dot_events", "always")
        identity = self.access.grant_identity("dot_events")
        receiver_id = await self.subscribe_after_approval(channel, channel, "https://example.org/original")

        async def pause(paused):
            await runtime.handle(ipc.ModulePause(op="module_pause", name="dot", running=not paused,
                                                 panel_token=self.window.panel_token))

        await pause(True)
        self.assertFalse(channel.describe()["subscribed"])
        await pause(False)
        self.assertTrue(channel.describe()["subscribed"])
        self.assertEqual((channel.sub.id, channel.sub.grant_id), (receiver_id, identity))
        await pause(True)
        self.access.set_policy("dot_events", "denied")
        await pause(False)
        self.access.set_policy("dot_events", "always")
        self.assertFalse(channel.describe()["subscribed"])
        self.assertNotEqual(self.access.grant_identity("dot_events"), identity)

    async def test_dot_image_consent_includes_desktop_provider_lifecycle(self):
        self.access.module("desktop", True)
        self.access.set_policy("dot_image", "session")

        def decide(grant, epoch):
            if restart_desktop:
                self.access.module("desktop", False)
                self.access.module("desktop", True)
            else:
                self.access.set_policy("read", "always")
            return b"synthetic", {}

        self.window.call.side_effect = decide
        for restart_desktop in (True, False):
            response = await self.mcp.call_tool("dot_get_probe_image", {"response_format": "image"})
            if restart_desktop:
                self.assertEqual(response.structuredContent["code"], "permission_denied")
            else:
                self.assertFalse(response.isError)
                self.assertEqual([part.type for part in response.content], ["image"])

    async def test_reply_requires_continuous_approval_of_the_receiver(self):
        self.access.set_policy("dot_events", "always")
        for channel in (self.requests, self.requests.briefings):
            for change in ("replace", "expire"):
                with self.subTest(channel=channel.name, change=change):
                    channel.reset()
                    received = []

                    def receiver(sub, body, event_id, check):
                        check()
                        if "challenge" in body:
                            return 200, json.dumps({"challenge": body["challenge"]}).encode()
                        received.append(body["data"])
                        return 202, b""

                    channel.sender = receiver
                    url = "https://example.org/original"
                    original = await self.subscribe_after_approval(self.requests, channel, url)
                    if channel is self.requests:
                        await channel.submit("Вопрос")
                        await asyncio.gather(*channel.jobs)
                    else:
                        channel.request(True)
                        await channel.tick()
                    (data,) = received
                    auth = {k: data[k] for k in ("device_id", "request_id", "reply_token")}
                    # Keep the request itself live while the recipient's lease changes.
                    clock = time.time() + (65 if change == "expire" else 0)
                    with patch("time.time", return_value=clock):
                        if change == "replace":
                            await self.subscribe_after_approval(self.requests, channel, "https://example.org/replacement")
                        self.assertEqual(await self.subscribe_after_approval(self.requests, channel, url), original)
                        if channel is self.requests:
                            receipt = await self.call("dot_acknowledge_request", **auth)
                        else:
                            receipt = await self.call("dot_acknowledge_briefing", correlation=auth)
                        self.assertEqual(receipt.get("code"), "permission_denied", receipt)
                    self.assertEqual(len(received), 1)

    async def test_protocol_to_local_answer_cancel_and_revocation(self):
        self.authorize()
        self.access.set_policy("dot_events", "always")
        received = []

        def echo(sub, body, event_id, check):
            check()
            if body.get("type") == "verification":
                return 200, json.dumps({"challenge": body["challenge"]}).encode()
            received.append(body)
            return 202, b""

        self.requests.sender = echo
        app = self.mcp.streamable_http_app()
        params = {
            "name": NAME,
            "arguments": {},
            "delivery": {
                "mode": "webhook",
                "url": "https://example.org/receiver",
                "secret": "whsec_" + base64.b64encode(bytes(range(32))).decode(),
            },
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(
                    app=install_events(app, self.mcp, self.requests)
                ),
                base_url="http://127.0.0.1:8765",
                headers={
                    "x-marvin-transport": "test-forwarder",
                    "accept": "application/json, text/event-stream",
                },
            ) as client,
        ):

            async def rpc(method, params):
                r = await client.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": method,
                        "params": params,
                    },
                )
                return r.json()

            handshake = await rpc(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "clientInfo": {"name": "test", "version": "1"},
                    "capabilities": {},
                },
            )
            self.assertIn("events", handshake["result"]["capabilities"])
            self.assertEqual(
                (await rpc("events/list", {}))["result"]["events"][0]["name"], NAME
            )
            with patch.object(self.requests, "approval_seconds", 0.03):
                self.assertEqual(
                    (await rpc("events/subscribe", params))["error"]["message"],
                    "approval_required",
                )
            self.requests.approve(self.requests.pending_url, self.requests.describe().get("proposal_token"))
            sub = (await rpc("events/subscribe", params))["result"]["id"]
            self.assertEqual(
                (await rpc("events/subscribe", params))["result"]["id"], sub
            )
            rid = await self.requests.submit("Test")
            await asyncio.gather(*self.requests.jobs)
            self.assertEqual(received[0]["eventId"], rid)
            # A confirmed delivery still belongs to the original right and receiver
            # when the user changes a different grant or re-saves the current one.
            identity = self.access.grant_identity("dot_events")
            self.access.set_policy("read", "always")
            self.access.set_policy("dot_events", "always")
            self.assertEqual(self.access.grant_identity("dot_events"), identity)
            self.assertTrue(self.requests.describe()["subscribed"])
            d = received[0]["data"].copy()
            d.pop("text")
            wrong_device = d | {"device_id": "other-device"}
            self.assertEqual(
                (await self.call("dot_answer_request", **wrong_device, answer="Read"))[
                    "code"
                ],
                "permission_denied",
            )
            self.assertEqual(
                (await self.call("dot_acknowledge_request", **wrong_device))["code"],
                "permission_denied",
            )
            for _ in range(2):
                receipt = await self.call("dot_acknowledge_request", **d)
                self.assertEqual(receipt, {"request_id": rid, "state": "running"})
            self.requests.state(
                rid, "sent"
            )  # Late delivery receipt cannot undo receiver progress.
            self.assertEqual(
                self.dot.local_snapshot()["requests"][0]["state"], "running"
            )
            answer = await self.call("dot_answer_request", **d, answer="Read")
            self.assertEqual(answer["state"], "answered")
            self.assertEqual(await self.call("dot_acknowledge_request", **d), answer)
            self.assertEqual(
                await self.call("dot_answer_request", **d, answer="Read"), answer
            )
            self.assertEqual(
                (await self.call("dot_answer_request", **d, answer="Different"))[
                    "code"
                ],
                "conflict",
            )
            self.assertEqual(self.dot.local_snapshot()["requests"][0]["answer"], "Read")
            self.assertEqual(History(self.core).page(kind="message")["counts"]["message"], 1)
            self.assertEqual(len(received), 1)
            rid2 = await self.requests.submit("Another")
            self.requests.cancel(rid2)
            await asyncio.gather(*self.requests.jobs)
            self.assertEqual(len(received), 1)
            expiring = await self.requests.submit("Deadline")
            await asyncio.gather(*self.requests.jobs)
            late = received[-1]["data"].copy()
            late.pop("text")
            self.assertEqual(
                (await self.call("dot_acknowledge_request", **late))["state"], "running"
            )
            self.store.run(
                lambda db: db.execute(
                    "UPDATE requests SET expires=0 WHERE id=?", (expiring,)
                )
            )
            self.assertEqual(
                (await self.call("dot_answer_request", **late, answer="Late"))["code"],
                "cancelled",
            )
            self.assertEqual(
                self.dot.local_snapshot()["requests"][0]["state"], "expired"
            )
            recovered = Requests(
                self.dot, self.probe.check, echo,
                authority=self.access.grant_identity, generation=self.access.generation,
            )
            self.assertIsNone(recovered.sub)
            self.assertTrue(recovered.describe()["subscribed"])
            self.assertEqual(recovered.sub.id, sub)
            await recovered.close()
            self.access.set_grant("dot_events", False)
            self.assertEqual(
                (await rpc("events/list", {}))["error"]["message"], "permission_denied"
            )
            self.assertRaises(
                ValueError,
                self.requests.complete,
                rid,
                d["device_id"],
                d["reply_token"],
                "Read",
            )
            self.access.set_grant("dot_events", True)
            self.assertEqual((await rpc("events/unsubscribe", params))["result"], {})
            self.assertIsNone(self.requests.sub)

    def test_callback_only_uses_public_destination_and_no_image_without_consent(self):
        from marvin.dot.events import Subscription

        sub = Subscription(
            "id", "https://example.org/receiver", bytes(32), 1, time.time() + 60
        )
        with (
            patch(
                "marvin.dot.events.socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("127.0.0.1", 443))],
            ),
            patch("marvin.dot.events.socket.create_connection") as connect,
        ):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                post(sub, {}, "test", lambda: None)
            connect.assert_not_called()
        self.access.configure({"dot_read"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.probe.check("dot_image")

    @unittest.skipUnless(
        os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
    )
    async def test_official_client_forwards_catalog_and_subscription(self):
        import uvicorn
        from tunnel_loopback import command_for, forward

        self.authorize()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            gateway = create_server(
                self.probe, port, dot=self.dot, requests=self.requests
            )
            app = install_events(gateway.streamable_http_app(), gateway, self.requests)
            server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(8):
                    while not server.started:
                        await asyncio.sleep(0.02)
                with ExitStack() as stack:
                    queues = []
                    self.requests.approval_seconds = 8
                    self.requests.sender = lambda sub, data, key, check: (
                        200,
                        json.dumps({"challenge": data["challenge"]}).encode(),
                    )
                    relay = forward(
                        self.profile,
                        port,
                        "events/list",
                        {},
                        on_queue=queues.append,
                        on_client=lambda client: setattr(self.window, "tunnel", client),
                    )
                    _, _, replies = await asyncio.to_thread(stack.enter_context, relay)
                    reply = await asyncio.to_thread(replies.get, True, 15)
                    reply_catalog = reply["resp_json"]["result"]["events"]
                    self.assertEqual(reply_catalog[0]["name"], NAME)
                    url = "https://example.org/callback"
                    params = {
                        "name": NAME,
                        "arguments": {},
                        "cursor": None,
                        "delivery": {
                            "mode": "webhook",
                            "url": url,
                            "secret": "whsec_" + base64.b64encode(bytes(32)).decode(),
                        },
                    }
                    queues[0].put(command_for("events/subscribe", params))
                    async with asyncio.timeout(7):
                        while self.requests.pending_url != url:
                            await asyncio.sleep(0.02)
                    self.requests.approve(url, self.requests.describe().get("proposal_token"))
                    reply = await asyncio.to_thread(replies.get, True, 15)
                    sid = reply["resp_json"]["result"]["id"]
                    queues[0].put(command_for("events/subscribe", params))
                    again = await asyncio.to_thread(replies.get, True, 15)
                    self.assertEqual(again["resp_json"]["result"]["id"], sid)
                    async def wire(method, params):
                        queues[0].put(command_for(method, params))
                        reply = await asyncio.to_thread(replies.get, True, 15)
                        return reply["resp_json"]["result"]

                    tools = {t["name"]: t for t in (await wire("tools/list", {}))["tools"]}
                    delivered = tools["marvin_show_message"]["inputSchema"]
                    self.assertTrue({"message_id","title","source"} <= set(delivered["required"]))
                    for field in ("message_id","title","source"):
                        self.assertEqual(delivered["properties"][field]["type"], "string")
                    self.assertIn("initiative", delivered["properties"])
                    self.assertNotIn("$ref", json.dumps(delivered))
                    schema = tools["dot_answer_request"]["inputSchema"]
                    self.assertEqual(schema["type"], "object")
                    self.assertNotIn("anyOf", schema)
                    self.assertEqual(set(schema["required"]), {"request_id", "device_id", "reply_token"})
                    rich = {"version": 1, "blocks": [
                        {"type": "metrics", "items": [{"label": "RAM", "value": 61}]},
                        {"type": "table", "columns": ["RAM"], "rows": [[61]]},
                        {"type": "chart", "kind": "line", "title": "RAM", "labels": ["now"],
                         "series": [{"name": "RAM", "values": [61]}]}]}
                    receipts = []
                    def receive(sub, body, key, check):
                        check()
                        if "challenge" in body:
                            return 200, json.dumps({"challenge": body["challenge"]}).encode()
                        receipts.append(body)
                        return 202, b""
                    self.requests.sender = receive
                    for fields in ({"answer": "ok"}, {"rich_response": rich}, {"answer": "ok", "rich_response": rich}):
                        await self.requests.submit("local wire check")
                        await asyncio.gather(*self.requests.jobs)
                        auth = {k: v for k, v in receipts[-1]["data"].items() if k != "text"}
                        result = await wire("tools/call", {"name": "dot_answer_request", "arguments": auth | fields})
                        self.assertEqual(result["structuredContent"]["state"], "answered", result.get("isError"))
                    stages = [row["stage"] for row in self.requests.diagnostics]
                    for stage in (
                        "events/list",
                        "events/subscribe",
                        "approval.granted",
                        "challenge.verified",
                        "subscription.saved",
                        "subscription.refreshed",
                    ):
                        self.assertIn(stage, stages)
                    self.assertEqual(stages.count("challenge.verified"), 1)
                    from marvin.dot.generation import BRIEFING

                    self.assertEqual(
                        [e["name"] for e in reply_catalog], [NAME, BRIEFING]
                    )
                    generation = self.requests.briefings
                    generation.sender = self.requests.sender
                    queues[0].put(
                        command_for("events/subscribe", params | {"name": BRIEFING})
                    )
                    async with asyncio.timeout(7):
                        while generation.pending_url != url:
                            await asyncio.sleep(0.02)
                    generation.approve(url, generation.describe().get("proposal_token"))
                    confirmed = await asyncio.to_thread(replies.get, True, 15)
                    self.assertNotEqual(confirmed["resp_json"]["result"]["id"], sid)
                    self.assertEqual(self.requests.sub.id, sid)
                    from marvin.dot.proactive import NAME as SIGNIFICANT
                    from marvin.core.catalog import CATALOG
                    from marvin.core.observations import Observation
                    self.access.module("codex",True)
                    self.access.configure({"dot_read","dot_briefing_read","dot_publish","dot_notify","dot_proactive","dot_events","codex_observations"})
                    self.dot.configure({"allowed":["system","projects"]})
                    engine = self.requests.proactive
                    engine.registry = CATALOG.events
                    listed = await wire("events/list",{})
                    self.assertEqual([e["name"] for e in listed["events"]],[NAME,BRIEFING,SIGNIFICANT])
                    delivered = []
                    def significant_peer(sub, body, key, check):
                        check()
                        if body.get("type") == "verification":
                            return 200,json.dumps({"challenge":body["challenge"]}).encode()
                        delivered.append(body["data"])
                        return 202,b""
                    engine.sender = significant_peer
                    queues[0].put(command_for("events/subscribe",params | {"name":SIGNIFICANT}))
                    async with asyncio.timeout(8):
                        while engine.pending_url != url:
                            await asyncio.sleep(.02)
                    engine.approve(url, engine.describe().get("proposal_token"))
                    subscribed = (await asyncio.to_thread(replies.get,True,15))["resp_json"]["result"]["id"]
                    self.assertNotIn(subscribed,{sid,confirmed["resp_json"]["result"]["id"]})
                    engine.configure(dict(level="active",categories=["development"],quiet_start=0,quiet_end=0,debounce=0))
                    now = datetime.now(UTC)
                    CATALOG.events.bind("codex",engine.receive)(Observation(schema_version=1,kind="codex.task_completed",
                        source_event_id="acceptance",subject_id="acceptance",position=1,historical=False,
                        observed_at=now,expires_at=now+timedelta(minutes=2),transition="point",facts={}))
                    stop = asyncio.Event()
                    worker = asyncio.create_task(engine.run(stop,None))
                    try:
                        async with asyncio.timeout(8):
                            while not delivered:
                                await asyncio.sleep(.02)
                        correlation = {k:delivered[0][k] for k in ("event_id","device_id","reply_token")}
                        async def briefing_call(name, **args):
                            result = await wire("tools/call", {"name": name, "arguments": args})
                            self.assertFalse(result.get("isError"), result)
                            return result["structuredContent"]
                        base = await briefing_call("dot_get_latest_briefing")
                        project = dict(category="projects", title="Готов результат", text="Задача завершилась.",
                                       provenance="Codex", observed_at=delivered[0]["observed_at"])
                        patch_args = dict(correlation=correlation, base_revision=base["revision"], cards=[project])
                        edition = await briefing_call("dot_update_briefing_for_event", **patch_args)
                        self.assertEqual(await briefing_call("dot_update_briefing_for_event", **patch_args), edition)
                        updated = await briefing_call("dot_get_latest_briefing")
                        self.assertEqual(updated["report"]["briefing_id"], edition["briefing_id"])
                        self.assertIn("projects", [c["category"] for c in updated["report"]["cards"]])
                        response = await wire("tools/call",{"name":"marvin_show_message","arguments":dict(
                            message_id="significant",source="Dot",title="Результат проверки",initiative=correlation,
                            rich_response=rich)})
                        self.assertFalse(response.get("isError"),response)
                    finally:
                        stop.set()
                        engine.wake.set()
                        await worker
                    self.access.module("dot", False)
                    off = await wire("tools/list", {})
                    self.assertNotIn("dot_answer_request", {tool["name"] for tool in off["tools"]})
                    self.access.module("dot", True)
                    restored = await wire("tools/list", {})
                    self.assertIn("dot_answer_request", {tool["name"] for tool in restored["tools"]})

            finally:
                server.should_exit = True
                await task

    def test_v3_answers_migrate_to_history_without_invented_times_or_popups(self):
        import pysqlite3

        from marvin.dot.schema import SCHEMA

        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)
            key = "a" * 32
            created = time.time() - 150
            with closing(pysqlite3.connect(str(profile / "dot.sqlite"))) as db, db:
                for migration in SCHEMA[1][:3]:
                    for statement in migration:
                        db.execute(statement)
                db.execute(f"PRAGMA application_id={SCHEMA[0]}")
                db.execute("PRAGMA user_version=3")
                db.execute(
                    "INSERT INTO requests VALUES (?,?,?,?,?,?,?)",
                    (
                        key,
                        "device",
                        created,
                        created + 120,
                        "answered",
                        "Старый вопрос",
                        "Старый ответ",
                    ),
                )
            for _ in range(2):
                with closing(Store(profile, "dot")) as store:
                    service = Service(store, self.core)
                    service.flush_request_results()
                    (item,) = service.request_history()["items"]
                    self.assertTrue(item["in_history"])
                    self.assertEqual(item["created"], created)
                    for field in (
                        "first_attempt_at",
                        "delivered_at",
                        "started_at",
                        "answered_at",
                        "elapsed_seconds",
                        "processing_seconds",
                    ):
                        self.assertIsNone(item[field])
                    record = History(self.core).message("dot:" + key)
                    self.assertEqual(
                        (record["delivery"], record["content_markdown"]),
                        ("stored", "Старый ответ"),
                    )
            self.assertTrue((profile / "backups/before-v3/dot.sqlite").is_file())
            self.assertEqual(
                History(self.core).page(kind="message")["counts"]["message"], 1
            )

    def test_migration_backup_restore_revokes_categories(self):
        import pysqlite3

        from marvin.dot.schema import SCHEMA

        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)
            path = profile / "dot.sqlite"
            db = pysqlite3.connect(str(path))
            with db:
                for statement in SCHEMA[1][0]:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id={SCHEMA[0]}")
                db.execute("PRAGMA user_version=1")
                append(
                    db,
                    event_id="old",
                    category="system",
                    kind="test",
                    source="probe",
                    severity="info",
                    observed=None,
                    summary="Before migration",
                )
            db.close()
            store = Store(profile, "dot")
            try:
                service = Service(store, self.core)
                service.configure({"allowed": ["system"]})
                self.assertTrue((profile / "backups/before-v1/dot.sqlite").exists())
                self.assertEqual(service.event_page(0, 4).events[0].event_id, "old")
                store.backup(profile / "copy.sqlite")
                store.restore(profile / "copy.sqlite")
                self.assertEqual(service.settings().allowed, [])
            finally:
                store.close()

    def test_callback_signature_covers_exact_body_and_refuses_redirect(self):
        import hashlib
        import hmac

        from marvin.dot.events import Subscription

        sub = Subscription(
            "sub-id", "https://example.org/event", bytes(range(32)), 1, time.time() + 20
        )
        body = {"eventId": "id", "data": {"text": "Проверка"}}
        with (
            patch(
                "marvin.dot.events.socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
            ),
            patch("marvin.dot.events.socket.create_connection") as sock,
            patch("marvin.dot.events.ssl.create_default_context") as context,
            patch("marvin.dot.events.http.client.HTTPSConnection") as connection,
        ):
            receiver = connection.return_value
            receiver.getresponse.return_value.status = 302
            receiver.getresponse.return_value.read.return_value = b""
            self.assertEqual(post(sub, body, "id", lambda: None)[0], 302)
            sock.assert_called_once_with(("93.184.216.34", 443), timeout=4)
            self.assertEqual(
                context.return_value.wrap_socket.call_args.kwargs["server_hostname"],
                "example.org",
            )
            receiver.request.assert_called_once()
            kwargs = receiver.request.call_args.kwargs
            headers = kwargs["headers"]
            signed = ("id." + headers["webhook-timestamp"] + ".").encode() + kwargs[
                "body"
            ]
            expected = base64.b64encode(
                hmac.digest(sub.key, signed, hashlib.sha256)
            ).decode()
            self.assertEqual(headers["webhook-signature"], "v1," + expected)
            self.assertEqual(headers["X-MCP-Subscription-Id"], "sub-id")

            sub.old_key, sub.rotate_until = b"previous-test-signing-key" * 2, 200
            for now, keys in ((199, [sub.key, sub.old_key]), (200, [sub.key])):
                with self.subTest(timestamp=now), patch("marvin.dot.events.time.time", return_value=now):
                    post(sub, body, "id", lambda: None)
                    sent = receiver.request.call_args.kwargs
                    signed = f"id.{now}.".encode() + sent["body"]
                    expected = ["v1," + base64.b64encode(hmac.digest(k, signed, "sha256")).decode() for k in keys]
                    self.assertEqual(sent["headers"]["webhook-signature"].split(), expected)


    def test_quiet_hours_cooldown_and_expired_queue(self):
        from marvin.dot.contracts import Notification

        self.authorize()
        moment = datetime.now(UTC)
        note = Notification(category="system", expires_at=moment + timedelta(minutes=1))

        def check():
            self.core.run(lambda db: self.dot.check_notification(db, note))

        hour = datetime.now().hour
        self.dot.configure({"quiet_start": hour, "quiet_end": (hour + 1) % 24})
        with self.assertRaisesRegex(ValueError, "quiet_hours"):
            check()
        self.dot.configure({"quiet_start": 0, "quiet_end": 0})
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            self.core.run(
                lambda db: self.dot.check_notification(
                    db, Notification(category="system", expires_at=moment)
                )
            )
        box = Outbox(self.core)
        for index in range(3):
            box.accept(
                "notify:" + str(index),
                json.dumps(
                    {
                        "origin": "remote_notification",
                        "category": "system",
                        "expires_at": time.time() + 60,
                    }
                ),
                lambda: None,
                before_insert=lambda db: self.dot.check_notification(db, note),
            )
        with self.assertRaisesRegex(ValueError, "busy"):
            check()
        self.assertFalse(History(self.core).message(notification_categories=[]))
        self.assertTrue(History(self.core).message(notification_categories=["system"]))
        box.accept(
            "local:expired", json.dumps({"expires_at": time.time() - 1}), lambda: None
        )
        History(self.core).message()
        self.assertEqual(box.status("local:expired").delivery, "expired")

    async def test_briefing_retry_rechecks_ack_after_connect(self):
        from dot_receipt_peer import DelayedReceiver

        self.authorize()
        self.dot.configure({"generation_retries": 1})
        await self.register_briefing()
        channel = self.requests.briefings
        connecting = DelayedReceiver()
        writes = []

        def receive(sub, event, key, check):
            if writes:
                connecting(sub, event, key, check)
            check()
            writes.append(key)
            if len(writes) == 1:
                raise ConnectionResetError("lost receipt")
            return 202, b""

        channel.sender = receive
        rid = channel.request(True)
        await channel.tick()
        self.store.run(lambda db: db.execute("UPDATE briefing_requests SET retry_at=0"))
        retry = asyncio.create_task(channel.tick())
        try:
            data = await asyncio.wait_for(connecting.event, 3)
            auth = {k: data[k] for k in ("request_id", "device_id", "reply_token")}
            self.assertEqual((await self.call("dot_acknowledge_briefing", correlation=auth))["state"], "running")
        finally:
            connecting.release.set()
            await retry
        self.assertEqual(writes, [rid])
        self.assertEqual(channel.snapshot()["state"], "running")
