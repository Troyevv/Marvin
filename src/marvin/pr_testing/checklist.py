"""Read the owner-facing checklist as plain text, without rendering PR Markdown."""

import re

from markdown_it import MarkdownIt


def items(body):
    if not isinstance(body, str) or not body:
        return []
    tokens = MarkdownIt("commonmark").parse(body)
    section = False
    result = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.level == 0 and token.tag in ("h1", "h2"):
            section = token.tag == "h2" and tokens[index + 1].content == "Пользовательская приёмка"
        if not section or token.type != "list_item_open" or token.level != 1 or token.markup != "-":
            continue
        if tokens[index + 1].type != "paragraph_open":
            continue
        # The GitHub checkbox is only a list marker. No vote or identity is
        # inferred here, even for checked or repeated items.
        match = re.fullmatch(r"\[[ xX]\]\s+(.+)", tokens[index + 2].content, re.DOTALL)
        if match and (text := match[1].strip()):
            result.append(text)
    return result
