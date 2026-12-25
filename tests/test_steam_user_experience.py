"""Primary Steam scenarios with synthetic accounts and no live HTTP."""

import asyncio
import json
import time
import unittest
from unittest.mock import patch

import test_steam as fixtures
from marvin.core.ipc import SteamRequest
from marvin.steam import sources, sync
from marvin.steam.descriptor import GRANTS, NEWS, WISHLIST


class ExperienceTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SteamTests.asyncSetUp
    apply = fixtures.SteamTests.apply
    call = fixtures.SteamTests.call
    prepare_population = fixtures.SteamTests.prepare_population

    async def test_foreground_price_finishes_while_population_achievements_wait(self):
        jobs = self.prepare_population()
        entered, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def fetch(source, profile, app, key, now, *, before_start=None):
            if before_start:
                await before_start()
            seen.append((source, app))
            if source == "schema":
                entered.set()
                await release.wait()
                return {"game": {"availableGameStats": {"achievements": []}}}
            self.assertEqual(source, "store")
            raw = fixtures.store_item()["620"]
            raw["data"]["steam_appid"] = app
            return {str(app): raw}

        with patch.object(sources, "fetch", side_effect=fetch):
            await jobs.start()
            self.addAsyncCleanup(jobs.stop)
            await self.service.command(SteamRequest(op="steam", action="sync", target="populate"))
            try:
                async with asyncio.timeout(4):
                    await entered.wait()
                    out = await self.service.command(SteamRequest(op="steam", action="sync", target="store", app_id=621, options={"foreground": True}))
                self.assertEqual(out["state"], "succeeded")
                self.assertIn(("store", 621), seen)
                self.assertFalse(release.is_set())
                self.assertIsNotNone(jobs.provider_worker)
            finally:
                release.set()
                await jobs.stop()

    async def test_history_starts_with_newest_checks_and_keeps_real_gaps(self):
        self.now -= 8 * sync.HOUR
        for delta in (0, 7205, 14410, 28000):
            self.apply("store", fixtures.store_item(), 620, delta)
        from marvin.steam.models import utc
        options = {"from": utc(self.now - 1).isoformat(), "to": utc(self.now + 28100).isoformat(),
                   "app_id": 620, "limit": 2, "panel": {}}

        async def page():
            return await self.service.command(SteamRequest(
                op="steam", action="view", target="steam_get_price_history", options=options))

        latest = await page()
        self.assertEqual(latest["data"]["points"][-1]["observed_at"],
                         utc(self.now + 28000).isoformat().replace("+00:00", "Z"))
        options["cursor"] = latest["next_cursor"]
        earlier = await page()
        self.assertIsNone(earlier["next_cursor"])
        self.assertEqual(len(earlier["data"]["points"]), 2)
        self.assertTrue(any(g["to"].startswith(utc(self.now + 28000).isoformat()[:19])
                            for g in latest["data"]["gaps"]))

    async def test_background_achievements_for_visible_owned_game_respect_grants(self):
        self.c = self.service.connection = self.c.model_copy(update={"sealed": "test"})
        self.service.visible_apps = (900, 620)
        self.assertEqual(self.db.run(self.service.due, self.c, "library"), [("schema", 620)])
        self.apply("schema", {"game": {"availableGameStats": {"achievements": [{"name": "a"}]}}}, 620)
        self.assertEqual(self.db.run(self.service.due, self.c, "library"), [("progress", 620)])
        self.access.configure({WISHLIST, NEWS})
        self.assertEqual(self.db.run(self.service.due, self.c, "library"), [])

    async def test_background_refreshes_older_games_without_opening_panel(self):
        games = [dict(appid=800 + n, rtime_last_played=self.now - n) for n in range(6)]
        self.apply("library", {"response": {"game_count": len(games), "games": games}})
        self.apply("wishlist", {"response": {"items": [], "count": 0}})
        for app in [620, 800, 801, 802, 803]:
            self.db.run(sync.record, self.c, "news", app, time.time())
        self.assertIn(("news", 804), self.db.run(self.service.due, self.c, "news"))

    async def test_price_priority_and_region_ttl(self):
        self.apply("wishlist", {"response": {"items": [dict(appid=620), dict(appid=621)]}}, delta=1)
        raw = fixtures.store_item(300000, 50)["620"]
        raw["data"]["steam_appid"] = 621
        self.apply("store", {"621": raw}, 621)
        self.apply("store", fixtures.store_item(507200, 20), 620)
        self.assertEqual(self.db.run(self.service.due, self.c, "store"), [("store", 730)])
        self.db.run(lambda db: db.execute("UPDATE sync SET due=0 WHERE source='store'"))
        self.assertEqual(self.db.run(self.service.due, self.c, "store"), [("store", 621)])
        self.service.visible_apps = (730,)
        self.assertEqual(self.db.run(self.service.due, self.c, "store"), [("store", 730)])

    async def test_unknown_discount_keeps_collectors_running_and_real_sale_first(self):
        self.apply("wishlist", {"response": {"items": [dict(appid=620), dict(appid=621)]}}, delta=1)
        unknown = fixtures.store_item(currency="KZT")
        del unknown["620"]["data"]["price_overview"]["discount_percent"]
        self.apply("store", unknown, 620)
        sale = fixtures.store_item(317000, 50)["620"]
        sale["data"]["steam_appid"] = 621
        self.apply("store", {"621": sale}, 621)
        self.db.run(lambda db: db.execute("UPDATE sync SET due=0"))

        for source, app in (("store", 621), ("wishlist", 0), ("news", 621)):
            with self.subTest(source=source):
                self.assertEqual(self.db.run(self.service.due, self.c, source), [(source, app)])

        saved = self.db.run(lambda db: db.execute("SELECT price FROM metadata WHERE app=620").fetchone()[0])
        self.assertIsNone(json.loads(saved)["discount_pct"])
        panel = await self.service.command(SteamRequest(
            op="steam", action="view", target="steam_list_wishlist", options={"panel": {}}
        ))
        for view in (await self.call("list_wishlist"), panel):
            price = next(row["price"]["value"] for row in view["data"] if row["metadata"]["app_id"] == 620)
            self.assertEqual(price["current"]["currency"], "KZT")
            self.assertIsNone(price["discount_pct"])

    async def test_cached_primary_views_need_no_network_after_connection_reload(self):
        self.apply("store", fixtures.store_item(507200, 20), 620)
        news = {"appnews": {"appid": 620, "count": 1, "newsitems": [fixtures.news_item("12", self.now)]}}
        self.apply("news", news, 620)
        self.apply("news", news, 620, 1)
        self.c = self.service.connection = self.c.model_copy()
        with patch.object(sources, "fetch", side_effect=AssertionError("local read used HTTP")):
            wishes = await self.call("list_wishlist")
            articles = await self.call("list_news")
        self.assertEqual(wishes["data"][0]["price"]["value"]["discount_pct"], 20)
        self.assertEqual(len(articles["data"]), 1)
        self.assertEqual(articles["data"][0]["title"], "Title")
        self.assertEqual(articles["data"][0]["excerpt"], "Text")

    async def test_manual_primary_does_not_accept_secondary_sources(self):
        with patch.object(sources, "fetch") as fetch:
            for target, app in (("news", 620), ("library", 0), ("populate", 0), ("store", 0), ("wishlist", 620)):
                with self.assertRaises(ValueError):
                    await self.service.command(SteamRequest(op="steam", action="sync", target=target, app_id=app, options={"foreground": True}))
            fetch.assert_not_called()

    async def test_panel_read_updates_viewport_priority_without_http(self):
        with patch.object(sources, "fetch", side_effect=AssertionError("local view used HTTP")):
            await self.service.command(SteamRequest(op="steam", action="view", target="steam_list_wishlist", options={"panel": {}, "visible": [621.0, 620]}))
        self.assertEqual(self.service.visible_apps, (621, 620))
        self.assertEqual(self.db.run(self.service.due, self.c, "store"), [("store", 621)])
        for invalid in ([True], [0], ["620"], [620.5], [620] * 25):
            with self.assertRaises(ValueError):
                self.service.set_visible(invalid)

    async def test_cancelled_foreground_releases_request_ownership(self):
        entered = asyncio.Event()
        async def fetch(*args, **kwargs):
            entered.set()
            await asyncio.Event().wait()
        with patch.object(sources, "fetch", side_effect=fetch):
            task = asyncio.create_task(self.service.command(SteamRequest(op="steam", action="sync", target="store", app_id=620, options={"foreground": True})))
            await entered.wait()
            lock = self.service.pending_requests[(self.c.generation, "store", 620)]
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(self.service.requests)
        self.assertFalse(lock.locked())
        self.assertIsNone(self.db.run(sync.status, self.c, "store", 620))

    async def test_foreground_timeout_leaves_margin_for_server_ipc_reply(self):
        timeout = asyncio.timeout

        def deadline(seconds):
            self.assertLess(seconds, 10, "Runtime IPC handler stops waiting at 10s")
            return timeout(0.02)

        async def fetch(*args, **kwargs):
            await asyncio.Event().wait()

        with (
            patch("marvin.steam.module.asyncio.timeout", side_effect=deadline),
            patch.object(sources, "fetch", side_effect=fetch),
        ):
            out = await self.service.command(SteamRequest(
                op="steam", action="sync", target="store", app_id=620,
                options={"foreground": True},
            ))
        self.assertEqual(out["state"], "timeout")
        self.assertFalse(self.service.requests)
        self.assertFalse(self.service.pending_requests[(self.c.generation, "store", 620)].locked())

    async def test_background_store_wishlist_and_news_are_scheduled(self):
        self.db.run(lambda db: db.execute("UPDATE sync SET due=0"))
        ready = self.db.run(self.service.due, self.c)
        self.assertIn(("wishlist", 0), ready)
        self.assertIn(("store", 620), ready)
        self.assertIn(("news", 620), ready)

    async def test_selected_price_does_not_need_provider_lane(self):
        with patch.object(sources, "fetch", return_value=fixtures.store_item()) as fetch:
            out = await self.service.command(SteamRequest(
                op="steam", action="sync", target="store", app_id=620,
                options={"foreground": True},
            ))
        self.assertEqual(out["state"], "succeeded")
        self.assertEqual(fetch.call_count, 1)
        self.assertIsNotNone((await self.call("get_game", {"game_key": "steam:620", "include_price": True}))["data"]["price"]["value"])

    async def test_background_requires_current_source_grant(self):
        self.db.run(lambda db: db.execute("UPDATE sync SET due=0"))
        self.access.configure(set(GRANTS) - {WISHLIST, NEWS})
        self.assertFalse(any(s in {"store", "wishlist", "news"} for s, _ in self.db.run(self.service.due, self.c)))

    async def test_background_price_rechecks_grant_before_commit(self):
        async def revoke(*args, **kwargs):
            self.access.configure(set(GRANTS) - {WISHLIST})
            return fixtures.store_item()
        with patch.object(sources, "fetch", side_effect=revoke):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.service.request(self.c, "store", 620, background=True)
        self.assertIsNone(self.db.run(sync.status, self.c, "store", 620))

    async def test_price_freshness_is_panel_only_and_preserves_success_stamp(self):
        self.apply("store", fixtures.store_item(), 620)
        observed = self.db.run(sync.status, self.c, "store", 620)["observed"]
        self.db.run(lambda db: db.execute("UPDATE sync SET due=0 WHERE source='store'"))
        out = await self.service.command(SteamRequest(op="steam", action="view", target="steam_list_wishlist", options={"panel": {}}))
        status = out["panel"]["prices"]["steam:620"]
        self.assertEqual(status["state"], "stale")
        self.assertIsNotNone(status["observed_at"])
        self.db.run(sync.record, self.c, "store", 620, time.time(), sources.Unavailable("offline", "transport_error"))
        out = await self.service.command(SteamRequest(op="steam", action="view", target="steam_list_wishlist", options={"panel": {}}))
        self.assertEqual(out["panel"]["prices"]["steam:620"]["state"], "offline")
        self.assertEqual(self.db.run(sync.status, self.c, "store", 620)["observed"], observed)
        self.assertIsNotNone(out["data"][0]["price"]["value"])
        self.assertNotIn("panel", await self.call("list_wishlist"))

    async def test_source_collectors_have_one_outbox_delivery_owner(self):
        with (
            patch.object(self.service, "due", return_value=[]),
            patch.object(self.service, "drain") as drain,
            patch("marvin.steam.module.asyncio.sleep", side_effect=asyncio.CancelledError),
        ):
            await asyncio.gather(
                *(self.service.collect(source) for source in ("wishlist", "store", "news", "library", "fx")),
                return_exceptions=True,
            )
        drain.assert_called_once_with(self.c)

    async def test_slow_news_does_not_hold_price_collector(self):
        entered, release, price = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def fetch(source, *args, **kwargs):
            if source == "news":
                entered.set()
                await release.wait()
                return {"appnews": {"appid": 620, "newsitems": []}}
            if source == "store":
                price.set()
                return fixtures.store_item()
            raise AssertionError(source)
        with patch.object(sources, "fetch", side_effect=fetch):
            news = asyncio.create_task(self.service.collect("news"))
            store = asyncio.create_task(self.service.collect("store"))
            try:
                async with asyncio.timeout(3):
                    await entered.wait()
                    await price.wait()
                self.assertFalse(release.is_set())
            finally:
                news.cancel()
                store.cancel()
                await asyncio.gather(news, store, return_exceptions=True)


class SteamOpeningTests(unittest.TestCase):
    def test_only_valid_appid_can_open_client(self):
        from marvin.ui.steam import SteamPanel
        with patch("marvin.ui.steam.QDesktopServices.openUrl", return_value=True) as open_url:
            self.assertTrue(SteamPanel.openGame(None, "620", False))
            self.assertEqual(open_url.call_args.args[0].toString(), "steam://store/620")
            self.assertTrue(SteamPanel.openGame(None, "620", True))
            self.assertEqual(open_url.call_args.args[0].toString(), "https://store.steampowered.com/app/620/")
            open_url.reset_mock()
            for invalid in ("0", "-1", "01", "4294967296", "620/../run", "620?x=y", "steam://run/620", "６２０", "620\n", "", "620 & calc"):
                self.assertFalse(SteamPanel.openGame(None, invalid, False), invalid)
            open_url.assert_not_called()

    def test_rejected_os_handoff_is_reported(self):
        from marvin.ui.steam import SteamPanel
        with patch("marvin.ui.steam.QDesktopServices.openUrl", return_value=False):
            self.assertFalse(SteamPanel.openGame(None, "620", False))
