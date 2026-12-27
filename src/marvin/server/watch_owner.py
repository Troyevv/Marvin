"""Only the authenticated local owner can enable sampling, export or a receiver."""

from html import escape
import secrets
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from starlette.responses import RedirectResponse

from .watch_sources import UNITS
from . import household
from .briefings import local


# While awaiting a receiver, never reload over a time picker or unsaved profile settings.
WAIT_SCRIPT = """
const timer = setTimeout(() => location.reload(), 4000);
for (const type of ['focusin', 'input', 'change', 'click', 'pointerdown', 'keydown']) {
    document.addEventListener(type, () => {
        clearTimeout(timer);
        document.getElementById('wait-hint').hidden = false;
    }, {capture: true, once: true});
}
"""


def family_panel(channel, family, roster, nonce, button):
    channel.reconcile()
    connected = bool(channel.sub)
    badge = '<span class="badge good">Dot подключён</span>' if connected else '<span class="badge">Нет подписки</span>'
    hidden = f'<input type="hidden" name="challenge" value="{nonce}">'
    body = f'<div class="caption"><h2>Брифинги семьи</h2>{badge}</div>'
    body += '<p>Один выпуск на личных устройствах профиля. Время по Москве. Общая задача Dot получает данные всех включённых профилей. На общем ТВ личных выпусков нет.</p>'
    if not family.profiles:
        body += "<p>Сначала добавьте личный профиль в разделе «Профили и устройства».</p>"
    if channel.pending_url:
        body += f'<form method="post">{hidden}<h2>Разрешить получение брифингов?</h2><p>{escape(channel.pending_url)}</p>'
        body += button("family_accept_" + channel.proposal_token, "Разрешить", "primary")
        if channel.indefinite_token:
            body += button("family_accept_" + channel.indefinite_token, "Разрешить бессрочно")
        body += button("family_reject_" + channel.proposal_token, "Отклонить") + "</form>"
    elif channel.profiles and not connected:
        body += "<aside>После согласования перехода приостановите прежнюю задачу брифинга. Подключите в Dot событие marvin.briefing.requested для сервера. Оставьте страницу открытой для подтверждения.</aside>"
    if connected or channel.consent:
        body += f'<form method="post">{hidden}' + button("family_revoke", "Отозвать подписку брифингов") + "</form>"
    labels = {"idle": "Первый выпуск ещё не запрошен", "waiting": "В очереди", "delivered": "Запрос доставлен",
              "running": "Dot готовит выпуск", "retry": "Повторяем доставку", "expired": "Время ожидания истекло",
              "cancelled": "Запрос отменён", "published": "Выпуск готов"}
    for profile, name in family.profiles.items():
        item = channel.profiles.get(profile)
        status = channel.state(profile)
        body += f'<hr><form method="post">{hidden}<input type="hidden" name="profile" value="{profile}">'
        body += f'<h2>{escape(name)}</h2>'
        names = [escape(row["label"]) for row in roster.values() if row["profile_id"] == profile]
        body += '<p>' + (", ".join(names) or "Нет личных устройств") + '</p>'
        if item and status:
            timing = "Вручную" if status["manual"] else "Ежедневно в " + item["hour"]
            received = item.get("task", {}).get("received")
            when = local(received).strftime(" · %d.%m %H:%M") if received else ""
            body += f'<p>{timing} · {labels[status["state"]]}{when}</p>'
            body += '<div class="actions">'
            if status["state"] in {"waiting", "retry", "delivered", "running"}:
                body += button("family_cancel", "Отменить запрос")
            elif connected:
                body += button("family_request", "Обновить брифинг", "primary")
            body += button("family_off", "Отключить", "danger") + '</div><details><summary>Время и исследования</summary>'
        elif item:
            body += '<p>Расписание приостановлено.</p>'
        else:
            body += '<p>Брифинг выключен. При включении Dot сможет использовать показатели личных устройств, сервера и разрешённые категории подключённого ПК.</p>'
        checked = " checked" if item and item.get("research") else ""
        body += (f'<label><input type="checkbox" name="research" style="width:auto"{checked}> '
                 'Искать проблемы с зарядом, памятью и нагревом телефона и планшета</label>'
                 '<p>Общий канал исследований Dot. До 8 личных находок за 7 дней. '
                 'При отключении поиска они удаляются.</p>')
        hour = item["hour"] if item else "09:00"
        body += f'<div class="actions"><input aria-label="Время по Москве" name="hour" style="width:auto" type="time" required value="{hour}">'
        body += button("family_on", "Сохранить" if item else "Включить брифинг", "primary") + '</div>'
        body += ('</details>' if item and status else '') + '</form>'
    return body + '<hr><h2>Наблюдение за сервером</h2>'


def family_action(channel, fields):
    choice = fields["choice"]
    if choice.startswith("family_accept_"):
        channel.approve(channel.pending_url, choice.removeprefix("family_accept_"))
    elif choice.startswith("family_reject_"):
        channel.reject(channel.pending_url, choice.removeprefix("family_reject_"))
    elif choice == "family_revoke":
        channel.reset()
    elif choice == "family_request":
        channel.request(fields["profile"])
    elif choice == "family_cancel":
        task = channel.profiles[fields["profile"]]["task"]
        if task["state"] in {"waiting", "retry", "delivered", "running"}:
            task["state"] = "cancelled"
            channel.watch.save()
    elif choice in {"family_on", "family_off"}:
        channel.configure(fields["profile"], fields["hour"] if choice == "family_on" else None)
        if choice == "family_on":
            item = channel.profiles[fields["profile"]]
            item["research"] = fields.get("research") == "on"
            if not item["research"]:
                item.pop("incidents", None)
                item.pop("reports", None)
            channel.watch.save()
    else:
        raise ValueError("invalid_argument")


def panel(owner, token, fields, path):
    from .n8n.owner import HEADERS, page

    challenges = owner.session(token)
    if challenges is None:
        raise ValueError("permission_denied")
    watch = owner.shell.core.registry.gateway.devices.watch
    policy = watch.policy
    family = watch.store.run(household.read)
    channel = watch.briefings
    generation = (policy["generation"], policy["paused"], family.generation,
                  tuple((k, v["key"], v["hour"], v.get("task", {}).get("id"))
                        for k, v in channel.profiles.items())) if policy else None
    roster = {r["device_id"]: r for r in watch.devices.roster()}
    devices = {r.device_id: r.digest for r in watch.devices.clients() if r.device_id in roster} if roster else {}
    if fields is not None:
        saved = challenges.pop(fields.get("challenge", ""), None)
        if saved != (path, generation, devices):
            raise ValueError("permission_denied")
        choice = fields["choice"]
        if choice.startswith("family_") and watch.enabled():
            family_action(channel, fields)
        elif choice == "enable" and not policy:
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
    if watch.enabled():
        body = family_panel(channel, family, roster, nonce, button) + body
        refresh = refresh or bool(channel.profiles and not channel.sub and not channel.pending_url)
        if channel.pending_url or watch.pending_url:
            refresh = False
    body += "</form>"
    if refresh and family.profiles:
        script_nonce = secrets.token_urlsafe(24)
        body += ('<p id="wait-hint" hidden>Автообновление приостановлено. '
                 'Сохраните изменения или обновите страницу для проверки подписки.</p>'
                 f'<script nonce="{script_nonce}">{WAIT_SCRIPT}</script>')
        response = page("Dot на сервере", body, active=path)
        response.headers["Content-Security-Policy"] += f"; script-src 'nonce-{script_nonce}'"
        return response
    response = page("Dot на сервере", body, active=path)
    if refresh:
        response.headers["Refresh"] = "4"
    return response
