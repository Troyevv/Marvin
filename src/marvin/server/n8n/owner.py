"""Single-owner HTTPS forms for one management proposal at a time."""

import asyncio
from base64 import urlsafe_b64encode
from collections import deque
from datetime import datetime, timezone
from hashlib import scrypt
from html import escape
import json
import re
import secrets
from time import monotonic, time
from urllib.parse import parse_qsl, urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from ..operations import OwnerDecision, RegistrationPlan, WorkflowPlan
from ..shell import DURATIONS
from ..owner_ui import layout
from ..root_worker import Proof, Review, RootGrant, SignedGrant
from .management import safe_error

ADMIN = "/v1/owner/shell"
ROOT = ADMIN + "/decision"
SESSION = ADMIN + "/session"
RENEW = SESSION + "/renew"
STATUS = SESSION + "/status"
WATCH = ADMIN + "/dot"
FAMILY = ADMIN + "/family"
PATH = "/v1/owner/registration-approvals/"
COOKIE = "__Host-marvin-owner"
LOGIN_REQUIRED = "X-Marvin-Owner-Login-Required"
LIFETIME = 30 * 86400
ACTIONS = {"create": "Зарегистрировать", "update": "Обновить", "disable": "Отключить",
           "pause": "Приостановить чтение", "refresh": "Подтвердить совместимость и включить",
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


def page(title, body="", status=200, *, active=None):
    return HTMLResponse(layout(title, body, active=active), status, headers=HEADERS)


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
    def __init__(self, management, address, n8n, verifier, shell=None):
        self.management = management
        self.shell = shell
        self.reg = management.reg if management else shell.ops.registration
        self.origin = address
        self.host = origin(address).netloc
        if (n8n and origin(n8n).hostname == origin(address).hostname) or len(verifier) != 48:
            raise ValueError("invalid_argument")
        self.result = (n8n or "") + "/webhook/marvin-result?id="
        self.salt, self.verifier = verifier[:16], verifier[16:]
        self.sessions = {}
        self.attempts = deque()

    def url(self, oid):
        return self.origin + PATH + oid

    def revoke(self):
        with self.reg.ops.core.lock:
            self.sessions.clear()
            if self.shell:
                self.shell.close("revoked")

    def verify_secret(self, secret):
        with self.reg.ops.core.lock:
            now = monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 5:
                raise ValueError("busy")
            self.attempts.append(now)
        if not secrets.compare_digest(derive(secret, self.salt), self.verifier):
            raise ValueError("permission_denied")
        return now

    def login(self, secret):
        now = self.verify_secret(secret)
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
                 "pause": "Пауза", "refresh": "Включён", "disable": "Отключён", "remove": "Удалён из каталога"}[change.action]
        target = change.manifest or before.manifest
        summary = details(target)
        if change.action == "pause":
            summary += ("<p>Новые вызовы остановятся. Публикуйте правки только после того, как Marvin "
                        "подтвердит завершение всех вызовов и готовность к обновлению.</p>")
        if change.action == "refresh":
            summary += (f"<p>Прежняя версия · {escape(before.manifest.n8n_published_version_id)}<br>"
                        f"Новая версия · {escape(target.n8n_published_version_id)}<br>"
                        f"Путь · {escape(target.webhook_path)}<br>Отпечаток · {target.publication_fingerprint}</p>"
                        "<p>Подтверждаю, что назначение, вход и выход не изменились. Workflow по-прежнему "
                        "только читает данные в прежних пределах. Если что-то изменилось, отклоните заявку "
                        "и выберите «Обновить» с новым ID и путём.</p>")
        if change.action in ("create", "enable", "refresh") and target.effect == "read":
            summary += ("<p>После включения ChatGPT с правом чтения сможет вызывать эту публикацию "
                        "без нового подтверждения. Убедитесь, что она только читает данные.</p>")
        if change.action == "update":
            summary += "<details><summary>До обновления</summary>" + details(before.manifest) + "</details>"
        if change.action == "remove":
            summary += "<p>Сам workflow сохранится в n8n.</p>"
        return self.confirmation(token, op, ACTIONS[change.action],
                                 f"{escape(change.registration_id)} · {old} → {after}", summary,
                                 "Подтверждение меняет каталог. Сам workflow сейчас не запускается.",
                                 change.action == "remove")

    def show_effect(self, token, op):
        plan = op.plan
        target = self.reg.ops.changes.authorize(plan, plan.policy_epoch).manifest
        step, = plan.steps
        values = json.dumps(json.loads(step.input_json), ensure_ascii=False, indent=2)
        summary = (f"<b>{escape(target.title)}</b><p>{escape(target.description)}</p>"
                   f"<h2>Параметры запуска</h2><pre style='white-space:pre-wrap'>{escape(values)}</pre>"
                   f"<p>Ключ запроса · {escape(plan.idempotency_key)}</p>"
                   f"<details><summary>Проверить публикацию и операцию</summary>"
                   f"Workflow n8n · {escape(target.n8n_workflow_id)}<br>"
                   f"Версия · {escape(target.n8n_published_version_id)}<br>"
                   f"Отпечаток · {step.publication_fingerprint}<br>"
                   f"Операция · {plan.operation_id}<br>SHA-256 · {op.digest}</details>")
        return self.confirmation(token, op, "Выполнить изменение",
                                 f"{target.id} · редакция {target.revision}", summary,
                                 "Вы разрешаете один запуск с этими параметрами. "
                                 "После отправки остановить изменение может быть уже невозможно.", True)

    def confirmation(self, token, op, action, heading, summary, warning, destructive):
        plan = op.plan
        expires = datetime.fromtimestamp(plan.expires, timezone.utc).strftime("%H:%M:%S UTC")
        nonce = secrets.token_urlsafe(32)
        challenges = self.session(token)
        if challenges is None:
            raise ValueError("permission_denied")
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[nonce] = (plan.operation_id, op.digest)
        danger = "danger" if destructive else ""
        return page(action, f"""
        <aside>{heading}</aside><p>{summary}</p>
        <small>Устройство · {escape(plan.device_id)}<br>Решение до {expires}</small>
        <p>{warning}</p>
        <form method="post"><input type="hidden" name="challenge" value="{nonce}">
        <input type="hidden" name="digest" value="{op.digest}">
        <button class="primary {danger}" name="choice" value="approve">{action}</button>
        <button name="choice" value="deny">Отклонить</button><br>
        <button class="logout" name="choice" value="logout">Выйти из Marvin</button></form>""")

    def root_form(self, token):
        shell = self.shell
        if not shell.review_origin or not shell.session:
            return ""
        challenges = self.session(token)
        for oid in list(shell.connections):
            if shell.ops.get(oid).state != "awaiting_approval":
                continue
            try:
                op, command = shell.root_review(oid)
            except ValueError:
                # A stale proposal must never hide the session stop button.
                return ""
            nonce = secrets.token_urlsafe(32)
            if len(challenges) >= 8:
                challenges.pop(next(iter(challenges)))
            challenges[nonce] = (oid, op.digest)
            review = Review(plan=op.plan, command=command, form_nonce=nonce)
            packet = urlsafe_b64encode(review.model_dump_json().encode()).decode()
            return f"""<h2>Ожидает решения · root</h2>
            <p>Проверьте адрес доверенной страницы перед подписью.</p>
            <form method="post" action="{escape(shell.review_origin)}/review">
            <input type="hidden" name="review" value="{packet}">
            <button type="submit">Проверить скрипт</button></form>"""
        return ""

    def offer(self, token, *, renew=False):
        shell = self.shell
        challenges = self.session(token)
        if challenges is None or not shell.unified or not shell.review_origin:
            raise ValueError("permission_denied")
        shell.current_permission()
        if shell.root_active() != renew:
            return None
        pending = next((oid for oid in list(shell.connections)
                        if shell.ops.get(oid).state == "awaiting_approval"), None)
        key = Ed25519PrivateKey.generate()
        grant = RootGrant(device_id=shell.core.device_id, instance_id=shell.core.instance_id,
                          session=shell.session or secrets.token_hex(16), nonce=secrets.token_urlsafe(32),
                          issued=int(time()), public_key=key.public_key().public_bytes_raw().hex(), pending=pending)
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[grant.nonce] = (shell.revision, grant, key)
        return grant

    def sign_session(self, token, fields):
        if set(fields) != {"choice", "challenge", "session_id", "key_id", "signature"} or fields["choice"] != "approve":
            raise ValueError("invalid_argument")
        with self.reg.ops.core.lock:
            challenges = self.session(token)
            entry = challenges.pop(fields["challenge"], None) if challenges else None
            if not entry or len(entry) != 3:
                raise ValueError("permission_denied")
            revision, grant, key = entry
            if fields["session_id"] != grant.session or revision != self.shell.revision:
                raise ValueError("conflict")
            permit = SignedGrant(grant=grant, owner=Proof(key_id=fields["key_id"], signature=fields["signature"]))
        self.shell.verify_grant(permit)
        with self.reg.ops.core.lock:
            if self.session(token) is None:
                raise ValueError("permission_denied")
            self.shell.open_root(permit, key, revision)
        return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)

    def decide_root(self, token, fields):
        if "session_id" in fields:
            return self.sign_session(token, fields)
        with self.reg.ops.core.lock:
            if (set(fields) != {"choice", "challenge", "operation_id", "digest", "key_id", "signature"}
                    or fields["choice"] not in ("approve", "deny")):
                raise ValueError("invalid_argument")
            op, _ = self.shell.root_review(fields["operation_id"])
            if fields["digest"] != op.digest:
                raise ValueError("conflict")
            proof = None
            if fields["choice"] == "approve":
                proof = Proof(key_id=fields["key_id"], signature=fields["signature"])
            self.consume(token, fields["challenge"], op)
            self.shell.decide_root(op, proof)
        return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)

    def shell_form(self, token, fields):
        shell = self.shell
        if shell.unified:
            shell.current_permission()
        else:
            shell.expire()
        challenges = self.session(token)
        if fields is not None:
            if (set(fields) != {"choice", "challenge", "minutes"}
                    or challenges.pop(fields["challenge"], None) != (ADMIN, shell.revision)
                    or fields["minutes"] not in {str(m) for m in DURATIONS}):
                raise ValueError("permission_denied")
            if fields["choice"] == "stop_root" and shell.root_access:
                shell.end_root("revoked")
                return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)
            if fields["choice"] == "logout":
                shell.end_root("logout")
                if shell.mode != "always":
                    shell.close()
                self.sessions.pop(token)
                response = page("Вы вышли из Marvin")
                response.delete_cookie(COOKIE, secure=True, httponly=True)
                return response
            shell.change_session(fields["choice"], int(fields["minutes"]))
            return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)
        review = self.root_form(token)
        renewing = shell.root_active()
        if shell.unified and shell.review_origin and (grant := self.offer(token, renew=renewing)):
            packet = urlsafe_b64encode(grant.model_dump_json().encode()).decode()
            review += f"""<form method="post" action="{escape(shell.review_origin)}/review">
            <input type="hidden" name="{'renew' if renewing else 'session'}" value="{packet}">
            <button type="submit">{'Продлить автономную сессию' if renewing else 'Обычные команды и root на 2 часа…'}</button></form>"""
        nonce = secrets.token_urlsafe(32)
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[nonce] = (ADMIN, shell.revision)
        options = "".join(f'<option value="{m}"{" selected" if m == 60 else ""}>{m} минут</option>'
                          for m in DURATIONS)
        state = "Сессия закрыта"
        actions = '<button class="primary" name="choice" value="open">Открыть сессию</button>'
        if shell.unified:
            options = options.replace('value="60" selected', 'value="60"').replace('value="15"', 'value="15" selected')
            state = "Выполнение команд запрещено"
            actions = """<button name="choice" value="once">Разрешить одну команду</button>
                <button class="primary" name="choice" value="open">Разрешить временно</button>
                <button name="choice" value="always">Разрешить постоянно до отзыва</button>"""
            if shell.session:
                actions = '<button class="danger" name="choice" value="close">Отозвать право и остановить</button>'
                if shell.mode == "always":
                    state = "Разрешено постоянно. Выход со страницы сохраняет разрешение."
                    if shell.access.permanent["server_admin"].value:
                        state += " Стандартное администрирование разрешено до отзыва."
                        actions += '<button class="danger" name="choice" value="revoke_admin">Отозвать только администрирование</button>'
                    else:
                        actions += '<button name="choice" value="admin">Разрешить стандартное администрирование до отзыва</button>'
                elif shell.mode == "session":
                    state = "Разрешено до остановки сервера"
                else:
                    end = datetime.now(timezone.utc).timestamp() + shell.deadline - monotonic()
                    state = ("Одна команда уже принята. Доступ к результату до " if shell.consumed else
                             "Одна команда до " if shell.mode == "once" else "Разрешено до ")
                    state += datetime.fromtimestamp(end, timezone.utc).strftime("%d.%m %H:%M:%S UTC")
        elif shell.session:
            end = datetime.now(timezone.utc).timestamp() + shell.deadline - monotonic()
            state = "Активна до " + datetime.fromtimestamp(end, timezone.utc).strftime("%d.%m %H:%M:%S UTC")
            actions = ('<button class="primary" name="choice" value="extend">Продлить</button>'
                       '<button class="primary danger" name="choice" value="close">Закрыть и остановить</button>')
        active = next(iter(shell.pending), None)
        current = f"Операция · {active}" if active else "Нет активных команд"
        warning = ("Все чаты, Codex и Dot с доступом к приватному Marvin Server смогут выполнять команды "
                   "от marvin-shell и читать результаты. Администрирование разрешает установку зависимостей, n8n, "
                   "изолированные приложения, их службы, журналы и резервные копии. Для произвольного "
                   "скрипта root вне автономной сессии нужна отдельная подпись."
                   if shell.unified else "Все клиенты административного подключения смогут выполнять команды "
                   "с правами marvin-shell и читать результаты. Закрытие сессии остановит выполняемую команду.")
        if shell.root_active():
            until = datetime.fromtimestamp(shell.root_access[0].grant.expires, timezone.utc)
            state += f"<br>Автономные команды и root до {until:%d.%m %H:%M:%S UTC}"
            actions = '<button class="danger" name="choice" value="stop_root">Остановить только root</button>' + actions
        response = page("Команды Linux", f"""
        <aside><b>{state}</b><br>{current}</aside>{review}
        <p>{warning}</p>
        <small>Устройство · {escape(shell.core.device_id)}</small>
        <form method="post"><input type="hidden" name="challenge" value="{nonce}">
        <p><label>{"Срок разового и временного доступа" if shell.unified else "Срок от текущего момента"} <select name="minutes">{options}</select></label></p>
        {actions}<br><button class="logout" name="choice" value="logout">Выйти из Marvin</button>
        </form>""", active=ADMIN)

        if review:
            response.headers["Referrer-Policy"] = "strict-origin"
            response.headers["Content-Security-Policy"] += f"; form-action 'self' {shell.review_origin}"
        return response

    def handle(self, oid, token, fields):
        if oid is not None:
            self.management.check()
        if fields is not None and set(fields) == {"secret"}:
            session = self.login(fields["secret"])
            response = RedirectResponse(self.url(oid) if oid else self.origin + ADMIN, 303, headers=HEADERS)
            response.set_cookie(COOKIE, session, max_age=LIFETIME, secure=True, httponly=True, samesite="lax")
            return response
        with self.reg.ops.core.lock:
            if self.session(token) is None:
                if fields is not None:
                    raise ValueError("permission_denied")
                label = "Войти и открыть план" if oid else "Войти"
                return page("Вход владельца", f"""<form method="post"><label>Секрет Marvin
                  <input name="secret" type="password" autocomplete="current-password" required></label>
                  <p>На этом устройстве вход сохранится до 30 дней или до перезапуска сервера.</p>
                  <button class="primary">{label}</button></form>""")
            if oid is None:
                return self.shell_form(token, fields)
            op = self.reg.ops.get(oid, remote=True)
            effect = isinstance(op.plan, WorkflowPlan)
            if effect and fields is None:
                if op.state == "awaiting_approval":
                    return self.show_effect(token, op)
                return page("Решение больше не требуется",
                            "<p>Проверьте итог в Marvin по номеру операции.</p><aside>" + oid + "</aside>")
            if not effect and (not isinstance(op.plan, RegistrationPlan) or op.plan.source != "management"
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
                if self.shell:
                    self.shell.close()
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
            self.reg.ops.providers[op.plan.action].check_decision(op.plan)
        self.reg.ops.decide_browser(decision, self, token, fields["challenge"])
        if effect:
            return page("Запуск одобрен" if decision.allow else "Запуск отклонён",
                        "<p>Проверьте итог в Marvin по номеру операции.</p><aside>" + oid + "</aside>")
        return RedirectResponse(self.result + oid, 303, headers=HEADERS)

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            match = re.fullmatch(PATH + "([0-9a-f]{32})", request.url.path)
            mobile = re.fullmatch(ADMIN + "/([0-9a-f]{32})", request.url.path)
            session_page = request.url.path == STATUS or (request.url.path in (SESSION, RENEW) and request.method == "GET")
            dashboard = request.url.path in (WATCH, FAMILY)
            shell_page = (dashboard or request.url.path == ADMIN or session_page or mobile and request.method == "GET") and self.shell is not None
            decision = (request.url.path == ROOT and self.shell is not None
                        and self.shell.review_origin and request.method == "POST")
            if (not (decision or shell_page or (match and self.management)) or request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                    or scope["raw_path"] != request.url.path.encode() or scope["query_string"]
                    or "authorization" in request.headers or request.method not in ("GET", "POST")):
                raise ValueError("permission_denied")
            fields = None
            if request.method == "POST":
                if (request.headers.getlist("origin") != [self.shell.review_origin if decision else self.origin]
                        or request.headers.getlist("content-type") != ["application/x-www-form-urlencoded"]):
                    raise ValueError("permission_denied")
                data = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(data) + len(chunk) > 2048:
                            raise ValueError("size_limit")
                        data.extend(chunk)
                pairs = parse_qsl(data.decode(), strict_parsing=True, max_num_fields=64 if request.url.path == WATCH else 6 if decision or dashboard else 3, keep_blank_values=True)
                fields = dict(pairs)
                if len(fields) != len(pairs):
                    raise ValueError("invalid_argument")
            token = request.cookies.get(COOKIE)
            if dashboard and self.session(token) is not None:
                if request.url.path == FAMILY:
                    from ..household_owner import panel
                else:
                    from ..watch_owner import panel
                response = panel(self, token, fields, request.url.path)
            elif dashboard and fields is not None and set(fields) != {"secret"}:
                raise ValueError("permission_denied")
            elif session_page and request.method == "POST":
                from ..phone_review import trust
                if fields and set(fields) == {"pin", "password"}:
                    await asyncio.to_thread(self.verify_secret,fields["password"])
                elif not fields or set(fields) != {"remove"}:
                    raise ValueError("invalid_argument")
                with self.reg.ops.core.lock:
                    if self.session(token) is None or not self.shell.unified or not self.shell.review_origin:
                        raise ValueError("permission_denied")
                    trust(self.shell.core.registry.gateway.devices, fields.get("pin",fields.get("remove")), "pin" in fields)
                response = RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)
            elif session_page:
                with self.reg.ops.core.lock:
                    if self.session(token) is None or not self.shell.unified or not self.shell.review_origin:
                        raise ValueError("permission_denied")
                    self.shell.current_permission()
                    grant = None if request.url.path == STATUS else self.offer(token, renew=request.url.path == RENEW)
                    active = self.shell.root_access
                    data = dict(offer=grant.model_dump() if grant else None,
                                until=active[0].grant.expires if active else None,
                                now=time(), admin=self.shell.access.permanent["server_admin"].value,
                                commands=bool(self.shell.session))
                    if request.url.path == STATUS and getattr(self.shell.core.registry.gateway, "devices", None):
                        from ..phone_review import settings
                        data.update(settings(self.shell.core.registry.gateway.devices))
                    response = Response(json.dumps(data), media_type="application/json", headers=HEADERS)
            elif mobile:
                with self.reg.ops.core.lock:
                    challenges = self.session(token)
                    if challenges is None or not self.shell.unified:
                        raise ValueError("permission_denied")
                    op, command = self.shell.root_review(mobile[1])
                    nonce = secrets.token_urlsafe(32)
                    if len(challenges) >= 8:
                        challenges.pop(next(iter(challenges)))
                    challenges[nonce] = (mobile[1], op.digest)
                    packet = Review(plan=op.plan, command=command, form_nonce=nonce)
                    response = Response(packet.model_dump_json(), media_type="application/json", headers=HEADERS)
            elif decision:
                response = await asyncio.to_thread(self.decide_root, token, fields)
            else:
                response = await asyncio.to_thread(self.handle, match[1] if match else None, token, fields)
        except Exception as exc:
            code = safe_error(exc)
            message = ERRORS.get(code, "Проверьте вход и откройте заявку заново.")
            response = page("Действие недоступно", f"<p>{message}</p>", 403)
        # A reviewer may outlive Core. Distinguish stale login from a rejected plan
        # without replaying decisions or changing the direct owner's login flow.
        if (response.status_code == 403 or request.method == "GET") and (token := request.cookies.get(COOKIE)):
            with self.reg.ops.core.lock:
                if self.session(token) is None:
                    response.headers[LOGIN_REQUIRED] = "1"
        await response(scope, receive, send)
