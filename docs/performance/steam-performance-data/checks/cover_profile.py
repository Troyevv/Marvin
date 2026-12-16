"""Actual cover_image/client/decode; MockTransport boundary, no network."""
import json
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

import httpx
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage
from marvin.steam import sources
from marvin.ui.steam import cover_image

image = QImage(64, 30, QImage.Format_RGB32)
image.fill(0xff204060)
buffer = QBuffer()
buffer.open(QIODevice.WriteOnly)
assert image.save(buffer, 'PNG')
body = bytes(buffer.data())
url = 'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/620/header.jpg'

def respond(transport, request):
    return httpx.Response(200, stream=httpx.ByteStream(body), request=request)

rows = []
for name in ('baseline_default_verify', 'cached_context'):
    durations = []
    sources.tls_context.cache_clear()
    cpu = time.process_time()
    start = time.perf_counter()
    with patch.object(httpx.HTTPTransport, 'handle_request', respond):
        for _ in range(20):
            before = time.perf_counter()
            if name == 'baseline_default_verify':
                # Passing True reproduces HTTPX's old default verify=True path.
                with patch.object(sources, 'tls_context', return_value=True):
                    result = cover_image(url)
            else:
                result = cover_image(url)
            assert not result.isNull()
            durations.append(time.perf_counter() - before)
    rows.append(dict(scenario=name, calls=20, seconds=time.perf_counter()-start,
                     cpu_seconds=time.process_time()-cpu, p50=statistics.median(durations)))
result = dict(mode='production cover_image, fresh HTTPX client, synthetic PNG and mocked transport; no DNS/TCP/TLS handshake/CDN', rows=rows)
Path(sys.argv[1]).write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result))
