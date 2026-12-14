"""Synthetic Steam responses. No Steam account, key or live HTTP required."""

import base64
import json
import os
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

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
        def change(*args):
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
