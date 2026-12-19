"""Presentation of the updater receipt and Core's current status. No probes or retries."""
import re
import time
from datetime import datetime, timezone

from .feed import VERSION

NAMES = {"media": "Медиа", "system": "Система", "desktop": "Рабочий стол", "edgpt": "EDGPT", "dot": "Dot", "codex": "Codex", "core": "Ядро"}
DOT = ("Запросы", "Сводки", "Инициатива")
PHASES = {"checking": "Проверка выпуска", "preflight": "Проверка места", "download": "Загрузка",
          "verify": "Проверка подписи и файла", "prepare": "Подготовка", "ready": "Перезапуск",
          "install": "Передача установки", "waiting": "Остановка Marvin", "copy": "Копирование профиля", "apply": "Применение пакета",
          "migrate": "Миграция данных", "switch": "Смена профиля", "probe": "Проверка запуска",
          "commit": "Подтверждение установки"}
OUTCOMES = {"installed": "Пакет установлен", "restored": "Предыдущая версия восстановлена",
            "deferred": "Установка отложена", "error": "Установка не началась", "unknown": "Результат не подтверждён"}


def version(value):
    return value if isinstance(value, str) and len(value) <= 48 and VERSION.fullmatch(value) else "—"


def safe_blockers(items):
    result = []
    for item in items[:8] if isinstance(items, list) else ():
        if not isinstance(item, dict) or item.get("reason") != "current_busy":
            continue
        pid, started = item.get("pid"), item.get("started")
        if type(pid) is not int or not 0 < pid <= 0xffffffff:
            continue
        if type(started) not in (int, float) or not 0 < started < 32503680000:
            started = None
        role = item.get("role")
        image = item.get("exe")
        result.append(dict(reason="current_busy", pid=pid, started=started, expired=item.get("expired") is True,
                           role=role if role in ("runtime", "launcher", "panel") else "unknown",
                           exe=image if image in ("Marvin.exe", "python/python.exe", "python/pythonw.exe") else "*.exe"))
    return result


def diagnostic(op, action, rows=()):
    # Only allowlisted facts. Neither exception text nor raw module/connection payloads cross this boundary.
    phase = str(op.get("phase"))
    stamp = op.get("time")
    when = (datetime.fromtimestamp(stamp, timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
            if isinstance(stamp, (int, float)) and 0 < stamp < 32503680000 else "—")
    channel = op.get("channel")
    lines = ["Обновление Marvin", f"Версии: {version(op.get('previous'))} → {version(op.get('target'))}",
             "Канал: " + (channel if channel in ("Stable", "Preview") else "—"),
             "Время: " + when, "Этап: " + (f"{PHASES[phase]} ({phase})" if phase in PHASES else "—"),
             "Итог: " + OUTCOMES[op["outcome"]]]
    if re.fullmatch("[0-9a-f]{32}", str(op.get("id"))):
        lines.append("Операция: " + op["id"])
    if re.fullmatch(r"(?:WinError|errno|HTTP) [0-9]{1,6}|InvalidSignature", str(op.get("code"))):
        lines.append("Код: " + op["code"])
    for item in safe_blockers(op.get("blockers")):
        timeout = "истёк" if item["expired"] else "не истёк"
        lines.append(f"current_busy · {item['role']} · PID {item['pid']} · {item['exe']} · "
                     f"создан (Unix UTC) {item['started'] or '—'} · срок {timeout}")
    lines.extend(row["name"] + ": " + row["label"] for row in rows)
    return "\n".join([*lines, "Дальше: " + action])


def error_code(exc):
    if getattr(exc, "winerror", None):
        return f"WinError {exc.winerror}"
    if getattr(exc, "errno", None):
        return f"errno {exc.errno}"
    return ""


def dot_state(status):
    phase = status.get("state")
    expiry = status.get("lease_expires_at")
    if phase == "expired" or isinstance(expiry, (float, int)) and expiry <= time.time():
        return "error", "Подписка истекла"
    if phase == "registered" and status.get("subscribed"):
        return "ok", "Подключено"
    if phase in ("verifying", "approved", "waiting_approval"):
        return "waiting", "Ждём разрешения" if phase == "waiting_approval" else "Проверяется"
    if phase in ("idle", "unsubscribed", "revoked", "permission_error") and not any(
        status.get(k) for k in ("approved", "consent_saved", "subscribed", "registered_at", "lease_expires_at")
    ):
        return "off", "Не настроено"
    return "error", "Нужно восстановить" if phase == "restore_required" else "Недоступно"


def present(op, current, core, ui, profile, stores, modules, tunnel, subscriptions):
    rows = []

    def add(name, state, label, dest=""):
        rows.append(dict(name=name, state=state, label=label, dest=dest))

    add("Ядро и интерфейс", "ok" if core and ui else "waiting", "Работают" if core and ui else "Проверяется")
    add("Рабочий профиль", "ok" if profile else "error", "Доступен" if profile else "Недоступен")
    missing = (set(op.get("stores", ())) | {"core"}) - set(stores)
    if missing:
        for name in sorted(missing):
            add("Хранилище · " + NAMES.get(name, "Модуль"), "error", "Недоступно", "storage")
    else:
        add("Хранилища", "ok", "Доступны")

    by_name = {m["name"]: m for m in modules}
    ready = []
    for key in sorted(set(by_name) | set(op.get("running", ()))):
        module = by_name.get(key, {})
        state = module.get("state")
        title = NAMES.get(key, "Модуль")
        if state in ("starting", "stopping"):
            add(title, "waiting", "Проверяется")
        elif module.get("paused") or state == "stopped":
            add(title, "off", "Приостановлен" if module.get("paused") else "Выключен")
        elif state == "running" and module.get("ready") is False:
            if module.get("reason") in ("codex_checking", "codex_stale"):
                add(title, "waiting", "Проверяется")
            elif module.get("reason") == "codex_missing" and key not in op.get("running", ()):
                add(title, "off", "Не настроено")
            else:
                add(title, "error", "Недоступен", key if key in NAMES else "modules")
        elif state == "running" and not module.get("error"):
            ready.append(title)
        else:
            add(title, "error", "Недоступен", key if key in NAMES else "modules")
    if ready:
        add("Модули · " + ", ".join(ready), "ok", "Работают" if len(ready) > 1 else "Работает")
    elif not by_name:
        add("Модули", "waiting", "Проверяется")

    phase = tunnel.get("phase") or tunnel.get("channel")
    if tunnel.get("configured") is False:
        add("Подключение ChatGPT", "off", "Не настроено")
    elif tunnel.get("disabled"):
        add("Подключение ChatGPT", "off", "Выключено")
    elif tunnel.get("error") or str(tunnel.get("mcp_probe")).startswith(("degraded/", "error/")):
        add("Подключение ChatGPT", "error", "Недоступно", "connection")
    elif tunnel.get("client_readiness") == "not_ready":
        add("Подключение ChatGPT", "waiting", "Проверяется")
    elif phase in ("connected", "recent_activity"):
        add("Подключение ChatGPT", "ok", "Подключено")
    elif phase in ("connecting", "retrying", "unknown", None):
        add("Подключение ChatGPT", "waiting", "Проверяется")
    else:
        add("Подключение ChatGPT", "error", "Недоступно", "connection")
    if by_name.get("dot", {}).get("state") == "running":
        channels = [dot_state(s) for s in subscriptions]
        if not channels:
            add("Подписки Dot", "error", "Недоступны", "dot")
        elif all(state == "off" for state, _ in channels):
            add("Подписки Dot", "off", "Не настроены")
        else:
            for name, (state, label) in zip(DOT, channels):
                add("Dot · " + name, state, label, "dot" if state == "error" else "")

    outcome = op["outcome"]
    if version(current) == "—" or current != op.get("target" if outcome == "installed" else "previous"):
        outcome = "unknown"
    if outcome != "installed":
        status, title = "error", OUTCOMES[outcome]
        action = "Проверьте версию и данные. Сохраните диагностику перед следующей попыткой."
    elif any(r["state"] == "error" for r in rows):
        status, title = "partial", "Marvin запущен частично"
        action = "Проверьте отмеченные компоненты и повторите проверку готовности."
    elif any(r["state"] == "waiting" for r in rows):
        status, title = "waiting", "Проверяем готовность Marvin"
        action = "Дождитесь запуска компонентов. Повторная проверка не запускает установку."
    else:
        status, title, action = "ready", "Marvin готов к работе", "Можно продолжить работу."
    return dict(status=status, title=title, action=action, outcome=OUTCOMES[outcome], rows=rows,
                current=version(current), target=version(op.get("target")),
                channel=op.get("channel") if op.get("channel") in ("Stable", "Preview") else "—",
                diagnostic=diagnostic(dict(op, outcome=outcome), action, rows))
