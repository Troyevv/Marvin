"""Adapt the existing private VPN portal. No credentials or host addresses in this kit."""

import html
import json
from pathlib import Path
import time

STATE = Path("/run/marvin-failover.json")
MANUAL = Path("/run/marvin-vpn-control/manual")


def snapshot(path=STATE):
    try:
        info = path.lstat()
        if info.st_uid or info.st_mode != 0o100644 or info.st_size > 1024:
            return {}
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or type(data.get("ts")) is not int or not 0 <= time.time() - data["ts"] < 40:
            return {}
        if data.get("active") not in ("adguard", "amnezia", "off", "unknown"):
            return {}
        if not all(type(data.get(k)) is bool for k in ("amnezia", "adguard", "manual")):
            return {}
        return {k: data[k] for k in ("active", "adguard", "amnezia", "manual", "ts")}
    except (OSError, ValueError):
        return {}


def describe(v):
    active = v.get("active")
    if not v:
        return ("Нет данных", "Статус неизвестен", "Статус неизвестен", "Нет свежей проверки", False)
    if active == "off":
        return ("Пауза", "Отключён", "Отключена", "VPN выключен", False)
    mode = "Ручной выбор" if v["manual"] else "Авторежим"
    ok = active in ("adguard", "amnezia") and v[active]
    title = ("AdGuard" if active == "adguard" else "AmneziaWG") if ok else "Нет связи"
    a = "Активен" if ok and active == "adguard" else ("Доступен" if v["adguard"] else "Нет связи")
    b = "Активна" if ok and active == "amnezia" else ("Резерв готов" if v["amnezia"] else "Нет связи")
    return title, a, b, mode, ok


def request_mode(action):
    if action not in ("reserve", "auto"):
        raise ValueError()
    pinned = action == "reserve"
    if pinned:
        current = snapshot()
        if not current.get("amnezia") or current["active"] not in ("adguard", "amnezia"):
            raise ValueError()
        MANUAL.touch(mode=0o600)
    else:
        MANUAL.unlink(missing_ok=True)
    # Acknowledge the controller's observed route, not the mere existence of a request.
    end = time.monotonic() + 16
    while time.monotonic() < end:
        v = snapshot()
        if v.get("manual") is pinned and v["active"] in ("adguard", "amnezia"):
            if not pinned or (v["active"] == "amnezia" and v["amnezia"]):
                return
            break
        time.sleep(0.25)
    if pinned:
        MANUAL.unlink(missing_ok=True)
    raise RuntimeError()


STYLE = """
main{max-width:560px;margin:20px auto}h1{font-size:30px;letter-spacing:-.7px;margin:12px 0}
h2{font-size:19px;margin:0}article{padding:20px}p{margin:8px 0 14px}
.flow{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.mode{color:#a7cef9;font-size:13px;border:1px solid #395571;border-radius:20px;padding:4px 10px}
.provider{padding:13px 0;border-top:1px solid #33404e}
.provider small{display:block;color:#aab8ca;margin-top:3px}
.provider strong{font-size:14px}.lead{font-weight:650;font-size:22px}
.primary{background:#98cbff;color:#0f2237;border-color:#98cbff;font-weight:650}
button:hover{filter:brightness(1.09)}button:focus-visible,a:focus-visible{outline:3px solid #9bcaff;outline-offset:3px}
.note{font-size:14px;line-height:1.55}.danger{background:#34232b;border-color:#78434c;color:#ffd2d4}
@media(max-width:420px){main{margin:6px auto;padding:12px}article{padding:15px}.flow{gap:6px}h1{font-size:26px}}
"""


def panel(d, csrf, message=""):
    def button(action, label, cls=""):
        return (
            f'<form method="post"><input type="hidden" name="csrf" value="{html.escape(csrf, quote=True)}">'
            f'<button class="{cls}" name="action" value="{action}">{label}</button></form>'
        )

    v = snapshot()
    title, a, b, mode, ok = describe(v)
    lead = "Трафик через " + title if ok else title

    def row(name, role, value, healthy):
        color = "ok" if healthy else "muted"
        return (
            f'<div class="flow provider"><div><b>{name}</b><small>{role}</small></div>'
            f'<strong class="{color}">{value}</strong></div>'
        )

    body = (
        f'<article><div class="flow"><span class="lead">{lead}</span><span class="mode">{mode}</span></div>'
        '<p class="muted note">Проверка DNS и HTTPS каждые 10 секунд</p>'
    )
    body += row("AdGuard · Berlin", "Основной канал", a, v.get("adguard"))
    body += row("AmneziaWG", "Резервный канал", b, v.get("amnezia"))
    if message:
        body += '<p class="warn note" role="status">' + html.escape(message) + "</p>"
    if d.get("manual") or v.get("manual"):
        body += '<p class="muted note">Выбрана AmneziaWG. При сбое используется доступный AdGuard. После перезагрузки включится авторежим.</p>'
        body += button("auto", "Вернуть авторежим", "primary")
    elif v.get("active") in ("adguard", "amnezia"):
        body += '<p class="muted note">При сбое AdGuard трафик перейдёт на AmneziaWG. После трёх успешных проверок вернётся на AdGuard.</p>'
        if v.get("amnezia"):
            body += button(
                "reserve",
                "Оставить AmneziaWG вручную" if title == "AmneziaWG" else "Перейти на AmneziaWG",
                "primary",
            )
        else:
            body += '<p class="warn note">Ручной переход станет доступен после проверки резерва.</p>'
    body += '<p class="note"><a href="/">Обновить статус</a></p></article>'
    body += (
        '<article><h2>Управление VPN</h2><p class="muted note">Автозапуск AdGuard '
        + ("включён" if d["autostart"] else "выключен")
        + "</p>"
    )
    if d["service"]:
        body += '<p class="warn note">Пауза отключит оба канала. Трафик может пойти напрямую, а удалённое управление стать недоступным.</p>'
        body += button("off", "Отключить на 2 минуты", "danger")
    else:
        body += button("on", "Включить VPN", "primary")
        if d["pending"]:
            body += '<p class="warn note">Запланировано автоматическое включение.</p>' + button(
                "keep_off", "Оставить выключенным", "danger"
            )
    return body + "</article>"
