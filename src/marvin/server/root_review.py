"""Independent owner origin. No access to the profile, MCP or either execution socket."""

import asyncio
from base64 import b64encode, b64decode
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import secrets
from time import time
from urllib.parse import parse_qsl

from starlette.requests import Request
from starlette.responses import HTMLResponse
import uvicorn

from marvin.core.operations import canonical, sha
from .n8n.owner import ADMIN, HEADERS, ROOT, STYLE, origin
from .n8n.runtime import private
from .root_worker import Review, RootGrant, signing_bytes, WINDOW


def render(title, content, target, payload=""):
    nonce = secrets.token_urlsafe(24)
    headers = dict(HEADERS)
    headers["Content-Security-Policy"] += f"; script-src 'nonce-{nonce}'; form-action {target}"
    headers["Cross-Origin-Opener-Policy"] = "same-origin"
    headers["Referrer-Policy"] = "strict-origin"
    script = Path(__file__).with_name("root_review.js").read_text(encoding="utf-8")
    return HTMLResponse(f"""<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Marvin · {title}</title><style>{STYLE}
    pre{{white-space:pre-wrap;tab-size:4;overflow-wrap:anywhere;padding:14px;border-radius:8px;
    background:#152832;color:#f0faf7;direction:ltr;unicode-bidi:isolate}}
    code{{font-size:.87rem}}button:disabled{{opacity:.55;cursor:default}}
    .warn{{border-left:4px solid #99372b;background:#fff0eb;padding:12px}}</style>
    <main><header>MARVIN · ПОДПИСЬ ВЛАДЕЛЬЦА</header><h1>{title}</h1>
    {content}<p role="status" id="status">Проверяю ключ браузера…</p>
    <details><summary>Открытый ключ браузера</summary><code id="public"></code></details>
    </main><script nonce="{nonce}" data-message="{payload}">{script}</script></html>""", headers=headers)


def protection(script):
    pin = ""
    if script.external_sha256:
        pin = f"""<h2>Внешний скрипт</h2><p>SHA-256 совпал с переданным значением.
        Сверьте его с независимым источником. Будет исполнен текст выше.</p>
        <code>{script.external_sha256}</code>"""
    guard = script.guard
    if not guard:
        return pin + '<p class="warn">Автоматического отката нет. Отклоните изменения доступа и запуск непроверенных внешних файлов.</p>'
    names = {"network": "Сеть", "vpn": "VPN", "firewall": "Межсетевой экран", "ssh": "SSH",
             "systemd": "Службы systemd", "marvin": "Управление Marvin"}
    titles = ("До изменения", "Проверка после изменения", "Локальный откат", "Проверка восстановления")
    scripts = "".join(f"<h3>{title}</h3><pre><code>{escape(text)}</code></pre><code>{sha(text)}</code>"
                      for title, text in zip(titles, guard.scripts(), strict=True))
    return pin + f"""<h2>{names[guard.target]} · защита доступа</h2>
    <p>Одна подпись разрешает также следующие скрипты от root из / без аргументов.
    Каждая проверка занимает до 20 с, откат до 60 с.</p>
    <p class="warn">После проверки у агента будет 90 с для подтверждения доступа извне.
    Без ответа или при сбое таймер запустит откат через {guard.delay(script.timeout_seconds)} с
    с момента постановки. Перезагрузка удалит таймер. Проверьте резервный доступ.</p>{scripts}"""


def session_page(grant, target, registration=""):
    if not 0 <= time() - grant.issued < WINDOW:
        raise ValueError("expired_plan")
    end = datetime.fromtimestamp(grant.expires, timezone.utc)
    pending = (f"<p>После подписи запустится также ожидающий скрипт <code>{grant.pending}</code>.</p>"
               if grant.pending else "")
    return render("Автономная сессия на 2 часа", f"""
    <aside>Сервер · <b>{escape(grant.device_id)}</b><br>До {end:%d.%m %H:%M:%S UTC}</aside>
    <p class="warn">Все чаты и клиенты единого MCP с доступом к командам смогут выполнять обычные команды
    и любые скрипты от root без повторной подписи. Это полный контроль над сервером, включая данные и сеть.</p>
    {pending}<p>Доступ можно отозвать на странице команд. Остановка не отменяет выполненных изменений.</p>
    <form method="post" action="{target}{ROOT}" id="decision">
      <input type="hidden" name="challenge" value="{grant.nonce}">
      <input type="hidden" name="session_id" value="{grant.session}">
      <input type="hidden" name="key_id"><input type="hidden" name="signature">
      <button type="button" class="primary danger" id="approve" disabled>Подписать доступ с root на 2 часа</button>
    </form><a href="{target}{ADMIN}">Вернуться без подписи</a>{registration}""",
                  target, b64encode(grant.message()).decode())


def review_page(review, target, registration=""):
    plan, script = review.plan, review.command
    script.verify(plan)
    now = time()
    if not now < plan.approve_by <= now + WINDOW:
        raise ValueError("expired_plan")
    expires = datetime.fromtimestamp(plan.approve_by, timezone.utc).strftime("%H:%M:%S UTC")
    digest = sha(canonical(plan.model_dump(mode="json")))
    # Only the trusted renderer constructs this form. No title, CSS, JS, destination
    # or summary is accepted from the proposing process.
    return render("Запуск от root", f"""
    <aside>Сервер · <b>{escape(plan.device_id)}</b><br>Запустить до {expires}</aside>
    <p class="warn">Скрипт получит полный контроль над сервером. Проверьте все строки и аргументы.
    Отмена остановит процессы, но не вернёт изменённые данные.</p>
    <h2>Скрипт · /bin/sh</h2><pre><code>{escape(script.script)}</code></pre>
    <p>Каталог · <code>{escape(json.dumps(script.cwd, ensure_ascii=False))}</code><br>
    Тайм-аут · {script.timeout_seconds} с</p>
    <h2>Аргументы по порядку</h2><pre>{escape(json.dumps(script.args, ensure_ascii=False))}</pre>
    {protection(script)}
    <details><summary>Точные байты и SHA-256</summary>
    <p>Скрипт UTF-8 в записи JSON</p><code>{escape(canonical(script.script))}</code>
    <p>Параметры</p><code>{escape(script.parameters())}</code>
    <p>Скрипт · <code>{plan.script_sha256}</code></p>
    <p>Параметры · <code>{plan.parameters_sha256}</code></p>
    <p>План · <code>{digest}</code></p>
    <p>Операция · <code>{plan.operation_id}</code></p>
    <p>Сессия · <code>{plan.session}</code></p></details>
    <form method="post" action="{target}{ROOT}" id="decision">
      <input type="hidden" name="challenge" value="{review.form_nonce}">
      <input type="hidden" name="digest" value="{digest}">
      <input type="hidden" name="operation_id" value="{plan.operation_id}">
      <input type="hidden" name="key_id"><input type="hidden" name="signature">
      <button name="choice" value="deny">Отклонить</button>
      <button type="button" class="primary danger" id="approve" disabled>Подписать и запустить один раз</button>
    </form>{registration}""", target, b64encode(signing_bytes(plan)).decode())


class Reviewer:
    def __init__(self, address, owner):
        self.host = origin(address).netloc
        if origin(owner).hostname == origin(address).hostname:
            raise ValueError("invalid_argument")
        self.owner = owner

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            if (request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                    or scope["query_string"] or scope["raw_path"] != request.url.path.encode()):
                raise ValueError()
            if request.method == "GET" and request.url.path == "/":
                response = render("Привязка браузера", """
                <p>Создайте ключ на этом устройстве. Добавьте открытый ключ в доверенные
                на сервере и сверьте отпечаток. Закрытый ключ останется в браузере.</p>
                <button id="enroll" class="primary" disabled>Создать ключ</button>""", self.owner)
            elif (request.method == "POST" and request.url.path == "/review"
                  and request.headers.getlist("origin") == [self.owner]
                  and request.headers.getlist("content-type") == ["application/x-www-form-urlencoded"]):
                data = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(data) + len(chunk) > 102400:
                            raise ValueError()
                        data.extend(chunk)
                (key, value), = parse_qsl(data.decode(), strict_parsing=True, max_num_fields=1)
                raw = b64decode(value, altchars=b"-_", validate=True)
                if key == "session":
                    response = session_page(RootGrant.model_validate_json(raw), self.owner)
                elif key == "review":
                    response = review_page(Review.model_validate_json(raw), self.owner)
                else:
                    raise ValueError()
            else:
                raise ValueError()
        except (ValueError, TimeoutError):
            response = HTMLResponse("Проверьте адрес и срок заявки в Marvin.", 403, headers=HEADERS)
        await response(scope, receive, send)


async def serve_both(app, settings, creds):
    import socket
    from .mobile import Mobile
    from .n8n.runtime import serve

    async def mobile():
        while True:
            try:
                frontend = Mobile(settings["mobile"], bytes.fromhex((creds / "mobile-verifier").read_text()),
                                  creds / "admin-ca.crt")
                with socket.socket() as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind((private(str(frontend.network.ip)), 18446))
                    async with serve(frontend, sock, ssl_keyfile=str(creds / "mobile.key"),
                                     ssl_certfile=str(creds / "mobile.crt")):
                        await asyncio.Future()
            except OSError:
                # A missing DHCP lease must never take down local signatures.
                await asyncio.sleep(10)

    task = asyncio.create_task(mobile()) if settings.get("mobile") else None
    try:
        config = uvicorn.Config(app, host=private(settings["bind"]), port=origin(settings["origin"]).port or 443,
                                ssl_keyfile=str(creds / "review.key"), ssl_certfile=str(creds / "review.crt"),
                                proxy_headers=False, access_log=False, ws="none", lifespan="off", limit_concurrency=8)
        await uvicorn.Server(config).serve()
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
    settings = json.loads((creds / "review.json").read_bytes())
    app = Reviewer(settings["origin"], settings["owner"])
    asyncio.run(serve_both(app, settings, creds))
