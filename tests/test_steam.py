"""Synthetic Steam responses. No Steam account, key or live HTTP required."""

import asyncio
import base64
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from marvin.core.ipc import SteamRequest
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe, create_server
from marvin.steam import activity, fx, sources, sync, tools
from marvin.steam.descriptor import GRANTS, LIBRARY, WISHLIST
from marvin.steam.models import utc
from marvin.steam.profile import Connection, Profile


def store_item(price=634000, pct=0, currency="KZT", soon=False):
    return {
        "620": dict(
            success=True,
            data=dict(
                steam_appid=620,
                type="game",
                name="A",
                is_free=False,
                release_date=dict(coming_soon=soon),
                genres=[dict(id="1", description="Action")],
                price_overview=dict(currency=currency, initial=634000, final=price, discount_percent=pct),
            ),
        )
    }


def news_item(gid, stamp):
    return dict(
        gid=gid,
        title="<b>Title</b>",
        appid=620,
        feedname="steam_community_announcements",
        date=stamp,
        url=f"https://steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/{gid}",
        contents="<div>Text</div>",
        tags=["patchnotes"],
    )


class SteamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stores = {n: self.enterContext(closing(Store(self.root, n))) for n in ("core", "steam")}
        self.db = self.stores["steam"]
        self.access = LocalAccess()
        self.registry = Registry(self.stores, EventBus(), self.access)
        self.service = self.registry.modules["steam"]
        await self.registry.change("steam", True)
        self.addAsyncCleanup(self.service.stop)
        self.access.configure(set(GRANTS))
        self.now = int(time.time()) - 50
        self.c = Connection(
            profile=Profile(
                steam_id="76561198000000001",
                library=True,
                wishlist=True,
                activity=True,
                folders=("test",),
                store=True,
                news=True,
                alerts=True,
                interests=(620,),
            ),
            configured=self.now,
            scope="test",
        )
        self.service.connection = self.c
        self.server = create_server(Probe(None, Mock(), self.access))
        self.service.register_tools(self.server)
        self.apply(
            "library",
            {
                "response": {
                    "game_count": 2,
                    "games": [
                        dict(appid=620, name="A", playtime_forever=0),
                        dict(appid=730, name="B", rtime_last_played=self.now),
                    ],
                }
            },
        )
        self.apply("wishlist", {"response": {"items": [dict(appid=620, date_added=self.now)]}})
        self.window = {"from": utc(self.now - 1).isoformat(), "to": utc(self.now + 48).isoformat()}

    def apply(self, source, body, app=0, delta=0):
        self.db.run(sync.apply, self.c, source, app, self.now + delta, body, self.service.grant)

    async def call(self, name, args=None, error=None):
        with patch.object(sources, "fetch", side_effect=AssertionError("network in MCP")):
            reply = await self.server.call_tool("steam_" + name, args or {})
        if error:
            self.assertTrue(reply.isError, reply)
            self.assertEqual(reply.structuredContent["code"], error)
            return
        self.assertFalse(getattr(reply, "isError", False), reply)
        result = reply[1] if isinstance(reply, tuple) else reply.structuredContent
        self.assertNotIn(self.c.profile.steam_id, json.dumps(result))
        return result

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    async def test_protected_connection(self):
        from marvin.core.config import protect_key
        from marvin.steam import profile

        key = "synthetic-test-key"
        sealed = base64.b64encode(protect_key(key)).decode()
        profile.save(self.root, self.c.model_copy(update={"sealed": sealed}))
        self.assertNotIn(key.encode(), profile.settings_path(self.root).read_bytes())
        self.assertEqual(profile.load(self.root).secret(), key)
        profile.save(self.root, None)
        self.assertIsNone(profile.load(self.root))

    async def test_store_only_no_membership_or_alert(self):
        self.access.configure({WISHLIST})
        self.c = self.c.model_copy(update={"profile": self.c.profile.model_copy(update={"wishlist": False})})
        self.service.connection = self.c
        self.apply("store", store_item(), 620)
        self.apply("store", store_item(507200, 20), 620, 4)
        args = dict(game_key="steam:620", include_price=True)
        card = (await self.call("get_game", args))["data"]
        self.assertIsNone(card.get("library"))
        self.assertEqual(card["price"]["value"]["current"]["minor"], 507200)
        history = (await self.call("get_price_history", dict(self.window, app_id=620)))["data"]
        self.assertEqual(len(history["points"]), 2)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 0)

    async def test_catalogue_permissions_and_cursor(self):
        catalog = {t.name: t for t in await self.server.list_tools()}
        for name, (query, *_) in tools.TOOLS.items():
            t = catalog[name]
            self.assertTrue(t.annotations.readOnlyHint)
            self.assertFalse(t.inputSchema["additionalProperties"])
            self.assertNotIn("$ref", json.dumps(t.inputSchema))
            self.assertEqual(set(query.model_json_schema()["properties"]), set(t.inputSchema["properties"]))
            self.assertIn("data", t.outputSchema["properties"])
        first = await self.call("list_library", dict(limit=1))
        args = dict(limit=1, cursor=first["next_cursor"])
        self.assertIsNotNone(args["cursor"])
        self.assertNotEqual(first["data"], (await self.call("list_library", args))["data"])
        await self.call("list_library", dict(args, played="never"), "cursor_expired")
        await self.call("list_library", dict(limit=True), "invalid_argument")
        await self.call("list_library", dict(limit=101), "invalid_argument")
        await self.call("list_library", dict(anything=2), "invalid_argument")
        self.assertEqual(
            (await self.call("list_library", dict(played="never")))["data"][0]["lifetime_minutes"]["value"], 0
        )
        self.access.set_grant(LIBRARY, False)
        self.assertIsNone((await self.call("status"))["data"]["library"])
        self.assertIsNone((await self.call("get_game", dict(game_key="steam:620")))["data"]["library"])
        await self.call("list_library", {}, "permission_denied")
        await self.call("list_news", dict(scope="library"), "permission_denied")
        self.access.set_grant(LIBRARY, True)
        await self.call("list_library", args, "cursor_expired")
        self.access.set_grant(WISHLIST, False)
        await self.call("get_game", dict(game_key="steam:620", include_price=True), "permission_denied")
        await self.registry.change("steam", False)
        await self.call("status", {}, "permission_denied")

    async def test_price_replay_currency_and_local_receipt(self):
        self.apply("store", store_item(), 620)
        self.apply("store", store_item(), 620, 2)
        self.assertEqual(self.db.db.execute("SELECT COUNT(*) FROM prices").fetchone()[0], 1)
        self.apply("store", store_item(507200, 20), 620, 4)
        self.apply("store", store_item(507200, 20), 620, 5)
        with self.assertRaises(sources.Unavailable):
            self.apply("store", store_item(currency="EUR"), 620, 6)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 1)
        history = (await self.call("get_price_history", dict(self.window, app_id=620, limit=1)))["data"]
        self.assertEqual(history["minimum_observed"]["amount"]["minor"], 507200)
        self.assertEqual(len(history["points"]), 1)
        self.service.drain(self.c)
        self.service.drain(self.c)
        self.assertEqual(self.stores["core"].db.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
        self.apply("store", store_item(400000, 30), 620, 7)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 2)
        old = self.c
        self.c = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"country": "DE"}), "generation": "other"}
        )
        self.apply("store", store_item(969, currency="EUR"), 620, 8)
        self.c = old
        self.assertEqual({r[0] for r in self.db.db.execute("SELECT currency FROM prices")}, {"KZT", "EUR"})
        self.assertEqual(
            sources.store_item(store_item(140000, currency="JPY"), 620, "JP")[1]["current"].minor, 1400
        )

    def briefing(self, *, start=-1, end=45, age=50, excluded=()):
        with patch.object(sources, "fetch", side_effect=AssertionError("network in briefing")):
            card = self.service.briefing(
                self.now + start, self.now + end, self.now + age, {}, set(excluded)
            )
        return card["text"] if card else ""

    async def test_dot_partial_access_reports_the_permitted_source_even_before_first_data(self):
        from marvin.dot.service import Service
        from marvin.steam.descriptor import ACTIVITY, NEWS

        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), self.stores["core"])
        dot.configure({"steam_briefing": True})
        self.access.configure(set())

        def view():
            return dot.local_snapshot(steam=self.service)["steam"]

        self.assertEqual(view()["state"], "permission_denied")
        self.access.set_policy(ACTIVITY, "session")
        self.assertEqual(view()["state"], "not_observed")
        self.db.run(sync.record, self.c, "activity", 0, self.now, sources.Unavailable("offline", "network_error"))
        self.assertEqual(view()["state"], "unavailable")
        self.access.set_policy(ACTIVITY, "denied")
        self.access.set_policy(NEWS, "session")
        self.assertEqual(view()["state"], "not_observed")
        self.assertFalse(any("count" in row for row in view()["rows"] if row["name"] != "news"))
        # No explicit interests and no right to derive targets from private lists.
        self.service.connection = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"interests": ()})}
        )
        self.assertEqual(view()["state"], "not_observed")
        self.assertIn({"name": "news", "state": "not_observed"}, view()["rows"])

    async def test_dot_upgrade_preserves_consent_and_revokes_old_steam_event(self):
        from marvin.core.contract import Catalog
        from marvin.core.catalog import CATALOG
        from marvin.dot.sources import GROUPS, PERMISSIONS
        from marvin.steam.descriptor import NEWS

        old = Catalog(m for m in CATALOG.modules.values() if m.name != "steam")
        access = LocalAccess(self.root, old)
        access.module("dot", True)
        access.set_policy("dot_proactive", "always")
        receiver_grant = access.grant_identity("dot_proactive")
        access = LocalAccess(self.root)
        access.module("dot", True)
        access.restore_policy()
        access.module("steam", True)
        self.registry.access = self.service.access = access
        self.assertEqual(access.grant_identity("dot_proactive"), receiver_grant)
        for name in GRANTS:
            self.assertEqual(access.catalog.bindings[name], "steam/1/read")
            self.assertIsNone(self.service.grant(name))
        kinds = {key: k for key, (owner, k) in access.catalog.events.kinds.items() if owner == "steam"}
        self.assertEqual(set(kinds), set(GROUPS["steam"]))
        self.assertEqual({k.read_permission for k in kinds.values()}, set(PERMISSIONS["steam"]))
        for key, kind in kinds.items():
            self.assertEqual(kind.category, "games")
            self.assertEqual(kind.read_permission, NEWS if key == "steam.official_news_published" else WISHLIST)
        access.set_policy(NEWS, "session")
        access.set_policy(WISHLIST, "always")
        original = access.grant_identity(WISHLIST)
        self.apply("store", store_item(soon=True), 620)
        self.apply("store", store_item(), 620, 1)
        restarted = LocalAccess(self.root)
        restarted.module("dot", True)
        restarted.restore_policy()
        restarted.module("steam", True)
        self.registry.access = self.service.access = restarted
        self.assertIsNone(self.service.grant(NEWS))
        self.assertEqual(restarted.grant_identity(WISHLIST), original)
        restarted.set_policy(WISHLIST, "denied")
        self.assertEqual(self.briefing(), "")
        restarted.set_policy(WISHLIST, "always")
        self.assertNotEqual(restarted.grant_identity(WISHLIST), original)
        self.assertIn("релиз", self.briefing())
        self.registry.observation_receiver = lambda *_: self.fail("revoked event reached Dot")
        self.service.drain(self.c)
        self.assertEqual(self.db.db.execute("SELECT status FROM observation_outbox").fetchone()[0], "expired")
        self.assertEqual(restarted.grant_identity("dot_proactive"), receiver_grant)

        # A future meaning cannot inherit today's consent by name.
        from dataclasses import replace
        steam = CATALOG.modules["steam"]
        changed = replace(steam, permissions=tuple(
            replace(g, revision=2) if g.id == WISHLIST else g for g in steam.permissions
        ))
        future = LocalAccess(self.root, Catalog(
            changed if m.name == "steam" else m for m in CATALOG.modules.values()
        ))
        future.module("steam", True)
        future.restore_policy()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            future.grant_identity(WISHLIST)

    async def test_dot_steam_context_is_evidence_not_a_local_card(self):
        from marvin.dot.service import Service
        from marvin.steam.descriptor import NEWS

        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), self.stores["core"],
                      steam_source=lambda: self.service)
        dot.configure({"steam_briefing": True})
        self.apply("news", {"appnews": {"appid": 620, "count": 1, "newsitems": [news_item("71", self.now)]}}, 620)
        for offset in (0, 10, 20):
            self.db.run(activity.sample, self.c, self.service.device, self.now + offset,
                        {620}, {620: ["a"]}, True)
        self.apply("store", store_item(), 620)
        self.apply("store", store_item(507200, 20), 620, 1)
        self.db.run(sync.record, self.c, "store", 620, self.now - 7300)

        def context():
            return dot.context(lambda: None).steam

        with patch.object(sources, "fetch", side_effect=AssertionError("network in context")):
            facts = context()
            self.assertEqual(facts.library_count, 2)
            self.assertEqual(facts.wishlist[0].previous, "6340.00")
            self.assertEqual(facts.wishlist[0].state, "stale")
            self.assertEqual(facts.observed_seconds_24h, 20)
            self.assertEqual(facts.news[0].title, "Title")
            self.assertNotIn("rich_response", facts.model_dump())
            self.access.configure({NEWS})
            news_only = context()
            self.assertNotEqual(facts.revision, news_only.revision)
            self.assertEqual(news_only.news, facts.news)
            self.assertIsNone(news_only.wishlist)
            self.assertIsNone(news_only.observed_seconds_24h)
            self.assertIsNone(news_only.library_count)
            dot.configure({"monitoring": False})
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                context()

    async def test_daily_dot_authorship_and_steam_revocation(self):
        from marvin.dot.service import Service
        from marvin.dot.events import Requests
        from marvin.core.storage import Outbox

        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), self.stores["core"])
        dot.steam_source = lambda: self.service
        self.access.module("dot", True)
        rights = {"dot_read", "dot_publish", "dot_briefing_read"}
        self.access.configure(rights | {WISHLIST})
        dot.configure({"allowed": ["system"], "steam_briefing": True})
        self.apply("store", store_item(507200, 20), 620)
        probe = Probe(None, Mock(), self.access, Outbox(self.stores["core"]))
        requests = Requests(dot, probe.check, authority=self.access.grant_identity, generation=self.access.generation)
        self.addAsyncCleanup(requests.close)
        server = create_server(probe, dot=dot, requests=requests)
        self.service.register_tools(server)

        async def call(name, **params):
            result = await server.call_tool(name, params)
            return result[1] if isinstance(result, tuple) else result.structuredContent

        catalog = {tool.name: tool for tool in await server.list_tools()}
        schemas = json.loads((Path(__file__).resolve().parents[1] / "docs/integration/dot-tools.schema.json").read_bytes())
        for name in ("dot_get_settings", "dot_get_context", "dot_publish_briefing", "dot_get_latest_briefing",
                     "dot_get_briefing_status", "dot_update_briefing_for_event"):
            self.assertEqual(schemas[name], dict(input=catalog[name].inputSchema, output=catalog[name].outputSchema))
        stamp = utc(self.now + 40).isoformat()
        system = dict(category="system", title="Обзор", text="Система", provenance="test", observed_at=stamp)
        report = dict(version=1, briefing_id="dotday", timezone="UTC", generated_at=stamp,
                      valid_until=utc(self.now+3600).isoformat(), cards=[system])
        async def publish():
            return await call("dot_publish_briefing", report=report)
        # A previous catalog can still send exactly the v1 envelope with no Steam card.
        old = dict(report, briefing_id="legacy", cards=[system])
        self.access.configure({"dot_publish", WISHLIST})
        legacy = await call("dot_publish_briefing", report=old)
        self.assertEqual(legacy.get("briefing_id"), "legacy", legacy)
        self.assertEqual(await call("dot_publish_briefing", report=old), legacy)
        self.access.configure(rights | {WISHLIST})
        settings = await call("dot_get_settings", include_steam=True)
        self.assertTrue(settings.get("steam_briefing"), settings)
        ctx = (await call("dot_get_context", include_steam=True))["steam"]
        self.assertEqual(ctx["sources"], ["wishlist"])
        self.assertEqual(ctx["wishlist_count"], 1)
        self.assertEqual(ctx["wishlist"][0]["current"], "5072.00")
        self.assertEqual(ctx["wishlist"][0]["discount_pct"], 20)
        self.assertIsNone(ctx["news"])
        self.assertIsNone(ctx["library_count"])
        entry = (await call("steam_list_wishlist"))["data"][0]
        self.assertEqual(entry["price"]["value"]["discount_pct"], 20)
        self.assertEqual(set(await call("dot_get_settings")), {"version", "allowed", "monitoring"})
        self.assertEqual(set(await call("dot_get_context")), {"categories"})
        for _ in range(2):
            rows = dot.local_snapshot(steam=self.service)["report"]["cards"]
            self.assertEqual([x["category"] for x in rows], ["system", "steam"])
            self.assertEqual(rows[1]["provenance"], "Marvin · локальный резерв Steam")
            self.assertIn("5072,00 KZT", rows[1]["text"])
        self.assertEqual(len((await call("dot_get_latest_briefing"))["report"]["cards"]), 1)
        self.assertEqual(len((await call("dot_get_latest_briefing", include_steam=True))["report"]["cards"]), 1)
        # Context was refreshed first. A cached publication schema still permits only v1 cards.
        partial = dict(old, briefing_id="partial", generated_at=utc(self.now + 41).isoformat())
        self.assertEqual((await call("dot_publish_briefing", report=partial))["briefing_id"], "partial")
        report["generated_at"] = utc(self.now + 42).isoformat()
        card = dict(system, category="steam", title="Мой выбор", text="Скидка 20 %", provenance="Dot · Steam",
                    source_revision=ctx["revision"])
        report["cards"].append(card)
        self.assertEqual((await publish())["code"], "invalid_argument")
        card["rich_response"] = dict(version=1, blocks=[dict(type="heading", text="Игра недели", level=2)])
        self.assertEqual((await call("dot_publish_briefing", report=dict(report, cards=[system, card, card])))["code"],
                         "invalid_argument")
        receipt = await publish()
        self.assertEqual(receipt.get("briefing_id"), "dotday", receipt)
        self.assertEqual(await publish(), receipt)
        remote = (await call("dot_get_latest_briefing", include_steam=True))["report"]["cards"]
        self.assertEqual([x["category"] for x in remote], ["system", "steam"])
        legacy_view = (await call("dot_get_latest_briefing"))["report"]
        self.assertEqual([c["category"] for c in legacy_view["cards"]], ["system"])
        self.assertNotIn("source_revision", legacy_view["cards"][0])
        self.assertEqual(await call("dot_publish_briefing", report=old), legacy)
        self.assertEqual((await call("dot_publish_briefing", report=dict(report, briefing_id="legacy")))["code"],
                         "conflict")
        older = dict(card, observed_at=utc(self.now + 20).isoformat())
        stale = dict(report, briefing_id="late", generated_at=utc(self.now + 43).isoformat(), cards=[system, older])
        self.assertEqual((await call("dot_publish_briefing", report=stale))["code"], "stale_observation")
        def local():
            return dot.local_snapshot("dotday", steam=self.service)["report"]["cards"]
        with patch.object(self.service, "briefing", side_effect=AssertionError("local replacement")):
            saved = local()
            self.assertEqual(len(saved), 2)
            for key in ("text", "title", "provenance", "rich_response"):
                self.assertEqual(saved[1][key], card[key])
                self.assertEqual(remote[1][key], card[key])
        from marvin.dot.contracts import CATEGORIES

        # A complete eight-card edition keeps the first one readable as authored.
        dot.configure({"allowed": list(CATEGORIES)})
        report.update(briefing_id="all", generated_at=utc(self.now + 44).isoformat(),
                      cards=[dict(system, category=name) for name in CATEGORIES] + [card])
        self.assertEqual((await publish())["briefing_id"], "all")
        latest = (await call("dot_get_latest_briefing", include_steam=True))["report"]
        self.assertEqual([c["category"] for c in latest["cards"]], [*CATEGORIES, "steam"])
        self.assertEqual(local()[1]["rich_response"], card["rich_response"])
        old_view = (await call("dot_get_latest_briefing"))["report"]["cards"]
        self.assertEqual([c["category"] for c in old_view], list(CATEGORIES))
        steam_only = dict(report, briefing_id="only", generated_at=utc(self.now + 45).isoformat(), cards=[card])
        self.assertEqual((await call("dot_publish_briefing", report=steam_only))["briefing_id"], "only")
        for options, key in (({}, "all"), ({"include_steam": True}, "only")):
            self.assertEqual((await call("dot_get_latest_briefing", **options))["report"]["briefing_id"], key)
            self.assertEqual((await call("dot_get_briefing_status", **options))["latest"]["briefing_id"], key)
        with patch.object(self.service, "briefing_access", side_effect=OSError("offline")):
            self.assertNotIn("Игра недели", str(local()))
            self.assertEqual(local()[0]["text"], "Система")
        self.service.connection = self.c.model_copy(update={"generation": "other-profile"})
        self.assertNotIn("Игра недели", str(local()))
        self.assertNotIn("Игра недели", str(await call("dot_get_latest_briefing", include_steam=True)))
        self.service.connection = self.c
        self.access.configure(rights)
        self.assertNotIn("Игра недели", str(local()))
        self.assertNotIn("Игра недели", str(await call("dot_get_latest_briefing", include_steam=True)))
        self.assertIsNone((await call("dot_get_context", include_steam=True)).get("steam"))
        self.access.configure(rights | {WISHLIST})
        self.assertEqual((await publish())["code"], "permission_denied")
        self.assertNotIn("Игра недели", str(local()))
        self.assertIn("Marvin", local()[1]["provenance"])
        dot.configure({"steam_briefing": False})
        self.assertEqual(len(local()), 1)
        self.assertIsNone((await call("dot_get_context", include_steam=True)).get("steam"))
        self.assertEqual((await publish())["code"], "permission_denied")

    async def test_daily_card_quiet_partial_stale_revoked_and_disabled(self):
        from marvin.dot.contracts import Report
        from marvin.dot.service import Service

        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), self.stores["core"])
        dot.configure({"steam_briefing": True, "allowed": ["system"]})
        self.assertIsNone(dot.local_snapshot(steam=self.service)["report"])
        stamp = utc(self.now + 40)
        dot.publish(Report(
            version=1, briefing_id="daily", timezone="UTC", generated_at=stamp,
            valid_until=utc(self.now + 3600),
            cards=[dict(category="system", title="Обзор", text="Система", provenance="test", observed_at=stamp)],
        ), lambda: None)

        def card():
            cards = dot.local_snapshot(steam=self.service)["report"]["cards"]
            self.assertEqual([x["category"] for x in cards], ["system", "steam"])
            return cards[-1]

        self.access.configure({WISHLIST})
        self.apply("store", store_item(507200, 20), 620)
        current = card()
        self.assertIn("В желаемом · 1", current["text"])
        self.assertIn("−20 %", current["text"])
        self.assertIn("5072,00 KZT", current["text"])
        self.assertNotIn("Цена снизилась", current["text"])
        self.assertIn("Нет доступа", current["text"])
        self.assertNotIn("В библиотеке", current["text"])
        self.assertEqual(current["observed_at"], utc(self.now).isoformat())
        self.assertEqual(len(current["offers"]), 1)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 0)
        self.db.run(sync.record, self.c, "store", 620, self.now - 7300)
        partial = card()
        self.assertIn("В желаемом · 1", partial["text"])
        self.assertIn("Устарели", partial["text"])
        self.assertNotIn("KZT", str(partial))
        self.db.run(sync.record, self.c, "wishlist", 0, self.now - 7300)
        self.assertEqual(card()["availability"], "last_known")
        self.assertNotIn("В желаемом · 1", card()["text"])
        self.db.run(sync.record, self.c, "wishlist", 0, self.now)
        self.db.run(sync.record, self.c, "store", 620, self.now)
        self.access.configure(set())
        denied = card()
        self.assertIn("Нет прав чтения", denied["text"])
        self.assertIsNone(denied["observed_at"])
        self.assertEqual(denied["offers"], [])
        self.assertIsNone(denied["source_deadline"])
        self.assertNotIn("AppID", str(denied))
        self.assertNotIn("KZT", str(denied))
        self.assertNotIn("В желаемом · 1", str(denied))
        self.access.configure({WISHLIST})
        self.assertIn("5072,00 KZT", card()["text"])
        stopped = dot.local_snapshot()["report"]["cards"][-1]
        self.assertEqual(stopped["category"], "steam")
        self.assertIn("выключен", stopped["text"])
        self.assertNotIn("KZT", str(stopped))
        dot.configure({"steam_briefing": False})
        self.assertEqual([x["category"] for x in dot.local_snapshot(steam=self.service)["report"]["cards"]], ["system"])

    async def test_briefing_ranks_current_wishlist_deals_without_creating_events(self):
        apps = (620, 730, 999)
        self.apply("wishlist", {"response": {"items": [dict(appid=a) for a in apps]}})
        for app, pct in zip(apps, (10, 50, 25)):
            item = store_item(6340 * (100 - pct), pct)["620"]
            item["data"].update(steam_appid=app, name=f"Game {app}")
            self.apply("store", {str(app): item}, app)
        text = self.briefing()
        self.assertIn("В желаемом · 3", text)
        self.assertIn("со скидкой · 3", text)
        self.assertLess(text.index("Game 730 · −50 %"), text.index("Game 999 · −25 %"))
        self.assertNotIn("Game 620", text)
        self.assertNotIn("Цена снизилась", text)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 0)

    async def test_briefing_news_from_explicit_interests_without_list_access(self):
        from marvin.steam.descriptor import NEWS

        self.access.configure({NEWS})
        self.apply("news", {"appnews": dict(appid=620, count=1, newsitems=[news_item("123", self.now)])}, 620)
        self.assertIn("AppID 620 · Title", self.briefing())
        self.assertNotIn("A · Title", self.briefing())
        self.assertIn("Проверено новостных лент · 1", self.briefing(start=1))
        self.assertNotIn("Title", self.briefing(start=1))
        self.service.connection = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"interests": ()})}
        )
        self.assertEqual(self.briefing(), "")
        self.access.set_grant(WISHLIST, True)
        self.assertIn("Title", self.briefing())
        self.access.set_grant(NEWS, False)
        self.assertNotIn("Title", self.briefing())

    async def test_briefing_changes_not_first_prices_and_no_remote_refresh(self):
        self.service.connection = self.c = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"fx": fx.Preferences(mode="auto")})}
        )
        self.apply("fx", (self.now, 1, "5"))
        self.apply("store", store_item(), 620)
        self.assertIn("6340,00 KZT", self.briefing())
        self.assertNotIn("Цена", self.briefing())
        self.apply("store", store_item(602300, 5), 620, 1)
        self.apply("store", store_item(602300, 5), 620, 2)
        text = self.briefing()
        self.assertIn("−5 %", text)
        self.assertIn("6023,00 KZT (≈ 1204,60 RUB)", text)
        self.assertIn("Цена снизилась с 6340,00 KZT до 6023,00 KZT", text)
        change = json.loads(self.db.db.execute("SELECT body FROM metadata WHERE app=620").fetchone()[0])["change"]
        shown = self.briefing(excluded=[change["source_id"]])
        self.assertNotIn("Цена снизилась", shown)
        self.assertIn("−5 %", shown)
        self.assertIn("−5 %", self.briefing(start=1))
        self.assertNotIn("Цена снизилась", self.briefing(start=1))
        self.assertNotIn("KZT", self.briefing(age=7300))
        self.assertNotIn("В желаемом", self.briefing(age=7300))
        self.access.set_grant(WISHLIST, False)
        self.assertIn("В библиотеке · 2", self.briefing())
        self.assertNotIn("KZT", self.briefing())
        self.access.set_grant(WISHLIST, True)
        self.apply("store", store_item(595960, 6), 620, 3)
        self.assertIn("−6 %", self.briefing())
        self.assertIn("Цена снизилась", self.briefing())
        self.apply("store", store_item(507200, 20), 620, 4)
        self.assertIn("Цена снизилась", self.briefing())
        self.apply("store", store_item(), 620, 5)
        self.assertIn("Цена выросла", self.briefing())
        self.db.run(
            sync.record,
            self.c,
            "wishlist",
            0,
            self.now + 6,
            sources.Unavailable("privacy_limited", "private"),
        )
        self.assertIn("В библиотеке · 2", self.briefing())
        self.assertNotIn("KZT", self.briefing())

    async def test_briefing_earned_release_and_significant_news(self):
        items = [news_item("123", self.now)]

        def publish():
            self.apply(
                "news",
                {"appnews": dict(appid=620, count=len(items), newsitems=items)},
                620,
                len(items),
            )

        publish()
        self.assertIn("A · Title", self.briefing())
        for i, (tag, title) in enumerate(
            [
                ("update", "Исправление"),
                ("dlc", "Расширение"),
                ("announcement", "Крупное обновление"),
            ],
            1,
        ):
            items.append(dict(news_item(str(i), self.now + i), tags=[tag], title=title))
        publish()
        early = store_item()
        early["620"]["data"]["genres"].append(dict(id="70", description="Early Access"))
        self.apply("store", early, 620)
        self.apply("store", store_item(), 620, 1)
        self.apply("store", store_item(), 620, 2)
        self.apply(
            "schema",
            {
                "game": {
                    "availableGameStats": {
                        "achievements": [
                            dict(name="A", displayName="Первый шаг"),
                            dict(name="B"),
                        ]
                    }
                }
            },
            620,
        )
        progress = [
            dict(apiname=key, achieved=1, unlocktime=self.now + delta)
            for key, delta in [("A", 2), ("B", -2)]
        ]
        self.apply(
            "progress",
            {"playerstats": dict(success=True, steamID=self.c.profile.steam_id, achievements=progress)},
            620,
            4,
        )
        text = self.briefing()
        for part in [
            "вышла из раннего доступа",
            "Получено достижений · 1",
            "Первый шаг",
            "Расширение",
            "Крупное обновление",
        ]:
            self.assertIn(part, text)
        self.assertNotIn("Исправление", text)
        self.assertNotIn("Title", text)
        self.assertNotIn(
            "Расширение",
            self.briefing(excluded=[sync.event_id(self.c, "steam.official_news_published", "2")]),
        )
        self.access.set_grant(LIBRARY, False)
        self.assertNotIn("достижений", self.briefing())
        self.assertIn("Расширение", self.briefing())  # Still tracked independently.
        self.access.set_grant("steam_news_read", False)
        self.assertNotIn("Расширение", self.briefing())

    async def test_briefing_activity_window_and_grounded_wish(self):
        self.apply("wishlist", {"response": {"items": [dict(appid=999)]}})
        self.apply("store", store_item(), 620)
        item = store_item()["620"]
        item["data"].update(steam_appid=999, name="Новая игра")
        self.apply("store", {"999": item}, 999)
        for offset in range(0, 1801, 10):
            self.db.run(
                activity.sample,
                self.c,
                self.service.device,
                self.now + offset,
                {620},
                {620: ["a"]},
                True,
            )
        text = self.briefing(end=1801, age=1802)
        self.assertIn("30 мин · начато сессий 1", text)
        self.assertIn("лидеры по времени — A", text)
        self.assertIn("Новая игра. Общий жанр с A — Action", text)
        self.assertNotIn("Общий жанр", self.briefing(end=60, age=1802))
        self.access.set_grant(WISHLIST, False)
        self.assertNotIn("Новая игра", self.briefing(end=1801, age=1802))
        self.access.set_grant("steam_activity_read", False)
        self.assertEqual(self.briefing(end=1801, age=1802), "В библиотеке · 2")

    async def test_wishlist_uses_authorized_title_and_allows_app_id_before_enrichment(
        self,
    ):
        result = await self.call("list_wishlist")
        self.assertEqual(result["data"][0]["metadata"]["title"]["value"], "A")
        self.access.set_grant(LIBRARY, False)
        result = await self.call("list_wishlist")
        self.assertIsNone(result["data"][0]["metadata"]["title"]["value"])
        self.apply("wishlist", {"response": {"items": [dict(appid=999)]}}, delta=1)
        page = self.service.read(
            "steam_list_wishlist", tools.Wishlist(), local=True, panel={"search": "999"}
        )
        self.assertEqual(page.data[0].metadata.app_id, 999)

    async def test_fx_ttl_and_opt_in(self):
        self.apply("store", store_item(507200, 20), 620)
        xml = b"<rss><channel><item><title>RUB</title><pubDate>15.12.2026</pubDate><quant>22</quant><description>125</description></item></channel></rss>"
        day, n, v = fx.parse_nbk(xml)
        self.apply("fx", (day, n, v))
        auto = fx.Preferences(mode="auto", adjustment="2")

        def quote(t):
            return self.db.run(fx.display, "KZ", auto, self.now, t, False)

        self.assertIsNone(quote(day - 1).quote)
        self.assertEqual(quote(day).quote.effective_rate, "0.17952")
        self.assertEqual(quote(day + 96 * 3600).reason, "expired")
        manual = fx.Preferences(mode="manual", manual="0.176", until=utc(self.now + 600))
        self.assertEqual(
            self.db.run(fx.display, "KZ", manual, self.now, self.now, False).reason, "permission_denied"
        )
        manual = manual.model_copy(update={"share_manual": True})
        self.assertEqual(
            self.db.run(fx.display, "KZ", manual, self.now, self.now + 601, True).reason, "expired"
        )
        self.service.connection = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"fx": auto})}
        )
        self.apply("fx", (self.now, n, v), delta=1)
        result = await self.call("list_wishlist", dict(include_display_estimate=True))
        self.assertEqual(result["data"][0]["display_estimate"]["amount"]["minor"], 91053)
        self.assertNotIn("display_fx", await self.call("list_wishlist"))
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 0)

    async def test_failures_privacy_and_achievements(self):
        self.apply(
            "schema",
            {
                "game": {
                    "availableGameStats": {"achievements": [dict(name="A", hidden=1, description="secret")]}
                }
            },
            620,
        )
        self.apply(
            "progress",
            {
                "playerstats": {
                    "success": True,
                    "steamID": self.c.profile.steam_id,
                    "achievements": [dict(apiname="A", achieved=0)],
                }
            },
            620,
        )
        result = await self.call("get_game", dict(game_key="steam:620", include_achievements=True))
        self.assertEqual(result["data"]["achievements"]["unlocked"]["value"], 0)
        self.assertNotIn("secret", json.dumps(result))
        with self.assertRaises(ValueError):
            self.apply("library", {"response": {"game_count": 2, "games": []}})
        with self.assertRaises(sources.Unavailable):
            self.apply("wishlist", {"response": {}})
        self.db.run(
            sync.record, self.c, "library", 0, self.now + 1, sources.Unavailable("offline", "network_error")
        )
        self.assertEqual(len((await self.call("list_library"))["data"]), 2)
        self.db.run(
            sync.record, self.c, "library", 0, self.now + 2, sources.Unavailable("privacy_limited", "hidden")
        )
        self.assertIsNone((await self.call("list_library"))["data"])
        self.apply("wishlist", {"response": {"items": [], "count": 0}}, delta=2)
        self.assertEqual((await self.call("list_wishlist"))["data"], [])
        self.assertEqual(sources.retry_at("120", 100), 220)
        self.db.run(sync.reserve, "news", self.now)
        self.db.run(
            sync.record,
            self.c,
            "news",
            620,
            self.now,
            sources.Unavailable("rate_limited", "http_429", self.now + 1000),
        )
        self.assertGreaterEqual(self.db.run(sync.reserve, "library", self.now + 10), self.now + 1000)

    async def test_activity_continuity_gap_and_parallel_union(self):
        device = self.service.device
        for offset, live, continuous in [
            (0, {620: ["a"]}, False),
            (5, {620: ["a"], 730: ["b"]}, True),
            (10, {620: ["a"], 730: ["b"]}, True),
            (30, {620: ["a"]}, False),
            (35, {620: ["a"]}, True),
        ]:
            self.db.run(activity.sample, self.c, device, self.now + offset, {620, 730}, live, continuous)
        result = (await self.call("list_sessions", self.window))["data"]
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["state"], "interrupted")
        self.assertEqual(result[1]["observed_seconds"], 15)
        self.assertEqual(len(result[1]["coverage_gaps"]), 1)
        data = (await self.call("get_activity_stats", self.window))["data"]
        self.assertEqual((data["observed_seconds"], data["session_count"]), (15, 2))
        await self.call(
            "get_activity_stats", {"from": self.window["to"], "to": self.window["from"]}, "invalid_argument"
        )

    async def test_local_news_receipt_replay_history_and_restart(self):
        from marvin.core import ipc
        from marvin.core.history import History
        from marvin.core.storage import Outbox
        from marvin.dot.service import Service

        def batch(*items):
            return {"appnews": dict(appid=620, count=len(items), newsitems=list(items))}

        self.service.connection = self.c = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"notify_news": ("patch",)})}
        )
        dot = self.registry.modules["dot"]
        dot.store = self.enterContext(closing(Store(self.root, "dot")))
        dot.service = Service(dot.store, self.stores["core"])
        dot.service.configure({"quiet_start": 0, "quiet_end": 0})
        old, item = news_item("101", self.now), news_item("102", self.now + 1)
        self.apply("news", batch(old), 620)
        self.service.drain(self.c)
        core = self.stores["core"]
        self.assertFalse(History(core).message())
        self.apply("news", batch(old, item), 620, 1)
        self.service.drain(self.c)
        mid = "local:steam:" + sync.event_id(self.c, "steam.official_news_published", "102")
        self.assertEqual(History(core).message()["id"], mid)
        self.assertEqual(len(mid), 76)

        def command(op, state):
            req = ipc.Request(version=1, nonce="1" * 32, id="2" * 32, proof="3" * 64,
                              command=dict(op=op, panel_token="4" * 64, id=mid, state=state))
            return ipc.Request.model_validate_json(req.model_dump_json()).command

        # A previous installation already committed the row. Preserve the same key.
        with closing(Store(self.root, "core")) as reopened:
            history = History(reopened)
            self.assertEqual(history.message()["id"], mid)
            for state in ("displayed", "displayed", "dismissed", "displayed"):
                cmd = command("message_state", state)
                history.delivery(cmd.id, cmd.state)
                self.assertFalse(history.message())
            self.assertEqual(history.message(command("message_get", "displayed").id)["delivery"], "dismissed")

        self.apply("news", batch(old, dict(item, title="Corrected headline")), 620, 2)
        self.service.drain(self.c)
        with closing(Store(self.root, "core")) as restarted:
            self.assertFalse(History(restarted).message())
            self.assertEqual(Outbox(restarted).status(mid).delivery, "dismissed")
            self.assertEqual(restarted.db.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
            self.assertEqual(dict(restarted.db.execute(
                "SELECT event,count(*) FROM audit WHERE object_id=? GROUP BY event", (mid,)
            )), {"message.accept": 1, "dot.displayed": 1})

    async def test_closed_local_news_does_not_return_as_a_new_briefing_item(self):
        from marvin.core.history import History
        from marvin.core.storage import Outbox
        from marvin.dot.contracts import Report
        from marvin.dot.service import Service

        core = self.stores["core"]
        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), core)
        dot.configure({"steam_briefing": True, "allowed": ["system"]})
        stamp = utc(self.now + 10)
        dot.publish(Report(
            version=1, briefing_id="daily", timezone="UTC", generated_at=stamp, valid_until=utc(self.now+3600),
            cards=[dict(category="system", title="Обзор", text="Система", provenance="test", observed_at=stamp)],
        ), lambda: None)
        item = dict(news_item("123", self.now), tags=["dlc"])
        self.apply("news", {"appnews": dict(appid=620, count=1, newsitems=[item])}, 620)
        mid = "local:steam:" + sync.event_id(self.c, "steam.official_news_published", "123")
        Outbox(core).accept(mid, "{}", lambda: None)

        def news():
            cards = dot.local_snapshot(steam=self.service)["report"]["cards"]
            return "\n".join(c["text"] for c in cards if c["category"] == "steam")

        self.assertIn("Title", news())
        History(core).delivery(mid, "displayed")
        self.assertNotIn("Title", news())
        History(core).delivery(mid, "expired")
        self.assertNotIn("Title", news())

    async def test_pending_paint_survives_deadline_without_reviving_old_alerts(self):
        from marvin.core.history import History
        from marvin.core.storage import Outbox

        history = History(self.stores["core"])
        box = Outbox(self.stores["core"])
        painted, unseen = ("local:steam:" + char * 64 for char in "ab")
        payload = json.dumps(dict(origin="local_rule", expires_at=self.now))
        for mid in (painted, unseen):
            box.accept(mid, payload, lambda: None)
        self.assertFalse(history.message(pending_receipts=[painted]))
        self.assertEqual(box.status(painted).delivery, "queued")
        self.assertEqual(box.status(unseen).delivery, "expired")
        for mid in (painted, unseen):
            history.delivery(mid, "displayed")
            history.delivery(mid, "dismissed")
        self.assertEqual(box.status(painted).delivery, "dismissed")
        self.assertEqual(box.status(unseen).delivery, "expired")
        self.assertFalse(history.message())
        self.assertEqual(len(history.page(kind="message")["items"]), 2)

    async def test_panel_only_steam_identifiers_are_exact(self):
        from marvin.core.ipc import MessageRequest
        from pydantic import ValidationError

        for op in ("message_get", "message_state"):
            for prefix, size in (("local:steam:", 64), ("local:alert-", 32), ("notify:", 64), ("dot:", 32)):
                mid = prefix + "a" * size
                self.assertEqual(MessageRequest(op=op, panel_token="0" * 64, id=mid).id, mid)
                for bad in (mid[:-1], mid + "0", mid[:-1] + "A", mid + "\n", "local:other:" + "a" * size):
                    with self.assertRaises(ValidationError):
                        MessageRequest(op=op, panel_token="0" * 64, id=bad)
        mid = "local:steam:" + "a" * 64
        with self.assertRaises(ValidationError):
            MessageRequest(op="message_state", id=mid)
        tools = {t.name: t for t in await self.server.list_tools()}
        pattern = tools["marvin_get_message_status"].inputSchema["properties"]["message_id"]["pattern"]
        self.assertIsNone(re.fullmatch(pattern, mid))
        self.assertIsNotNone(re.fullmatch(pattern, "notify:" + "a" * 64))
        self.access.set_grant("message", True)
        rejected = await self.server.call_tool("marvin_get_message_status", {"message_id": mid})
        self.assertTrue(rejected.isError)
        self.assertEqual(rejected.structuredContent["code"], "invalid_argument")

    async def test_official_news_dedup_and_rollback(self):
        def batch(*items):
            return {"appnews": dict(appid=620, count=len(items), newsitems=list(items))}

        a, b = news_item("1", self.now), news_item("2", self.now)
        self.apply("news", batch(a, {"feedname": "external"}), 620)
        with self.assertRaises(KeyError):
            self.apply("news", batch(b, {}), 620, 1)
        self.assertFalse(self.db.db.execute("SELECT * FROM observation_outbox").fetchall())
        self.apply("news", batch(a, b), 620, 2)
        self.apply("news", batch(a, b), 620, 3)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 1)
        items = (await self.call("list_news"))["data"]
        self.assertEqual([x["original_id"] for x in items], ["1", "2"])
        self.assertEqual(items[0]["title"], "Title")
        self.assertEqual(items[0]["type"], "patch")

    async def test_inflight_profile_change_discards_response(self):
        def change(*args, **kwargs):
            self.service.connection = self.c.model_copy(update={"scope": "other"})
            return {"response": {"game_count": 0}}

        with patch.object(sources, "fetch", side_effect=change):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.service.request(self.c, "wishlist", 0, True)
        self.assertEqual(len(self.db.run(sync.members, self.c, "wishlist")), 1)
        self.assertIsNone((await self.call("list_wishlist"))["data"])

    async def test_restore_withdraws_delivery_and_rechecks_personal_data(self):
        self.apply("store", store_item(), 620)
        self.apply("store", store_item(507200, 20), 620, 4)
        backup = self.root / "backup.sqlite"
        self.db.backup(backup)
        self.db.restore(backup)
        self.assertEqual(self.db.db.execute("SELECT COUNT(*) FROM prices").fetchone()[0], 2)
        self.assertEqual(self.db.db.execute("SELECT status FROM observation_outbox").fetchone()[0], "revoked")
        self.assertIsNone((await self.call("list_library"))["data"])
        self.assertIsNone((await self.call("list_wishlist"))["data"])

    async def test_nbk_today_in_kazakhstan_and_future_cache_recovery(self):
        from datetime import date
        import httpx

        xml = b"<rates><date>15.12.2026</date><item><title>RUB</title><quant>1</quant><description>5.66</description></item></rates>"
        day = date(2026, 12, 15)
        start = 1797274800
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def response(*args, **kwargs):
            yield httpx.Response(200, content=xml)

        with patch.object(httpx.AsyncClient, "stream", side_effect=response) as stream:
            rate = await sources.fetch("fx", self.c.profile, 0, None, start + sync.DAY - 1)
            self.assertEqual(stream.call_args.kwargs["params"], {"fdate": "15.12.2026"})
        self.assertEqual(rate, (start, 1, "5.66"))
        self.assertEqual(fx.local_day(start), day)
        with self.assertRaises(ValueError):
            fx.parse_nbk(xml, fx.local_day(start + sync.DAY))
        p = self.c.profile.model_copy(update={"news": False, "fx": fx.Preferences(mode="auto")})
        self.c = self.service.connection = self.c.model_copy(update={"profile": p})
        self.apply("fx", (self.now + 1800, 1, "5.65"))
        self.assertEqual(self.db.run(self.service.due, self.c, "fx"), [("fx", 0)])
        with patch.object(sources, "fetch", return_value=(self.now - 200, 1, "5.66")) as fetch:
            await self.service.request(self.c, "fx", 0)
            await self.service.request(self.c, "fx", 0)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.db.run(self.service.due, self.c, "fx"), [])
        self.apply("store", store_item(76000, 90), 620)
        for target in ("list_wishlist", "get_game"):
            options = dict(include_display_estimate=True, panel={})
            if target == "get_game":
                options.update(game_key="steam:620", include_price=True)
            out = await self.service.command(SteamRequest(op="steam", action="view", target="steam_"+target, options=options))
            self.assertEqual(out["panel"]["rate"]["state"], "fresh")
            row = out["data"] if target == "get_game" else out["data"][0]
            self.assertEqual(row["display_estimate"]["amount"]["minor"], 13428)
            self.assertEqual(row["price"]["value"]["current"]["minor"], 76000)

    async def test_panel_history_only_real_checks_and_unchanged_mcp(self):
        for delta in (0, 20):
            self.apply("store", store_item(), 620, delta)
        options = dict(self.window, app_id=620)
        cmd = SteamRequest(op="steam", action="view", target="steam_get_price_history",
                           options=dict(options, panel={}))
        points = (await self.service.command(cmd))["data"]["points"]
        self.assertEqual([x["observed_at"] for x in points],
                         [utc(self.now + i).isoformat().replace("+00:00", "Z") for i in (0, 20)])
        self.assertEqual(len((await self.call("get_price_history", options))["data"]["points"]), 1)

    async def test_adaptive_budget_is_bounded_and_host_specific(self):
        web, store = self.service.pace["web"], self.service.pace["store"]
        for _ in range(30):
            web.observe(0.1)
        self.assertEqual(web.interval, 0.25)
        self.assertEqual(store.interval, 1)
        web.observe(1)
        self.assertEqual(web.interval, 0.5)
        web.observe(0.1, sources.Unavailable("rate_limited", "http_429", time.time() + 180))
        self.assertGreaterEqual(web.interval, 1)
        self.assertEqual(sources.retry_at("180", self.now), self.now + 180)
        self.assertEqual(sources.retry_at("Tue, 15 Dec 2026 19:00:00 GMT", self.now), 1797361200)

    async def test_minimum_inside_a_compressed_price_run(self):
        for delta in (0, 10, 20):
            self.apply("store", store_item(), 620, delta)
        window = {"from": utc(self.now + 1).isoformat(), "to": utc(self.now + 19).isoformat()}
        result = await self.call("get_price_history", dict(window, app_id=620))
        self.assertEqual(result["data"]["minimum_observed"]["amount"]["minor"], 634000)
        self.assertEqual(len(result["data"]["points"]), 1)

    async def test_release_and_drop_replay_and_new_account(self):
        self.apply("store", store_item(soon=True), 620)
        self.apply("store", store_item(), 620, 2)
        self.apply("store", store_item(soon=True), 620, 3)
        self.apply("store", store_item(), 620, 4)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM observation_outbox").fetchone()[0], 1)
        self.service.connection = self.c.model_copy(update={"scope": "other", "generation": "new"})
        self.service.drain(self.service.connection)
        self.assertEqual(self.stores["core"].db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)

    def prepare_population(self):
        from marvin.core.jobs import Jobs

        jobs = Jobs(self.stores, self.root)
        self.service.jobs = jobs
        jobs.register_handler(
            "steam_sync",
            self.service.run_job,
            inspect=self.service.check_job,
            admit=self.service.admit,
        )
        self.c = self.service.connection = self.c.model_copy(update={"sealed": "test"})
        self.enterContext(patch.object(Connection, "secret", return_value="test"))
        return jobs

    async def test_population_large_clean_profile_and_reuse(self):
        jobs = self.prepare_population()
        self.db.run(lambda db: db.execute("DELETE FROM membership"))
        self.db.run(lambda db: db.execute("DELETE FROM sync"))
        seen = set()
        first = []

        async def fetch(source, profile, app, key, now, *, before_start=None):
            if before_start:
                await before_start()
            if (source, app) in seen:
                raise AssertionError("duplicate request")
            seen.add((source, app))
            if source == "library":
                return {
                    "response": {
                        "game_count": 244,
                        "games": [
                            dict(appid=i, name=f"Title {i}", rtime_last_played=i)
                            for i in range(1, 245)
                        ],
                    }
                }
            if source == "wishlist":
                return {"response": {"items": [dict(appid=i) for i in range(244, 368)]}}
            if source == "store":
                assert key is None
                first.append(app)
                body = store_item()["620"]
                body["data"].update(
                    steam_appid=app,
                    name=f"Title {app}",
                    header_image=f"https://shared.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg",
                )
                return {str(app): body}
            if source == "schema":
                return {
                    "game": {"availableGameStats": {"achievements": [{"name": "one"}]}}
                }
            assert source == "progress" and app <= 244 and key == "test"
            return {
                "playerstats": dict(
                    steamID=profile.steam_id,
                    success=True,
                    achievements=[dict(apiname="one", achieved=1, unlocktime=self.now)],
                )
            }

        query = SteamRequest(op="steam", action="sync", target="populate")
        status = SteamRequest(
            op="steam", action="view", target="steam_status", options={"panel": {}}
        )
        self.assertIsNone(
            (await self.service.command(status))["panel"]["coverage"]["total"]
        )
        job = await self.service.command(query)
        self.assertEqual(job, await self.service.command(query))
        self.assertEqual(
            (await self.service.command(SteamRequest(op="steam", action="settings")))[
                "population"
            ],
            job["job_id"],
        )
        with (
            patch.object(sources, "fetch", side_effect=fetch),
            patch.object(sync, "INTERVAL", 0),
        ):
            # Execute the same provider slices without wall-clock sleeps for 857 HTTP calls.
            from marvin.core.jobs import ProviderDeferred
            from unittest.mock import AsyncMock

            async def execute(identifier):
                plan = jobs.provider_request("steam_sync", identifier)["plan"]
                for _ in range(100):
                    try:
                        return await self.service.run_job(identifier, plan, AsyncMock())
                    except ProviderDeferred:
                        state = self.service.job_status(self.c, identifier)[
                            "population"
                        ]
                        self.assertEqual(state["processed"] + state["remaining"], 367)
                self.fail("population did not finish")

            result = await execute(job["job_id"])
            self.assertEqual(first[:4], [244, 243, 242, 241])
            self.assertEqual(len(seen), 857)
            self.assertEqual(
                (result["processed"], result["failed"], result["deferred"]), (367, 0, 0)
            )
            self.assertNotIn(self.c.profile.steam_id, json.dumps(result))
            self.assertEqual(
                (await self.service.command(status))["panel"]["coverage"],
                dict(
                    total=367,
                    cards=367,
                    owned=244,
                    wishes=124,
                    prices=124,
                    progress=244,
                ),
            )
            for section in ("library", "wishlist"):
                response = await self.service.command(
                    SteamRequest(
                        op="steam",
                        action="view",
                        target="steam_list_" + section,
                        options={"panel": {}, "limit": 14},
                    )
                )
                self.assertTrue(response["next_cursor"])
                self.assertTrue(
                    all(g["metadata"]["cover_url"]["value"] for g in response["data"])
                )
                if section == "library":
                    self.assertEqual(len(response["panel"]["counts"]), 14)
                else:
                    self.assertTrue(
                        all(
                            g["price"]["value"]["current"]["currency"] == "KZT"
                            for g in response["data"]
                        )
                    )
            jobs.cancel(job["job_id"])
            other = await self.service.command(query)
            self.assertEqual(await execute(other["job_id"]), result)
            self.assertEqual(len(first), 367)

    async def test_population_queued_partial_failure_and_cancel(self):
        import asyncio

        waiting = False
        started = asyncio.Event()
        release = asyncio.Event()
        jobs = self.prepare_population()
        self.apply(
            "wishlist",
            {"response": {"items": [dict(appid=i) for i in range(620, 627)]}},
        )

        async def fetch(source, profile, app, key, now, *, before_start=None):
            if before_start:
                await before_start()
            if waiting:
                started.set()
                await release.wait()
            if source == "schema":
                return {"game": {"availableGameStats": {"achievements": []}}}
            if app == 620:
                raise sources.Unavailable("unverified", "store_unavailable")
            body = store_item()["620"]
            body["data"]["steam_appid"] = app
            return {str(app): body}

        query = SteamRequest(op="steam", action="sync", target="populate")
        job = await self.service.command(query)
        get = SteamRequest(op="steam", action="job", target=job["job_id"])
        self.assertEqual((await self.service.command(get))["state"], "queued")
        with (
            patch.object(sources, "fetch", side_effect=fetch),
            patch.object(sync, "INTERVAL", 0),
        ):
            await jobs.start()
            self.addAsyncCleanup(jobs.stop)
            async with asyncio.timeout(10):
                while (state := await self.service.command(get))["state"] in (
                    "queued",
                    "running",
                ):
                    await asyncio.sleep(0.04)
            self.assertEqual(state["state"], "succeeded")
            reason = state["population"]["reasons"]["store"]
            self.assertEqual(reason["reason"], "store_unavailable")
            self.assertIsNotNone(reason["retry_at"])
            self.assertEqual(
                state["population"],
                dict(
                    reasons={"store":reason},
                    library_ready=True,
                    store_remaining=0,
                    achievements_remaining=0,
                    total=8,
                    processed=8,
                    remaining=0,
                    failed=1,
                    deferred=0,
                    issues={"store": 1},
                ),
            )
            self.assertEqual(
                self.db.run(
                    lambda db: db.execute("SELECT count(*) FROM metadata").fetchone()[0]
                ),
                7,
            )
            # A warm pass may finish before cancel arrives. Hold an actual stale
            # request, rather than asserting cancellation of an already finished job.
            waiting = True
            self.db.run(lambda db: db.execute("UPDATE sync SET due=0 WHERE source='store' AND app=730"))
            other = await self.service.command(query)
            await asyncio.wait_for(started.wait(), 5)
            cancel = SteamRequest(
                op="steam",
                action="job",
                target=other["job_id"],
                options={"cancel": True},
            )
            await self.service.command(cancel)
            async with asyncio.timeout(5):
                while (state := await self.service.command(cancel))["state"] in (
                    "queued",
                    "running",
                ):
                    await asyncio.sleep(0.05)
            self.assertEqual(state["state"], "cancelled")

    async def test_population_respects_privacy_permissions_and_host_budget(self):
        from unittest.mock import AsyncMock

        self.prepare_population()
        self.apply(
            "wishlist",
            {"response": {"items": [dict(appid=i) for i in range(620, 623)]}},
        )
        self.db.run(
            sync.record,
            self.c,
            "library",
            0,
            time.time(),
            sources.Unavailable("privacy_limited", "library_not_visible"),
        )
        plan = self.service.population_plan(self.c)
        with patch.object(
            sources,
            "fetch",
            side_effect=sources.Unavailable(
                "rate_limited", "http_429", time.time() + 180
            ),
        ) as fetch:
            result = await self.service.run_job("test", plan, AsyncMock())
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args[0], "store")
            self.assertEqual(
                (result["total"], result["failed"], result["deferred"]), (3, 1, 2)
            )
            self.assertEqual(result["issues"], {"library": 1, "store": 1})
            self.assertIsNone(self.db.run(sync.status, self.c, "store", 730))
            self.c = self.service.connection = self.c.model_copy(
                update={"profile": self.c.profile.model_copy(update={"store": False})}
            )
            result = await self.service.run_job("other", plan, AsyncMock())
            self.assertEqual(result["total"], 0)
            self.assertEqual(fetch.call_count, 1)
        self.service.connection = self.c.model_copy(update={"generation": "changed"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.service.check_job(plan)

    async def test_population_resume_queued_crashed_cancelled_and_expired(self):
        import asyncio
        from marvin.steam.populate import games

        jobs = self.prepare_population()
        command = SteamRequest(op="steam", action="sync", target="populate")

        async def submit():
            return (await self.service.command(command))["job_id"]

        async def reopen():
            with (
                patch("marvin.steam.module.profile.load", return_value=self.c),
                patch.object(self.service, "launch"),
            ):
                await self.registry.change("steam", True)
            self.assertEqual(self.service.state, "running")

        def job():
            return jobs.provider_request("steam_sync", identifier)

        self.assertEqual(self.db.run(games, self.c)[0][0], 730)
        self.db.run(sync.replace_members, self.c, "installed", {620: {}}, time.time())
        self.db.run(sync.record, self.c, "activity", 0, time.time())
        self.assertEqual(self.db.run(games, self.c)[0][0], 620)
        identifier = await submit()
        self.apply("store", store_item(), 620)
        self.assertEqual(jobs.core.run(jobs.claim)[0], identifier)
        await self.service.stop()
        jobs.recover_queue()
        self.assertEqual(job()["state"], "interrupted")
        await reopen()
        self.assertEqual(job()["state"], "queued")
        self.assertEqual(identifier, await submit())
        with patch.object(sources, "fetch") as fetch:
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.service.check_job([[self.c.generation, "populate", "legacy-run"]])
            fetch.assert_not_called()
        await self.service.stop()
        await reopen()
        self.assertEqual(job()["state"], "queued")
        jobs.cancel(identifier)
        await self.service.stop()
        await reopen()
        self.assertEqual(job()["state"], "cancelled")
        identifier = await submit()
        await self.service.stop()
        jobs.core.run(
            lambda db: db.execute(
                "UPDATE jobs SET created=? WHERE id=?",
                (utc(time.time() - 3 * 3600).isoformat(), identifier),
            )
        )
        await reopen()
        self.assertEqual(job()["state"], "cancelled")

        identifier = await submit()
        seen = []

        async def fetch(source, profile, app, secret, now, *, before_start=None):
            if before_start:
                await before_start()
            seen.append((source, app))
            if source == "store":
                data = store_item()["620"]
                data["data"]["steam_appid"] = app
                return {str(app): data}
            return {"game": {"availableGameStats": {"achievements": []}}}

        with patch.object(sources, "fetch", fetch), patch.object(sync, "INTERVAL", 0):
            await jobs.start()
            self.addAsyncCleanup(jobs.stop)
            async with asyncio.timeout(6):
                while job()["state"] in ("running", "queued"):
                    await asyncio.sleep(0.04)
            self.assertEqual(job()["state"], "succeeded")
            self.assertCountEqual(seen, [("schema", 620), ("schema", 730), ("store", 730)])
            await self.service.stop()
            await reopen()
            self.assertEqual(job()["state"], "succeeded")

    async def test_population_inflight_shutdown_reopens_same_job_and_only_missing_apps(self):
        import asyncio
        import threading
        from marvin.core.jobs import Jobs

        jobs = self.prepare_population()
        self.c = self.service.connection = self.c.model_copy(
            update={"profile": self.c.profile.model_copy(update={"library": False})}
        )
        self.apply("wishlist", {"response": {"items": [dict(appid=a) for a in range(620, 625)]}}, delta=2)
        identifier = await self.service.submit(self.c, "populate", 0)
        second = threading.Event()
        release = threading.Event()
        seen = []

        async def fetch(source, profile, app, secret, now, *, before_start=None):
            if before_start:
                await before_start()
            seen.append(app)
            if len(seen) == 2:
                second.set()
                await asyncio.to_thread(release.wait, 5)
            data = store_item()["620"]
            data["data"]["steam_appid"] = app
            return {str(app): data}

        with patch.object(sources, "fetch", fetch), patch.object(sync, "INTERVAL", 0.1):
            await jobs.start()
            try:
                self.assertTrue(await asyncio.to_thread(second.wait, 4))
                async with asyncio.timeout(3):
                    while not self.db.run(sync.status, self.c, "store", 620):
                        await asyncio.sleep(0.01)
                await self.service.stop()
                await jobs.stop()
            finally:
                release.set()
            self.assertEqual(jobs.provider_request("steam_sync", identifier)["state"], "queued")
            fresh = Jobs(self.stores, self.root)
            self.service.jobs = fresh
            fresh.register_handler(
                "steam_sync", self.service.run_job, inspect=self.service.check_job, admit=self.service.admit
            )
            await fresh.start()
            self.addAsyncCleanup(fresh.stop)
            with (
                patch("marvin.steam.module.profile.load", return_value=self.c),
                patch.object(self.service, "launch"),
            ):
                await self.registry.change("steam", True)
            async with asyncio.timeout(6):
                while (job := fresh.provider_request("steam_sync", identifier))["state"] in (
                    "running",
                    "queued",
                ):
                    await asyncio.sleep(0.04)
            self.assertEqual(job["state"], "succeeded")
            self.assertEqual(job["result"]["processed"], 5)
            self.assertEqual(seen.count(620), 1)
            self.assertEqual(set(seen), set(range(620, 625)))

    async def test_slow_requests_observe_fifo_host_budget_and_coalesce(self):
        import asyncio
        import threading

        self.prepare_population()
        times = []
        active = peak = 0
        mutex = threading.Lock()

        async def fetch(source, profile, app, secret, now, *, before_start=None):
            if before_start:
                await before_start()
            nonlocal active, peak
            with mutex:
                times.append((time.monotonic(), app))
                active += 1
                peak = max(active, peak)
            await asyncio.sleep(0.16)
            with mutex:
                active -= 1
            data = store_item()["620"]
            data["data"]["steam_appid"] = app
            return {str(app): data}

        # Durable admission can precede the real HTTP start by a slow WAL commit.
        reserve = sync.reserve
        delayed = False

        def delayed_commit(*args):
            nonlocal delayed
            due = reserve(*args)
            if not delayed and not due:
                delayed = True
                time.sleep(0.06)
            return due

        apps = [620, 620, 730, 731, 732]
        with (
            patch.object(sources, "fetch", fetch),
            patch.object(sync, "INTERVAL", 0.09),
            patch.object(sync, "reserve", delayed_commit),
        ):
            await asyncio.gather(*(self.service.request(self.c, "store", a, manual=True) for a in apps))
        self.assertEqual(peak, 2)
        self.assertCountEqual([a for _, a in times], [620, 730, 731, 732])
        self.assertTrue(all(b[0] - a[0] >= 0.075 for a, b in zip(times, times[1:])), times)

    async def test_manual_web_jobs_early_timer(self):
        from unittest.mock import AsyncMock

        now = self.now
        clock = Mock(time=lambda: now, monotonic=lambda: now)

        async def early(seconds):
            nonlocal now
            # A Windows event loop may fire a timer just before the wall clock deadline.
            now += seconds - 0.008

        async def fetch(source, *_, before_start=None):
            if before_start:
                await before_start()
            return {
                "wishlist": {"response": {"items": [{"appid": 730}]}},
                "schema": {"game": {"availableGameStats": {"achievements": [{"name": "A"}]}}},
                "progress": {
                    "playerstats": {
                        "success": True,
                        "steamID": self.c.profile.steam_id,
                        "achievements": [{"apiname": "A", "achieved": 1, "unlocktime": self.now}],
                    }
                },
            }[source]

        self.db.run(sync.reserve, "news", now)
        with (
            patch("marvin.steam.module.time", clock),
            patch("marvin.steam.module.asyncio.sleep", side_effect=early),
            patch.object(sources, "fetch", side_effect=fetch) as http,
        ):
            for plan in ([("wishlist", 0)], [("schema", 620), ("progress", 620)]):
                await self.service.run_job("test", [[self.c.generation, k, a] for k, a in plan], AsyncMock())
        self.assertEqual(http.call_count, 3)
        self.assertEqual(set(self.db.run(sync.members, self.c, "wishlist")), {730})
        card = (await self.call("get_game", dict(game_key="steam:620", include_achievements=True)))["data"]
        self.assertEqual(card["achievements"]["unlocked"]["value"], 1)
        self.assertIsNotNone(card["achievements"]["items"][0]["unlocked_at"]["value"])

    async def test_web_deferral_does_not_invent_attempt(self):
        self.db.db.execute("DELETE FROM sync WHERE source='wishlist'")
        self.db.db.commit()
        now = time.time()
        self.db.run(sync.reserve, "news", now)
        self.db.run(
            sync.record, self.c, "news", 620, now, sources.Unavailable("rate_limited", "http_429", now + 900)
        )
        for source, app in (("wishlist", 0), ("progress", 620)):
            with patch.object(sources, "fetch") as http:
                with self.assertRaises(ValueError):
                    await self.service.request(self.c, source, app, True)
                http.assert_not_called()
        status = (await self.call("status"))["data"]["wishlist"][0]
        self.assertEqual(status["state"], "rate_limited")
        self.assertEqual(status["reason"], "host_backoff")
        self.assertIsNone(status["last_attempt_at"])
        self.assertIsNotNone(status["retry_at"])
        card = await self.call("get_game", dict(game_key="steam:620", include_achievements=True))
        self.assertEqual(card["data"]["achievements"]["unlocked"]["reason"], "unavailable")
        self.assertEqual(card["sources"][-1]["reason"], "host_backoff")

    async def test_news_mixed_results_and_scope(self):
        self.apply("news", {"appnews": dict(appid=620, count=1, newsitems=[news_item("1", self.now)])}, 620)
        self.db.run(
            sync.record, self.c, "news", 730, self.now, sources.Unavailable("unverified", "access_denied")
        )
        news = await self.call("list_news", dict(scope="library"))
        self.assertEqual(news["status"], "partial")
        self.assertEqual(len(news["data"]), 1)
        self.assertEqual(
            [(s["state"], s["reason"]) for s in news["sources"]],
            [("fresh", None), ("unverified", "access_denied")],
        )
        self.assertEqual((await self.call("status"))["data"]["news"], news["sources"])
        self.assertEqual((await self.call("list_news", dict(app_id=620)))["status"], "ok")
        self.assertIsNone((await self.call("list_news", dict(app_id=730)))["data"])
        self.access.set_grant(LIBRARY, False)
        self.assertEqual(len((await self.call("status"))["data"]["news"]), 1)

    async def test_news_markup_word_boundary_and_type(self):
        def article(text, tags, title="Update?"):
            n = news_item("123", self.now)
            n.update(contents=text, tags=tags, title=title)
            return next(
                sources.announcements(dict(appnews=dict(appid=620, count=1, newsitems=[n])), 620, self.now)
            )

        text = '[p]Привет, [b]пилот[/b]![/p][img]{STEAM_CLAN_IMAGE}/123/abc.png[/img][p]Список[/p][list][*]но[i]во[/i]сти[/*][*]и [url="https://example.org"]патчи[/url].[/*][/list]'
        self.assertEqual(article(text, []).excerpt, "Привет, пилот! Список новости и патчи.")
        self.assertEqual(article("<p>Hi <b>you</b>!</p><br>Next", []).excerpt, "Hi you! Next")
        self.assertEqual(
            article("новость " * 74 + "длинноеслово", []).excerpt, ("новость " * 74).strip() + "…"
        )
        self.assertEqual(article("текст", ["patchnotes"]).type, "patch")
        self.assertEqual(article("текст", ["mod_reviewed"], "Patch 2.51 hits Cyberpunk 2077!").type, "patch")
        self.assertEqual(
            article("текст", ["mod_reviewed"], "What about a patch or DLC?").type, "announcement"
        )

    def test_panel_artwork_and_external_links_are_bounded(self):
        from marvin.ui.steam import LINK, cover_image
        from marvin.steam.artwork import trusted

        valid = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/620/header.jpg"
        self.assertTrue(trusted(valid + "?t=1234567890"))
        self.assertTrue(LINK.fullmatch(news_item("1234", self.now)["url"]))
        with patch("marvin.ui.steam.httpx.stream") as get:
            for invalid in ("file:///tmp/image.jpg", valid + "?steamid=1", valid + "#key",
                            valid.replace("steamstatic.com", "steamstatic.com.invalid"),
                            valid.replace("shared.akamai", "user@shared")):
                self.assertTrue(cover_image(invalid).isNull())
                self.assertFalse(LINK.fullmatch(invalid))
            get.assert_not_called()
            get.return_value.__enter__.return_value.status_code = 302
            self.assertTrue(cover_image(valid).isNull())
            get.assert_called_once_with(
                "GET", valid, timeout=6, follow_redirects=False, verify=sources.tls_context()
            )

    async def test_private_panel_filters_and_tag_identity(self):
        async def view(name, panel):
            return await self.service.command(
                SteamRequest(op="steam", action="view", target="steam_list_" + name, options={"panel": panel})
            )

        for app, tag in ((620, 55), (730, 56)):
            data = store_item()["620"]
            data["data"].update(steam_appid=app, name="Орбита " + str(app),
                                categories=[dict(id=tag, description="Облако"),
                                            dict(id=57, description="#category_untranslated")])
            self.apply("store", {str(app): data}, app)
        both = await view("library", {"category_label": "Облако"})
        self.assertEqual(both["panel"]["total"], 2)
        self.assertEqual(set(both["panel"]["categories"]), {55, 56})
        self.assertEqual(len(both["data"][0]["metadata"]["categories"]["value"]), 2)
        self.assertEqual((await view("library", {"recent": "recent"}))["panel"]["total"], 1)
        self.assertEqual((await view("library", {"recent": "old"}))["panel"]["total"], 0)
        self.assertEqual((await view("wishlist", {"search": "орби"}))["panel"]["total"], 1)
        self.assertEqual((await view("wishlist", {"search": "730"}))["panel"]["total"], 0)
        with self.assertRaises(ValueError):
            await view("library", {"recent": "invalid"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.service.read("steam_list_library", tools.Library(), panel={})
        public = await self.call("list_library", {"category": 55})
        self.assertNotIn("panel", public)
        self.assertEqual([g["metadata"]["app_id"] for g in public["data"]], [620])

    async def test_library_metadata_only_once_in_detail(self):
        listing = (await self.call("list_library"))["data"]
        card = (await self.call("get_game", dict(game_key="steam:620")))["data"]
        row = next(i for i in listing if i["metadata"]["app_id"] == 620)
        self.assertEqual(row.pop("metadata"), card["metadata"])
        self.assertEqual(row, card["library"])

    async def test_local_retry_follows_observer(self):
        for i in range(10):
            self.db.run(
                sync.record,
                self.c,
                "activity",
                0,
                self.now + i,
                sources.Unavailable("unverified", "process_unconfirmed"),
            )
        status = (await self.call("status"))["data"]["activity"][0]
        self.assertEqual(
            status["retry_at"], utc(self.now + 9 + sync.PERIOD["activity"]).isoformat().replace("+00:00", "Z")
        )

    async def test_job_diagnostics_are_scoped_and_show_blocked_progress(self):
        import asyncio

        from marvin.core.ipc import SteamRequest
        from marvin.core.jobs import Jobs

        jobs = Jobs(self.stores, self.root)
        self.service.jobs = jobs
        jobs.register_handler("steam_sync", self.service.run_job, inspect=self.service.check_job)
        self.apply("schema", {"game": {"availableGameStats": {"achievements": [{"name": "A"}]}}}, 620)
        self.db.run(sync.reserve, "news", time.time())
        self.db.run(
            sync.record,
            self.c,
            "news",
            620,
            time.time(),
            sources.Unavailable("rate_limited", "http_429", time.time() + 400),
        )
        await jobs.start()
        self.addAsyncCleanup(jobs.stop)
        with patch.object(sources, "fetch") as http:
            started = await self.service.command(
                SteamRequest(op="steam", action="sync", target="achievements", app_id=620)
            )
            query = SteamRequest(op="steam", action="job", target=started["job_id"])
            async with asyncio.timeout(10):
                while (job := await self.service.command(query))["state"] in ("running", "queued"):
                    await asyncio.sleep(0.05)
            http.assert_not_called()
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["error"], "source_unavailable")
        self.assertEqual(job["current_sources"]["schema"]["state"], "fresh")
        self.assertEqual(job["current_sources"]["progress"]["reason"], "host_backoff")
        self.assertNotIn(self.c.generation, json.dumps(job))
        self.service.connection = self.c.model_copy(update={"generation": "other"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.service.command(query)

    async def test_personal_privacy_and_partial_progress_are_explicit(self):
        self.apply("schema", {"game": {"availableGameStats": {"achievements": [{"name": "A"}]}}}, 620)
        args = dict(game_key="steam:620", include_achievements=True)
        with patch.object(
            sources,
            "fetch",
            return_value={
                "playerstats": {"success": True, "steamID": self.c.profile.steam_id, "achievements": []}
            },
        ):
            with self.assertRaises(ValueError):
                await self.service.request(self.c, "progress", 620, manual=True)
        card = await self.call("get_game", args)
        self.assertEqual(card["sources"][-1]["reason"], "partial_progress")
        self.assertEqual(card["data"]["achievements"]["items"][0]["unlocked"]["reason"], "unavailable")
        self.db.run(
            sync.record,
            self.c,
            "progress",
            620,
            time.time(),
            sources.Unavailable("privacy_limited", "progress_not_visible"),
        )
        self.db.run(sync.defer, self.c, "progress", 620, time.time() + 60)
        card = await self.call("get_game", args)
        self.assertEqual(card["data"]["achievements"]["items"][0]["unlocked"]["reason"], "privacy_limited")

    def test_acceptance_arguments_and_redaction(self):
        from marvin.steam import acceptance as cli

        args = cli.parse_args(
            "view steam_get_game --app 1091500 --achievements --achievement-limit 50 --price --estimate".split()
        )
        self.assertEqual(
            args.options,
            dict(
                game_key="steam:1091500",
                include_achievements=True,
                achievement_limit=50,
                include_price=True,
                include_display_estimate=True,
            ),
        )
        history = cli.parse_args(
            "view steam_get_price_history --app 359320 --from 2026-12-01T00:00:00Z --to 2026-12-19T00:00:00Z".split()
        )
        self.assertEqual(history.options["app_id"], 359320)
        self.assertIn("from", history.options)
        self.assertFalse(cli.parse_args("view steam_list_wishlist --no-on-sale".split()).options["on_sale"])
        self.assertEqual(cli.parse_args("fx --mode auto --adjustment 2".split()).options["adjustment"], "2")
        self.assertEqual(cli.parse_args("sync wishlist --wait 0".split()).wait, 0)
        path = self.root / "test parameters.json"
        path.write_text('{"query":"Проверка"}', encoding="utf-8-sig")
        self.assertEqual(
            cli.parse_args(["view", "steam_list_library", "--options-file", str(path)]).options,
            {"query": "Проверка"},
        )
        self.assertEqual(
            cli.parse_args(["view", "steam_list_news", "--options", '{"limit":3}']).options, {"limit": 3}
        )
        for opts in (
            ["--options", "{PRIVATE}"],
            ["--limit", "PRIVATE"],
            ["--options", '{"PRIVATE":42}'],
            ["--PRIVATE"],
        ):
            with self.assertRaises(ValueError) as failure:
                cli.parse_args(["view", "steam_list_library", *opts])
            self.assertNotIn("PRIVATE", cli.explain(failure.exception))
        self.assertNotIn("PRIVATE", cli.explain(ValueError("PRIVATE")))
        with self.assertRaisesRegex(ValueError, "--app"):
            cli.parse_args(["sync", "achievements"])
        with patch.object(cli.time, "sleep"):
            check = Mock(side_effect=[dict(state="queued"), dict(state="failed", error="source_unavailable")])
            self.assertEqual(cli.job_result(check, "a" * 32, 1)["state"], "failed")

    async def test_native_local_process_and_media_history(self):
        """Real process, manifest, observation and stores. Only Steam login and parent name are fixtures."""
        import shutil
        import subprocess
        import psutil
        from marvin.media import history
        from marvin.media.service import Media

        apps = self.root / "steamapps"
        game = apps / "common" / "Fixture"
        game.mkdir(parents=True)
        (apps / "appmanifest_620.acf").write_text(
            '"AppState"\n{\n"appid" "620"\n"StateFlags" "4"\n"installdir" "Fixture"\n"name" "Test Game"\n}',
            encoding="utf-8",
        )
        # sort waits for EOF on its private input pipe. It never sees user files.
        program = Path(os.environ["SystemRoot"]) / "System32" / "sort.exe" if os.name == "nt" else Path("/usr/bin/sort")
        executable = shutil.copy2(program, game)
        profile = self.c.profile.model_copy(update={"folders": (str(self.root),)})
        self.service.connection = self.c.model_copy(update={"profile": profile})
        store = self.enterContext(closing(Store(self.root, "media")))
        media = Media(store, local_game=self.service.local_game)
        observer = history.Observer()
        track = dict(title="Song", artist="Artist", album="Album")
        name = psutil.Process.name
        self.enterContext(patch.object(psutil.Process, "name", lambda p: "steam.exe" if p.pid == os.getpid() else name(p)))
        self.enterContext(patch.object(activity, "active_account", return_value=profile.steam_id))
        manual = self.enterContext(patch("marvin.media.games.foreground", return_value=None))

        async def sample(second):
            with (patch("marvin.steam.module.asyncio.sleep", side_effect=StopAsyncIteration),
                  self.assertRaises(StopAsyncIteration)):
                await self.service.observe()
            ms = second * 1000
            observer.observe(store, track, True, ms, self.now * 1000 + ms, media.current_game())

        await sample(0)
        with subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as process:
            try:
                await sample(5)
                await sample(10)
                self.assertIsNone(process.poll())
                self.assertEqual(self.service.local_game()[:2], ("Test Game", 620))
            finally:
                process.communicate(timeout=5)
        await sample(15)
        self.assertIsNone(self.service.local_game())
        self.assertEqual(manual.call_count, 2)
        report = history.report(store, "all")
        self.assertEqual((report["ms"], report["count"]), (15000, 1))
        self.assertEqual([(row["name"], row["ms"]) for row in report["games"]], [("Test Game", 5000)])

    async def test_committed_local_session_for_media(self):
        from marvin.steam.descriptor import ACTIVITY

        async def sample(live):
            def scan(profile, titles):
                titles.update({620: "Portal 2", 730: "Counter-Strike"})
                return {620, 730}, live
            with (patch.object(activity, "scan", side_effect=scan) as observed,
                  patch("marvin.steam.module.asyncio.sleep", side_effect=StopAsyncIteration),
                  self.assertRaises(StopAsyncIteration)):
                await self.service.observe()
            observed.assert_called_once()
            return self.service.local_game()

        self.assertIsNone(self.service.local_game())
        both = {730: ["b"], 620: ["a"]}
        first = await sample(both)
        self.assertEqual(first[:2], ("Portal 2", 620))
        self.assertEqual(await sample(both), first)
        self.assertNotEqual((await sample({620: ["new"]}))[2], first[2])
        self.assertEqual((await sample({730: ["b"]}))[:2], ("Counter-Strike", 730))
        self.assertIsNone(await sample({}))
        await sample(both)
        with patch("marvin.steam.module.time.monotonic", return_value=time.monotonic() + 11):
            self.assertIsNone(self.service.local_game())
        self.access.set_grant(ACTIVITY, False)
        self.assertIsNone(self.service.local_game())
        self.access.set_grant(ACTIVITY, True)
        self.assertIsNone(self.service.local_game())
        await sample(both)
        self.service.connection = self.c.model_copy()
        self.assertIsNone(self.service.local_game())
        self.service.connection = self.c
        with (patch.object(activity, "scan", side_effect=ValueError("account_changed")),
              patch("marvin.steam.module.asyncio.sleep", side_effect=StopAsyncIteration),
              self.assertRaises(StopAsyncIteration)):
            await self.service.observe()
        self.assertIsNone(self.service.local_game())
        await sample(both)
        await self.service.stop()
        self.assertIsNone(self.service.local_game())

    async def test_achievement_queue_failure_is_not_a_process_gap(self):
        self.service.connection = self.c.model_copy(update={"sealed": "unused"})
        with (
            patch.object(activity, "scan", return_value=({620}, {})),
            patch.object(activity, "sample", return_value=([620], None)),
            patch.object(self.service, "submit", side_effect=ValueError("queue_full")),
            patch.object(sync, "record") as record,
            patch("marvin.steam.module.asyncio.sleep", side_effect=StopAsyncIteration),
        ):
            with self.assertRaises(StopAsyncIteration):
                await self.service.observe()
            record.assert_not_called()

    def test_asset_paths_are_opaque_but_origins_and_content_are_verified(self):
        import time
        import httpx
        from contextlib import contextmanager
        from PySide6.QtCore import QBuffer, QIODevice, QObject
        from PySide6.QtGui import QImage
        from marvin.steam.artwork import trusted
        from marvin.ui.steam import cover_image, SteamPanel

        origin = "https://shared.akamai.steamstatic.com/"
        for path in [
            "unknown/asset%20name",
            "steam/apps/582660/header_alt_assets_27.jpg?t=1",
            "other/v10/file.X",
            "store_item_assets/steam/apps/252950/hash/header_alt_assets_18.jpg",
        ]:
            self.assertTrue(trusted(origin + path))
        for url in [
            "http://shared.steamstatic.com/i",
            "https://shared.steamstatic.com:8080/a",
            "https://other.steamstatic.com/i",
            "https://a@shared.steamstatic.com/i",
            "https://[",
            origin + "path?key=private",
        ]:
            self.assertFalse(trusted(url))
        image = QImage(1920, 1080, QImage.Format_RGB32)
        image.fill(42)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        self.assertTrue(image.save(buf, "PNG"))
        ok = bytes(buf.data())
        requests = []

        @contextmanager
        def get(_, url, **options):
            requests.append(url)
            self.assertFalse(options["follow_redirects"])
            content = {"broken": b"<html>", "huge": b"a" * 5_000_001}.get(url.split("/")[-1], ok)
            status = 302 if url.endswith("/redirect") else 429 if url.endswith("/pause") else 200
            yield httpx.Response(
                status,
                headers={
                    "location": origin + "alternate",
                    "Retry-After": "120",
                    "content-type": "image/jpeg",
                },
                stream=httpx.ByteStream(content),
            )

        class Host(QObject):
            def schedule(self, key, work, done, **kw):
                done(work())

        panel = SteamPanel(Host())
        urls = [origin + "broken", origin + "any/no-extension"]
        with patch("marvin.ui.steam.httpx.stream", get):
            self.assertEqual(panel.artwork(urls), {})
            self.assertFalse(requests)
            panel.store_enabled = True
            panel.artwork(urls)
            panel.artwork(urls)
            self.assertEqual(panel.artwork(urls)["width"], 1920)
            self.assertEqual(requests, urls)
            self.assertTrue(cover_image(origin + "huge").isNull())
            self.assertTrue(cover_image(origin + "redirect").isNull())
            panel.artwork([origin + "pause"])
            panel.artwork([origin + "another"])
            self.assertEqual(requests[-1], origin + "pause")
            self.assertGreater(panel.retry_after, time.time() + 115)
            panel.leave()
            self.assertFalse(panel.covers.images)

    async def test_store_art_fallback_and_unknown_reference(self):
        row = store_item(507200, 20)
        data = row["620"]["data"]
        data["header_image"] = "https://other.invalid/img"
        fallback = "https://shared.fastly.steamstatic.com/new-location/cover"
        data["screenshots"] = [{"path_full": fallback}]
        del data["price_overview"]["initial"]
        self.apply("store", row, 620)
        remote = await self.call("list_wishlist")
        self.assertNotIn("panel", remote)
        first = remote["data"][0]
        self.assertEqual(first["metadata"]["cover_url"]["value"], fallback)
        self.assertIsNone(first["price"]["value"]["reference"])
        self.assertEqual(first["price"]["value"]["current"]["minor"], 507200)
        result = await self.service.command(
            SteamRequest(op="steam", action="view", target="steam_list_wishlist", options={"panel": {}})
        )
        self.assertEqual(result["panel"]["artwork"]["steam:620"], [fallback])
        del data["price_overview"]["discount_percent"]
        self.apply("store", row, 620, delta=1)
        self.assertIsNone((await self.call("list_wishlist"))["data"][0]["price"]["value"]["discount_pct"])

    async def test_cold_store_starts_before_slow_wishlist_and_does_not_duplicate(self):
        import threading
        from unittest.mock import AsyncMock

        self.prepare_population()
        self.db.run(lambda db: db.execute("DELETE FROM sync WHERE source='wishlist'"))
        loaded = threading.Event()
        seen = []

        async def fetch(source, profile, app, secret, now, *, before_start=None):
            if before_start:
                await before_start()
            seen.append((source, app))
            if source == "wishlist":
                if not await asyncio.to_thread(loaded.wait, 3):
                    raise AssertionError("Store blocked by wishlist")
                return {"response": {"items": [{"appid": 730}]}}
            if source == "schema":
                return {"game": {"availableGameStats": {"achievements": []}}}
            loaded.set()
            item = store_item()["620"]
            item["data"]["steam_appid"] = app
            return {str(app): item}

        with patch.object(sources, "fetch", fetch), patch.object(sync, "INTERVAL", 0):
            report = await self.service.run_job("cold", self.service.population_plan(self.c), AsyncMock())
        self.assertFalse(report["issues"])
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(report["processed"], 2)

    async def test_panel_refresh_only_visible_and_next_page_during_collection(self):
        async def panel(**opts):
            return await self.service.command(SteamRequest(
                op="steam", action="view", target="steam_list_library", options={"limit": 1, "panel": opts}
            ))

        first = await panel()
        app = first["data"][0]["metadata"]["app_id"]
        other = 730 if app == 620 else 620
        self.apply("store", store_item(), 620)
        more = await panel(shown=[app])
        self.assertEqual(more["data"][0]["metadata"]["app_id"], other)
        refreshed = await panel(focus=[app, 999])
        self.assertEqual(len(refreshed["data"]), 1)
        self.assertEqual(refreshed["data"][0]["metadata"]["app_id"], app)
        self.assertEqual(refreshed["panel"]["total"], 2)

    async def test_population_parallel_origins_and_visible_priority(self):
        import threading
        from unittest.mock import AsyncMock

        self.prepare_population()
        self.c = self.service.connection = self.c.model_copy(update={"sealed": "test"})
        self.service.visible_apps = (999, 730)
        first = threading.Barrier(2, timeout=3)
        seen = []

        async def fetch(source, profile, app, secret, now, *, before_start=None):
            if before_start:
                await before_start()
            seen.append((source, app))
            if app == 730:
                await asyncio.to_thread(first.wait)
            if source == "schema":
                return {"game": {"availableGameStats": {"achievements": []}}}
            item = store_item()["620"]
            item["data"]["steam_appid"] = app
            return {str(app): item}

        # Nonzero pacing keeps this a two-origin overlap test, not a race between
        # executor key preparation and an unlimited number of zero-interval starts.
        with patch.object(sources, "fetch", fetch), patch.object(sync, "INTERVAL", 0.05):
            result = await self.service.run_job("abc", self.service.population_plan(self.c), AsyncMock())
            self.assertEqual(result["processed"], 2)
            self.assertEqual(result["failed"], 0)
            self.assertCountEqual(seen[:2], [("store", 730), ("schema", 730)])
            self.assertEqual(len(seen), 4)
            self.assertNotIn(999, [app for source, app in seen])
            other = await self.service.run_job("another", self.service.population_plan(self.c), AsyncMock())
            self.assertEqual(other, result)
            self.assertEqual(len(seen), 4)

    async def test_dot_steam_health_without_edition_does_not_fetch_or_leak_after_revoke(self):
        from marvin.dot.service import Service

        dot = Service(self.enterContext(closing(Store(self.root, "dot"))), self.stores["core"])
        with patch.object(sources, "fetch", side_effect=AssertionError("network")):
            snapshot = lambda: dot.local_snapshot(steam=self.service)
            self.assertEqual(snapshot()["steam"], {"state": "disabled"})
            dot.configure({"steam_briefing": True})
            self.assertIsNone(snapshot()["report"])
            view = snapshot()["steam"]
            self.assertEqual(view["state"], "partial")
            self.assertEqual(next(x for x in view["rows"] if x["name"] == "library")["count"], 2)
            with patch("marvin.steam.module.time") as clock:
                clock.time.return_value = self.now + sync.DAY * 10
                self.assertEqual(snapshot()["steam"]["state"], "stale")
            self.access.configure(set())
            view = snapshot()["steam"]
            self.assertEqual(view["state"], "permission_denied")
            self.assertNotIn("count", str(view))
            dot.configure({"monitoring": False})
            self.assertEqual(snapshot()["steam"], {"state": "disabled"})
