"""Render the production QML with synthetic Windows inventory in a disposable profile."""

from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import visual_item
from marvin.mcp.access import LocalAccess
from marvin.system.lifecycle_inventory import target
from marvin.ui.panel import RuntimePanel


def inventory(kind):
    if kind == "processes":
        names = ["firefox", "swriter", "charmap", "explorer", "winver", "dwm"]
        return [
            target(
                name=name + ".exe",
                pid=4200 + i,
                identity=f"{4200 + i}/134405683200000000",
                created_ticks="134405683200000000",
                source="Windows · Win32",
                executable=path,
                actions=["close", "terminate"] if control else [],
                memory_bytes=mib * 1048576,
            )
            for i, (name, path, control, mib) in enumerate(
                zip(
                    names,
                    [
                        r"C:\Program Files\Mozilla Firefox\firefox.exe",
                        r"C:\Program Files\LibreOffice\program\swriter.exe",
                        r"C:\Windows\System32\charmap.exe",
                        r"C:\Windows\explorer.exe",
                        r"C:\Windows\System32\winver.exe",
                        r"C:\Windows\System32\dwm.exe",
                    ],
                    [True, True, True, False, True, False],
                    [574, 183, 16, 92, 9, 65],
                    strict=True,
                )
            )
        ]
    return [
        target(
            name=name,
            identity=name,
            source=source,
            version=version,
            publisher=publisher,
            actions=actions,
        )
        for name, source, version, publisher, actions in [
            (
                "Contour Studio",
                "Windows Installer · пользователь",
                "1.4.0",
                "Contour",
                ["uninstall"],
            ),
            ("Mozilla Firefox", "Windows · Program Files", None, None, ["launch"]),
            ("Таблица символов", "Windows · System32", None, None, ["launch"]),
            ("LibreOffice", "HKLM64", "26.2", "The Document Foundation", []),
            (
                "Microsoft.WindowsCalculator",
                "appx",
                "11.26",
                "Microsoft Corporation",
                [],
            ),
        ]
    ]


def capture(profile, dest):
    app = QApplication([])
    dest.mkdir(parents=True, exist_ok=True)
    access = LocalAccess()
    access.configure({"system_app_inventory", "system_app_control", "operations"})
    scenario = "active"

    extensions = []

    def request(panel, op, fields=None, callback=None, **options):
        if op == "command_session_extend":
            assert options["trusted"]
            extensions.append(fields)
        if op == "system_control_targets":
            rows = inventory(fields["kind"]) if scenario == "active" else []
            data = dict(
                snapshot="a" * 32,
                observed_at="2026-12-04T06:00:00Z",
                total=len(rows),
                items=[r.model_dump() for r in rows],
                limitations=[],
            )
            QTimer.singleShot(
                0,
                lambda: callback(
                    data if scenario != "error" else {"error": "source_unavailable"}
                ),
            )

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(RuntimePanel, "tick", lambda self: None),
        patch.object(RuntimePanel, "request", request),
    ):
        panel = RuntimePanel(Mock(), access, Path(tmp), Mock(), Mock(), "")
        try:
            panel.preference("assistant", profile)
            panel.preference("animations", False)
            panel.display(
                {
                    "pid": 4201,
                    "modules": [
                        {"name": "system", "state": "running", "builtin": True}
                    ],
                }
            )
            panel.update_metrics(
                {
                    "cpu": 18,
                    "series": [
                        {"cpu": v, "x": i / 5}
                        for i, v in enumerate((9, 12, 16, 14, 22, 18))
                    ],
                }
            )
            window = panel.window
            window.show()
            window.resize(1920, 1080)
            window.go("modules", "system", 2)
            detail = visual_item(window, "moduleDetail")

            def shot(window, name):
                QTest.qWait(170)
                image = window.grabWindow()
                assert not image.isNull()
                assert image.save(str(dest / f"{profile}-{name}.webp"), "WEBP", 85)

            for tab, name in [(2, "processes"), (5, "applications")]:
                detail.setProperty("tab", tab)
                QTest.qWait(180)
                page = visual_item(window, "lifecyclePage")
                assert page.property("page")["total"] > 0
                shot(window, name)
            for scenario in ("empty", "error"):
                page.reset()
                shot(window, scenario)
            scenario = "active"
            detail.setProperty("tab", 2)
            window.resize(470, 350)
            QTest.qWait(180)
            page = visual_item(window, "lifecyclePage")
            scroll = visual_item(window, "pageScroll")
            scroll.setProperty(
                "contentY",
                page.mapToItem(scroll.property("contentItem"), QPointF()).y(),
            )
            shot(window, "minimum")
            step = inventory("processes")[0].step("terminate").model_dump()
            op = dict(
                kind="plan",
                plan=dict(
                    action="application_lifecycle",
                    steps=[step],
                    expires=1796369999,
                    operation_id="1" * 32,
                    reversible=False,
                ),
                digest="a" * 64,
                state="awaiting_approval",
                steps=["pending"],
            )
            panel.set_dialog(op)
            shot(panel.consent, "approval")
            panel.set_dialog({})
            panel.set_dialog(
                dict(op, kind="result", state="succeeded", steps=["applied"])
            )
            shot(panel.consent, "result")
            panel.set_dialog({})
            command = "Write-Output '<literal> & Пример'\nGet-Date"
            plan = dict(op["plan"], action="windows_command",
                        steps=[dict(shell="powershell", cwd=r"C:\Windows", timeout=15, command=command)])
            panel.set_dialog(dict(op, plan=plan))
            shot(panel.consent, "command-approval")
            assert visual_item(panel.consent, "commandPreview").property("text") == command
            panel.set_dialog({})
            panel.set_dialog(dict(op, plan=plan, kind="result", state="failed", error="nonzero_exit",
                                  command_result={"exit_code": 7}))
            shot(panel.consent, "command-result")
            panel.set_dialog({})
            panel.set_dialog(dict(op, plan=dict(plan, verification_code="073125")))
            shot(panel.consent, "command-session-offer")
            assert visual_item(panel.consent, "approveDecision").property("text") == "Только эту команду"
            duration = visual_item(panel.consent, "commandSessionDuration")
            assert duration.property("minutes") == 10
            approve = visual_item(panel.consent, "approveCommandSession")
            for index, label in enumerate(("10 минут", "30 минут", "1 час", "2 часа")):
                duration.setProperty("currentIndex", index)
                assert approve.property("text") == "Разрешить на " + label
            panel.set_dialog({})
            panel.set_dialog(dict(op, plan=dict(plan, verification_code="073125",
                                                tunnel_generation="server:" + "b"*32)))
            shot(panel.consent, "server-command-session")
            assert visual_item(panel.consent, "commandSessionDuration").property("minutes") == 120
            assert visual_item(panel.consent, "approveCommandSession").property("text") == "Разрешить на 2 часа"
            panel.set_dialog({})
            panel.command_session = dict(id="1"*32, code="073125", seconds=7200, revision=0)
            panel.commandSessionChanged.emit()
            window.go("history", "", 1)
            panel.historyReady.emit(dict(items=[dict(kind="action", module="system", title="Windows PowerShell",
                                    summary="Get-Date", event="operation.prepared", delivery="succeeded",
                                    object_id="1"*32, at="2026-12-13T10:00:00Z")], counts={}, next=0))
            shot(window, "command-session-minimum")
            bar = visual_item(window, "commandSessionBar")
            assert bar.property("remaining") == "2:00:00"

            def click(name):
                button = visual_item(window, name)
                center = button.mapToScene(button.boundingRect().center()).toPoint()
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center)
                QTest.qWait(50)

            click("extendCommandSession")
            shot(window, "command-session-extension")
            choice = visual_item(window, "commandExtensionDuration")
            choice.setProperty("currentIndex", 2)
            assert not extensions
            click("confirmCommandExtension")
            assert extensions == [dict(id="1"*32, revision=0, minutes=60)]
            panel.command_session = dict(panel.command_session, revision=1, seconds=10799)
            panel.commandSessionChanged.emit()
            window.resize(1920, 1080)
            shot(window, "command-session-active")
            assert visual_item(window, "stopCommandSession").isVisible()
            panel.command_session = {}
            panel.commandSessionChanged.emit()
            panel.set_dialog(dict(op, plan=dict(plan, elevation=True, risk="admin_command")))
            shot(panel.consent, "command-uac")
            assert visual_item(panel.consent, "commandPreview").property("text") == command
            assert visual_item(panel.consent, "approveDecision").property("text") == "Запросить UAC"
        finally:
            panel.close()
            app.processEvents()


if __name__ == "__main__":
    capture(sys.argv[1], Path(sys.argv[2]))
