"""Measured local HTTP-client preparation with synthetic transport, no network."""
import asyncio
import json
from pathlib import Path
import statistics
import sys
import time
from contextlib import asynccontextmanager
from unittest.mock import patch
import httpx
from marvin.steam import sources
from marvin.steam.profile import Profile

async def main():
    factory = httpx.AsyncClient
    records = []
    construction = []
    @asynccontextmanager
    async def stream(*args, **kwargs):
        yield httpx.Response(200, json={'ok': True})
    def client(**kwargs):
        before = time.perf_counter()
        result = factory(**kwargs)
        construction.append(time.perf_counter() - before)
        return result
    profile = Profile(steam_id='76561198000000001')
    with patch.object(factory, 'stream', stream), patch.object(httpx, 'AsyncClient', side_effect=client):
        for _ in range(40):
            before = time.perf_counter()
            assert await sources.fetch('store', profile, 620, None, time.time()) == {'ok': True}
            records.append(time.perf_counter() - before)
    result = {'mode':'production sources.fetch; MockTransport; no DNS/TCP/TLS handshake; no pacing',
              'calls':len(records),'total_seconds':sum(records),'client_seconds':sum(construction),
              'request_p50':statistics.median(records),'client_p50':statistics.median(construction)}
    Path(sys.argv[1]).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
asyncio.run(main())
