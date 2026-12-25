"""Shared, self-contained markup for the private owner and reviewer origins."""

from base64 import b64encode
from datetime import datetime, timezone
from html import escape
from pathlib import Path

ASSETS = Path(__file__).with_name("owner_assets")
STYLE = (ASSETS / "owner.css").read_text(encoding="utf-8")
ICONS = {path.stem: path.read_text(encoding="utf-8") for path in ASSETS.glob("*.svg")}
SHIELD = b64encode((ASSETS / "shield.webp").read_bytes()).decode("ascii")


def icon(name):
    return f'<span class="icon" aria-hidden="true">{ICONS[name]}</span>'


def layout(title, body, *, active=None, logout="", script=""):
    from .n8n.owner import ADMIN, FAMILY, WATCH

    brand = f'<div class="brand">{icon("marvin-icon")}<b>marvin</b> Server</div>'
    heading = f"<h1>{escape(title)}</h1>"
    if active:
        links = ""
        for url, symbol, label in ((ADMIN, "shield-check", "Доступ"), (FAMILY, "stack", "Профили и устройства"),
                                   (WATCH, "monitor", "Dot на сервере")):
            current = ' aria-current="page"' if active == url else ""
            links += f'<a href="{url}"{current}>{icon(symbol)}{label}</a>'
        brand = f"""<header>{brand}<small>Владелец</small><nav aria-label="Панель владельца">{links}</nav>
                    {logout}</header>"""
        heading = f"""<div class="heading">{heading}
            <a href="{active}" aria-label="Обновить">{icon("arrows-clockwise")}<span>Обновить</span></a></div>"""
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Marvin · {escape(title)}</title><style>{STYLE}</style>
    <body class="{'panel' if active else 'standalone'}">{brand}
    <main>{heading}{body}</main>{script}</body></html>"""


def local_time(timestamp):
    utc = datetime.fromtimestamp(timestamp, timezone.utc)
    return f'<time datetime="{utc.isoformat()}">{utc:%d.%m %H:%M:%S UTC}</time>'


def dashboard(state, trusted, csrf, registration):
    from .n8n.owner import ADMIN, RENEW, SESSION

    token = f'<input type="hidden" name="csrf" value="{csrf}">'
    until = state["until"]
    if until:
        status = '<span class="badge good">Активна</span>'
        remaining = max(0, int(until - state["now"]))
        visual = f"""<div class="timer" data-remaining="{remaining}">
            <canvas width="540" height="540" aria-hidden="true"></canvas>
            <strong role="timer">{remaining//3600:02}:{remaining//60%60:02}:{remaining%60:02}</strong>осталось</div>"""
        info = f"""<p>Полный доступ root действует до {local_time(until)}</p>
            <form method="post" action="{ADMIN}" class="actions">{token}
            <a class="button primary" href="{RENEW}">{icon("clock")}Продлить</a>
            <button name="revoke" value="root" class="danger" title="Остановить только root">
            {icon("stop-circle")}Остановить root</button></form>
            <small>Для продления нужна новая подпись.</small>"""
    else:
        status = '<span class="badge">Неактивна</span>'
        visual = f'<img class="shield" alt="" src="data:image/webp;base64,{SHIELD}">'
        info = f"""<p>Команды и полный доступ root на 2 часа для клиентов MCP.</p>
            <a class="button primary" href="{SESSION}">Перейти к подписи{icon("caret-right")}</a>"""
    cards = ""
    for pin in sorted(trusted):
        cards += f"""<details class="pin" data-pin="{pin}"><summary>{icon("key")}
            <span class="identity"><span class="name">Браузер</span>
            <span class="verified" hidden>{icon("check-circle")}Привязан</span>
            <code>{pin[:6]}…{pin[-4:]}</code></span>{icon("caret-down")}</summary>
            <div class="inside"><small>Отпечаток ключа</small><code>{pin}</code>
            <details class="public" hidden><summary>Открытый ключ браузера</summary><code></code></details>
            <form method="post">{token}<p>После отзыва для подписи понадобится повторная привязка.</p>
            <button class="danger" name="remove" value="{pin}">Отозвать ключ</button></form></div></details>"""
    rights = ""
    if state["admin"]:
        rights += '<button name="revoke" value="admin" class="danger">Отозвать стандартное администрирование</button>'
    if state["commands"]:
        rights += '<button name="revoke" value="all" class="danger">Отозвать все права команд</button>'
    return f"""<section class="session"><div><div class="caption"><h2>Автономная сессия</h2>{status}</div>
            <div class="live">{info}</div>
            <p class="expired" hidden>Срок сессии истёк. <a href="{ADMIN}">Обновить состояние</a></p></div>
            {visual}</section>
        <section aria-labelledby="browsers"><h2 id="browsers">Доверенные браузеры</h2>
        {registration}<div id="pins">{cards or '<p>Пока нет привязанных браузеров.</p>'}</div></section>
        <details class="rights"><summary>{icon("shield-check")}Управление правами{icon("caret-down")}</summary>
        <p>Обычные команды · {'разрешены' if state['commands'] else 'запрещены'}</p>
        <p>Стандартное администрирование · {'разрешено' if state['admin'] else 'запрещено'}</p>
        <form method="post" class="actions">{token}{rights}</form></details>"""
