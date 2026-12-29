"""Browser access to the home portal only. No user-controlled upstream address or forwarding headers."""

import asyncio
import gzip
import json
import re
import secrets
import time

import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from .n8n.history import read_file

COOKIE = "__Host-marvin-portal"
GAMES = {"/control/rpg": 8001, "/control/wow": 8002, "/control/spt": 8003}
PAGES = {"/", "/resources"}
DATA = {"/api/overview", "/api/status", "/api/resources", "/api/disk-report", "/api/models", "/api/director"}
ACTIONS = {"/api/models": "X-Marvin-Models", "/api/director": "X-Living-Director"}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
LOGIN = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Портал Marvin</title><style>body{background:#0b111c;color:#eee;font:18px system-ui;
margin:15vh auto;padding:24px;max-width:28em}b{color:#edc684}</style>
<b>MARVIN</b><p>Открываем портал…</p><script>
const ticket=location.hash.slice(1);
history.replaceState(null,"","/start");
(async()=>{
  if(/^[a-f0-9]{64}$/.test(ticket)){
    try{
      const result=await fetch("/enter",{method:"POST",credentials:"same-origin",
          headers:{"Content-Type":"application/json"},body:JSON.stringify({ticket})});
      if(result.ok){ location.replace("/"); return; }
    }catch{}
  }
  document.querySelector("p").textContent="Откройте портал заново из приложения Marvin.";
})();
</script></html>"""


def render(page, address, *, overview=False):
    # The portal uses absolute LAN links even for its own controls.
    base = "http://" + address
    page = page.replace("http://marvin.local:8080/resources", "/resources")
    page = page.replace("http://marvin.local/", "/")
    page = page.replace(base + ":8080/api/models", "/api/models")
    for path, port in GAMES.items():
        page = page.replace(f"{base}:{port}/control", path)
    # Only the home chart needs a light snapshot. Preserve the full contract
    # for the game view, and leave other versions of the home portal untouched.
    home, marker, game = page.partition('<div id="wow-view" hidden>')
    fetch = 'fetch("/api/status",'
    if (overview and marker and home.count(fetch) == 1 and 'new CustomEvent("telemetry"' in home
            and fetch in game and "s.wow?.detail" in game):
        page = home.replace(fetch, 'fetch("/api/overview",') + marker + game
    # Keep service status elements and ids for the dashboard's JS, disable outbound links.
    return re.sub(r'href=["\'](?:https?:)?//[^"\']*["\']',
                  'aria-disabled="true" title="Только в домашней сети"', page, flags=re.I)


async def payload(request):
    if (request.headers.getlist("content-type") != ["application/json"]
            or "transfer-encoding" in request.headers):
        raise PermissionError
    size, = request.headers.getlist("content-length")
    if not 1 <= int(size) <= 512:
        raise PermissionError
    async with asyncio.timeout(4):
        body = await request.body()
    if len(body) != int(size):
        raise PermissionError
    data = json.loads(body)
    if not isinstance(data, dict):
        raise PermissionError
    return data


def command(path, data):
    if path in GAMES:
        return set(data) == {"enabled"} and isinstance(data["enabled"], bool)
    if path == "/api/models":
        return (set(data) == {"source", "action", "name"} and data["source"] in ("author", "wow")
                and data["action"] in ("load", "unload") and isinstance(data["name"], str))
    return (path == "/api/director" and set(data) == {"action", "revision"}
            and data["action"] in ("pause", "resume", "cancel") and type(data["revision"]) in (int, str))


class Portal:
    def __init__(self, link, host, token):
        self.link, self.host, self.token = link, host + ":8443", token
        self.tickets, self.sessions = {}, {}

    def live(self, row):
        self.link.devices.app.core.registry.check("server_read")
        return self.link.devices.private_link is self.link and self.link.devices.valid(row)

    def issue(self, row, request):
        # At most one outstanding login and one browser session per paired device.
        ticket = secrets.token_hex(32)
        self.put(self.tickets, row, ticket, 45)
        return {"request": request, "ticket": ticket}

    @staticmethod
    def put(entries, row, key, ttl):
        now = time.monotonic()
        for other, (device, expiry) in list(entries.items()):
            if expiry <= now or row.device_id == device.device_id:
                del entries[other]
        entries[key] = row, now + ttl

    async def dispatch(self, request):
        scope, headers, method = request.scope, request.headers, request.method
        path = scope["path"]
        if (scope["client"][0] != "127.0.0.1" or headers.getlist("host") != [self.host]
                or scope["raw_path"] != path.encode() or scope["query_string"]
                or self.link.portal is not self or self.link.devices.private_link is not self.link):
            raise PermissionError
        if path == "/start" and method == "GET":
            return HTMLResponse(LOGIN)
        data = None
        if method == "POST":
            if headers.getlist("origin") != ["https://" + self.host]:
                raise PermissionError
            data = await payload(request)
            if path == "/enter":
                row, deadline = self.tickets.pop(data["ticket"])
                if time.monotonic() >= deadline or not self.live(row):
                    raise PermissionError
                key = secrets.token_hex(32)
                self.put(self.sessions, row, key, 7200)
                response = Response(status_code=204)
                response.set_cookie(COOKIE, key, max_age=7200, secure=True, httponly=True, samesite="strict")
                return response
            if not command(path, data) or (path in ACTIONS and headers.getlist(ACTIONS[path]) != ["1"]):
                raise PermissionError
        elif method != "GET" or path not in PAGES | DATA | GAMES.keys():
            raise PermissionError
        row, deadline = self.sessions[request.cookies[COOKIE]]
        if time.monotonic() >= deadline or not self.live(row):
            raise PermissionError
        response = await self.forward(path, data)
        if method == "GET" and response.status_code == 200 and len(response.body) >= 1024:
            response.headers.add_vary_header("Accept-Encoding")
            encodings = ",".join(headers.getlist("accept-encoding")).lower().split(",")
            if any(item.strip() == "gzip" for item in encodings):
                packed = await asyncio.to_thread(gzip.compress, response.body, compresslevel=3, mtime=0)
                if len(packed) < len(response.body):
                    response.body = packed
                    response.headers["content-encoding"] = "gzip"
                    response.headers["content-length"] = str(len(packed))
        return response

    async def forward(self, path, data):
        ip = str(self.link.address.ip)
        port = GAMES.get(path, 8080)
        url = f"http://{ip}:{port}" + ("/control" if path in GAMES else path)
        headers = {"Accept-Encoding": "identity"}
        if data is not None:
            headers["Origin"] = "http://marvin.local"
            if path in ACTIONS:
                headers[ACTIONS[path]] = "1"
        if path in (*ACTIONS, "/api/disk-report"):
            try:
                token = read_file(self.token)
            except FileNotFoundError:
                pass
            else:
                if not re.fullmatch(b"[a-f0-9]{64}", token):
                    raise PermissionError
                headers["X-Marvin-Portal"] = token.decode("ascii")
        timeout = 160 if path == "/api/models" and data is not None else 9
        async with asyncio.timeout(timeout), httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
            async with client.stream("GET" if data is None else "POST", url, headers=headers, json=data) as upstream:
                if upstream.status_code not in (200, 202, 400, 403, 404, 409, 503):
                    raise PermissionError
                if "content-encoding" in upstream.headers:
                    raise PermissionError
                limit = 64 * 1024 if path == "/api/overview" else 8 * 1024 * 1024
                buf = bytearray()
                async for chunk in upstream.aiter_raw():
                    buf.extend(chunk)
                    if len(buf) > limit:
                        raise ValueError
                if path in PAGES:
                    if upstream.status_code != 200:
                        raise PermissionError
                    overview = path == "/" and upstream.headers.get("X-Marvin-Overview") == "1"
                    return HTMLResponse(render(buf.decode(), ip, overview=overview))
                value = json.loads(buf)
                if path == "/api/overview" and (not isinstance(value, dict) or "wow" in value):
                    raise PermissionError
                return Response(bytes(buf), status_code=upstream.status_code, media_type="application/json")

    async def __call__(self, scope, receive, send):
        try:
            response = await self.dispatch(Request(scope, receive))
        except (ValueError, KeyError, TypeError, RecursionError, PermissionError):
            response = Response(status_code=403)
        except (OSError, httpx.HTTPError):
            response = Response(status_code=503)
        response.headers.update({"Cache-Control": "private, no-store", "Content-Security-Policy": CSP,
                                 "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY"})
        await response(scope, receive, send)
