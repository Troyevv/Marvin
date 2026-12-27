"""Private owner page for personal and shared equipment."""

from html import escape
import secrets

from starlette.responses import RedirectResponse

from . import enrollment, household, personal_findings


def panel(owner, token, fields, path):
    from .n8n.owner import HEADERS, page

    challenges = owner.session(token)
    if challenges is None:
        raise ValueError("permission_denied")
    devices = owner.shell.core.registry.gateway.devices
    family = devices.store.run(household.read)
    roster = devices.roster(family)
    ids = {row["device_id"] for row in roster}
    credentials = {row.device_id: row.digest for row in devices.clients() if row.device_id in ids} if ids else {}
    link = devices.private_link
    network = devices.private_network
    ticket = link.ticket if link else None
    state = (path, family.generation, credentials, ticket.invitation if ticket else None,
             bool(network and network.enabled))
    if fields is not None:
        if (set(fields) != {"challenge", "action", "target", "value"}
                or challenges.pop(fields["challenge"], None) != state):
            raise ValueError("permission_denied")
        try:
            action, target, value = fields["action"], fields["target"], fields["value"]
            if action == "enable" and network and not network.enabled:
                network.set_enabled(True)
            elif action == "disable" and network and network.enabled:
                network.set_enabled(False)
            elif action == "offer" and link and (value in family.profiles or value == "shared"):
                link.offer(value)
            elif action == "cancel" and link:
                link.ticket = None
            elif action == "forget" and target in credentials:
                devices.store.run(enrollment.forget, target, credentials[target])
                from .phone_review import forget
                forget(devices,target)
                devices.sessions.pop(target, None)
                devices.watch.closed(target, True)
            else:
                devices.store.run(household.change, family.generation, credentials, action, target, value)
                if action == "assign":
                    personal_findings.forget(devices.watch, target)
                    from .phone_review import forget
                    forget(devices,target)
                if action == "remove" and target in devices.watch.briefings.profiles:
                    from . import editions
                    devices.store.run(editions.withdraw, target)
                    devices.watch.briefings.profiles.pop(target)
                    devices.watch.save()
                if link and action == "remove" and ticket and ticket.group == target:
                    link.ticket = None
        except ValueError as exc:
            message = {"duplicate_name": "Такое имя уже есть. Выберите другое.",
                       "profile_in_use": "Сначала перенесите устройства этого профиля.",
                       "stale_revision": "Данные изменились. Обновите список."}.get(
                           str(exc), "Начните имя с буквы или цифры. Допустимы пробел, точка, дефис и подчёркивание.")
            return page("Изменения не сохранены", f'<p>{message}</p><a href="{path}">Вернуться к профилям</a>')
        return RedirectResponse(owner.origin + path, 303, headers=HEADERS)

    nonce = secrets.token_urlsafe(32)
    for key, value in list(challenges.items()):
        if value[0] == path:
            del challenges[key]
    if len(challenges) >= 8:
        challenges.pop(next(iter(challenges)))
    challenges[nonce] = state

    def form(action, target, controls, submit, style=""):
        return f"""<form method="post"><input type="hidden" name="challenge" value="{nonce}">
        <input type="hidden" name="action" value="{action}"><input type="hidden" name="target" value="{target}">
        {controls}<button class="{style}">{submit}</button></form>"""

    def name_field(value=""):
        return f'<label>Имя профиля<input name="value" value="{escape(value)}" maxlength="48" required></label>'

    body = f"""
    <aside>Назначьте личную технику членам семьи, а общую оставьте для всех.
    ChatGPT видит все профили. Разрешения устройств сохраняются.</aside>
    <h2>Профили семьи · {len(family.profiles)}</h2>"""
    for key, name in family.profiles.items():
        count = sum(row["profile_id"] == key for row in roster)
        body += f'<details><summary><b>{escape(name)}</b> · {count} шт.</summary>'
        body += form("rename", key, name_field(name), "Сохранить имя")
        if not count:
            body += '<details><summary>Удалить профиль</summary>'
            body += form("remove", key, '<input type="hidden" name="value" value="">', "Подтвердить удаление", "danger")
            body += "</details>"
        body += "</details>"
    if len(family.profiles) < 32:
        controls = form("create", "", name_field(), "Добавить профиль", "primary")
        body += f"<details><summary>Новый профиль</summary>{controls}</details>" if family.profiles else controls
    empty = '<input type="hidden" name="value" value="">'
    if network or link:
        body += invitations(link, network, family, form, empty)
    removable = {row.device_id for row in devices.enrolled() if credentials.get(row.device_id) == row.digest}
    body += '<h2>Устройства</h2><p><b>Marvin Server</b> · общий для всех</p>'
    if not roster:
        body += "<p>К серверу пока не привязаны другие устройства.</p>"
    for row in roster:
        selected = "shared" if row["shared"] else row["profile_id"] or ""
        choices = {"": "Без профиля", "shared": "Общее устройство", **family.profiles}
        options = "".join(f'<option value="{key}"{" selected" if key == selected else ""}>{escape(name)}</option>'
                          for key, name in choices.items())
        status = "Занято" if row["busy"] else "В сети" if row["online"] else "Не в сети"
        body += f"""<section style="border-top:1px solid var(--line);margin-top:18px;padding-top:12px">
        <b>{escape(row['label'])}</b> · {status}<br><small>{row['device_id']}</small>"""
        controls = f'<label>Кто пользуется<select style="width:100%" name="value">{options}</select></label>'
        body += form("assign", row["device_id"], controls, "Сохранить")
        if row["device_id"] in removable:
            body += "<details><summary>Отвязать устройство</summary><p>Для возврата понадобится новый код.</p>"
            body += form("forget", row["device_id"], empty, "Подтвердить отвязку", "danger") + "</details>"
        body += "</section>"
    if network and network.enabled:
        body += "<details><summary>Отключить частное подключение</summary><p>Все устройства, добавленные по коду, потеряют связь до повторного включения. Привязки сохранятся.</p>"
        body += form("disable", "", empty, "Отключить", "danger") + "</details>"
    return page("Профили и устройства", body, active=path)


def invitations(link, network, family, form, empty):
    from time import monotonic
    import segno

    heading = "<h2>Подключение нового устройства</h2>"
    if not link:
        if not network.enabled:
            return (heading + f"<p>Разрешить приём устройств в сети {network.address.network}?</p>"
                    + form("enable", "", empty, "Включить подключение по коду"))
        if network.failed:
            return heading + "<aside>Проверьте сетевой адрес сервера и доступность порта 8769.</aside>"
        return heading + "<p>Включаем подключение. Обновите список через несколько секунд.</p>"
    ticket = link.ticket
    if not ticket or not ticket.active:
        choices = {**family.profiles, "shared": "Общее устройство"}
        options = "".join(f'<option value="{key}">{escape(name)}</option>' for key, name in choices.items())
        control = f'<label>Кто пользуется<select name="value" style="width:100%">{options}</select></label>'
        return heading + form("offer", "", control, "Создать код на 3 минуты", "primary")
    seconds = max(0, int(ticket.deadline - monotonic()))
    url = f"marvin://pair/{link.host}#{link.pin}/{ticket.server}/{ticket.invitation}/{ticket.code}"
    svg = segno.make(url, micro=False).svg_inline(scale=4, omitsize=True)
    group = family.profiles.get(ticket.group, "Общее устройство")
    return heading + f"""<p>{escape(group)} · осталось {seconds} с на момент открытия страницы</p>
        <div class="qr">{svg}</div>
        <aside>Одноразовый код <b style="font-size:1.6rem;letter-spacing:3px">{ticket.code}</b><br>
        Откройте Marvin на новом устройстве. Отсканируйте QR-код или используйте ссылку подключения.
        При ручном вводе сначала сверьте отпечаток сервера <code>{link.pin[:16]}</code>.
        Не пересылайте код и ссылку другим людям.</aside>
        <details><summary>Ссылка для подключения</summary>
        <label>Скопируйте в Marvin<input readonly value="{escape(url)}"></label></details>""" + form(
            "cancel", "", empty, "Отменить приглашение")
