
from marvin.core.language import descriptor
from marvin.ui.language import qt_tr
from marvin.core.language import messages
from marvin.core.catalog import CATALOG
from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt("commonmark", {"html": False, "maxNesting": 20}).enable("table")
# Untrusted content can neither fetch a resource nor create a local control.
MARKDOWN.renderer.rules["image"] = lambda *args: ""

MARKDOWN.renderer.rules["table_open"] = lambda *args: (
    '<table border="1" cellspacing="0" cellpadding="6" style="border-color:#475268">'
)
MARKDOWN.renderer.rules["th_open"] = lambda *args: '<th bgcolor="#303746">'

MODULES = {k: m.ui for k, m in CATALOG.modules.items() if m.ui}


@messages
def GRANT_LABELS():
    return {k: descriptor(p.title) for k, p in CATALOG.permissions.items()}


@messages
def EVENTS():
    return {
        "codex.transfer_authorized": qt_tr("ui.formatting", "Frame transfer to Codex allowed"),
        "codex.turn_accepted": qt_tr("ui.formatting", "External Codex accepted request"),
        "module.enabled": qt_tr("ui.formatting", "Module enabled"),
        "module.disabled": qt_tr("ui.formatting", "Module disabled"),
        "grant.enabled": qt_tr("ui.formatting", "Access granted"),
        "grant.disabled": qt_tr("ui.formatting", "Access disabled"),
        "message.accept": qt_tr("ui.formatting", "Response saved"),
        "job.submit": qt_tr("ui.formatting", "Task created"),
        "job.cancel": qt_tr("ui.formatting", "Cancellation requested"),
        "job.succeeded": qt_tr("ui.formatting", "Task complete"),
        "job.cancelled": qt_tr("ui.formatting", "Task cancelled"),
        "job.failed": qt_tr("ui.formatting", "Task failed"),
        "operation.awaiting_approval": qt_tr("ui.formatting", "Decision required"),
        "operation.running": qt_tr("ui.formatting", "Execution started"),
        "operation.partially_succeeded": qt_tr("ui.formatting", "Some changes complete"),
        "operation.needs_review": qt_tr("ui.formatting", "Review required"),
        "operation.denied": qt_tr("ui.formatting", "Operation denied"),
        "operation.prepared": qt_tr("ui.formatting", "Plan prepared"),
        "operation.approved": qt_tr("ui.formatting", "Plan approved"),
        "operation.session_started": qt_tr("ui.formatting", "Autonomous session opened"),
        "operation.session_authorized": qt_tr("ui.formatting", "Command allowed in session"),
        "operation.session_revoked": qt_tr("ui.formatting", "Autonomous session stopped"),
        "operation.session_expired": qt_tr("ui.formatting", "Autonomous session expired"),
        "operation.succeeded": qt_tr("ui.formatting", "Result verified"),
        "operation.cancelled": qt_tr("ui.formatting", "Operation cancelled"),
        "operation.failed": qt_tr("ui.formatting", "Execution error"),
        "operation.expired": qt_tr("ui.formatting", "Plan expired"),
    }


def module_rows(modules):
    rows = []
    for m in modules:
        name = m["name"]
        title, short, description, category, icon = m.get("ui") or MODULES.get(
            name, (name, name, name, qt_tr("ui.formatting", "MODULE"), "cube")
        )
        rows.append(
            dict(
                m,
                title=descriptor(title),
                short=descriptor(short),
                description=descriptor(description),
                category=descriptor(category),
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
            label = {"intent": qt_tr("ui.formatting", "Change started"), "applied": qt_tr("ui.formatting", "Value verified")}.get(
                phase, phase
            )
            row["title"] = qt_tr("ui.formatting", "Step {0} · {1}").format(int(ordinal) + 1, label)
            row["module"] = "system"
        module = descriptor(MODULES.get(row["module"], ("Marvin",))[0])
        if row["event"].startswith("grant."):
            summary = GRANT_LABELS.get(row["object_id"], row["object_id"])
        elif row["event"].startswith("module."):
            summary = descriptor(MODULES.get(row["object_id"], (row["object_id"],))[0])
        elif row["kind"] == "message":
            summary = qt_tr("ui.formatting", "Response via MCP")
        else:
            summary = module + (
                qt_tr("ui.formatting", " · system operation")
                if row["event"].startswith(("operation.", "step."))
                else qt_tr("ui.formatting", " · background task")
            )
        if "command" in row:
            row["title"] = "CMD" if row["title"] == "cmd" else "Windows PowerShell"
            summary = row.pop("command")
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
            plain_rows = []
            for cell in part:
                if cell.type == "tr_open":
                    rows.append([])
                    plain_rows.append([])
                elif cell.type == "inline":
                    rows[-1].append(render(cell.children or []))
                    plain_rows[-1].append(cell.content)
            blocks.append(
                {
                    "type": "table",
                    "rows": rows,
                    "tsv": "\n".join("\t".join(row) for row in plain_rows),
                }
            )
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


def display_number(value, precision=15):
    """Locale-specific display notation for typed values. The persisted payload stays numeric."""
    from decimal import Decimal

    if value is None:
        return "—"
    if not isinstance(value, (float, int)):
        return str(value)
    if value == 0:
        return "0"
    from marvin.core.language import current
    from PySide6.QtCore import QLocale
    locale = QLocale(current())
    rounded = Decimal(format(value, f".{max(1, min(16, precision))}g"))
    if abs(rounded) < Decimal("0.000001"):
        mantissa, exponent = format(rounded.normalize(), "E").split("E")
        return (mantissa.replace(".", locale.decimalPoint()) + "e" + str(int(exponent))).replace("-", "−")
    grouped = format(rounded, ",f")
    if "." in grouped:
        grouped = grouped.rstrip("0").rstrip(".")
    return grouped.translate(str.maketrans({",": " " if current() == "ru" else locale.groupSeparator(), ".": locale.decimalPoint(), "-": "−"}))


def response_blocks(rich, fallback):
    """Only HTML produced here or by the inert Markdown renderer reaches rich text controls."""
    import html

    blocks = []
    if rich.get("version") == 1:
        for source_index, block in enumerate(rich["blocks"]):
            first = len(blocks)
            kind = block["type"]
            if kind == "markdown":
                blocks.extend(markdown_blocks(block["text"]))
            elif kind == "heading":
                blocks.append(dict(block, html=html.escape(block["text"])))
            elif kind == "table":
                plain = [
                    block["columns"],
                    *[[display_number(v) for v in row] for row in block["rows"]],
                ]
                blocks.append(
                    dict(
                        type="table",
                        rows=[[html.escape(v) for v in row] for row in plain],
                        tsv="\n".join("\t".join(row) for row in plain),
                    )
                )
            else:
                blocks.append(dict(block))
            for part in blocks[first:]:
                part["sourceIndex"] = source_index
    else:
        blocks = markdown_blocks(fallback)
    for block in blocks:
        if block["type"] == "code":
            block["highlight"] = highlight_code(block["text"])
    return blocks


def highlight_code(text):
    import html
    import re

    pattern = r"""(\#[^\n]*|//[^\n]*|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\b\d+(?:\.\d+)?\b|\b(?:def|function|return|import|from|class|if|else|for|in|const|let|true|false|null|None|True|False)\b)"""
    parts = re.split(pattern, text)
    for i in range(1, len(parts), 2):
        token = parts[i]
        color = (
            "#9cabb9"
            if token.startswith(("#", "//"))
            else "#a2d4ba"
            if token[0] in "\"'"
            else "#d8b3ef"
        )
        parts[i] = f'<span style="color:{color}">{html.escape(token)}</span>'
    parts[::2] = [html.escape(s) for s in parts[::2]]
    return '<pre style="margin:0">' + "".join(parts) + "</pre>"


def dot_response_blocks(rich, answer, request):
    """Reuse the RichBody blocks for local request context and the validated answer."""
    from html import escape

    def plain(text):
        return escape(text).replace("\n", "<br>")

    blocks = [
        {"type": "heading", "level": 3, "html": qt_tr("ui.formatting", "Your question")},
        {"type": "quote", "html": plain(request["question"])},
    ]
    completed = request.get("answered_at")
    if completed is not None:
        started = request.get("started_at")
        sent = request.get("created")

        def duration(seconds):
            return display_number(round(seconds, 1)) + qt_tr("ui.formatting", " s")

        times = []
        if started is not None and completed >= started:
            times.append(qt_tr("ui.formatting", "Processing ") + duration(completed - started))
        if sent is not None and completed >= sent:
            times.append(qt_tr("ui.formatting", "Time to response ") + duration(completed - sent))
        if times:
            blocks.append({"type": "text", "html": plain(" · ".join(times))})
    blocks.append(
        {
            "type": "heading",
            "level": 3,
            "html": qt_tr("ui.formatting", "Response") if request["state"] == "answered" else qt_tr("ui.formatting", "Request status"),
        }
    )
    if answer:
        blocks.extend(markdown_blocks(answer))
    if rich:
        blocks.extend(response_blocks(rich, ""))
    return blocks


def response_text(message):
    rich = message.get("rich_response")
    if message.get("origin") == "dot_reply":
        parts = [
            qt_tr("ui.formatting", "Your question"),
            message["dot_request"]["question"],
            message.get("content_markdown", ""),
        ]
        if rich:
            parts.append(response_text({"rich_response": rich}))
        return "\n".join(filter(None, parts))
    if not rich:
        return message.get("content_markdown", "")
    parts = []
    for block in rich["blocks"]:
        kind = block["type"]
        if kind == "metrics":
            parts.extend(
                f"{m['label']}: {display_number(m['value'])} {m['unit']}".rstrip()
                for m in block["items"]
            )
        elif kind == "table":
            parts.extend(
                "\t".join(map(display_number, row))
                for row in [block["columns"], *block["rows"]]
            )
        elif kind == "chart":
            parts.append(block["title"] + " " + block["unit"])
            parts.append("\t".join(["", *block["labels"]]))
            parts.extend(
                "\t".join([s["name"], *map(display_number, s["values"])])
                for s in block["series"]
            )
        elif kind == "progress":
            parts.append(f"{block['label']}: {block['value']:g}%")
        elif kind == "steps":
            parts.extend(
                f"{s['label']} ({s['state']}) {s['detail']}".rstrip()
                for s in block["items"]
            )
        elif kind == "comparison":
            parts.append(
                f"{block['label']}: {block['before']} → {block['after']} {block['unit']}".rstrip()
            )
        else:
            parts.append(block.get("text", "────"))
    return "\n".join(parts)
