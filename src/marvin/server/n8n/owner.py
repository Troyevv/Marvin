"""Single-owner HTTPS forms for one management proposal at a time."""

import asyncio
from collections import deque
from datetime import datetime, timezone
from hashlib import scrypt
from html import escape
import re
import secrets
from time import monotonic
from urllib.parse import parse_qsl, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from ..operations import OwnerDecision, RegistrationPlan
from .management import safe_error

PATH = "/v1/owner/registration-approvals/"
COOKIE = "__Host-marvin-owner"
LIFETIME = 30 * 86400
ACTIONS = {"create": "Зарегистрировать", "update": "Обновить", "disable": "Отключить",
           "enable": "Включить", "remove": "Удалить регистрацию"}
ERRORS = {
    "stale_revision": "Каталог изменился. Подготовьте новую заявку.",
    "expired_plan": "Срок заявки истёк. Подготовьте новую заявку.",
    "workflow_publication_changed": "Публикация изменилась. Проверьте редакцию в n8n.",
    "workflow_publication_unverified": "Не удалось проверить публикацию в n8n.",
    "busy": "Сейчас операция недоступна. Проверьте состояние в n8n.",
    "needs_review": "Требуется сверка. Проверьте состояние заявки в n8n.",
}
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
           "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#edf3f2;color:#1d2930;font:16px/1.5 system-ui}
main{margin:5vh auto;padding:clamp(18px,4vw,36px);max-width:610px;background:white;border-radius:16px;
overflow-wrap:anywhere}h1{font-size:1.6rem;line-height:1.25}h2{font-size:1rem;margin-bottom:0}
header,b,a{color:#075f54}header{font-weight:700}p{margin:10px 0}ul{margin:4px 0;padding-left:22px}
aside{background:#ddf2eb;padding:12px;border-radius:8px}small{color:#465961}
button,input{font:inherit;padding:12px 16px;border:1px solid #075f54;border-radius:8px;
background:white;color:#075f54;margin:8px 4px 0 0;cursor:pointer}
input{width:100%;color:#1d2930}button.primary{background:#075f54;color:white;font-weight:600}
button.danger{background:#99372b;border-color:#99372b}button:hover{box-shadow:0 0 0 2px #6dbbb1}
button.logout{border:0;text-decoration:underline;padding-left:0}details{margin:12px 0}
@media(max-width:640px){main{margin:12px}button{width:100%}}
"""


def page(title, body="", status=200):
    return HTMLResponse(f'''<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Marvin · {title}</title><style>{STYLE}</style><main><header>MARVIN SERVER</header>
<h1>{title}</h1>{body}</main></html>''', status, headers=HEADERS)


def derive(secret, salt):
    return scrypt(secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64*1024*1024, dklen=32)


def origin(value):
    parsed = urlsplit(value)
    if (not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]+)?", value) or not parsed.hostname
            or parsed.port == 0 or parsed.port == 443 or parsed.hostname.endswith(".")):
        raise ValueError("invalid_argument")
    return parsed


def details(target):
    types = {"string": "строка", "integer": "целое", "number": "число", "boolean": "да/нет",
             "object": "объект", "array": "список"}
    parts = [f"<b>{escape(target.title)}</b> · редакция {target.revision}",
             f"<p>{escape(target.description)}</p>", "Чтение" if target.effect == "read" else "Изменение"]
    for label, schema in (("Вход", target.input_schema), ("Выход", target.output_schema)):
        parts.append(f"<h2>{label}</h2><ul>")
        for name, field in schema.properties.items():
            kind = types[field.type]
            required = "обязательный" if name in (schema.required or ()) else "необязательный"
            hint = f" — {escape(field.description)}" if field.description else ""
            parts.append(f"<li>{escape(name)} · {kind} · {required}{hint}</li>")
        parts.append("</ul>" if schema.properties else "</ul>Нет параметров")
    parts.append(f"""<details><summary>Публикация и точная схема</summary>
    <p>Workflow n8n · {escape(target.n8n_workflow_id)}<br>Версия · {escape(target.n8n_published_version_id)}</p>
    <p>Вход · {escape(target.input_schema.model_dump_json(exclude_none=True))}</p>
    <p>Выход · {escape(target.output_schema.model_dump_json(exclude_none=True))}</p></details>""")
    return "".join(parts)


class Owner:
    def __init__(self, management, address, n8n, verifier):
        self.management = management
        self.reg = management.reg
        self.origin = address
        self.host = origin(address).netloc
        if origin(n8n).hostname == origin(address).hostname or len(verifier) != 48:
            raise ValueError("invalid_argument")
        self.result = n8n + "/webhook/marvin-result?id="
        self.salt, self.verifier = verifier[:16], verifier[16:]
        self.sessions = {}
        self.attempts = deque()

    def url(self, oid):
        return self.origin + PATH + oid

    def revoke(self):
        with self.reg.ops.core.lock:
            self.sessions.clear()

    def login(self, secret):
        with self.reg.ops.core.lock:
            now = monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 5:
                raise ValueError("busy")
            self.attempts.append(now)
        if not secrets.compare_digest(derive(secret, self.salt), self.verifier):
            raise ValueError("permission_denied")
        token = secrets.token_urlsafe(32)
        with self.reg.ops.core.lock:
            if len(self.sessions) >= 8:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[token] = (now + LIFETIME, {})
        return token

    def session(self, token):
        expires, challenges = self.sessions.get(token, (0, None))
        if expires <= monotonic():
            self.sessions.pop(token, None)
            return None
        return challenges

    def consume(self, token, nonce, op):
        challenges = self.session(token)
        if challenges is None or challenges.pop(nonce, None) != (op.plan.operation_id, op.digest):
            raise ValueError("permission_denied")

    def show(self, token, op):
        plan = op.plan
        change = plan.steps[0].change
        self.reg.authorize(plan, plan.policy_epoch)
        before = self.reg.book.snapshot.get(change.registration_id)
        old = "Нет записи" if not before else ("Включён" if before.enabled else "Отключён")
        after = {"create": "Включён", "enable": "Включён", "update": "Отключён",
                 "disable": "Отключён", "remove": "Удалён из каталога"}[change.action]
        summary = details(change.manifest or before.manifest)
        if change.action == "update":
            summary += "<details><summary>До обновления</summary>" + details(before.manifest) + "</details>"
        if change.action == "remove":
            summary += "<p>Сам workflow сохранится в n8n.</p>"
        expires = datetime.fromtimestamp(plan.expires, timezone.utc).strftime("%H:%M:%S UTC")
        nonce = secrets.token_urlsafe(32)
        challenges = self.session(token)
        if challenges is None:
            raise ValueError("permission_denied")
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[nonce] = (plan.operation_id, op.digest)
        action = ACTIONS[change.action]
        danger = "danger" if change.action == "remove" else ""
        return page(action, f"""
        <aside>{escape(change.registration_id)} · {old} → {after}</aside><p>{summary}</p>
        <small>Устройство · {escape(plan.device_id)}<br>Решение до {expires}</small>
        <p>Меняется только каталог. Запуск workflow закрыт.</p>
        <form method="post"><input type="hidden" name="challenge" value="{nonce}">
        <input type="hidden" name="digest" value="{op.digest}">
        <button class="primary {danger}" name="choice" value="approve">{action}</button>
        <button name="choice" value="deny">Отклонить</button><br>
        <button class="logout" name="choice" value="logout">Выйти из Marvin</button></form>""")

    def handle(self, oid, token, fields):
        self.management.check()
        if fields is not None and set(fields) == {"secret"}:
            session = self.login(fields["secret"])
            response = RedirectResponse(self.url(oid), 303, headers=HEADERS)
            response.set_cookie(COOKIE, session, max_age=LIFETIME, secure=True, httponly=True, samesite="lax")
            return response
        with self.reg.ops.core.lock:
            if self.session(token) is None:
                if fields is not None:
                    raise ValueError("permission_denied")
                return page("Вход владельца", """<form method="post"><label>Секрет Marvin
                  <input name="secret" type="password" autocomplete="current-password" required></label>
                  <p>На этом устройстве вход сохранится до 30 дней или до перезапуска сервера.</p>
                  <button class="primary">Войти и открыть план</button></form>""")
            op = self.reg.ops.get(oid, remote=True)
            if (not isinstance(op.plan, RegistrationPlan) or op.plan.source != "management"
                    or op.plan.principal != self.management.principal):
                raise ValueError("permission_denied")
            if fields is None:
                if op.state == "awaiting_approval":
                    return self.show(token, op)
                return RedirectResponse(self.result + oid, 303, headers=HEADERS)
            if set(fields) != {"choice", "digest", "challenge"} or fields["digest"] != op.digest:
                raise ValueError("permission_denied")
            if fields["choice"] == "logout":
                self.consume(token, fields["challenge"], op)
                self.sessions.pop(token)
                response = page("Вы вышли из Marvin")
                response.delete_cookie(COOKIE, secure=True, httponly=True)
                return response
            if fields["choice"] not in ("approve", "deny") or op.state != "awaiting_approval":
                raise ValueError("conflict")
            if self.sessions[token][1].get(fields["challenge"]) != (oid, op.digest):
                raise ValueError("permission_denied")
        decision = OwnerDecision(**op.binding(), allow=fields["choice"] == "approve")
        if decision.allow:
            self.reg.check_decision(op.plan)
        self.reg.ops.decide_browser(decision, self, token, fields["challenge"])
        return RedirectResponse(self.result + oid, 303, headers=HEADERS)

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            match = re.fullmatch(PATH + "([0-9a-f]{32})", request.url.path)
            if (not match or request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                    or scope["raw_path"] != request.url.path.encode() or scope["query_string"]
                    or "authorization" in request.headers or request.method not in ("GET", "POST")):
                raise ValueError("permission_denied")
            fields = None
            if request.method == "POST":
                if (request.headers.getlist("origin") != [self.origin]
                        or request.headers.getlist("content-type") != ["application/x-www-form-urlencoded"]):
                    raise ValueError("permission_denied")
                data = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(data) + len(chunk) > 2048:
                            raise ValueError("size_limit")
                        data.extend(chunk)
                pairs = parse_qsl(data.decode(), strict_parsing=True, max_num_fields=3, keep_blank_values=True)
                fields = dict(pairs)
                if len(fields) != len(pairs):
                    raise ValueError("invalid_argument")
            response = await asyncio.to_thread(self.handle, match[1], request.cookies.get(COOKIE), fields)
        except Exception as exc:
            code = safe_error(exc)
            message = ERRORS.get(code, "Проверьте вход и откройте заявку заново.")
            response = page("Действие недоступно", f"<p>{message}</p>", 403)
        await response(scope, receive, send)
