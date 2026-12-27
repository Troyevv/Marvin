"""Private LAN front end of the independent reviewer. No MCP, Docker or root socket."""
import asyncio
from collections import deque
from hashlib import sha256
from ipaddress import ip_address, ip_interface
import os
from pathlib import Path
import re
import secrets
import ssl
import time
from urllib.parse import parse_qsl

from cryptography.hazmat.primitives.asymmetric import ec
import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from .n8n.owner import ADMIN, COOKIE, FAMILY, HEADERS, LIFETIME, LOGIN_REQUIRED, RENEW, ROOT, SESSION, STATUS, WATCH, derive, page
from .owner_ui import dashboard, icon
from .root_review import render, review_page, session_page
from .root_worker import Review, RootGrant

LOCAL = "https://admin.marvin.localhost:18445"
SIGN = "https://review.marvin.localhost:18444"
MOBILE = Path("/var/lib/marvin-review")
ID = r"[0-9a-f]{32}"
TRUST = "__Host-marvin-review"


class LoginExpired(Exception):
    pass


def login_page():
    return page("Вход владельца", """<form method="post"><label>Секрет Marvin
        <input type="password" name="secret" required autocomplete="current-password"></label>
        <p>После перезапуска сервера войдите снова. Привязка браузера сохранится.</p>
        <button class="primary">Открыть</button></form>""")


class Mobile:
    def __init__(self, network, verifier, ca, folder=MOBILE):
        self.network = ip_interface(network)
        self.origin = f"https://{self.network.ip}:18446"
        self.host = self.origin[8:]
        self.folder = folder
        self.tls = ssl.create_default_context(cafile=str(ca))
        self.attempts = deque()
        self.sessions = {}
        self.verifier = verifier
        if len(verifier) != 48:
            raise ValueError("invalid_verifier")

    async def backend(self, path, cookie=None, data=None):
        headers = {"Host": LOCAL[8:]}
        if data is not None:
            headers["Origin"] = SIGN if path == ROOT else LOCAL
        if cookie:
            headers["Cookie"] = f"{COOKIE}={cookie}"
        async with httpx.AsyncClient(verify=self.tls, trust_env=False, timeout=5) as http:
            response = await http.request("GET" if data is None else "POST", "https://127.0.0.1:18445" + path,
                                          headers=headers, data=data,
                                          extensions={"sni_hostname": "admin.marvin.localhost"})
        if cookie and response.headers.get(LOGIN_REQUIRED) == "1":
            raise LoginExpired
        if path == FAMILY and data is not None and response.status_code == 200:
            return response
        if response.status_code != (200 if data is None or data.get("choice") == "logout" else 303):
            raise ValueError("denied")
        return response

    async def authenticate(self, secret):
        now = time.monotonic()
        while self.attempts and self.attempts[0] < now - 60:
            self.attempts.popleft()
        if len(self.attempts) >= 5:
            raise ValueError("busy")
        self.attempts.append(now)
        actual = await asyncio.to_thread(derive, secret, self.verifier[:16])
        if not secrets.compare_digest(actual, self.verifier[16:]):
            raise ValueError("denied")
    async def login(self, secret, path):
        await self.authenticate(secret)
        result = await self.backend(ADMIN, data={"secret": secret})
        token = secrets.token_urlsafe(32)
        if len(self.sessions) >= 8:
            self.sessions.pop(next(iter(self.sessions)))
        self.sessions[token] = (time.monotonic() + LIFETIME, result.cookies[COOKIE], secrets.token_urlsafe(32))
        out = RedirectResponse(self.origin + path, 303, headers=HEADERS)
        out.set_cookie(TRUST, token, max_age=LIFETIME, secure=True, httponly=True, samesite="lax")
        return out

    def register(self, point):
        if not re.fullmatch("04[a-f0-9]{128}", point):
            raise ValueError("bad_key")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(point))
        identifier = sha256(point.encode()).hexdigest()
        pin = self.folder / identifier
        if not pin.exists():
            if len(list(self.folder.glob("?" * 64))) >= 8:
                raise ValueError("limit")
            with pin.open("x") as stream:
                stream.write(point)
                stream.flush()
                os.fsync(stream.fileno())
        return identifier

    async def handle(self, request):
        path = request.url.path
        oid = re.fullmatch(ADMIN + "/(" + ID + ")", path)
        if (request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                or ip_address(request.client.host) not in self.network.network
                or request.scope["query_string"] or request.scope["raw_path"] != path.encode()
                or request.method not in ("GET", "POST") or not (oid or path in (ADMIN, ROOT, SESSION, RENEW, WATCH, FAMILY))
                or any(k in ("forwarded", "authorization", "x-real-ip") or k.startswith("x-forwarded-")
                       for k in request.headers)):
            raise ValueError("denied")
        fields = {}
        if request.method == "POST":
            if (request.headers.getlist("origin") != [self.origin] or request.headers.getlist("content-type")
                    != ["application/x-www-form-urlencoded"]):
                raise ValueError("origin")
            body = bytearray()
            async with asyncio.timeout(5):
                async for block in request.stream():
                    body.extend(block)
                    if len(body) > 2048:
                        raise ValueError("size")
            pairs = parse_qsl(body.decode(), keep_blank_values=True, max_num_fields=64 if path == WATCH else 6, strict_parsing=True)
            fields = dict(pairs)
            if not fields or len(fields) != len(pairs):
                raise ValueError("fields")
        if set(fields) == {"secret"} and path != ROOT:
            return await self.login(fields["secret"], path)
        token = request.cookies.get(TRUST)
        expires, cookie, csrf = self.sessions.get(token, (0, None, None))
        if time.monotonic() >= expires:
            if fields or path == ROOT:
                raise ValueError("expired")
            return login_page()
        if path in (WATCH, FAMILY):
            result = await self.backend(path, cookie, fields or None)
            if fields and result.status_code == 303:
                return RedirectResponse(self.origin + path, 303, headers=HEADERS)
            headers = dict(HEADERS)
            if path == WATCH and (nonce := re.search(rb'<script nonce="([a-zA-Z0-9_-]{32})">', result.content)):
                directive = f"; script-src 'nonce-{nonce[1].decode()}'"
                if result.headers.get("Content-Security-Policy") == HEADERS["Content-Security-Policy"] + directive:
                    headers["Content-Security-Policy"] += directive
            if result.headers.get("Refresh") == "4":
                headers["Refresh"] = "4"
            return HTMLResponse(result.content, headers=headers)
        if path == ROOT:
            if not re.fullmatch(ID, fields.get("operation_id", fields.get("session_id", ""))):
                raise ValueError("invalid")
            await self.backend(ROOT, cookie, fields)
            if "session_id" in fields:
                return RedirectResponse(self.origin + SESSION, 303, headers=HEADERS)
            return page("Решение передано", "<p>Результат операции появится в чате.</p>")
        if fields:
            if not secrets.compare_digest(fields.get("csrf", ""), csrf):
                raise ValueError("csrf")
            if set(fields) == {"csrf", "phone", "password"}:
                await self.authenticate(fields["password"])
                state = (await self.backend(STATUS, cookie)).json()
                phone = next((p for p in state["phones"] if p["pin"] == fields["phone"]), None)
                if (state["approver"] or not phone or sha256(phone["point"].encode()).hexdigest() != fields["phone"]
                        or (self.folder / fields["phone"]).exists()):
                    raise ValueError("conflict")
                await self.backend(STATUS,cookie,dict(pin=fields["phone"],password=fields["password"]))
                try:
                    self.register(phone["point"])
                except Exception:
                    await self.backend(STATUS,cookie,dict(remove=fields["phone"]))
                    raise
                return RedirectResponse(self.origin + ADMIN,303,headers=HEADERS)
            if set(fields) == {"csrf", "point", "password"}:
                # A session cookie alone must never suffice to register another device.
                await self.authenticate(fields["password"])
                pin = self.register(fields["point"])
                return page("Устройство зарегистрировано", f'<code>{pin}</code><p><a href="{path}">Продолжить</a></p>')
            if set(fields) == {"csrf", "remove"} and re.fullmatch("[a-f0-9]{64}", fields["remove"]):
                await self.backend(STATUS,cookie,dict(remove=fields["remove"]))
                (self.folder / fields["remove"]).unlink(missing_ok=True)
            elif fields.get("revoke") in ("admin", "root", "all") or fields.get("logout") == "yes":
                form = await self.backend(ADMIN, cookie)
                challenge = re.findall(r'name="challenge" value="([a-zA-Z0-9_-]{43})"', form.text)
                if len(challenge) != 1:
                    raise ValueError("challenge")
                choice = "logout" if fields.get("logout") == "yes" else (
                    {"root": "stop_root", "admin": "revoke_admin", "all": "close"}[fields["revoke"]])
                await self.backend(ADMIN, cookie, dict(choice=choice, minutes="15", challenge=challenge[0]))
                if choice == "logout":
                    self.sessions.pop(token)
            else:
                raise ValueError("unknown")
            return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)
        trusted = [p.name for p in self.folder.iterdir() if re.fullmatch("[0-9a-f]{64}", p.name)]
        register = f"""<details data-trusted="{' '.join(trusted)}"><summary>Привязать этот браузер</summary>
          <p>Используйте постоянный профиль. Закрытый ключ останется на устройстве.</p>
          <button id="enroll" disabled>Создать ключ</button>
          <form method="post" id="register" hidden><input name="csrf" type="hidden" value="{csrf}">
          <input name="point" type="hidden"><label>Подтвердите секрет владельца
          <input name="password" type="password" autocomplete="current-password" required></label>
          <button class="primary">Доверять этому устройству</button></form></details>"""
        state = None
        if path in (SESSION, RENEW):
            state = (await self.backend(path, cookie)).json()
            if state["offer"]:
                return session_page(RootGrant.model_validate(state["offer"]), self.origin, register,
                                    renew=path == RENEW)
            if path == RENEW:
                return page("Сессия уже завершена", f'<a href="{SESSION}">Открыть новую сессию</a>')
        if oid:
            result = await self.backend(path, cookie)
            packet = Review.model_validate_json(result.content)
            if packet.plan.operation_id != oid[1]:
                raise ValueError("conflict")
            return review_page(packet, self.origin,
                               f'<p><a href="{SESSION}">Разрешить также следующие команды и root на 2 часа…</a></p>' + register)
        if state is None:
            state = (await self.backend(STATUS, cookie)).json()
        from .phone_review import controls
        if state.get("approver"):
            trusted = [pin for pin in trusted if pin != state["approver"]["pin"]]
        register = controls(state,csrf) + register
        logout = f"""<form method="post" action="{ADMIN}"><input type="hidden" name="csrf" value="{csrf}">
            <button class="logout" name="logout" value="yes">{icon("power")}Выйти</button></form>"""
        return render("Управление доступом", dashboard(state, trusted, csrf, register), self.origin, logout=logout)

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            response = await self.handle(request)
        except LoginExpired:
            self.sessions.pop(request.cookies.get(TRUST), None)
            if request.method == "GET":
                response = login_page()
            else:
                response = page("Вход завершён", f'<p>Откройте заявку заново или <a href="{ADMIN}">войдите снова</a>.</p>', 403)
            response.delete_cookie(TRUST, secure=True, httponly=True, samesite="lax")
        except (ValueError, KeyError, TypeError, OSError, httpx.HTTPError):
            response = page("Действие недоступно", f'<p>Проверьте вход, адрес и срок заявки.</p>'
                            f'<a href="{ADMIN}">Вернуться к управлению доступом</a>', 403)
        await response(scope, receive, send)
