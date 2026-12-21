"""Exercise the production QML against an isolated runtime and loopback MCP.

Run with a new output directory. The plan scenario uses an in-memory registry.
No production entry point imports this driver.
"""

import argparse
import base64
import faulthandler
import json
import os
import socket
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin import runtime
from marvin.ui.panel import RuntimePanel
from test_operations import Markers


def phase(name):
    print("capture-lifecycle", json.dumps({
        "pid": os.getpid(), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": "measure-only" if os.environ.get("MARVIN_MEASURE_ONLY") else "capture",
        "phase": name,
    }), flush=True)


class CaptureMarkers(Markers):
    """Exercise native progress and error screens with deterministic effects in memory."""

    def apply(self, plan, step, digest, authorize):
        if plan.idempotency_key == "visual-approval":
            time.sleep(1.6)
        if plan.idempotency_key == "visual-failure" or (
            plan.idempotency_key == "visual-partial" and step.slot == "B"
        ):
            raise ValueError("stale_target")
        super().apply(plan, step, digest, authorize)


def close_panel(panel):
    panel.close()
    # Test profiles are deleted immediately. Join the writers even on failure.
    for worker in (panel.preference_worker, panel.access_worker, panel.export_worker):
        worker.shutdown(wait=True)
    if panel.preference_write is not None:
        panel.preference_write.result()


def loaded_page(window, source, name):
    from PySide6.QtTest import QSignalSpy

    expression = QQmlExpression(qmlContext(window), window,
        "JSON.stringify([mainLoader.source.toString(), mainLoader.status, "
        "mainLoader.item && mainLoader.item.objectName, mainLoader.visible, "
        "mainLoader.status === Loader.Error, mainLoader.status === Loader.Ready])")
    deadline = time.monotonic() + 5
    while True:
        value, _ = expression.evaluate()
        if expression.hasError():
            raise AssertionError(expression.error().toString())
        url, status, item, visible, error, ready = json.loads(value)
        if error or time.monotonic() >= deadline:
            raise AssertionError(f"{name}: {url=} {status=} {item=} {visible=}")
        if ready and visible and url.rsplit("/", 1)[-1] == source and item == name:
            break
        QTest.qWait(10)
    swapped = QSignalSpy(window.frameSwapped)
    window.update()
    if not swapped.count() and not swapped.wait(3000):
        raise AssertionError(f"No rendered frame for {source}")
    return visual_item(window, name)


def visual_item(window, name, *, timeout=5):
    def walk(item):
        if item.objectName() == name and item.isVisible():
            return item
        for child in item.childItems():
            result = walk(child)
            if result is not None:
                return result

    # Children can already be visible during incubation, before their parent's
    # Component.onCompleted initializes fields, routes and layout. Wait for the
    # page Loader to publish its item, not just the first matching child.
    ready = (QQmlExpression(qmlContext(window), window,
                            "mainLoader.status !== Loader.Loading && overviewPage.status !== Loader.Loading")
             if window.objectName() == "controlCenter" else None)

    def completed_item():
        if ready is not None:
            complete, _ = ready.evaluate()
            if ready.hasError():
                raise AssertionError(ready.error().toString())
            if not complete:
                return None
        return walk(window.contentItem())

    deadline = time.monotonic() + timeout
    item = completed_item()
    while item is None and time.monotonic() < deadline:
        QTest.qWait(10)
        item = completed_item()
    if item is None:
        raise AssertionError("Не найден элемент " + name)
    return item


def click(window, name, *, item=None, x=0.5, y=0.5):
    deadline = time.monotonic() + 5
    if item is None:
        item = visual_item(window, name)
    # Loader.Ready publishes the item before the outer ColumnLayout's queued
    # polish. Drain that turn before reading scroll extents or click geometry.
    # qWait(0) processes pending events; it adds no fixed layout delay.
    QTest.qWait(0)
    # A real read may start during that turn and temporarily disable the button.
    # Wait for actionable state, then dispatch without another event-loop turn
    # between the readiness check and the input. Never click a disabled control.
    # Share the existing five-second element-lookup budget; do not extend it.
    while not item.isEnabled() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert item.isEnabled(), name
    point_in_item = QPointF(item.width() * x, item.height() * y)
    parent = item.parentItem()
    while parent is not None:
        # isVisible() includes items outside a clipped Flickable. Bring the
        # control into its viewport the way a user scrolls before clicking.
        if parent.clip() and parent.metaObject().indexOfProperty("contentY") >= 0:
            local = item.mapToItem(parent, point_in_item)
            for axis, point, span, extent in (
                ("contentX", local.x(), parent.width(), "contentWidth"),
                ("contentY", local.y(), parent.height(), "contentHeight"),
            ):
                if not 0 <= point < span:
                    end = max(0, parent.property(extent) - span)
                    parent.setProperty(
                        axis, min(end, max(0, parent.property(axis) + point - span / 2))
                    )
        parent = parent.parentItem()
    pos = item.mapToScene(point_in_item).toPoint()
    QTest.mouseClick(
        window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos
    )


def capture_panel(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    phase("ui.enter")
    faulthandler.enable()
    # Keep this one-shot dump armed through interpreter/thread-pool shutdown,
    # including a stall after the callback returns. Never stop the scenario.
    faulthandler.dump_traceback_later(180, repeat=False, exit=False)
    out = Path(os.environ["MARVIN_CAPTURE_DEST"])
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    phase("ui.ready")
    win = panel.window
    # Render the full-size evidence surface even on a smaller CI monitor.
    win.setMaximumWidth(8192)
    win.setMaximumHeight(8192)
    win.resize(1272, 890)
    pool = ThreadPoolExecutor(max_workers=2)

    def spin(seconds=0.15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.006)

    def wait(check, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            spin(0.04)
            if check():
                return
        raise AssertionError("Ожидание: " + str(check))

    def shot(name, window=win, *, scroll_to_end=None):
        # Each image is a render at its target geometry, never a scaled screenshot.
        original = window.size()
        if window is win:
            sizes = [(1440, 960), (1100, 800), (768, 650)]
        elif window is panel.overlay:
            sizes = [(600, None), (490, None), (360, None)]
        else:
            sizes = [(680, 780), (580, 640), (445, 520)]
        for folder, (width, height) in zip(
            ("wide", "medium", "compact"), sizes, strict=True
        ):
            if height:
                window.resize(width, height)
            else:
                window.setWidth(width)
            spin(0.26)
            if scroll_to_end is not None:
                scroll_to_end.setProperty(
                    "contentY",
                    max(
                        0,
                        scroll_to_end.property("contentHeight")
                        - scroll_to_end.height(),
                    ),
                )
                spin(0.08)
            img = window.grabWindow()
            assert not img.isNull() and img.width() > 100
            directory = out / folder
            directory.mkdir(exist_ok=True)
            assert img.save(str(directory / (name + ".png")))
        window.resize(original)
        spin(0.10)

    url = "http://127.0.0.1:" + os.environ["MARVIN_CAPTURE_PORT"] + "/mcp"

    def remote(name, args, *, transport=None):
        def post():
            with httpx.Client(trust_env=False, timeout=36) as http:
                return http.post(
                    url,
                    headers={"Accept": "application/json, text/event-stream",
                             **({"x-marvin-transport": transport} if transport else {})},
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": args},
                    },
                ).json()["result"]

        return pool.submit(post)

    def call(name, args):
        job = remote(name, args)
        wait(job.done)
        result = job.result()
        assert not result["isError"], result
        return result["structuredContent"]["data"]

    try:
        if os.environ.get("MARVIN_DESKTOP_VISUAL"):
            from desktop_visual import run
            run(panel, out, spin, wait, remote, click, visual_item)
            (out / "verified.txt").write_text("Desktop native UI verified")
            return
        if os.environ.get("MARVIN_R17_EVIDENCE"):
            from desktop_windows import run
            run(panel, out, spin, wait, call, remote, click)
            (out / "verified.txt").write_text("Desktop / WGC / Qt / HTTP MCP OK")
            return
        wait(lambda: panel.metrics.get("cpu") is not None and panel.recent)
        if os.environ.get("MARVIN_RESPONSE_EVIDENCE"):
            from response_evidence import run
            run(panel, out, spin, wait, call, remote)
            (out / "verified.txt").write_text("Rich Response / Qt / Gateway OK")
            return
        if os.environ.get("MARVIN_DPI_EVIDENCE"):
            for page, module, tab in [
                ("overview", "", 0),
                ("modules", "", 0),
                ("modules", "system", 0),
                ("modules", "edgpt", 0),
                ("modules", "desktop", 0),
                ("settings", "", 5),
            ]:
                win.go(page, module, tab)
                spin(0.45)
                assert win.grabWindow().save(str(out / ((module or page) + ".png")))
            panel.previewLongAnswer()
            spin(0.4)
            assert panel.overlay.grabWindow().save(str(out / "overlay.png"))
            screens = []
            for screen in app.screens():
                win.setScreen(screen)
                win.setPosition(screen.availableGeometry().topLeft())
                spin(0.25)
                screens.append({"screen": screen.name(), "screen_dpr": screen.devicePixelRatio(),
                                "window_dpr": win.devicePixelRatio()})
                assert win.screen() == screen and abs(win.devicePixelRatio() - screen.devicePixelRatio()) < .01
            (out / "displays.json").write_text(json.dumps(screens, indent=2))
            (out / "verified.txt").write_text(str(win.devicePixelRatio()))
            return
        if os.environ.get("MARVIN_MEASURE_ONLY"):
            from identity_evidence import performance

            performance(panel, out, spin)
            (out / "verified.txt").write_text("Замер завершён.", encoding="utf8")
            return
        wait(lambda: len(panel.metrics.get("series", [])) >= 6, 20)
        shot("overview")
        click(win, "overviewPrimary")
        wait(lambda: win.property("page") == "settings" and win.property("settingsTab") == 0)
        click(win, "nav-overview")
        click(win, "overview-modules")
        wait(lambda: win.property("page") == "modules" and win.property("listFilter") == 0)
        click(win, "nav-overview")
        click(win, "openLocalMenu")
        wait(lambda: win.findChild(QObject, "localActions").property("visible"))
        shot("local-menu")
        QTest.keyClick(win, Qt.Key.Key_Escape)
        wait(lambda: not win.findChild(QObject, "localActions").property("visible"))

        page_scroll = visual_item(win, "pageScroll")
        shot("overview-more", scroll_to_end=page_scroll)
        page_scroll.setProperty("contentY", 0)
        if panel.tray:
            win.close()
            spin()
            assert not win.isVisible() and panel.snapshot.get("pid")
            panel.tray_activated(panel.tray.ActivationReason.DoubleClick)
            wait(win.isVisible)
            (out / "tray.txt").write_text(
                "Закрытие скрыло окно, двойной клик открыл тот же центр.",
                encoding="utf8",
            )
        audit_row = next(
            row
            for row in panel.recent
            if row["kind"] == "audit"
            and not row["event"].startswith(("job.", "operation.", "step."))
        )
        win.inspect(audit_row)
        shot("audit-detail")
        click(win, "closeAuditDetail")
        wait(lambda: not win.findChild(QObject, "auditDetails").property("visible"))
        for key in ["modules", "tasks", "history", "settings"]:
            click(win, "nav-" + key)
            wait(lambda: win.property("page") == key)
            shot(key)
        for i in range(6):
            click(win, "tab-" + str(i))
            assert win.property("settingsTab") == i
            shot("settings-" + str(i))
            if i == 2:
                click(win, "overlay-heightMode")
                shot("height-choice")
                QTest.keyClick(win, Qt.Key.Key_Escape)
            if i in (0, 2):
                shot("settings-" + str(i) + "-more", scroll_to_end=page_scroll)
                page_scroll.setProperty("contentY", 0)
        for name, total in [("system", 8), ("edgpt", 7), ("desktop", 0)]:
            win.go("modules", name, 0)
            shot(name)
            for i in range(total):
                click(win, "tab-" + str(i))
                shot(name + "-" + str(i))
        win.go("overview", "", 0)
        win.resize(768, 650)
        shot("overview-768")
        win.resize(1272, 890)
        for zoom in (125, 150):
            panel.preference("scale", zoom)
            shot("scale-" + str(zoom))
        panel.preference("scale", 100)
        panel.module("edgpt", False)
        wait(
            lambda: any(
                m["name"] == "edgpt" and m["state"] == "stopped"
                for m in panel.snapshot.get("modules", ())
            )
        )
        assert not panel.access.enabled("edgpt")
        win.go("modules", "edgpt", 0)
        shot("module-off")
        panel.module("edgpt", True)
        wait(lambda: panel.access.enabled("edgpt"))
        win.go("settings", "", 0)
        panel.connectTunnel({"tunnel_id": "invalid"}, "")
        shot("connection-error")
        assert panel.problem
        panel.clearError()
        # Measure the real top-level popup in every content/mode combination.
        # A visual sample never enters the runtime message queue.
        popup = panel.overlay
        panel.setNumber("maxHeightPercent", 70)
        heights = {}
        native_windows = os.name == "nt" and app.platformName() == "windows"
        for mode in ("auto", "fixed"):
            panel.preference("heightMode", mode)
            heights[mode] = {}
            for name, preview in (
                ("short", panel.previewAnswer),
                ("long", panel.previewLongAnswer),
            ):
                preview()
                spin(0.35)
                body = visual_item(popup, "answerMarkdown")
                if name == "short":
                    assert body.height() + 1 >= body.property("contentHeight")
                assert popup.isVisible()
                if native_windows:
                    import win32gui

                    _, y1, _, y2 = win32gui.GetWindowRect(int(popup.winId()))
                    height = y2 - y1
                    assert (
                        abs(height - round(popup.height() * popup.devicePixelRatio()))
                        <= 1
                    )
                else:
                    height = popup.height()
                heights[mode][name] = height
                shot("preview-" + mode + "-" + name, popup)
        assert heights["auto"]["short"] < heights["auto"]["long"], heights
        assert heights["fixed"]["short"] == heights["fixed"]["long"], heights
        (out / "overlay-modes.json").write_text(json.dumps(heights), encoding="utf8")
        panel.closeAnswer("dismissed")
        panel.resetOverlay()
        panel.grant("message", True)
        payload = dict(
            message_id="acceptance-message",
            title="Проверка доставки",
            source="Приёмочный стенд",
            content_markdown="## Локальная проверка\n\nОтвет **сохранён** в истории.\n\n| Этап | Состояние |\n| --- | --- |\n| Доставка | Принято |\n\n1. Проверить таблицу.\n2. Скопировать ответ.\n\n> Открытие истории сохраняет текст сообщения.\n\n```text\nmessage_id = acceptance-message\n```",
            persistent=True,
        )
        panel.preference("dnd", True)
        assert call("marvin_show_message", payload)["delivery"] == "queued"
        assert not panel.overlay.isVisible()
        foreground = None
        if os.name == "nt" and app.platformName() == "windows":
            import win32gui

            win.showNormal()
            win.requestActivate()
            spin(0.3)
            foreground = win32gui.GetForegroundWindow()
        panel.preference("dnd", False)
        wait(lambda: panel.overlay.isExposed() and panel.acked == "acceptance-message")
        spin(0.4)
        assert (
            call("marvin_get_message_status", {"message_id": payload["message_id"]})[
                "delivery"
            ]
            == "displayed"
        )
        assert call("marvin_show_message", payload)["delivery"] == "displayed"
        if foreground:
            import win32gui

            assert win32gui.GetForegroundWindow() == foreground
            (out / "focus.txt").write_text(
                "При появлении карточки HWND активного окна сохранился.",
                encoding="utf8",
            )
        if os.name == "nt" and app.platformName() == "windows":
            import win32gui

            hwnd = int(panel.overlay.winId())
            initial = win32gui.GetWindowRect(hwnd)
            panel.setNumber("width", 590)
            panel.setNumber("offset", 38)
            spin()
            moved = win32gui.GetWindowRect(hwnd)
            assert moved[0] > initial[0] and moved[1] > initial[1], (moved, initial)
            assert moved[2] - moved[0] > initial[2] - initial[0]
            sizes = {}
            card = next(
                item
                for item in panel.overlay.contentItem().childItems()
                if item.property("realOverlay")
            )
            wait(lambda: not card.property("revealing"))
            dpi = panel.overlay.devicePixelRatio()

            def at_target_height():
                target = max(
                    card.property("controlMinimum"),
                    min(panel.placement["maxHeight"], card.property("naturalHeight")),
                )
                _, top, _, bottom = win32gui.GetWindowRect(hwnd)
                return abs(bottom - top - round(target * dpi)) <= 1

            for percent in (20, 90):
                panel.setNumber("maxHeightPercent", percent)
                wait(at_target_height)
                rect = win32gui.GetWindowRect(hwnd)
                physical = rect[3] - rect[1]
                assert abs(physical - round(panel.overlay.height() * dpi)) <= 1, (
                    physical,
                    dpi,
                    percent,
                )
                limit = max(panel.placement["maxHeight"], panel.overlay.property("controlMinimum"))
                assert physical <= round(limit * dpi) + 1, (rect, percent, limit, dpi)
                assert panel.overlay.screen().availableGeometry().contains(panel.overlay.geometry())
                sizes[str(percent)] = physical
            assert sizes["90"] > sizes["20"], sizes
            (out / "overlay-hwnd-height.json").write_text(
                json.dumps(sizes), encoding="utf8"
            )
            panel.resetOverlay()
            spin()
            restored = win32gui.GetWindowRect(hwnd)
            assert restored[:3] == initial[:3], (initial, restored)
        shot("answer", panel.overlay)
        body = visual_item(panel.overlay, "answerMarkdown")
        shot("answer-code", panel.overlay, scroll_to_end=body)
        click(panel.overlay, "pinAnswer")
        assert not panel.overlay.property("pinned")
        click(panel.overlay, "pinAnswer")
        assert panel.overlay.property("pinned")
        click(panel.overlay, "copyAnswer")
        assert app.clipboard().text() == payload["content_markdown"]
        click(panel.overlay, "openAnswerHistory")
        wait(lambda: panel.dialog.get("kind") == "message")
        shot("message-history", panel.consent)
        panel.closeDialog()
        panel.grant("image", True)
        image_request = remote("probe_get_image", {"response_format": "image"})
        wait(lambda: panel.dialog.get("kind") == "capture")
        shot("capture-consent", panel.consent)
        click(panel.consent, "declineDecision")
        wait(image_request.done)
        assert image_request.result()["isError"]
        image_request = remote("probe_get_image", {"response_format": "image"})
        wait(lambda: panel.dialog.get("kind") == "capture" and panel.presented)
        click(panel.consent, "approveDecision")
        wait(image_request.done)
        image = next(
            part
            for part in image_request.result()["content"]
            if part["type"] == "image"
        )
        png = base64.b64decode(image["data"], validate=True)
        assert image["mimeType"] == "image/png" and png.startswith(b"\x89PNG\r\n\x1a\n")
        assert int.from_bytes(png[16:20], "big") == 480
        panel.grant("operations", True)
        operation = call(
            "system_prepare_probe_markers",
            dict(
                idempotency_key="visual-approval",
                scope="user",
                slots=["A", "B"],
                value=1,
            ),
        )
        wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented)
        shot("plan", panel.consent)
        details = panel.consent.findChild(QObject, "planDetails")
        details.setProperty("expanded", True)
        scroll = visual_item(panel.consent, "decisionScroll")
        spin()
        scroll.setProperty(
            "contentY", scroll.property("contentHeight") - scroll.height()
        )
        shot("plan-details", panel.consent, scroll_to_end=scroll)
        details.setProperty("expanded", False)
        scroll.setProperty("contentY", 0)
        click(panel.consent, "approveDecision")
        wait(lambda: panel.dialog.get("state") in {"approved", "running"})
        shot("progress", panel.consent)
        wait(lambda: panel.dialog.get("state") == "succeeded", 20)
        shot("result", panel.consent)
        panel.rollback(operation["plan"]["operation_id"])
        wait(
            lambda: (
                panel.dialog.get("kind") == "plan"
                and panel.dialog["plan"]["rollback_of"]
            )
        )
        shot("rollback", panel.consent)
        click(panel.consent, "declineDecision")
        wait(lambda: panel.dialog.get("state") == "cancelled")
        shot("declined", panel.consent)
        panel.closeDialog()
        call(
            "operations_prepare_rollback",
            {
                "operation_id": operation["plan"]["operation_id"],
                "idempotency_key": "visual-undo",
            },
        )
        wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented)
        click(panel.consent, "approveDecision")
        wait(lambda: panel.dialog.get("state") == "succeeded")
        shot("restored", panel.consent)
        panel.closeDialog()
        for key, expected in [
            ("visual-failure", "failed"),
            ("visual-partial", "partially_succeeded"),
        ]:
            call(
                "system_prepare_probe_markers",
                dict(idempotency_key=key, scope="user", slots=["A", "B"], value=1),
            )
            wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented)
            click(panel.consent, "approveDecision")
            wait(lambda: panel.dialog.get("state") == expected)
            shot(key, panel.consent)
            panel.closeDialog()
        call(
            "system_prepare_probe_markers",
            dict(
                idempotency_key="visual-machine", scope="machine", slots=["A"], value=1
            ),
        )
        wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented)
        shot("plan-machine", panel.consent)
        click(panel.consent, "declineDecision")
        wait(lambda: panel.dialog.get("state") == "cancelled")
        panel.closeDialog()
        panel.startJob("verify_storage")

        def stored_job():
            return next(
                (
                    j
                    for j in panel.snapshot.get("jobs", [])
                    if j["kind"] == "verify_storage" and j["state"] == "succeeded"
                ),
                None,
            )

        wait(stored_job)
        panel.jobDetails(stored_job()["id"])
        wait(lambda: panel.dialog.get("kind") == "job")
        shot("job-detail", panel.consent)
        panel.closeDialog()
        win.go("tasks", "", 0)
        shot("tasks-completed")
        win.go("history", "", 0)
        spin(0.4)
        shot("history-completed")
        if os.environ.get("MARVIN_CAPTURE_MOTION"):
            from identity_evidence import capture

            capture(panel, out / "identity", spin)
        (out / "verified.txt").write_text(
            "Проверки QML и loopback MCP пройдены. Реестр для планов изолирован.",
            encoding="utf8",
        )
    except BaseException:
        (out / "failure.txt").write_text(traceback.format_exc(), encoding="utf8")
        phase("ui.scenario.failed")
    finally:
        phase("ui.cleanup.enter")
        pool.shutdown(wait=False, cancel_futures=True)
        phase("ui.quitRuntime.before")
        panel.quitRuntime()
        phase("ui.quitRuntime.after")
        phase("ui.spin.before")
        spin(1)
        phase("ui.spin.after")
        phase("ui.close.before")
        panel.close()
        phase("ui.close.after")
        phase("ui.return")


async def observe_capture(profile, port, dest):
    """A UI crash must not leave the independent runtime serving until job timeout."""
    import asyncio
    from multiprocessing.connection import wait

    loop = asyncio.get_running_loop()
    started = loop.create_future()

    class CaptureHost(runtime.PanelHost):
        def open(self):
            super().open()
            loop.call_soon_threadsafe(started.set_result, self.current.process)

    async def watch_panel():
        process = await started
        await asyncio.to_thread(wait, [process.sentinel])
        code = process.exitcode
        result = dict(pid=process.pid, exit=code)
        (dest / "panel-exit.json").write_text(json.dumps(result))
        print("Capture panel exit", result, flush=True)
        if code != 0 or not (dest / "verified.txt").is_file():
            failure = dest / "failure.txt"
            reason = failure.read_text(encoding="utf-8") if failure.is_file() else "missing completion"
            raise RuntimeError(f"Capture panel {result}: {reason}")

    with patch.object(runtime, "PanelHost", CaptureHost):
        async with asyncio.TaskGroup() as group:
            group.create_task(watch_panel())
            await runtime.run(profile, False, port)


def launch(profile, port):
    with (
        patch.object(runtime, "run_panel", capture_panel),
        patch("marvin.core.operations.MarkerRegistry", CaptureMarkers),
    ):
        import asyncio
        from PySide6.QtCore import QCoreApplication
        from marvin.core.config import prepare_profile

        app = QCoreApplication([])
        prepare_profile(profile)
        if os.environ.get("MARVIN_R17_EVIDENCE") and not os.environ.get("MARVIN_DESKTOP_VISUAL"):
            import sys
            spawn = asyncio.create_subprocess_exec

            async def peer(binary, *args, **kwargs):
                if binary == sys.executable and (args == ("--version",) or args[:1] == ("app-server",)):
                    return await spawn(binary, str(Path(__file__).with_name("codex_stdio_fixture.py")),
                                       "native-desktop", str(profile), *args, **kwargs)
                return await spawn(binary, *args, **kwargs)

            from desktop_windows import dot_peer
            # Output the existing, content-free per-stage measurements.
            import logging
            timings = logging.getLogger("marvin.desktop.assistant")
            timings.setLevel(logging.DEBUG)
            timings.propagate = False
            timings.addHandler(logging.StreamHandler())
            with (dot_peer(port), patch("marvin.codex.app_server.AppServer.locate", return_value=sys.executable),
                  patch("marvin.codex.app_server.elevated", return_value=False),
                  patch("asyncio.create_subprocess_exec", peer)):
                asyncio.run(runtime.run(profile, False, port))
        elif os.environ.get("MARVIN_RESPONSE_EVIDENCE"):
            asyncio.run(observe_capture(profile, port, Path(os.environ["MARVIN_CAPTURE_DEST"])))
        elif os.environ.get("MARVIN_DESKTOP_VISUAL"):
            from desktop_visual import observe_stages
            with observe_stages(Path(os.environ["MARVIN_CAPTURE_DEST"])):
                asyncio.run(runtime.run(profile, False, port))
        else:
            asyncio.run(runtime.run(profile, False, port))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    dest = args.directory.resolve()
    if args.measure_only:
        os.environ["MARVIN_MEASURE_ONLY"] = "1"
    phase("cli.enter")
    # As in the UI process, normal process exit releases the diagnostic timer.
    faulthandler.dump_traceback_later(180, repeat=False, exit=False)
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise SystemExit("Для снимков нужен пустой каталог.")
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # Mirror Runtime.main and WireHarness. Windows TEMP can be an 8.3
        # alias, rejected by the normalized handle check on Gaming profiles.
        profile = Path(tmp).resolve(strict=True)
        os.environ.update(
            MARVIN_CAPTURE_DEST=str(dest),
            MARVIN_CAPTURE_PORT=str(port),
            ELITE_JOURNAL_DIR=str(profile / "Journal"),
        )
        phase("runtime.enter")
        with tempfile.TemporaryDirectory() as saves:
            os.environ["MARVIN_FIXTURE_SAVES"] = str(Path(saves).resolve(strict=True))
            launch(profile, port)
        phase("runtime.return")
    if not (dest / "verified.txt").exists():
        raise SystemExit(
            (dest / "failure.txt").read_text()
            if (dest / "failure.txt").exists()
            else "UI завершён до проверки"
        )
    phase("cli.return")
