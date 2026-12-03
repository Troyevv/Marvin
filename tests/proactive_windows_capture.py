"""Capture the production Action Center QML using isolated, synthetic operation states."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import click, visual_item
from marvin.dot.contracts import Preferences
from marvin.dot.proactive import Policy
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def scroll_to(window, name):
    scroller = visual_item(window, "pageScroll")
    target = visual_item(window, name)
    position = target.mapToItem(scroller.property("contentItem"), 0, 0)
    scroller.setProperty(
        "contentY",
        min(
            max(0, position.y() - 6),
            max(0, scroller.property("contentHeight") - scroller.height()),
        ),
    )
    QTest.qWait(150)


def capture(dest):
    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        access = LocalAccess()
        access.module("dot", True)
        panel = RuntimePanel(Mock(), access, Path(directory), Mock(), Mock(), "")
        win = panel.window
        try:
            panel.request = lambda op, fields=None, callback=None, **kwargs: (
                callback(panel.dot_data) if callback and op == "dot_panel" else None
            )
            panel.preference("typingEnabled", False)
            win.setProperty("firstExposure", False)
            win.setMaximumWidth(4096)
            win.setMaximumHeight(2160)
            win.show()
            ratio = win.devicePixelRatio()
            expected = float(os.environ.get("QT_SCALE_FACTOR", "1"))
            assert ratio >= expected - .01, (ratio, expected)
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "display.json").write_text(json.dumps(dict(platform=app.platformName(),
                screen=win.screen().name(), window_dpr=ratio, requested_scale=expected)))
            for profile in ("marvin", "covas"):
                panel.preference("assistant", profile)
                target = dest / profile
                target.mkdir(parents=True, exist_ok=True)
                for state in (
                    "empty",
                    "awaiting_approval",
                    "running",
                    "succeeded",
                    "failed",
                ):
                    pending = int(state == "awaiting_approval")
                    plan = dict(
                        operation_id="a" * 32,
                        scope="user",
                        expires=int(time.time()) + 240,
                        steps=[dict(slot="A", before=0, after=1)],
                    )
                    items = (
                        []
                        if state == "empty"
                        else [
                            dict(
                                plan=plan,
                                source="codex",
                                event_id="b" * 32,
                                observed=time.time(),
                                reason="Проверить значение в реестре текущего пользователя.",
                                state=state,
                                error="stale_target" if state == "failed" else None,
                                task_id="c" * 32 if state == "running" else None,
                                steps=[
                                    "applied" if state == "succeeded" else "pending"
                                ],
                            )
                        ]
                    )
                    queue = dict(items=items, pending=pending)
                    panel.dot_data = dict(
                        enabled=True,
                        preferences=Preferences().model_dump(),
                        history=[],
                        requests=[],
                        initiative=dict(
                            operations=queue,
                            policy=Policy().model_dump(),
                            history=[],
                            delegations=[],
                        ),
                    )
                    panel.display(
                        dict(
                            pid=os.getpid(),
                            modules=[dict(name="dot", state="running")],
                            counts=dict(active=int(state == "running")), action_center=queue,
                        )
                    )
                    panel.dotChanged.emit()
                    for w, h in ((1920, 1080), (470, 350)):
                        win.resize(w, h)
                        win.go("modules", "dot", 0)
                        QTest.qWait(150)
                        visual_item(win, "dotMonitoring").setProperty("tab", 4)
                        QTest.qWait(250)
                        visual_item(win, "actionCenter")
                        if w == 470:
                            scroll_to(win, "actionCenter")
                        assert win.grabWindow().save(
                            str(target / f"dot-{state}-{w}x{h}.png")
                        )
                    if pending:
                        win.resize(1920, 1080)
                        win.go("overview", "", 0)
                        QTest.qWait(300)
                        assert win.grabWindow().save(
                            str(target / "overview-awaiting.png")
                        )
                win.resize(960, 640)
                win.go("overview", "", 0)
                QTest.qWait(200)
                def counts(active, pending):
                    panel.display(dict(pid=os.getpid(), modules=[dict(name="dot",state="running")],
                                       counts=dict(active=active,pending=pending),
                                       action_center=dict(items=[],pending=pending)))
                counts(0, 0)
                tasks = visual_item(win, "overview-tasks")
                approvals = visual_item(win, "overview-approvals")
                assert not tasks.property("highlighted") and not approvals.property("highlighted")
                frames = []
                def record_flash():
                    frames.append((round((time.perf_counter() - started) * 1000), tasks.property("flash")))
                tasks.flashChanged.connect(record_flash)
                clip_frames = []
                if expected == 1:
                    from identity_evidence import bitmap
                    from PySide6.QtCore import QPointF
                    origin = tasks.mapToScene(QPointF())
                    region = (int(origin.x()), int(origin.y()), int(tasks.width()), int(tasks.height()))
                    clip_frames.append(bitmap(win.grabWindow().copy(*region)))
                started = time.perf_counter()
                counts(2, 1)
                if clip_frames:
                    for _ in range(9):
                        QTest.qWait(35)
                        clip_frames.append(bitmap(win.grabWindow().copy(*region)))
                    clip_frames[0].save(target / "counter-increase.gif", save_all=True,
                                        append_images=clip_frames[1:], duration=45, optimize=False)
                else:
                    QTest.qWait(100)
                assert tasks.property("count") == 2 and approvals.property("highlighted")
                assert tasks.property("highlighted")
                assert win.grabWindow().save(str(target / "overview-active-highlight.png"))
                QTest.qWait(500)
                tasks.flashChanged.disconnect(record_flash)
                assert any(value > 0 for _, value in frames) and tasks.property("flash") == 0, (profile, frames, win.visibility(), tasks.property("previous"))
                (target / "counter-animation.json").write_text(json.dumps(frames))
                click(win, "overview-tasks")
                assert win.property("page") == "tasks" and win.property("listFilter") == 1
                win.go("overview", "", 0)
                QTest.qWait(200)
                click(win, "overview-approvals")
                assert win.property("moduleId") == "dot" and win.property("dotTab") == 4
                counts(0, 0)
                # The finding is synthetic. No repository or model is contacted.
                did = "d" * 32
                sha = "1" * 40
                finding = dict(
                    repository="example/engine",
                    branch="main",
                    sha=sha,
                    hypothesis="При пустом имени сохранение пропускает обязательный аргумент.",
                    risk="low",
                    confidence=0.72,
                    plan=["Сверить обработчик пустого имени на указанной ревизии."],
                    open_issues="unknown",
                    open_prs="unknown",
                    active_tasks="unknown",
                    evidence=[
                        dict(
                            path="src/save.py",
                            line=7,
                            end_line=7,
                            link=f"https://github.com/example/engine/blob/{sha}/src/save.py#L7",
                            observation="Вызов на строке 7 передаёт только имя.",
                        )
                    ],
                )
                sample = dict(
                    id=did,
                    repo=finding["repository"],
                    sha=sha,
                    hypothesis=finding["hypothesis"],
                    state="deferred",
                )
                initiative = panel.dot_data["initiative"]
                initiative.update(
                    policy=Policy(discovery=True, level="active", categories=["development"], repositories=["example/engine"]).model_dump(),
                    discoveries=dict(items=[sample]),
                    selected_discovery=dict(id=did, finding=finding, handoff=None),
                )
                now = time.time()
                initiative.update(stats=dict(messages=0, research=1, delegations=0),
                                  research=[dict(id="e"*32, repo=sample["repo"], category="development", created=now,
                                                 expires=now+900, state="saved", discovery_id=did)])
                panel.dotChanged.emit()
                win.go("modules", "dot", 0)
                QTest.qWait(150)
                visual_item(win, "dotMonitoring").setProperty("tab", 4)
                for w, h in ((1920, 1080), (470, 350)):
                    win.resize(w, h)
                    QTest.qWait(300)
                    scroll_to(win, "discoveryQueue")
                    assert win.grabWindow().save(
                        str(target / f"discovery-deferred-{w}x{h}.png")
                    )
                for w, h in ((1920, 1080), (830, 650), (470, 350)):
                    win.resize(w, h)
                    for section, name in enumerate(("overview", "activity", "settings")):
                        win.setProperty("initiativeSection", section)
                        QTest.qWait(200)
                        scroll_to(win, "initiativeTabs")
                        assert win.grabWindow().save(str(target / f"initiative-{name}-{w}x{h}.png"))
                    win.setProperty("initiativeSection", 0)
                    win.go("overview", "", 0)
                    QTest.qWait(250)
                    assert win.grabWindow().save(str(target / f"system-overview-{w}x{h}.png"))
                    win.go("modules", "dot", 0)
                    QTest.qWait(150)
                    visual_item(win, "dotMonitoring").setProperty("tab", 4)
                panel.show_message(
                    dict(
                        id="notify:" + "d" * 64,
                        source="Dot",
                        title="example/engine",
                        origin="remote_notification",
                        content_markdown="Посмотрел сохранение. Похоже, при пустом имени теряется аргумент. Отправить Codex на проверку?",
                        discovery_id=did,
                        persistent=True,
                        delivery="queued",
                    )
                )
                QTest.qWait(350)
                assert panel.overlay.grabWindow().save(
                    str(target / "discovery-overlay.png")
                )
                panel.closeAnswer("dismissed")
        finally:
            panel.close()
            app.processEvents()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
