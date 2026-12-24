"""Only the authenticated local owner can enable sampling, export or a receiver."""

from html import escape
import secrets
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from starlette.responses import RedirectResponse

from .watch_sources import UNITS


def panel(owner, token, fields, path):
    from .n8n.owner import ADMIN, HEADERS, page

    challenges = owner.session(token)
    if challenges is None:
        raise ValueError("permission_denied")
    watch = owner.shell.core.registry.gateway.devices.watch
    policy = watch.policy
    generation = (policy["generation"], policy["paused"]) if policy else None
    roster = {r["device_id"]: r for r in watch.devices.roster()}
    devices = {r.device_id: r.digest for r in watch.devices.clients() if r.device_id in roster} if roster else {}
    if fields is not None:
        saved = challenges.pop(fields.get("challenge", ""), None)
        if saved != (path, generation, devices):
            raise ValueError("permission_denied")
        choice = fields["choice"]
        if choice == "enable" and not policy:
            zone = fields["zone"]
            try:
                ZoneInfo(zone)
            except ZoneInfoNotFoundError:
                raise ValueError("invalid_argument") from None
            selected = {k for k, v in fields.items() if v == "on"}
            units = sorted(selected.intersection(UNITS))
            watched = {k: v for k, v in devices.items() if "monitor_" + k in selected}
            share = {k: v for k, v in devices.items() if "share_" + k in selected}
            if (not units and not watched and not selected.intersection({"resources", "n8n"})
                    or len(watched) + len(units) > 31):
                raise ValueError("invalid_argument")
            watch.configure(dict(units=units, resources="resources" in selected, n8n="n8n" in selected,
                                 devices=watched, share=share, zone=zone))
        elif policy and choice == "disable":
            watch.configure()
        elif policy and choice == "withdraw":
            watch.reset()
        elif policy and choice in {"pause", "resume"}:
            watch.pause(choice == "pause")
        elif policy and choice.startswith("approve_"):
            watch.approve(watch.pending_url, choice.removeprefix("approve_"))
        elif policy and choice.startswith("reject_"):
            watch.reject(watch.pending_url, choice.removeprefix("reject_"))
        else:
            raise ValueError("invalid_argument")
        return RedirectResponse(owner.origin + path, 303, headers=HEADERS)

    nonce = secrets.token_urlsafe(32)
    # Waiting for the connector must not evict pending command approvals.
    for key, value in list(challenges.items()):
        if value[0] == path:
            del challenges[key]
    if len(challenges) >= 8:
        challenges.pop(next(iter(challenges)))
    challenges[nonce] = (path, generation, devices)

    def option(key, text, checked=False):
        mark = " checked" if checked else ""
        return f'<label><input style="width:auto" type="checkbox" name="{key}"{mark}> {escape(text)}</label><br>'

    def button(action, label, style=""):
        return f'<button name="choice" value="{escape(action)}" class="{style}">{label}</button>'

    body = f'<form method="post"><input type="hidden" name="challenge" value="{nonce}">'
    refresh = False
    if not policy:
        watch.bind()
        body += """<aside>Наблюдение выключено. После включения все клиенты MCP с правом
        server_read смогут читать выбранные показатели и отчёт Dot. Команды и журналы сюда не входят.</aside>
        <p>Проверка каждые 45 секунд. До 8 новых событий в сутки, интервал от 5 минут.
        С 22 до 7 часов уведомления не отправляются.</p>
        <label>Часовой пояс<input name="zone" value="Europe/Moscow" required maxlength="64"></label>"""
        body += option("resources", "Процессор, память, диск и температура", True)
        body += option("n8n", "Готовность настроенного n8n", True)
        body += "<h2>Службы</h2>" + "".join(option(k, v, True) for k, v in UNITS.items())
        for key in devices:
            label = roster[key]["label"] + " · " + key[:8]
            body += "<h2>" + escape(label) + "</h2>"
            body += option("share_" + key, "Передавать на этот ПК сводку для брифинга и отчёт Dot")
            body += option("monitor_" + key, "Сообщать о потере связи после 3 минут")
        body += button("enable", "Включить выбранное", "primary")
    else:
        body += "<p>Сервер · " + escape(watch.devices.server) + "</p>"
        if watch.enabled():
            status = watch.summary()
            body += "<aside>" + ("Пауза" if status.paused else "Наблюдение включено")
            body += " · " + ("Dot подключён" if status.subscribed else "Нет подписки Dot") + "</aside>"
            if watch.pending_url:
                body += "<h2>Разрешить получение событий сервера?</h2><p>" + escape(watch.pending_url) + "</p>"
                body += button("approve_" + watch.proposal_token, "Разрешить", "primary")
                if watch.indefinite_token:
                    body += button("approve_" + watch.indefinite_token, "Разрешить бессрочно")
                body += button("reject_" + watch.proposal_token, "Отклонить")
                body += "<p>Согласие на этот адрес сохранится до отзыва. Доступны только выбранные данные.</p>"
            else:
                refresh = not status.subscribed
                body += "<p>Для регистрации оставьте страницу открытой и запросите в Dot событие marvin.context.significant_event для сервера.</p>"
            body += f"<p>Осталось событий за сутки · {status.remaining}. Тишина с 22 до 7 ({escape(policy['zone'])}).</p>"
            body += "<p>Показатели · " + escape(", ".join(policy["units"] +
                    [k for k in ("resources", "n8n") if policy[k]])) + "</p>"
            for k, label in (("share", "Брифинг"), ("devices", "Связь")):
                body += "<p>" + label + " · " + escape(", ".join(
                    roster[key]["label"] + " " + key[:8] for key, digest in policy[k].items()
                    if devices.get(key) == digest) or "нет устройств") + "</p>"
            body += button("resume", "Возобновить") if status.paused else button("pause", "Пауза на обслуживание")
            body += button("withdraw", "Отозвать подписку")
        else:
            body += "<p>Право чтения изменилось. Выключите наблюдение и заново выберите источники.</p>"
        body += '<details><summary>Изменить источники или отключить</summary><p>Подписка и локальная история сервера будут удалены.</p>'
        body += button("disable", "Отключить и сбросить", "danger") + "</details>"
    response = page("Dot на сервере", body + f'</form><p><a href="{path}">Обновить</a> · <a href="{ADMIN}">Назад</a></p>')
    if refresh:
        response.headers["Refresh"] = "4"
    return response
