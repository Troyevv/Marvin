"""Performance/data regressions: synthetic transport, account and local libraries only."""
import asyncio
from contextlib import asynccontextmanager
import json
import ssl
import time
import unittest
from unittest.mock import patch

import httpx
import test_steam as fixtures
from marvin.steam import activity, sources, sync


class PerformanceDataTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SteamTests.asyncSetUp
    apply = fixtures.SteamTests.apply
    call = fixtures.SteamTests.call

    async def test_tls_trust_is_prepared_once_without_sharing_cookies_or_keys(self):
        clients = []
        factory = httpx.AsyncClient
        context_factory = ssl.create_default_context
        @asynccontextmanager
        async def stream(client, *args, **kwargs):
            clients.append(client)
            self.assertFalse(client.cookies)
            client.cookies.set('synthetic', 'private')
            self.assertNotIn('x-webapi-key', client.headers)
            yield httpx.Response(200, json={})
        # Clear only the optimization under test; no test order dependency.
        if hasattr(sources, 'tls_context'):
            sources.tls_context.cache_clear()
        with patch.object(ssl, 'create_default_context', wraps=context_factory) as prepare, patch.object(factory, 'stream', stream):
            for _ in range(3):
                await sources.fetch('store', self.c.profile, 620, None, time.time())
        self.assertEqual(len({id(c) for c in clients}), 3)
        self.assertTrue(all(c.is_closed for c in clients))
        self.assertEqual(prepare.call_count, 1, 'repeated certificate/trust initialization')

    async def test_partial_progress_preserves_confirmed_items_and_unknown_total(self):
        self.apply('schema', {'game': {'availableGameStats': {'achievements': [{'name':'A'}, {'name':'B'}]}}}, 620)
        payload = {'playerstats': {'success':True, 'steamID':self.c.profile.steam_id,
                                  'achievements':[{'apiname':'A','achieved':1,'unlocktime':self.now}]}}
        with patch.object(sources, 'fetch', return_value=payload):
            with self.assertRaisesRegex(ValueError, 'source_unavailable'):
                await self.service.request(self.c, 'progress', 620, manual=True)
        card = await self.call('get_game', {'game_key':'steam:620', 'include_achievements':True})
        page = card['data']['achievements']
        items = {i['id']: i for i in page['items']}
        self.assertTrue(items['A']['unlocked']['value'])
        self.assertIsNone(items['B']['unlocked']['value'])
        self.assertIsNone(page['unlocked']['value'], 'partial count is not a complete total')
        self.assertEqual(card['sources'][-1]['reason'], 'partial_progress')
        self.assertEqual(self.db.run(sync.status, self.c, 'progress', 620)['failures'], 1)

    async def test_new_achievement_does_not_become_zero_against_old_empty_schema(self):
        self.apply('schema', {'game': {'availableGameStats': {'achievements': []}}}, 620)
        self.apply('progress', {'playerstats': {'success':True, 'steamID':self.c.profile.steam_id,
                   'achievements':[{'apiname':'NEW','achieved':1}]}}, 620)
        card = await self.call('get_game', {'game_key':'steam:620', 'include_achievements':True})
        page = card['data']['achievements']
        self.assertIsNone(page['total']['value'])
        self.assertIsNone(page['unlocked']['value'])
        self.assertTrue(page['items'][0]['unlocked']['value'])
        self.assertEqual(card['sources'][-1]['reason'], 'partial_progress')

    async def test_scan_maps_unavailable_library_without_reading_live_processes(self):
        with patch.object(activity, 'active_account', return_value=self.c.profile.steam_id), patch.object(activity, 'installations', side_effect=FileNotFoundError('synthetic-private-path')), patch.object(activity.psutil, 'process_iter') as processes:
            with self.assertRaisesRegex(ValueError, '^library_unavailable$'):
                activity.scan(self.c.profile)
            processes.assert_not_called()

    async def test_session_failures_explain_the_actual_blocker(self):
        for reason in ('account_unconfirmed', 'account_changed', 'invalid_library', 'library_unavailable', 'partial_manifest', 'clock_changed'):
            with self.subTest(reason=reason), patch.object(activity, 'scan', side_effect=ValueError(reason)), patch('marvin.steam.module.asyncio.sleep', side_effect=StopAsyncIteration):
                with self.assertRaises(StopAsyncIteration):
                    await self.service.observe()
                row = self.db.run(sync.status, self.c, 'activity')
                self.assertEqual(row['reason'], reason)
                self.assertEqual(row['state'], 'unverified')

    async def test_session_unexpected_failure_does_not_blame_steam_account(self):
        with patch.object(activity, 'scan', side_effect=RuntimeError('synthetic-private-path')), patch('marvin.steam.module.asyncio.sleep', side_effect=StopAsyncIteration):
            with self.assertRaises(StopAsyncIteration):
                await self.service.observe()
        row = self.db.run(sync.status, self.c, 'activity')
        self.assertEqual(row['reason'], 'observation_failed')
        self.assertNotIn('private', row['reason'])

    async def test_partial_progress_for_other_account_is_never_saved(self):
        self.apply('schema', {'game': {'availableGameStats': {'achievements': [{'name':'A'}]}}}, 620)
        payload = {'playerstats': {'success':True, 'steamID':'76561198000000002',
                                  'achievements':[{'apiname':'B','achieved':1}]}}
        with patch.object(sources, 'fetch', return_value=payload):
            with self.assertRaises(ValueError):
                await self.service.request(self.c, 'progress', 620, manual=True)
        self.assertIsNone(self.db.db.execute("SELECT body FROM achievement WHERE source='progress'").fetchone())
        self.assertEqual(self.db.run(sync.status, self.c, 'progress', 620)['reason'], 'account_mismatch')
