"""Capture the production Action Center QML using isolated, synthetic operation states."""

import json
import os
from pathlib import Path
import sys
from datetime import UTC, datetime
from shutil import copyfile
import subprocess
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


def focused_editor(checkpoint, profile):
    """Give a separate native process keyboard focus before showing the overlay."""
    import psutil
    import win32api
    import win32con
    import win32gui
    import win32process
    from frame_target import editor_window, owner
    from dot_reply_desktop import EDITOR_TITLE

    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("dot_reply_desktop.py")), "--editor"])
    launcher = psutil.Process(process.pid)
    selected = None
    clicked = False
    try:
        until = time.monotonic() + 15
        while time.monotonic() < until:
            if process.poll() is not None:
                raise RuntimeError(f"Editor exited: {process.returncode}")
            if selected is None:
                handles = []
                win32gui.EnumWindows(lambda h, _: handles.append(h), None)
                selected = editor_window(handles, EDITOR_TITLE, launcher, win32gui, win32process)
                if selected:
                    hwnd, ui = selected
                    checkpoint("activate", profile=profile, launcher=process.pid, editor=ui.pid, hwnd=hwnd)
            if selected:
                if not ui.is_running() or owner(hwnd, win32gui, win32process) != ui.pid:
                    raise RuntimeError("Editor generation lost")
                if not clicked:
                    point = win32gui.ClientToScreen(hwnd, (35, 40))
                    if owner(win32gui.WindowFromPoint(point), win32gui, win32process) == ui.pid:
                        win32api.SetCursorPos(point)
                        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
                        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
                        clicked = True
                elif win32gui.GetForegroundWindow() == hwnd:
                    checkpoint("focused", profile=profile, launcher=process.pid, editor=ui.pid, hwnd=hwnd)
                    print(f"Editor launcher={process.pid} ui={ui.pid} hwnd={hwnd}", flush=True)
                    return (process, ui), hwnd
            QTest.qWait(80)
        raise AssertionError(f"Editor focus timeout: launcher={process.pid}, selected={selected}, "
                             f"foreground={win32gui.GetForegroundWindow()}")
    except BaseException:
        if selected and ui.is_running():
            ui.terminate()
        elif process.poll() is None:
            process.terminate()
        process.wait(10)
        raise


def capture(dest):
    dest.mkdir(parents=True, exist_ok=True)

    def checkpoint(phase, **data):
        (dest / "last-phase.json").write_text(json.dumps(dict(
            pid=os.getpid(), scale=os.getenv("QT_SCALE_FACTOR"), phase=phase, **data)))

    checkpoint("create")
    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(RuntimePanel, "tick", lambda self: None),
        # Display fixtures must neither register a desktop-wide hotkey nor inherit
        # a conflict from another application. Native hotkeys have their own suite.
        patch("marvin.ui.panel.EmergencyKey.install", return_value=""),
        patch("marvin.ui.media.Shortcut.set", side_effect=lambda value, field: value),
    ):
        access = LocalAccess()
        access.module("dot", True)
        access.set_policy("dot_notify", "session")
        panel = RuntimePanel(Mock(), access, Path(directory), Mock(), Mock(), "")
        win = panel.window
        editor = None
        try:
            def fixture_request(op, fields=None, callback=None, **kwargs):
                if op != "dot_panel" or not callback:
                    return
                if fields and fields.get("action") == "github_projects":
                    change = fields["changes"]
                    names = ["example/engine","example/tools"] if not change["cursor"] else ["example/demo"]
                    if change["query"]:
                        names = [name for name in names if change["query"] in name]
                    callback(dict(state="ready",repositories=names,next_cursor="" if change["cursor"] or change["query"] else "next"))
                    return
                if fields and fields.get("action") == "add_github_projects":
                    panel.dot_data["initiative"]["policy"]["repositories"].extend(fields["changes"]["repositories"])
                if fields and fields.get("action") == "initiative_settings":
                    policy = panel.dot_data["initiative"]["policy"]
                    policy.update(Policy.model_validate({**policy, **fields["changes"]}).model_dump())
                callback(panel.dot_data)
            panel.request = fixture_request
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
                win.setProperty("initiativeSection", 0)
                win.setProperty("initiativePendingOnly", False)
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
                    checkpoint("queue", profile=profile, state=state)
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
                    if state == "empty":
                        # Isolated example of a configured companion without a proactive receiver.
                        quiet = panel.dot_data["initiative"]
                        quiet.update(policy=Policy(level="companion").model_dump(),
                                     subscription=dict(subscribed=False,state="idle"),
                                     stats=dict(messages=0,research=0,delegations=0,new_findings=0,deferred_findings=0))
                        panel.dot_data["subscribed"] = True
                        panel.dotChanged.emit()
                        win.resize(1060,790)
                        scroll_to(win,"initiativeTabs")
                        visual_item(win,"emptyProposalQueue")
                        visual_item(win,"askDotToConnect")
                        assert win.grabWindow().save(str(target / "initiative-empty-companion.png"))
                        click(win,"proposalHistory")
                        assert visual_item(win,"proposalHistory").property("selected")
                        click(win,"proposalHistory")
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
                win.setProperty("initiativePendingOnly", False)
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
                    category="development",
                    repo=finding["repository"],
                    sha=sha,
                    hypothesis=finding["hypothesis"],
                    state="deferred",
                    updated=time.time()-3600,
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
                # All examples here are local display fixtures. No provider executes a job.
                stamp = datetime.now(UTC).isoformat()
                eid = "e" * 32
                queue = dict(pending=1, items=[dict(
                    plan=plan, digest="f"*64, source="dot", observed=now,
                    reason="Проверить изменение параметра в реестре пользователя.",
                    event_id=eid, state="awaiting_approval", steps=["pending"],
                )])
                task = dict(id="b"*32, task_id="a"*32, event_id="b"*32, state="succeeded", reason="explain_measurements",
                            created=now-300, finished=now-30, model="Codex", result="Изменение не потребовалось.")
                initiative.pop("selected_discovery", None)
                initiative.update(subscription=dict(subscribed=True,state="registered"), operations=queue, delegations=[task],
                                  discoveries=dict(items=[dict(sample, id="c"*32, state="new", updated=now), sample]),
                                  stats=dict(messages=1, research=1, delegations=1, new_findings=1, deferred_findings=1))
                panel.dotChanged.emit()
                panel.display(dict(pid=os.getpid(), modules=[dict(name=n,state="running") for n in ("dot","codex","system")],
                                   counts=dict(active=2,running=2,primary_kind="system_diagnostics",primary_category="storage"), action_center=queue,
                                   tunnel=dict(phase="connected",last_remote_request=stamp)))
                # The inventory is intentionally unsorted, with a large secondary volume.
                volumes = [dict(path="D:/",label="Проекты",system=False,free=32*1024**3,percent=90),
                           dict(path="C:/",label="Windows",system=True,free=214*1024**3,percent=55)]
                measurements = dict(cpu=18,ram=46,gpu=None,measuredAt=now,disksMeasuredAt=now-4,disks=volumes)
                panel.update_metrics(measurements)
                win.resize(1920,1080)
                win.go("overview","",0)
                QTest.qWait(240)
                subtitle = visual_item(win,"assistantTaskDescription")
                assert subtitle.property("visible") and subtitle.property("text") == "Анализ накопителей  ·  ещё 1", (
                    subtitle.property("visible"), subtitle.property("text"),
                    visual_item(win, "assistantSurface").property("stateKey"), panel.state.get("counts"),
                    panel.problem, panel.state.get("pending_operation"))
                for key, value in (("cpu",18), ("ram",46), ("gpu",None)):
                    meter = visual_item(win, "resource-" + key)
                    if value is None:
                        assert meter.property("display") == "Нет данных"
                    else:
                        assert meter.property("percent") == value
                from PySide6.QtCore import QPointF
                from PySide6.QtGui import QColor
                primary = visual_item(win,"volume-C:/")
                secondary = visual_item(win,"volume-D:/")
                assert not primary.property("critical") and secondary.property("critical")
                # The system volume appears first even if the provider returns it last.
                start = primary.mapToScene(QPointF())
                following = secondary.mapToScene(QPointF())
                assert following.y() > start.y() or following.x() > start.x()
                normal_ink = visual_item(win,"usage-C:/").property("ink")
                warning_ink = visual_item(win,"usage-D:/").property("ink")
                assert normal_ink != warning_ink and QColor(warning_ink).red() > QColor(warning_ink).green()
                for percent, critical in ((89.9,False),(90,True),(96,True),(None,False),(15,False)):
                    panel.update_metrics(dict(measurements,cpu=percent,ram=percent,gpu=percent,
                                              disks=[dict(volumes[0],percent=percent),volumes[1]]))
                    QTest.qWait(60)
                    for key in ("resource-cpu","resource-ram","resource-gpu","volume-D:/"):
                        assert visual_item(win,key).property("critical") == critical
                    assert visual_item(win,"usage-D:/").property("ink") == (warning_ink if critical else normal_ink)
                panel.update_metrics(dict(measurements,cpu=92))
                QTest.qWait(230)
                for w,h in ((470,350),(830,650),(1920,1080)):
                    win.resize(w,h)
                    QTest.qWait(130)
                    scroll_to(win,"overviewDisks")
                    for key in ("cpu","ram","gpu"):
                        cell = visual_item(win,"resource-" + key)
                        icon = visual_item(win,"resource-icon-" + key)
                        center = icon.mapToItem(cell,icon.width()/2,0).x()
                        assert abs(center - cell.width()/2) <= 1, (w,key,center,cell.width())
                    assert win.grabWindow().save(str(target / f"hardware-two-volumes-{w}x{h}.png"))
                panel.update_metrics(measurements)
                visual_item(win,"pageScroll").setProperty("contentY",0)
                QTest.qWait(230)
                assert win.grabWindow().save(str(target / "dashboard-running.png"))
                panel.dot_data["subscribed"] = True
                connection = visual_item(win,"initiativeConnection")
                # Exercise the displayed counters, including an unknown measurement.
                for count, display in ((3, "3"), (0, "0"), (None, "—"), (1, "1")):
                    initiative["stats"]["new_findings"] = count
                    panel.dotChanged.emit()
                    QTest.qWait(50)
                    assert visual_item(win, "metricValue-flag").property("text") == display
                for stage, status in (
                    ("permission",dict(subscribed=False,state="permission_error")),
                    ("ask",dict(subscribed=False,state="idle")),
                    ("approve",dict(subscribed=False,state="waiting_approval",pending_url="https://example.org/dot")),
                    ("verify",dict(subscribed=False,state="verifying")),
                    ("ready",dict(subscribed=True,state="registered")),
                ):
                    initiative["subscription"] = status
                    panel.dotChanged.emit()
                    QTest.qWait(120)
                    assert connection.property("stage") == stage, (profile,stage,connection.property("stage"))
                    assert connection.property("configuring") == (stage != "ready")
                    if stage != "ready":
                        assert connection.property("step") == {"permission":0,"ask":1,"approve":2,"verify":2}[stage]
                    if stage in ("ask","approve"):
                        assert win.grabWindow().save(str(target / ("connect-" + stage + ".png")))
                win.showFullScreen()
                QTest.qWait(280)
                assert win.grabWindow().save(str(target / "dashboard-fullscreen.png"))
                win.showNormal()
                win.resize(1920,1080)
                win.setProperty("initiativePendingOnly", True)
                win.setProperty("initiativeSection", 2)
                if profile == "marvin":
                    click(win,"overviewDotHeading")
                else:
                    from PySide6.QtCore import Qt
                    visual_item(win,"overviewDotHeading").forceActiveFocus(Qt.FocusReason.TabFocusReason)
                    QTest.keyClick(win,Qt.Key.Key_Return)
                    QTest.qWait(120)
                assert win.property("moduleId") == "dot" and win.property("dotTab") == 4
                assert win.property("initiativeSection") == 0 and not win.property("initiativePendingOnly")
                for section, name in enumerate(("proposals","chronology","policy")):
                    win.setProperty("initiativeSection",section)
                    QTest.qWait(200)
                    if section == 0:
                        for width, height in ((470,350),(830,650),(1920,1080)):
                            win.resize(width,height)
                            QTest.qWait(120)
                            starts = [
                                visual_item(win,name).mapToItem(win.contentItem(),0,0).x()
                                for name in ("reviewOperation","sendFinding-new","sendFinding-deferred")
                            ]
                            assert max(starts)-min(starts) <= 1, (width, starts)
                    scroll_to(win,"initiativeTabs")
                    assert win.grabWindow().save(str(target / (name + ".png")))
                policy = initiative["policy"]
                before = list(policy["sources"])
                initiative.update(blocked={"network":["system_network"]}, used=policy["per_day"])
                panel.dotChanged.emit()
                QTest.qWait(120)
                click(win,"initiative-source-network")
                QTest.qWait(100)
                assert policy["sources"] == before
                assert visual_item(win,"initiative-blocked-network").property("text") == "Доступ к сети закрыт"
                for width in (1920,470):
                    win.resize(width,1080)
                    QTest.qWait(150)
                    scroll_to(win, "initiativeTabs")
                    assert win.grabWindow().save(str(target / f"sources-{width}.png"))
                click(win,"initiativeSave")
                assert policy["sources"] == before + ["network"]
                win.resize(1920,1080)
                QTest.qWait(150)
                def hidden(name):
                    # These toggles and the fixture's callbacks are synchronous.
                    # Establish the page boundary and flush queued bindings before
                    # checking absence; do not spend a positive-lookup timeout on
                    # every correctly hidden control. Positive lookups retain 5 s.
                    visual_item(win, "dotMonitoring")
                    QTest.qWait(0)
                    try:
                        visual_item(win, name, timeout=0)
                    except AssertionError:
                        return True
                    return False

                icons = [visual_item(win,"modeIcon-"+level).property("glyph") for level in ("off","important","active","companion")]
                assert len(set(icons)) == 4
                assert hidden("initiativeCodexBudget")
                assert not hidden("initiativeProjects")
                click(win,"initiative-toggle-discovery")
                assert hidden("initiativeProjects")
                click(win,"initiative-toggle-discovery")
                assert visual_item(win,"initiativeResearchSummary").property("label").endswith(": 1")
                click(win,"initiative-toggle-delegate")
                click(win,"initiativeCodexBudget-toggle")
                QTest.qWait(240)
                assert visual_item(win,"initiative-field-reserve_percent").property("value") == 25
                click(win,"initiative-toggle-delegate")
                assert hidden("initiative-field-reserve_percent")
                click(win,"initiative-mode-off")
                assert hidden("initiative-toggle-discovery") and hidden("initiativeQuiet")
                visual_item(win,"initiativeAccess-toggle")
                click(win,"initiative-mode-active")
                assert visual_item(win,"initiativeResearchSummary").property("label").endswith(": 1")
                assert hidden("chooseGithubProjects")
                initiative["github_project_revision"] = "fixture-account"
                panel.dotChanged.emit()
                QTest.qWait(120)
                click(win,"chooseGithubProjects")
                QTest.qWait(120)
                assert not visual_item(win,"github-project-example/engine").isEnabled()
                click(win,"github-project-example/tools")
                click(win,"nextGithubProjects")
                QTest.qWait(120)
                click(win,"github-project-example/demo")
                click(win,"previousGithubProjects")
                QTest.qWait(120)
                visual_item(win,"githubProjectSearch").setProperty("text","tools")
                click(win,"searchGithubProjects")
                QTest.qWait(120)
                assert hidden("github-project-example/engine")
                assert visual_item(win,"github-project-example/tools").property("selected")
                assert win.grabWindow().save(str(target / "projects-with-test-provider.png"))
                click(win,"addGithubProjects")
                initiative.pop("github_project_revision")
                panel.dotChanged.emit()
                QTest.qWait(120)
                assert hidden("chooseGithubProjects")
                assert visual_item(win,"initiativeResearchSummary").property("label").endswith(": 3")
                click(win,"editProjectList")
                manual = visual_item(win,"projectNamesEntry")
                assert manual.property("text") == "example/engine, example/tools, example/demo"
                manual.setProperty("text","invalid")
                assert not visual_item(win,"saveProjectNames").isEnabled()
                manual.setProperty("text","example/engine, local/project")
                click(win,"saveProjectNames")
                assert visual_item(win,"initiativeResearchSummary").property("label").endswith(": 2")
                native_focus = sys.platform == "win32" and app.platformName() == "windows" and expected == 1
                if native_focus:
                    import win32gui
                    win.showMinimized()
                    checkpoint("editor", profile=profile)
                    editor, foreground = focused_editor(checkpoint, profile)
                for name, title, body, context in (
                    ("discovery","example/engine","Посмотрел сохранение. Похоже, при пустом имени теряется аргумент. Отправить Codex на проверку?",dict(discovery_id="c"*32, activity_category="development")),
                    ("operation","Проверка параметра","Нашёл расхождение в настройке. Посмотри план изменения, прежде чем его запускать.",dict(event_id=eid, operation_id=plan["operation_id"], plan_digest="f"*64,activity_category="system")),
                    ("codex-result","Проверка завершена","Codex проверил наблюдение. Изменение не потребовалось.",dict(event_id=task["event_id"],related_task_id=task["task_id"],activity_category="development")),
                ):
                    view = {"discovery": {"finding_state":"new"}, "operation": {"operation_state":"awaiting_approval"},
                            "codex-result": {"task": {"state":task["state"], "finished":task["finished"]}}}[name]
                    checkpoint("overlay", profile=profile, name=name)
                    panel.show_message(dict(id="notify:"+name,initiative_view=view, source="Dot",title=title,origin="remote_notification",
                                            content_markdown=body,rich_response=dict(version=1,blocks=[dict(type="markdown",text=body)]),
                                            accepted_at=stamp, persistent=False, delivery="queued", **context))
                    for _ in range(10):
                        QTest.qWait(35)
                        if native_focus:
                            assert editor[1].is_running() and win32gui.GetForegroundWindow() == foreground and win.visibility().name == "Minimized", name
                    path = target / (name + "-overlay.png")
                    if native_focus:
                        import win32con
                        from PIL import ImageGrab
                        hwnd = int(panel.overlay.winId())
                        assert win32gui.GetWindowLong(hwnd,win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST
                        ImageGrab.grab(bbox=win32gui.GetWindowRect(hwnd)).save(path)
                    else:
                        assert panel.overlay.grabWindow().save(str(path))
                    panel.closeAnswer("dismissed")
                if editor:
                    editor[1].terminate()
                    editor[0].wait(10)
                    editor = None
                    win.showNormal()
            if expected == 1:
                checkpoint("review")
                review = dest.parent / "review"
                review.mkdir(exist_ok=True)
                for index, (profile,name) in enumerate((
                    ("marvin","dashboard-fullscreen"), ("covas","dashboard-fullscreen"), ("marvin","proposals"),
                    ("marvin","chronology"), ("covas","policy"), ("covas","discovery-overlay"),
                    ("marvin","operation-overlay"), ("covas","codex-result-overlay"), ("marvin","dashboard-running")
                ),1):
                    copyfile(dest/profile/(name+".png"),review/f"{index:02}-{profile}-{name}.png")
                for profile in ("marvin","covas"):
                    for width in (1920, 470):
                        copyfile(dest/profile/f"sources-{width}.png", review/f"{profile}-sources-{width}.png")
                    copyfile(dest/profile/"hardware-two-volumes-1920x1080.png",review/f"{profile}-disks.png")
                    copyfile(dest/profile/"initiative-empty-companion.png",review/f"{profile}-initiative-empty.png")
                    copyfile(dest/profile/"projects-with-test-provider.png",review/f"{profile}-project-picker.png")
                (review / "README.txt").write_text(
                    "Окна работающего приложения. Все задачи, измерения, находки и предложения в этой серии "
                    "получены из изолированных демонстрационных данных. Codex и операции Windows не запускались.",
                    encoding="utf-8")
        finally:
            if editor:
                editor[1].terminate()
                editor[0].wait(10)
            panel.close()
            app.processEvents()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
