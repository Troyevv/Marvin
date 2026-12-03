"""Capture the production Action Center QML using isolated, synthetic operation states."""

import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import visual_item
from marvin.dot.contracts import Preferences
from marvin.dot.proactive import Policy
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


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
            win.setProperty("firstExposure", False)
            win.setMaximumWidth(4096)
            win.setMaximumHeight(2160)
            win.show()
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
                                reason="Проверить тестовый маркер профиля приёмки.",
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
                            action_center=queue,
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
        finally:
            panel.close()
            app.processEvents()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
