"""Wall-clock production scheduler + HTTP setup + SQLite; synthetic replies only."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import json
from pathlib import Path
import statistics
import sys
import time
import unittest
from unittest.mock import patch

import httpx
from test_steam import SteamTests, store_item
from marvin.core.jobs import ProviderDeferred
from marvin.steam import sources, sync
from marvin.steam.populate import Population
from marvin.steam.profile import Connection

class Fixture(unittest.TestCase):
    apply = SteamTests.apply
    def addAsyncCleanup(self, *args):
        pass

async def main():
    case = Fixture()
    await SteamTests.asyncSetUp(case)
    service = case.service
    from types import SimpleNamespace
    service.jobs = SimpleNamespace(wake=asyncio.Event(), cancel_provider=lambda *a, **kw: None)
    c = case.c.model_copy(update={'sealed':'synthetic', 'profile':case.c.profile.model_copy(update={'activity':False,'news':False})})
    case.c = c
    service.connection = c
    apps = list(range(10000, 10012))
    service.visible_apps = (apps[-1], apps[-2])
    counts = Counter()
    starts = []
    initial = time.perf_counter()
    active = Counter()
    maximum = Counter()
    lag = []
    running = True
    async def heartbeat():
        while running:
            before = time.perf_counter()
            await asyncio.sleep(.01)
            lag.append(max(0, time.perf_counter()-before-.01))
    @asynccontextmanager
    async def stream(client, method, url, *, params, headers):
        source = next((k for k,v in sources.API.items() if url.endswith(v)), 'store')
        host = sync.HOST.get(source, 'web')
        app = params.get('appid', params.get('appids', 0))
        counts[source] += 1
        starts.append({'source':source,'app':app,'at':time.perf_counter()-initial})
        active[host] += 1
        maximum[host] = max(maximum[host], active[host])
        try:
            await asyncio.sleep(.025)
            if source == 'library':
                raw = {'response':{'game_count':len(apps), 'games':[{'appid':a,'name':f'Synthetic {a}','playtime_forever':0} for a in apps]}}
            elif source == 'wishlist':
                raw = {'response':{'items':[{'appid':a} for a in apps[-3:]]}}
            elif source == 'store':
                raw = store_item()['620']
                raw['data']['steam_appid'] = app
                raw = {str(app):raw}
            elif source == 'schema':
                raw = {'game':{'availableGameStats':{'achievements':[{'name':'A'}]}}}
            else:
                raw = {'playerstats':{'success':True,'steamID':c.profile.steam_id,'achievements':[{'apiname':'A','achieved':0}]}}
            yield httpx.Response(200, json=raw)
        finally:
            active[host] -= 1
    # Remove only fixture membership and freshness, never any user storage.
    case.db.run(lambda db: [db.execute(f'DELETE FROM {t}') for t in ('membership','sync')])
    beat = asyncio.create_task(heartbeat())
    rows = []
    try:
        with patch.object(httpx.AsyncClient, 'stream', stream), patch.object(Connection, 'secret', return_value='synthetic'):
            for scenario in ('cold','warm'):
                counts.clear(); starts.clear(); lag.clear()
                initial = time.perf_counter(); cpu = time.process_time()
                batch = Population(scenario)
                while True:
                    try:
                        report = await batch.run(service, c)
                        break
                    except ProviderDeferred:
                        await asyncio.sleep(.11)
                rows.append({'scenario':scenario,'games':len(apps),'seconds':time.perf_counter()-initial,
                    'cpu_seconds':time.process_time()-cpu,'requests':dict(counts),'max_active':dict(maximum),
                    'first_start':{s:next((x['at'] for x in starts if x['source']==s),None) for s in ('library','wishlist','store','schema','progress')},
                    'first_apps':{s:[x['app'] for x in starts if x['source']==s][:3] for s in ('store','schema')},
                    'heartbeat_lag_p95':sorted(lag)[int((len(lag)-1)*.95)] if lag else 0,
                    'heartbeat_lag_max':max(lag,default=0),'report':report})
        result = {'mode':'real wall clock and production pacing; real client setup/SQLite; HTTP stream replaced; 25ms fixture response', 'rows':rows}
        Path(sys.argv[1]).write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(result))
    finally:
        running = False
        await beat
        await service.stop()
        case.doCleanups()
asyncio.run(main())
