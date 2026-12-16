"""Wall-clock SQLite/projection benchmark. NO HTTP or accelerated clocks.
Run only through checks/run_isolated.py; paths and revision label are arguments.
"""
import asyncio
from collections import Counter
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import statistics
import sys
import time
import unittest

from test_steam import SteamTests, store_item
from marvin.core.ipc import SteamRequest
from marvin.steam import sync
from marvin.steam.populate import pending


def percentile(values, p):
    return sorted(values)[min(len(values)-1, int((len(values)-1)*p))] if values else 0


def peak_rss():
    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
            'PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage',
            'QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
    data = Counters()
    data.cb = ctypes.sizeof(data)
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    info = ctypes.windll.psapi.GetProcessMemoryInfo
    info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    info.restype = wintypes.BOOL
    if not info(process(), ctypes.byref(data), data.cb):
        raise ctypes.WinError()
    return data.PeakWorkingSetSize


class Fixture(unittest.TestCase):
    apply = SteamTests.apply

    def addAsyncCleanup(self, fn, *args):
        self.async_cleanup = (fn, args)


async def sample(size):
    case = Fixture()
    await SteamTests.asyncSetUp(case)
    original = case.db.run
    sql = Counter()
    lock_wait = []
    db_seconds = []
    lag = []
    alive = True

    def timed(fn, *args):
        before = time.perf_counter()
        with case.db.lock:
            acquired = time.perf_counter()
            try:
                return original(fn, *args)
            finally:
                lock_wait.append(acquired-before)
                db_seconds.append(time.perf_counter()-acquired)

    def trace(statement):
        sql[statement.split(None, 1)[0].upper()] += 1
        if statement.startswith('DELETE FROM prices WHERE last_seen'):
            sql['retention_delete'] += 1

    async def heartbeat():
        while alive:
            before = time.perf_counter()
            await asyncio.sleep(.01)
            lag.append(max(0, time.perf_counter()-before-.01))

    case.db.run = timed
    case.db.db.set_trace_callback(trace)
    beat = asyncio.create_task(heartbeat())
    apps = list(range(10000, 10000+size))
    result = {'games':size, 'mode':'real wall clock; synthetic snapshots; HTTP=0'}
    try:
        games = [dict(appid=a, name=f'Synthetic {a}', playtime_forever=0) for a in apps]
        await asyncio.to_thread(case.apply, 'library', {'response':{'game_count':size,'games':games}})
        await asyncio.to_thread(case.apply, 'wishlist', {'response':{'items':[dict(appid=a) for a in apps]}})
        for scenario in ('cold','warm','partial_error'):
            sql.clear(); lock_wait.clear(); db_seconds.clear(); lag.clear()
            before = time.perf_counter(); cpu = time.process_time()
            first = None
            snapshots = errors = 0
            if scenario != 'warm':
                for i, app in enumerate(apps):
                    if scenario == 'partial_error' and i % 10 == 0:
                        from marvin.steam.sources import Unavailable
                        await asyncio.to_thread(case.db.run, sync.record, case.c, 'store', app, time.time(), Unavailable('unverified','resource_unavailable'))
                        errors += 1
                    else:
                        body = store_item()['620']
                        body['data']['steam_appid'] = app
                        await asyncio.to_thread(case.apply, 'store', {str(app):body}, app, 2 if scenario == 'partial_error' else 0)
                        snapshots += 1
                    if first is None:
                        first = time.perf_counter()-before
            cold_time = time.perf_counter()-before
            timings = []
            for _ in range(15):
                t = time.perf_counter()
                reply = await case.service.command(SteamRequest(op='steam', action='view', target='steam_list_library', options={'limit':18,'panel':{}}))
                assert len(reply['data']) == 18
                timings.append(time.perf_counter()-t)
            due = await asyncio.to_thread(case.db.run, lambda db: len(pending(db, case.c)[1]))
            result[scenario] = dict(snapshot_seconds=cold_time, first_snapshot_seconds=first,
                snapshots=snapshots, synthetic_errors=errors, http_requests=0, eligible_store=due,
                projection_p50=statistics.median(timings),projection_p95=percentile(timings,.95),
                cpu_seconds=time.process_time()-cpu, sql=dict(sql),sql_seconds=sum(db_seconds),
                lock_wait_p95=percentile(lock_wait,.95),heartbeat_lag_p95=percentile(lag,.95),
                heartbeat_lag_max=max(lag,default=0),peak_rss_bytes=peak_rss())
        # Isolate retention complexity with 30 observations/game. Real Price JSON is
        # copied from the verified seed; no fake clock and no user database.
        def retention_probe(db):
            for day in range(1,30):
                db.execute('INSERT INTO prices SELECT scope,app,country,currency,at-?,last_seen,body,episode,checks FROM prices WHERE at=?', (day*sync.DAY, case.now))
            steps = 0
            def progress():
                nonlocal steps
                steps += 1
                return 0
            db.set_progress_handler(progress, 1)
            start = time.perf_counter()
            db.execute('DELETE FROM prices WHERE last_seen<?', (0,))
            seconds = time.perf_counter()-start
            db.set_progress_handler(None, 0)
            return {'observations':db.execute('SELECT count(*) FROM prices').fetchone()[0], 'vm_steps':steps,'seconds':seconds,
                    'plan':[tuple(r) for r in db.execute('EXPLAIN QUERY PLAN DELETE FROM prices WHERE last_seen<?',(0,))]}
        result['retention_probe'] = await asyncio.to_thread(case.db.run, retention_probe)
        return result
    finally:
        alive = False
        await beat
        case.db.db.set_trace_callback(None)
        await case.service.stop()
        case.doCleanups()


async def main():
    rows = []
    for size in (100,500,1000,2000):
        row = await sample(size)
        rows.append(row)
        print(json.dumps(row), flush=True)
    Path(sys.argv[1]).write_text(json.dumps({'label':sys.argv[2], 'results':rows}, indent=2), encoding='utf-8')

asyncio.run(main())
