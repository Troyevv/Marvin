"""Exercise an open native panel through real local IPC, its Dot journal and the MCP HTTP endpoint."""

import asyncio
import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QPointF
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication
from marvin import runtime
from marvin.core.config import prepare_profile
from marvin.dot.events import NAME
from marvin.ui.panel import RuntimePanel

sys.path.append(str(Path(__file__).resolve().parent))
from control_center_capture import click, visual_item

URL = "https://receiver.example/dot"
QUESTION = "Сколько места доступно на томе профиля?"
TITLE = "Свободное место на томе профиля"


def operate(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    win = panel.window
    out = Path(os.environ["MARVIN_DOT_CAPTURE"])

    def wait(label, condition, seconds=30):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.015)
        raise AssertionError(
            f"Ожидание {label}, страница {win.property('page')}, {panel.errorText}"
        )

    def settle():
        end = time.monotonic() + 0.55
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.015)

    def overview():
        return visual_item(win, "systemOverview")

    try:
        win.showNormal()
        win.setMaximumWidth(4096)
        win.setMaximumHeight(2160)
        win.resize(1360, 960)
        wait("runtime", lambda: panel.snapshot.get("modules"))
        panel.module("dot", True)
        wait(
            "модуль Dot",
            lambda: any(
                m["state"] == "running" and m["name"] == "dot"
                for m in panel.snapshot.get("modules", [])
            ),
        )
        win.go("modules", "dot", 0)
        wait("ошибка первого чтения", lambda: panel.dot_read_failed and "dot-read" not in panel.pending)
        assert not panel.dot_data
        monitor = visual_item(win, "dotMonitoring")

        def content():
            return next(child for child in monitor.childItems() if child.inherits("QQuickLoader"))

        assert not content().isVisible()
        (out / "available").touch()
        # The normal visible-page refresh must repair the first read without a click.
        wait("восстановление Dot", lambda: panel.dot_data.get("enabled") and not panel.dot_read_failed)
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            for index in range(5):
                click(win, "dotTab" + str(index))
                wait("содержимое вкладки", lambda: monitor.property("tab") == index and
                     content().isVisible() and content().property("item") is not None and content().height() > 0)
            settle()
            assert win.grabWindow().save(str(out / (theme + "-recovered.png")))
        panel.hideCenter()
        wait("скрытие центра", lambda: not win.isVisible() or win.visibility() == QWindow.Visibility.Minimized)
        panel.reveal()
        wait("повторное открытие", lambda: win.isVisible() and win.visibility() != QWindow.Visibility.Minimized and not panel.dot_read_failed)
        panel.grantPolicy("dot_events", "session")
        win.go("overview", "", 0)
        wait("локальное одобрение", lambda: panel.dot_data.get("pending_url") == URL
             and panel.dot_data.get("proposal_token"))
        panel.dotAction("approve_callback", URL, {"proposal_token": panel.dot_data["proposal_token"]})
        wait("подписка", lambda: panel.dot_data.get("subscribed"))
        wait(
            "начальный счётчик",
            lambda: (
                visual_item(win, "metricValue-magnifying-glass").property("text") == "0"
            ),
        )
        panel.dotAction("request", QUESTION, {})

        # No manual refresh. All transitions below are observed in the open overview.
        def running():
            return visual_item(win, "metricValue-magnifying-glass").property(
                "text"
            ) == "1" and any(
                r.get("started_at") and r["state"] == "running"
                for r in panel.dot_data["requests"]
            )

        wait("начало исследования", running)
        assert overview().property("working").toVariant()["title"] == QUESTION
        (out / "started").touch()

        def painted():
            reports = panel.dot_data.get("initiative", {}).get("reports", [])
            return reports and reports[0]["delivery"] == "displayed"

        wait("отрисовка и квитанция", painted)
        mid = panel.dot_data["initiative"]["reports"][0]["id"]
        assert visual_item(win, "metricValue-magnifying-glass").property("text") == "1"
        assert (
            not overview().property("working")
            or not overview().property("working").toVariant()
        )
        panel.dotAction("settings", "", {"auto_show_answers": False})
        wait(
            "сохранение настройки",
            lambda: panel.dot_data["preferences"]["auto_show_answers"] is False,
        )
        panel.dotAction("request", "Сколько памяти занимает процесс Marvin?", {})

        def saved():
            reports = panel.dot_data["initiative"]["reports"]
            return len(reports) == 2 and reports[0]["delivery"] == "stored"

        wait("второй отчёт в истории", saved)
        assert visual_item(win, "metricValue-magnifying-glass").property("text") == "2"
        wait("завершение обработки", lambda: win.property("dotActivity") == "answered")
        for theme, width in (
            ("marvin", 1360),
            ("covas", 1360),
            ("marvin", 470),
            ("covas", 470),
        ):
            win.resize(width, 960)
            panel.preference("assistant", theme)
            settle()
            row = visual_item(win, "dotReport-" + mid)
            assert row.property("modelData")["title"] == TITLE
            assert "ГиБ" in row.property("modelData")["detail"]

            card = visual_item(win, "overviewDotCard")
            scroll = visual_item(win, "pageScroll")
            scroll.setProperty(
                "contentY",
                min(
                    max(0, scroll.property("contentHeight") - scroll.height()),
                    max(
                        0,
                        scroll.property("contentY")
                        + card.mapToScene(QPointF()).y()
                        - 100,
                    ),
                ),
            )
            settle()
            image = win.grabWindow()
            top = card.mapToScene(QPointF())
            view_top = scroll.mapToScene(QPointF()).y()
            assert view_top - 1 <= top.y() and top.y() + card.height() <= view_top + scroll.height() + 1
            dpr = image.devicePixelRatio()
            assert image.copy(
                round(top.x() * dpr),
                round(top.y() * dpr),
                round(card.width() * dpr),
                round(card.height() * dpr),
            ).save(str(out / (theme + ("-compact" if width < 1000 else "") + ".png")))
        click(win, "overviewInitiativeSettings")
        wait(
            "настройки инициативы",
            lambda: (
                win.property("moduleId") == "dot"
                and win.property("initiativeSection") == 2
            ),
        )
        visual_item(win, "initiative-mode-off")
        win.go("overview", "", 0)
        app.processEvents()
        row = visual_item(win, "dotReport-" + mid)
        scroll = visual_item(win, "pageScroll")
        scroll.setProperty(
            "contentY",
            min(
                max(0, scroll.property("contentHeight") - scroll.height()),
                max(
                    0, scroll.property("contentY") + row.mapToScene(QPointF()).y() - 160
                ),
            ),
        )
        app.processEvents()
        click(win, "dotReport-" + mid)
        wait("полный отчёт", lambda: panel.dialog.get("title") == TITLE)
        assert panel.dialog["id"] == mid
        (out / "verified.json").write_text(
            json.dumps(dict(running=True, delivery="displayed", opened=True))
        )
    except Exception:
        (out / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        panel.quitRuntime()
        for _ in range(50):
            app.processEvents()
            time.sleep(0.018)
        panel.close()


async def run(profile, port, out):
    # This receiver is private to the disposable profile. No cloud task or external callback.
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    received = asyncio.Queue()
    loop = asyncio.get_running_loop()
    capture = runtime.create_server

    def gateway(*args, **kwargs):
        def receive(sub, event, key, check):
            check()
            if "challenge" in event:
                return 200, json.dumps({"challenge": event["challenge"]}).encode()
            loop.call_soon_threadsafe(received.put_nowait, event["data"])
            return 202, b""

        nonlocal requests
        requests = kwargs["requests"]
        requests.sender = receive
        return capture(*args, **kwargs)

    async def receiver():
        async with asyncio.timeout(90):
            while requests is None:
                await asyncio.sleep(0.1)
            while True:
                try:
                    requests.check("dot_events")
                    break
                except ValueError:
                    if (out/"failure.txt").exists():
                        raise AssertionError((out/"failure.txt").read_text(encoding="utf-8")) from None
                    await asyncio.sleep(0.1)
            await requests.rpc(
                "events/subscribe",
                dict(
                    name=NAME,
                    delivery=dict(
                        mode="webhook",
                        url=URL,
                        secret="whsec_"
                        + base64.b64encode(secrets.token_bytes(32)).decode(),
                    ),
                ),
            )
            data = await received.get()
            credentials = {
                k: data[k] for k in ("request_id", "device_id", "reply_token")
            }
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (
                reader,
                writer,
                _,
            ):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    result = await client.call_tool(
                        "dot_acknowledge_request", credentials
                    )
                    assert not result.isError, result
                    while not (out / "started").exists():
                        await asyncio.sleep(0.1)
                    disk = shutil.disk_usage(profile)
                    detail = f"Свободно {disk.free / 2**30:.1f} ГиБ из {disk.total / 2**30:.1f} ГиБ по измерению файловой системы."
                    args = dict(
                        message_id="profile-space",
                        title=TITLE,
                        source="Локальная диагностика",
                        dot_request=credentials,
                        rich_response=dict(
                            version=1, blocks=[dict(type="markdown", text=detail)]
                        ),
                    )
                    for _ in range(2):
                        result = await client.call_tool("marvin_show_message", args)
                        assert not result.isError, result
                    import psutil

                    second = await received.get()
                    credentials = {
                        k: second[k] for k in ("request_id", "device_id", "reply_token")
                    }
                    rss = psutil.Process().memory_info().rss / 2**20
                    result = await client.call_tool(
                        "marvin_show_message",
                        dict(
                            message_id="runtime-memory",
                            title="Память процесса Marvin",
                            source="Локальная диагностика",
                            dot_request=credentials,
                            content_markdown=f"Рабочий набор процесса во время измерения — {rss:.1f} МиБ.",
                        ),
                    )
                    assert not result.isError, result

    start_ipc = runtime.ipc.Server.start

    def publish(server):
        # Subscribers rely on Probe.check seeing a live panel as soon as the
        # endpoint is published. Management.active cannot serialize MCP calls.
        assert server.handler.__self__.windows.is_alive()
        start_ipc(server)

    dot_panel = runtime.Management.dot_panel

    async def temporarily_unavailable(manager, command):
        if command.action == "read" and not (out / "available").exists():
            raise ValueError("runtime_busy")
        return await dot_panel(manager, command)

    requests = None
    with (
        patch.object(runtime.ipc.Server, "start", publish),
        patch.object(runtime.Management, "dot_panel", temporarily_unavailable),
        patch.object(runtime, "run_panel", operate),
        patch.object(runtime, "create_server", gateway),
    ):
        async with asyncio.TaskGroup() as group:
            group.create_task(runtime.run(profile, False, port))
            group.create_task(receiver())


def main(out):
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        raise ValueError("Evidence directory must be empty")
    app = QCoreApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp).resolve() / "profile"
        prepare_profile(profile)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with patch.dict(os.environ, MARVIN_DOT_CAPTURE=str(out)):
            asyncio.run(run(profile, port, out))
    assert app
    assert (out / "verified.json").exists(), (out / "failure.txt").read_text()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
