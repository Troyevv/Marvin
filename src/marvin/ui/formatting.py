from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt("commonmark", {"html": False, "maxNesting": 20}).enable("table")
# Untrusted content can neither fetch a resource nor create a local control.
MARKDOWN.renderer.rules["image"] = lambda *args: ""

MARKDOWN.renderer.rules["table_open"] = lambda *args: (
    '<table border="1" cellspacing="0" cellpadding="6" style="border-color:#475268">'
)
MARKDOWN.renderer.rules["th_open"] = lambda *args: '<th bgcolor="#303746">'

MODULES = {
    "system": (
        "Система",
        "Диагностика Windows",
        "Оборудование, ресурсы и состояние Windows",
        "WINDOWS",
        "cpu",
    ),
    "edgpt": (
        "EDGPT",
        "Elite Dangerous",
        "Корабль, сессии и игровые данные Elite Dangerous",
        "ELITE DANGEROUS",
        "planet",
    ),
    "desktop": (
        "Desktop",
        "Рабочий стол",
        "Наблюдение и управление рабочим столом",
        "РАБОЧИЙ СТОЛ",
        "cursor",
    ),
}
GRANT_LABELS = {
    "read": "Чтение тестового маркера и состояния ядра",
    "message": "Ответы ChatGPT и квитанции доставки",
    "jobs": "Проверка хранилищ и чтение результата",
    "edgpt_read": "Чтение состояния источника EDGPT",
    "operations": "Планы системных операций",
    "image": "Запрос одного снимка тестового окна",
    "write": "Изменение тестового маркера",
}
EVENTS = {
    "module.enabled": "Модуль включён",
    "module.disabled": "Модуль выключен",
    "grant.enabled": "Доступ разрешён",
    "grant.disabled": "Доступ отключён",
    "message.accept": "Ответ сохранён",
    "job.submit": "Задача создана",
    "job.cancel": "Запрошена отмена",
    "job.succeeded": "Задача завершена",
    "job.cancelled": "Задача отменена",
    "job.failed": "Ошибка задачи",
    "operation.awaiting_approval": "Требуется решение",
    "operation.running": "Начато выполнение",
    "operation.partially_succeeded": "Часть изменений выполнена",
    "operation.needs_review": "Требуется сверка",
    "operation.denied": "Операция отклонена",
    "operation.prepared": "План подготовлен",
    "operation.approved": "План подтверждён",
    "operation.succeeded": "Результат проверен",
    "operation.cancelled": "Операция отменена",
    "operation.failed": "Ошибка выполнения",
    "operation.expired": "Срок плана истёк",
}


def module_rows(modules):
    rows = []
    for m in modules:
        name = m["name"]
        title, short, description, category, icon = MODULES.get(
            name, (name, name, name, "МОДУЛЬ", "cube")
        )
        rows.append(
            dict(
                m,
                title=title,
                short=short,
                description=description,
                category=category,
                icon=icon,
            )
        )
    order = list(MODULES)
    return sorted(
        rows, key=lambda m: order.index(m["name"]) if m["name"] in order else len(order)
    )


def history_rows(page):
    for row in page["items"]:
        row["title"] = row["title"] or EVENTS.get(row["event"], row["event"])
        row["subject"] = GRANT_LABELS.get(row["object_id"], row["object_id"])
        if row["event"].startswith("step."):
            _, ordinal, phase = row["event"].split(".")
            label = {"intent": "Начато изменение", "applied": "Значение проверено"}.get(
                phase, phase
            )
            row["title"] = f"Шаг {int(ordinal) + 1} · {label}"
            row["module"] = "system"
        module = MODULES.get(row["module"], ("Marvin",))[0]
        if row["event"].startswith("grant."):
            summary = GRANT_LABELS.get(row["object_id"], row["object_id"])
        elif row["event"].startswith("module."):
            summary = MODULES.get(row["object_id"], (row["object_id"],))[0]
        elif row["kind"] == "message":
            summary = "Ответ через MCP"
        else:
            summary = module + (
                " · системная операция"
                if row["event"].startswith(("operation.", "step."))
                else " · фоновая задача"
            )
        row["summary"] = summary
    return page


def markdown_blocks(text):
    """Group CommonMark tokens without reparsing, with native tables and code blocks."""
    tokens = MARKDOWN.parse(text)
    blocks = []
    index = 0
    render = lambda items: MARKDOWN.renderer.render(items, MARKDOWN.options, {})
    while index < len(tokens):
        start = index
        token = tokens[index]
        index += 1
        if token.nesting == 1:
            while index < len(tokens):
                final = tokens[index]
                index += 1
                if final.nesting == -1 and final.level == token.level:
                    break
        part = tokens[start:index]
        if token.type == "table_open":
            rows = []
            for cell in part:
                if cell.type == "tr_open":
                    rows.append([])
                elif cell.type == "inline":
                    rows[-1].append(render(cell.children or []))
            blocks.append({"type": "table", "rows": rows})
        elif token.type in {"fence", "code_block"}:
            blocks.append(
                {
                    "type": "code",
                    "text": token.content.removesuffix("\n"),
                    "language": token.info.split()[0][:32]
                    if token.info.strip()
                    else "",
                }
            )
        elif token.type == "heading_open":
            blocks.append(
                {
                    "type": "heading",
                    "level": int(token.tag[1]),
                    "html": render(part[1].children or []),
                }
            )
        elif token.type == "blockquote_open":
            blocks.append({"type": "quote", "html": render(part[1:-1])})
        elif token.type == "hr":
            blocks.append({"type": "rule"})
        else:
            blocks.append({"type": "text", "html": render(part)})
    return blocks
