"""Publish an isolated acceptance report and exercise the real category controls."""

import argparse
import json
import os
import tempfile
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from control_center_capture import click, visual_item, close_panel
from dot_companion_evidence import Capture, rect, until, wait
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.core.storage import Store
from marvin.dot.contracts import Report
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def edition(now):
    earlier = now - timedelta(minutes=3)
    cards = [
        {
            "category": "system",
            "title": "Оперативная память",
            "text": "Последний замер сохранён в журнале. Его можно сравнить с предыдущими наблюдениями.",
            "provenance": "Приёмочный профиль · журнал измерений",
            "observed_at": earlier,
            "fresh_for_seconds": 120,
            "rich_response": {
                "version": 1,
                "blocks": [
                    {
                        "type": "metrics",
                        "items": [
                            {"label": "Занято", "value": 12.6, "unit": "ГБ"},
                            {"label": "Всего", "value": 32, "unit": "ГБ"},
                        ],
                    },
                    {
                        "type": "chart",
                        "kind": "line",
                        "title": "Память за пять измерений",
                        "unit": "ГБ",
                        "labels": ["−8 мин", "−6 мин", "−4 мин", "−2 мин", "Замер"],
                        "series": [
                            {"name": "Занято", "values": [10.2, 12.1, 11.3, 13.4, 12.6]}
                        ],
                    },
                ],
            },
        },
        {
            "category": "projects",
            "title": "Приёмка Daily Briefing",
            "text": "Три сценария чтения сводки в двух профилях оформления.",
            "provenance": "Приёмочный профиль · план проверки",
            "observed_at": earlier,
            "rich_response": {
                "version": 1,
                "blocks": [
                    {
                        "type": "table",
                        "columns": ["Сценарий", "Результат"],
                        "rows": [
                            ["Чтение текста", "Проверено"],
                            ["Переход по категории", "Проверено"],
                            ["Живая публикация", "Ожидает проверки"],
                        ],
                    },
                    {"type": "progress", "label": "Проверено сценариев", "value": 67},
                ],
            },
            "links": [
                {
                    "label": "Открыть задачу R1.6",
                    "url": "https://github.com/Troyevv/Marvin/issues/29",
                }
            ],
        },
        {
            "category": "news",
            "title": "События в MCP",
            "text": "Документация описывает регистрацию подписки и проверку получателя.",
            "provenance": "OpenAI Developers",
            "observed_at": earlier,
            "rich_response": {
                "version": 1,
                "blocks": [
                    {
                        "type": "markdown",
                        "text": "**Регистрация** начинается с выбора события. Получатель подтверждает адрес одноразовым проверочным ответом. [Открыть документацию MCP Events](https://developers.openai.com/plugins/build/mcp-events).",
                    }
                ],
            },
            "links": [
                {
                    "label": "Документация источника",
                    "url": "https://developers.openai.com/plugins/build/mcp-events",
                }
            ],
        },
    ]
    return Report(
        version=1,
        briefing_id="rich-acceptance",
        timezone="UTC",
        generated_at=earlier,
        valid_until=earlier + timedelta(hours=1),
        cards=cards,
    )


def exercise(profile, directory):
    app = QApplication([])
    with ExitStack() as stack:
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(RuntimePanel, "tick", lambda self: None))
        dot, core = Store(path, "dot"), Store(path, "core")
        stack.callback(core.close)
        stack.callback(dot.close)
        service = Service(dot, core)
        service.configure({"allowed": ["system", "projects", "news"]})
        service.publish(edition(datetime.now(UTC)), lambda: None)
        (path / "appearance.json").write_text(
            json.dumps({"assistant": profile, "scale": 100})
        )
        panel = RuntimePanel(Mock(), LocalAccess(), path, Mock(), Mock(), "")
        stack.callback(close_panel, panel)

        def local(op, fields, callback=None, **kwargs):
            if op == "dot_panel":
                if fields["action"] == "briefing_displayed":
                    service.briefing_displayed(fields["key"])
                    return
                if fields["action"] == "seen":
                    service.seen(fields["key"])
                callback(service.local_snapshot() | {"enabled": True})

        panel.request = local
        panel.display(
            {"pid": os.getpid(), "modules": [{"name": "dot", "state": "running"}]}
        )
        window = panel.window
        # Render the full-size evidence surface even on a smaller CI monitor.
        window.setMaximumWidth(8192)
        window.setMaximumHeight(8192)
        window.show()
        window.resize(1920, 1080)
        window.requestActivate()
        window.go("overview", "", 0)
        panel.dotAction("read", "", {})
        wait(350)
        capture = Capture(window, directory / (profile + ".mp4")) if directory else None
        try:
            click(window, "sharedDot")
            until(
                lambda: (
                    window.property("page") == "briefing"
                    and not visual_item(window, "dotPassage").property("moving")
                )
            )
            wait(650)

            def shot(name):
                if not directory:
                    return
                assert window.grabWindow().save(
                    str(directory / (profile + "-" + name + ".png"))
                )

            shot("briefing")
            for category in ("system", "projects", "news"):
                click(window, "category-" + category)
                wait(650)
                story = visual_item(window, "story-" + category)
                viewport = rect(visual_item(window, "pageScroll"))
                assert abs(rect(story).top() - viewport.top() - 18) < 3, (
                    category,
                    rect(story),
                    viewport,
                )
                assert viewport.intersects(rect(story)), (
                    category,
                    viewport,
                    rect(story),
                )
                assert (
                    visual_item(window, "dailyBriefing").property("selectedCategory")
                    == category
                )
                tag = "stale" if category == "system" else "fresh"
                assert story.property("observation") == tag
                if category == "projects":
                    with patch.object(QDesktopServices, "openUrl") as open_url:
                        click(window, "storyLink-projects-0")
                        assert (
                            open_url.call_args.args[0].toString().endswith("/issues/29")
                        )
                shot(category)
                wait(900 if capture else 25)
                click(window, "backToCategories-" + category)
                wait(650)
            if not capture:
                window.resize(600, 820)
                panel.preference("scale", 125)
                wait(220)
                tile = visual_item(window, "category-calendar")
                tile.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                wait(480)
                daily = visual_item(window, "dailyBriefing")
                assert daily.property("selectedCategory") == "calendar"
                assert not daily.property("wide")
                assert rect(daily).right() <= window.width() + 1
                click(window, "category-projects")
                wait(650)
                story = visual_item(window, "story-projects")
                viewport = rect(visual_item(window, "pageScroll"))
                assert viewport.intersects(rect(story))
                assert rect(story).right() <= window.width() + 1
                # A clipped vector chart must not paint into the title bar or navigation
                # when the actual window scrolls the chart above the viewport.
                chart = visual_item(window, "richChart-1")
                before = window.grabWindow()
                chart.setProperty("paintPlot", False)
                wait(130)
                after = window.grabWindow()
                height = int(viewport.top() * before.devicePixelRatio())
                assert before.copy(0, 0, before.width(), height) == after.copy(
                    0, 0, after.width(), height
                )
            window.closeBriefing()
            wait(1400)
        finally:
            if capture:
                capture.close()
        app.processEvents()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=["marvin", "covas"])
    parser.add_argument("directory", type=Path, nargs="?")
    args = parser.parse_args()
    if args.directory:
        args.directory.mkdir(parents=True, exist_ok=True)
    exercise(args.profile, args.directory)
