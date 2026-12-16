"""Regression guarantees for the independent Steam audit, synthetic profiles only."""
import asyncio
from contextlib import contextmanager, asynccontextmanager
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
import test_steam as fixtures
from test_steam import store_item
from marvin.steam import sources, sync
from marvin.core.storage import Store


class StabilizationTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SteamTests.asyncSetUp
    apply = fixtures.SteamTests.apply

    async def test_cancel_closes_actual_transport_before_reusing_slot(self):
        active = set()
        started = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        class Response:
            status_code = 200
            headers = {}
            def iter_bytes(response, size):
                with lock:
                    active.add(threading.get_ident())
                    if len(active) == 2:
                        started.set()
                try:
                    release.wait(3)
                    yield b'{}'
                finally:
                    with lock:
                        active.discard(threading.get_ident())
            async def aiter_bytes(response, size):
                ident = id(asyncio.current_task())
                active.add(ident)
                if len(active) == 2:
                    started.set()
                try:
                    while not release.is_set():
                        await asyncio.sleep(.005)
                    yield b'{}'
                finally:
                    active.discard(ident)
        @contextmanager
        def stream(*args, **kwargs):
            yield Response()
        @asynccontextmanager
        async def astream(*args, **kwargs):
            yield Response()
        # Both sides use their production HTTP path; only transport I/O is replaced.
        with patch.object(httpx, 'stream', stream), patch.object(httpx.AsyncClient, 'stream', astream), patch.object(sync, 'INTERVAL', 0):
            tasks = [asyncio.create_task(self.service.request(self.c, 'store', a, True)) for a in (620,730)]
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self.assertEqual(len(active), 0, 'cancel returned with unaccounted transport operations')
            finally:
                release.set()
                await asyncio.gather(*tasks, return_exceptions=True)
                await asyncio.sleep(.02)

    async def test_resource_404_does_not_pause_healthy_game(self):
        @contextmanager
        def stream(*args, **kwargs):
            yield httpx.Response(404, content=b'')
        @asynccontextmanager
        async def astream(*args, **kwargs):
            yield httpx.Response(404, content=b'')
        with patch.object(httpx, 'stream', stream), patch.object(httpx.AsyncClient, 'stream', astream), patch.object(sync, 'INTERVAL', 0):
            with self.assertRaisesRegex(ValueError, 'source_unavailable'):
                await self.service.request(self.c, 'news', 620, True)
        due = self.db.run(lambda db: db.execute("SELECT due FROM budget WHERE host='web'").fetchone()[0])
        self.assertLessEqual(due, time.time())
        row = self.db.run(sync.status, self.c, 'news', 620)
        self.assertEqual(row['state'], 'unverified')
        pace = sync.Pace('web')
        pace.factor = .25
        pace.observe(.01, sources.Unavailable('unverified', 'resource_unavailable', scope='resource'))
        self.assertEqual(pace.factor, .25)

    async def test_retention_is_indexed_and_not_per_snapshot(self):
        plan = self.db.run(lambda db: list(db.execute('EXPLAIN QUERY PLAN DELETE FROM prices WHERE last_seen<?', (0,))))
        self.assertTrue(any('INDEX' in str(tuple(r)) for r in plan), [tuple(r) for r in plan])
        statements = []
        self.db.db.set_trace_callback(statements.append)
        try:
            self.apply('store', store_item(), 620)
            self.apply('store', store_item(500000), 620, 1)
        finally:
            self.db.db.set_trace_callback(None)
        self.assertFalse(any('DELETE FROM prices WHERE last_seen' in s for s in statements), statements)

    async def test_focus_returns_authoritative_order_for_loaded_rows(self):
        # A genre changes during population. The old visible row is rejected; offscreen survives.
        for app in (620,730):
            data = store_item()['620']
            data['data']['steam_appid'] = app
            self.apply('store', {str(app):data}, app)
        data = store_item()['620']
        data['data']['genres'] = [{'id':'2','description':'Other'}]
        self.apply('store', {'620':data},620,1)
        from marvin.core.ipc import SteamRequest
        response = await self.service.command(SteamRequest(op='steam',action='view',target='steam_list_library',options={
            'genre':1,'panel':{'focus':[620], 'shown':[620,730]}}))
        self.assertEqual(response['data'], [])
        self.assertEqual(response['panel']['total'], 1)
        self.assertEqual(response['panel'].get('order'), [730])


    async def test_404_then_healthy_game_still_updates(self):
        factory = httpx.AsyncClient

        def response(request):
            if request.url.params.get('appid') == '620':
                return httpx.Response(404)
            return httpx.Response(200, json={'appnews':{'appid':730,'count':0,'newsitems':[]}})

        transport = httpx.MockTransport(response)
        with patch.object(httpx, 'AsyncClient', side_effect=lambda **kw: factory(transport=transport, **kw)), patch.object(sync, 'INTERVAL', 0):
            with self.assertRaisesRegex(ValueError, 'source_unavailable'):
                await self.service.request(self.c, 'news', 620, True)
            await self.service.request(self.c, 'news', 730, True)
        self.assertEqual(self.db.run(sync.status, self.c, 'news', 730)['state'], 'fresh')

    async def test_daily_budget_is_not_bypassed_for_large_library(self):
        # Production reservation, unchanged quota, no clock monkeypatch or HTTP.
        now = int(time.time() // sync.DAY) * sync.DAY + 1
        for index in range(3000):
            self.assertIsNone(self.db.run(sync.reserve, 'schema', now + index))
        due = self.db.run(sync.reserve, 'progress', now + 3000)
        self.assertEqual(due, (int(now // sync.DAY) + 1) * sync.DAY)
        self.assertEqual(self.db.db.execute("SELECT count FROM budget WHERE host='web'").fetchone()[0], 3000)
        self.assertIsNone(self.db.run(sync.reserve, 'store', now + 3000))

    async def test_currency_minor_units_free_and_unknown_price(self):
        for country, currency, expected_minor, scale in (
            ('KZ','KZT',120000,2),('DE','EUR',120000,2),
            ('US','USD',120000,2),('JP','JPY',1200,0),
        ):
            _, offer = sources.store_item(store_item(120000, 20, currency), 620, country)
            self.assertEqual((offer['current'].minor,offer['current'].scale), (expected_minor,scale))
        free = store_item()
        free['620']['data'].update(is_free=True)
        meta, offer = sources.store_item(free, 620, 'KZ')
        self.assertEqual(meta['availability'], 'free')
        self.assertIsNone(offer)
        unknown = store_item()
        unknown['620']['data'].pop('price_overview')
        meta, offer = sources.store_item(unknown, 620, 'KZ')
        self.assertEqual(meta['availability'], 'released_unknown_price')
        self.assertIsNone(offer)
        with self.assertRaises(sources.Unavailable):
            sources.store_item({'620':{'success':False}}, 620, 'KZ')
        from pydantic import ValidationError
        from marvin.steam.profile import Profile
        with self.assertRaises(ValidationError):
            Profile.model_validate(self.c.profile.model_dump() | {'country':'RU'})

    async def test_http_status_scope_and_retry_after(self):
        # Real HTTPX response handling; synthetic transport, no DNS/sockets.
        factory = httpx.AsyncClient
        for status, source, expected, scope in (
            (404, 'news', 'unverified', 'resource'),
            (400, 'wishlist', 'unverified', 'source'),
            (401, 'schema', 'invalid_credentials', 'account'),
            (403, 'wishlist', 'privacy_limited', 'source'),
            (429, 'news', 'rate_limited', 'host'),
            (503, 'news', 'offline', 'host'),
        ):
            with self.subTest(status=status, source=source):
                transport = httpx.MockTransport(lambda request: httpx.Response(status, headers={'Retry-After':'120'}))
                with patch.object(httpx, 'AsyncClient', side_effect=lambda **kw: factory(transport=transport, **kw)):
                    with self.assertRaises(sources.Unavailable) as caught:
                        await sources.fetch(source, self.c.profile, 620 if source != 'wishlist' else 0, 'synthetic-key', time.time())
                error = caught.exception
                self.assertEqual((error.state, error.scope), (expected, scope))
                if scope == 'host':
                    self.assertGreater(error.retry, time.time() + 110)

    async def test_actual_httpx_stream_is_closed_on_cancel_and_stop(self):
        active = set()
        started = asyncio.Event()
        factory = httpx.AsyncClient

        class Body(httpx.AsyncByteStream):
            async def __aiter__(body):
                active.add(body)
                if len(active) == 2:
                    started.set()
                await asyncio.Event().wait()
                yield b'{}'

            async def aclose(body):
                active.discard(body)

        transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Body()))
        with patch.object(httpx, 'AsyncClient', side_effect=lambda **kw: factory(transport=transport, **kw)), patch.object(sync, 'INTERVAL', 0):
            tasks = [asyncio.create_task(self.service.request(self.c, 'store', app, True)) for app in (620, 730)]
            await asyncio.wait_for(started.wait(), 3)
            await self.service.stop()
            self.assertFalse(active)
            self.assertFalse(self.service.requests)
            self.assertTrue(all(task.cancelled() for task in tasks))
            self.assertIsNone(self.db.run(sync.status, self.c, 'store', 620))

    async def test_stop_joins_inflight_sqlite_transaction_and_rolls_back_stale_result(self):
        from unittest.mock import AsyncMock
        started, release = threading.Event(), threading.Event()
        original = sync.apply

        def paused(*args):
            started.set()
            if not release.wait(3):
                raise AssertionError('transaction not released')
            return original(*args)

        with patch.object(sources, 'fetch', new_callable=AsyncMock, return_value=store_item()), patch.object(sync, 'apply', paused), patch.object(sync, 'INTERVAL', 0):
            task = asyncio.create_task(self.service.request(self.c, 'store', 620, True))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                stop = asyncio.create_task(self.service.stop())
                await asyncio.sleep(.02)
                self.assertFalse(stop.done(), 'Stop returned before its SQLite worker')
                release.set()
                await asyncio.wait_for(stop, 2)
                await asyncio.gather(task, return_exceptions=True)
                self.assertIsNone(self.db.run(sync.status, self.c, 'store', 620))
                self.assertFalse(self.service.requests)
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)

    async def test_cancel_waiting_for_slot_never_starts_http(self):
        from unittest.mock import AsyncMock
        gate = self.service.network['store']
        await gate.acquire()
        await gate.acquire()
        with patch.object(sources, 'fetch', new_callable=AsyncMock) as fetch:
            task = asyncio.create_task(self.service.request(self.c, 'store', 620, True))
            await asyncio.sleep(.02)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            fetch.assert_not_called()
        gate.release()
        gate.release()
        self.assertFalse(self.service.requests)

    async def test_retention_daily_and_migration_preserve_history(self):
        from marvin.steam.descriptor import SCHEMA
        from contextlib import closing
        root = self.root / 'migration'
        root.mkdir()
        old = {'steam': (SCHEMA[0], SCHEMA[1][:1])}
        with closing(Store(root, 'steam', schemas=old)) as store:
            store.run(lambda db: db.executemany(
                'INSERT INTO prices VALUES (?,?,?,?,?,?,?,?,?)',
                [('test', 620, 'KZ', 'KZT', at, at, '{}', None, '[]') for at in (1, time.time())]))
        with closing(Store(root, 'steam', schemas={'steam':SCHEMA})) as store:
            self.assertEqual(store.db.execute('PRAGMA user_version').fetchone()[0], 2)
            self.assertEqual(store.db.execute('SELECT count(*) FROM prices').fetchone()[0], 2)
            statements = []
            store.db.set_trace_callback(statements.append)
            now = time.time()
            store.run(sync.maintain, now)
            store.run(sync.maintain, now + 1)
            self.assertEqual(store.db.execute('SELECT count(*) FROM prices').fetchone()[0], 1)
            self.assertEqual(sum('DELETE FROM prices WHERE last_seen' in s for s in statements), 1)
            self.assertTrue(list((root/'backups').rglob('steam.sqlite')))
            store.run(sync.maintain, now + sync.DAY)
            self.assertEqual(sum('DELETE FROM prices WHERE last_seen' in s for s in statements), 2)
        with self.assertRaisesRegex(ValueError, 'Несовместимая схема'):
            Store(root, 'steam', schemas=old)

    async def test_focus_remaining_rows_offer_next_page(self):
        from marvin.core.ipc import SteamRequest
        result = await self.service.command(SteamRequest(op='steam', action='view', target='steam_list_library', options={
            'limit':1, 'panel':{'focus':[620], 'shown':[620]}}))
        self.assertEqual(result['panel']['order'], [620])
        self.assertTrue(result['panel']['has_more'])
        self.assertEqual(result['panel']['total'], 2)
        more = await self.service.command(SteamRequest(op='steam', action='view', target='steam_list_library', options={
            'limit':1, 'panel':{'shown':[620]}}))
        self.assertEqual([g['metadata']['app_id'] for g in more['data']], [730])


class QmlRefreshTests(unittest.TestCase):
    def test_real_accept_removes_filtered_row_keeps_offscreen_and_order(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtQml import QJSEngine
        self.app = QApplication.instance() or QApplication([])
        engine = QJSEngine()
        qml = (Path(__file__).parents[1]/'src/marvin/ui/qml/SteamPage.qml').read_text(encoding='utf-8')
        start = qml.index('    function accept(key, result, request) {')
        end = qml.index('\n    Connections {', start)
        code = '''var dataSet={library:{data:[620].concat(Array.from({length:20},(_,i)=>730+i)).map(id=>({metadata:{game_key:'steam:'+id,app_id:id}})),next_cursor:'old',panel:{counts:{},artwork:{}}}};
        var loadingGames=true, detail='', body={item:null},tab=1;
        function put(key,value){ dataSet[key]=value; }
        ''' + qml[start:end] + '''
        accept('library',{data:[],next_cursor:null,panel:{refresh:true,total:20,order:Array.from({length:20},(_,i)=>730+i),has_more:false}}, {append:false});
        JSON.stringify({ids:dataSet.library.data.map(g=>g.metadata.app_id),cursor:dataSet.library.next_cursor});'''
        result = engine.evaluate(code)
        self.assertFalse(result.isError(), result.toString())
        value = json.loads(result.toString())
        self.assertEqual(value['ids'], list(range(730, 750)))
        self.assertIsNone(value['cursor'])


class CaptureTests(unittest.TestCase):
    def test_failed_capture_releases_profile(self):
        import steam_capture

        def fail(folder, theme, case):
            asyncio.run(case.asyncSetUp())
            self.assertTrue(case.root.exists())
            raise AssertionError("capture failed")

        with patch.object(steam_capture, "capture_pages", side_effect=fail) as pages:
            with self.assertRaisesRegex(AssertionError, "capture failed"):
                steam_capture.capture(None, "marvin")
        case = pages.call_args.args[2]
        self.assertFalse(case.root.exists())
        self.assertIsNone(case.service.connection)

    def test_refresh_during_frame_wait_also_drains_price_request(self):
        import steam_capture

        panel = SimpleNamespace(pending={})
        requests = iter(["steam-panel-wishes", "steam-panel-history", None])

        def pump(ms):
            if ms == 170:
                return
            panel.pending.clear()
            if key := next(requests, None):
                panel.pending[key] = None

        with patch.object(steam_capture, "wait", pump):
            steam_capture.settle(panel)
        self.assertFalse(panel.pending)
        self.assertEqual(list(requests), [])

    def test_stuck_refresh_fails_within_original_budget(self):
        import steam_capture

        panel = SimpleNamespace(pending={})
        elapsed = 0

        def pump(ms):
            nonlocal elapsed
            elapsed += ms
            if elapsed >= 270:
                panel.pending["steam-panel-wishes"] = None
            self.assertLessEqual(elapsed, 170 + 3000 + 100)

        with patch.object(steam_capture, "wait", pump), patch.object(steam_capture, "time") as clock:
            clock.monotonic.side_effect = lambda: elapsed / 1000
            with self.assertRaisesRegex(AssertionError, "steam-panel-wishes"):
                steam_capture.settle(panel)
        self.assertGreaterEqual(elapsed, 170 + 3000)
