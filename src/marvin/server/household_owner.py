"""Private owner page for personal and shared equipment."""

from html import escape
import secrets

from starlette.responses import RedirectResponse

from . import household


def panel(owner, token, fields, path):
    from .n8n.owner import ADMIN, HEADERS, page

    challenges = owner.session(token)
    if challenges is None:
        raise ValueError("permission_denied")
    devices = owner.shell.core.registry.gateway.devices
    family = devices.store.run(household.read)
    roster = devices.roster(family)
    ids = {row["device_id"] for row in roster}
    credentials = {row.device_id: row.digest for row in devices.clients() if row.device_id in ids} if ids else {}
    state = (path, family.generation, credentials)
    if fields is not None:
        if (set(fields) != {"challenge", "action", "target", "value"}
                or challenges.pop(fields["challenge"], None) != state):
            raise ValueError("permission_denied")
        try:
            devices.store.run(household.change, family.generation, credentials,
                              fields["action"], fields["target"], fields["value"])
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

    body = f"""<p><a href="{ADMIN}">К управлению сервером</a></p>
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
    body += '<h2>Устройства</h2><p><b>Marvin Server</b> · общий для всех</p>'
    if not roster:
        body += "<p>К серверу пока не привязаны другие устройства.</p>"
    for row in roster:
        selected = "shared" if row["shared"] else row["profile_id"] or ""
        choices = {"": "Без профиля", "shared": "Общее устройство", **family.profiles}
        options = "".join(f'<option value="{key}"{" selected" if key == selected else ""}>{escape(name)}</option>'
                          for key, name in choices.items())
        status = "Занято" if row["busy"] else "В сети" if row["online"] else "Не в сети"
        body += f"""<section style="border-top:1px solid #c8dbd8;margin-top:18px;padding-top:12px">
        <b>{escape(row['label'])}</b> · {status}<br><small>{row['device_id']}</small>"""
        controls = f'<label>Кто пользуется<select style="width:100%" name="value">{options}</select></label>'
        body += form("assign", row["device_id"], controls, "Сохранить") + "</section>"
    return page("Профили и устройства", body + f'<p><a href="{path}">Обновить список</a></p>')
