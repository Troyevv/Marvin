"""Receive a Dot reply through HTTP in the real runtime and native R1.4 panel.

Only the external webhook recipient is substituted. On a Windows desktop a second
application owns keyboard focus throughout delivery. The offscreen run checks the
same IPC, HTTP, persistence and QML paint path without making native focus claims.
"""

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from PySide6.QtCore import QCoreApplication

from dot_http_evidence import ColdRequest
from marvin import runtime
from marvin.core import ipc
from marvin.core.config import prepare_profile
from marvin.core.history import History
from marvin.core.storage import Store
from marvin.dot.events import NAME
from marvin.dot.generation import BRIEFING
from marvin.mcp.access import LocalAccess

EDITOR_TITLE = "Marvin acceptance editor"
NATIVE = sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen"


async def until(check, label, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        await asyncio.sleep(0.035)
    raise AssertionError(f"Timed out waiting for {label}")


def editor():
    from PySide6.QtWidgets import QApplication, QPlainTextEdit

    app = QApplication([])
    view = QPlainTextEdit(
        "Проверка фонового ответа. Клавиатурный фокус остаётся в этом редакторе."
    )
    view.setWindowTitle(EDITOR_TITLE)
    view.setGeometry(45, 70, 460, 240)
    view.show()
    sys.exit(app.exec())


async def exercise(profile, name, out):
    prepare_profile(profile)
    with closing(Store(profile, "core")) as core:
        core.run(lambda db: db.execute("INSERT INTO module_policy VALUES ('dot',1)"))
    access = LocalAccess(profile)
    access.module("dot", True)
    for scope in ("dot_events", "dot_publish", "dot_read", "dot_briefing_read"):
        access.set_policy(scope, "always")
    (profile / "appearance.json").write_text(
        json.dumps(
            {
                "assistant": name,
                "startHidden": False,
                "animations": name == "marvin",
                "duration": 40,
                "anchor": 8,
                "width": 500,
                "typingSpeed": 80,
            }
        ),
        encoding="utf-8",
    )
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    manager = None
    original = runtime.Management

    def observe(*args):
        nonlocal manager
        manager = original(*args)
        return manager

    cold = ColdRequest(out / (name + "-first-http.json"))
    with patch.object(runtime, "Management", observe), cold.gateway():
        task = asyncio.create_task(runtime.run(profile, False, port))
        external = watcher = None
        release = threading.Event()
        try:
            await until(lambda: (profile / "instance.json").exists(), "local IPC")
            requests = manager.requests
            auth = {}

            def recipient(sub, event, key, check):
                check()
                if event.get("type") == "verification":
                    return 200, json.dumps({"challenge": event["challenge"]}).encode()
                auth.update({k: v for k, v in event["data"].items() if k != "text"})
                assert release.wait(70), "UI did not return before delivery"
                return 202, b""

            requests.sender = recipient

            async def panel(action, key="", **changes):
                async with asyncio.timeout(16):
                    while True:
                        try:
                            return await manager.handle(
                                ipc.DotCommand(
                                    op="dot_panel",
                                    action=action,
                                    key=key,
                                    changes=changes,
                                    panel_token=manager.windows.panel_token,
                                )
                            )
                        except ValueError as exc:
                            if str(exc) != "runtime_busy":
                                raise
                            await asyncio.sleep(0.04)

            url = "https://example.org/dot-acceptance"
            registration = asyncio.create_task(
                requests.rpc(
                    "events/subscribe",
                    {
                        "name": NAME,
                        "delivery": {
                            "mode": "webhook",
                            "url": url,
                            "secret": "whsec_"
                            + base64.b64encode(os.urandom(32)).decode(),
                        },
                    },
                )
            )
            await until(lambda: requests.pending_url, "pending recipient")
            await panel("approve_callback", url, proposal_token=(await panel("read"))["proposal_token"])
            await registration
            question = "Какие этапы проверки уже завершены?"
            await panel("request", question)
            await until(lambda: auth, "background event")
            rid = auth["request_id"]
            mid = "dot:" + rid
            focus_samples = []
            if NATIVE:
                import win32api
                import win32con as wc
                import win32gui as gui

                def window(title):
                    matches = []

                    def collect(hwnd, _):
                        if gui.IsWindowVisible(hwnd) and gui.GetWindowText(
                            hwnd
                        ).startswith(title):
                            matches.append(hwnd)

                    gui.EnumWindows(collect, None)
                    return next(iter(matches), None)

                center = await until(
                    lambda: window(name.upper() + " · Центр управления"),
                    "control center",
                )
                gui.ShowWindow(center, wc.SW_MINIMIZE)
                external = subprocess.Popen([sys.executable, __file__, "--editor"])
                edit = await until(lambda: window(EDITOR_TITLE), "external editor")
                x, y = gui.ClientToScreen(edit, (32, 40))
                win32api.SetCursorPos((x, y))
                win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN, 0, 0)
                win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP, 0, 0)
                await until(
                    lambda: gui.GetForegroundWindow() == edit and gui.IsIconic(center),
                    "external keyboard focus",
                )

                async def watch_foreground():
                    while True:
                        focus_samples.append(
                            gui.GetForegroundWindow() == edit
                            and bool(gui.IsIconic(center))
                        )
                        await asyncio.sleep(0.02)

                watcher = asyncio.create_task(watch_foreground())
            release.set()
            await asyncio.gather(*requests.jobs)
            # The webhook has accepted this exact request. Change an independent
            # Core right before the receiver acknowledges it through HTTP.
            manager.windows.access.set_policy("read", "always")
            history = History(manager.dot.core)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False,
                headers={"Accept": "application/json, text/event-stream"},
            ) as client:

                async def call(tool, **fields):
                    r = await client.post(
                        "/mcp",
                        extensions={"trace": cold.transport},
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {"name": tool, "arguments": dict(auth, **fields)},
                        },
                    )
                    r.raise_for_status()
                    result = r.json()["result"]
                    assert not result.get("isError"), tool
                    return result["structuredContent"]

                assert (await cold.acknowledge(call, requests, rid))["state"] == "running"
                answer = "Доставка события и подтверждение начала обработки получены."
                fields = dict(
                    answer=answer,
                    rich_response={
                        "version": 1,
                        "blocks": [
                            {
                                "type": "progress",
                                "label": "Этапы проверки",
                                "value": 100,
                            }
                        ],
                    },
                )
                assert (await call("dot_answer_request", **fields))[
                    "state"
                ] == "answered"
                assert (await call("dot_answer_request", **fields))[
                    "state"
                ] == "answered"

            def painted():
                if NATIVE:
                    focus_samples.append(
                        gui.GetForegroundWindow() == edit and bool(gui.IsIconic(center))
                    )
                return (history.message(mid) or {}).get("delivery") == "displayed"

            try:
                await until(painted, "QML first paint")
            except AssertionError:
                print(
                    "Panel alive:",
                    manager.windows.is_alive(),
                    "messages:",
                    manager.dot.core.run(
                        lambda db: [
                            tuple(r)
                            for r in db.execute(
                                "SELECT delivery,json_extract(payload,'$.origin') FROM messages"
                            )
                        ]
                    ),
                    flush=True,
                )
                raise
            if NATIVE:
                from PIL import ImageGrab

                overlay = await until(
                    lambda: window(name.upper() + " · Ответ"), "native overlay"
                )
                assert gui.IsWindowVisible(overlay)
                assert gui.GetWindowLong(overlay, wc.GWL_EXSTYLE) & wc.WS_EX_TOPMOST
                for _ in range(60):
                    assert painted()
                    await asyncio.sleep(0.05)
                assert all(focus_samples), (
                    "Foreground changed or control center was restored"
                )
                ImageGrab.grab(bbox=gui.GetWindowRect(overlay)).save(
                    out / (name + "-dot-reply.png")
                )
            saved = history.message(mid)
            assert (
                saved["source"] == "Dot"
                and saved["dot_request"]["question"] == question
            )
            assert (
                saved["content_markdown"] == answer
                and saved["rich_response"] == fields["rich_response"]
            )
            page = await panel("request_history")
            (entry,) = page["items"]
            assert entry["in_history"] and entry["id"] == rid
            assert (
                entry["created"]
                <= entry["delivered_at"]
                <= entry["started_at"]
                <= entry["answered_at"]
            )
            assert history.page(kind="message")["counts"]["message"] == 1
            # The second automation uses its own recipient. The boot-time request
            # was persisted before registration; there is no manual request or schedule.
            await panel("settings", allowed=["system", "projects"])
            generation = requests.briefings
            assert (await panel("read"))["generation"]["state"] == "waiting_registration"
            received = {}

            def briefing_recipient(sub, event, key, check):
                check()
                if "challenge" in event:
                    return 200, json.dumps({"challenge": event["challenge"]}).encode()
                assert event["name"] == BRIEFING
                received.update(event["data"])
                return 202, b""

            generation.sender = briefing_recipient
            briefing_url = "https://example.org/briefing-acceptance"
            registration = asyncio.create_task(
                requests.rpc(
                    "events/subscribe",
                    {
                        "name": BRIEFING,
                        "delivery": {
                            "mode": "webhook",
                            "url": briefing_url,
                            "secret": "whsec_"
                            + base64.b64encode(os.urandom(32)).decode(),
                        },
                    },
                )
            )
            await until(
                lambda: generation.pending_url == briefing_url, "briefing consent"
            )
            await panel("approve_briefing", briefing_url, proposal_token=(await panel("read"))["briefing_subscription"]["proposal_token"])
            await registration
            await until(lambda: received, "automatic startup event")
            received.pop("expires_at")
            now = datetime.now(UTC)
            report = {
                "version": 1,
                "briefing_id": "desktop-acceptance",
                "generated_at": now.isoformat(),
                "valid_until": (now + timedelta(hours=1)).isoformat(),
                "timezone": "UTC",
                "cards": [
                    {
                        "category": "system",
                        "title": "Проверка доставки",
                        "text": "Сводка получена после ухода с экрана ожидания.",
                        "provenance": "local_test",
                        "observed_at": now.isoformat(),
                        "event_ids": [],
                    }
                ],
            }
            report["cards"].append({"category": "projects", "title": "Проекты", "text": "Private fixture",
                                    "provenance": "local_test", "observed_at": now.isoformat()})
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False,
                headers={"Accept": "application/json, text/event-stream"},
            ) as client:
                for tool, fields in (
                    ("dot_acknowledge_briefing", {}),
                    ("dot_publish_briefing", {"report": report}),
                ):
                    result = await client.post(
                        "/mcp",
                        json={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {
                                "name": tool,
                                "arguments": {"correlation": received, **fields},
                            },
                        },
                    )
                    result.raise_for_status()
                    assert not result.json()["result"].get("isError"), tool
                # Apply the normal local control, then read both views across the real HTTP Gateway.
                await panel("settings", allowed=["system"])
                async def read_briefing(tool):
                    response = await client.post("/mcp", json={
                        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": tool, "arguments": {}},
                    })
                    response.raise_for_status()
                    result = response.json()["result"]
                    assert not result.get("isError"), tool
                    return result["structuredContent"]

                status = await read_briefing("dot_get_briefing_status")
                latest = await read_briefing("dot_get_latest_briefing")
                assert status["freshness"] == "fresh"
                assert status["latest"]["briefing_id"] == latest["report"]["briefing_id"] == report["briefing_id"]
                assert [card["category"] for card in latest["report"]["cards"]] == ["system"]
            await until(
                lambda: not generation.notice(), "panel handled the ready notification"
            )
            assert generation.snapshot()["state"] == "published"
            assert (await panel("read"))["report"]["briefing_id"] == report[
                "briefing_id"
            ]
            if NATIVE:
                # Handling the ready toast cannot confirm a displayed edition behind the editor.
                assert generation.snapshot()["displayed_at"] is None
                assert (
                    all(focus_samples)
                    and gui.IsIconic(center)
                    and gui.GetForegroundWindow() == edit
                )
            evidence = dict(
                profile=name,
                real_http_reply=True,
                automatic_briefing_received=True,
                briefing_views_agree_after_category_revocation=True,
                submission_returned_before_webhook=True,
                paint=saved["delivery"],
                history_messages=1,
                native_desktop=NATIVE,
                foreground_and_minimized_samples=len(focus_samples),
                timings={
                    k: entry[k]
                    for k in (
                        "created",
                        "delivered_at",
                        "started_at",
                        "answered_at",
                        "processing_seconds",
                        "elapsed_seconds",
                    )
                },
            )
            (out / (name + "-dot-reply.json")).write_text(
                json.dumps(evidence, indent=2), encoding="utf-8"
            )
        finally:
            release.set()
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            if external:
                external.terminate()
                external.wait(8)
            if manager:
                manager.server.should_exit = True
            await asyncio.wait_for(task, 30)


async def main(out):
    out.mkdir(parents=True, exist_ok=True)
    for name in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as temp:
            await exercise(Path(temp), name, out)


if __name__ == "__main__":
    if sys.argv[1] == "--editor":
        editor()
    else:
        app = QCoreApplication([])
        asyncio.run(main(Path(sys.argv[1])))
