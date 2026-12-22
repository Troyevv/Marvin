"""Actual Qt window size after disclosure, live result replacement and manual resizing."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DecisionGeometry(unittest.TestCase):
    def test_first_frame_precedes_first_protected_consent(self):
        self.run_consent("--first-consent")

    def test_unavailable_consent_preserves_control_center_and_denies_request(self):
        self.run_consent("--unavailable-consent")

    def run_consent(self, mode):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run(
                [sys.executable, __file__, directory, mode],
                cwd=directory,
                env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_fit_and_manual_size_in_logical_pixels(self):
        for scale in ("1", "1.5"):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory() as directory:
                Path(directory, "screen.json").write_text(
                    json.dumps(
                        {
                            "screens": [
                                dict(
                                    name="Test",
                                    x=0,
                                    y=0,
                                    width=2560,
                                    height=2160,
                                    logicalDpi=96,
                                    logicalBaseDpi=96,
                                    dpr=1,
                                )
                            ]
                        }
                    )
                )
                run = subprocess.run(
                    [sys.executable, __file__, directory],
                    cwd=directory,
                    env=os.environ
                    | {
                        "QT_QPA_PLATFORM": "offscreen:configfile=screen.json",
                        "QT_SCALE_FACTOR": scale,
                        "QT_QUICK_BACKEND": "software",
                    },
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def exercise(directory):
    from unittest.mock import Mock, patch
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from PySide6.QtCore import QObject
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel
    from control_center_capture import visual_item

    app = QApplication([])
    with patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
    try:
        w = panel.consent
        panel.set_dialog(
            dict(
                kind="result",
                state="succeeded",
                plan=dict(
                    operation_id="abc", steps=[dict(slot="A", before=0, after=1)]
                ),
                steps=["applied"],
            )
        )
        QTest.qWait(240)
        scroll = visual_item(w, "decisionScroll")
        small = w.height()
        assert scroll.property("contentHeight") <= scroll.height() + 1, (
            small,
            scroll.height(),
            scroll.property("contentHeight"),
        )
        details = w.findChild(QObject, "planDetails")
        details.setProperty("expanded", True)
        QTest.qWait(320)
        assert w.height() > small and w.screen().availableGeometry().contains(
            w.frameGeometry()
        ), (small, w.height(), w.frameGeometry())
        details.setProperty("expanded", False)
        QTest.qWait(320)
        assert w.height() == small
        w.resize(w.width() - 24, small - 90)
        QTest.qWait(60)
        manual = w.size()
        details.setProperty("expanded", True)
        QTest.qWait(300)
        assert w.size() == manual and scroll.property("contentHeight") > scroll.height()
        assert visual_item(w, "declineDecision").isVisible()
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            step = dict(effect="stellaris_command", caption="Отправить флот", summary="Сол · 17", arguments_json=json.dumps(
                dict(arguments=dict(params=dict(fleet_id=17, system_id=8, queue=True)))))
            panel.set_dialog(dict(kind="plan", plan=dict(action="gaming_action", game="stellaris",
                             operation_id="abc", steps=[step], expires=1900000000)))
            QTest.qWait(240)
            target = visual_item(w, "stellarTarget")
            assert target and target.isVisible() and target.property("value") == "Сол · 17"
            for key, value in (("fleet_id", "17"), ("system_id", "8"), ("queue", "Да")):
                arg = visual_item(w, "stellarArgument-" + key)
                assert arg and arg.property("value") == value, (theme, key)
            assert visual_item(w, "approveDecision").isVisible()
    finally:
        panel.close()
        app.quit()


def first_consent(directory, unavailable):
    import multiprocessing
    import shutil
    import time
    from unittest.mock import Mock, patch
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import click, visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.mcp.window import PanelReply, PanelRequest
    from marvin.ui import panel as panel_module
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    runtime, channel = multiprocessing.Pipe()
    profile = Path(directory)
    access = LocalAccess(profile)
    qml = panel_module.QML
    if unavailable:
        qml = shutil.copytree(qml, profile / "ui" / "qml")
        (qml / "DecisionWindow.qml").unlink()
        shutil.copytree(panel_module.QML.parent / "art", qml.parent / "art")
    with patch.object(RuntimePanel, "tick", lambda self: None), patch.object(panel_module, "QML", qml):
        panel = RuntimePanel(channel, access, profile, Mock(), Mock(), "")
    try:
        frame = QSignalSpy(panel.window.frameSwapped)
        panel.window.update()
        assert frame.count() or frame.wait(3000), "the control center never rendered"
        assert panel.window.findChild(QQuickWindow, "decisionWindow") is None, "idle startup created a consent window"

        def request(letter, grant, payload):
            until = time.monotonic() + 3
            while panel.access_pending and time.monotonic() < until:
                QTest.qWait(5)
            assert not panel.access_pending
            req = PanelRequest(version=1, id=letter * 32, grant=grant,
                               deadline=time.monotonic() + 15, epoch=access.require(grant), payload=payload)
            runtime.send_bytes(req.model_dump_json().encode())
            panel.dispatch_capture()
            return req.id

        if unavailable:
            panel.grantPolicy("system_file_read", "session")
            key = request("c", "system_file_read", {"file": "test.txt", "byte_range": "0 + 16"})
            assert runtime.poll()
            reply = PanelReply.model_validate_json(runtime.recv_bytes())
            assert reply.id == key and reply.error == "source_unavailable"
            assert panel.window.isExposed() and not panel.dialog and not panel.capture_request
            assert panel.window.findChild(QQuickWindow, "decisionWindow") is None
            return

        panel.grantPolicy("desktop_capture", "session")
        windows = []
        def protect(handle):
            window = panel.window.findChild(QQuickWindow, "decisionWindow")
            assert window and int(window.winId()) == handle
            assert not window.isVisible() and not panel.dialog, "unprotected consent was published"
            windows.append(window)
            if len(windows) == 3:
                access.set_policy("desktop_capture", "denied")
            return len(windows) > 1

        with patch("marvin.desktop.windows.protect_consent", side_effect=protect):
            request("a", "desktop_capture", {"source_id": "test-display"})
            assert runtime.poll() and PanelReply.model_validate_json(runtime.recv_bytes()).error == "unsupported"
            assert not windows[0].isVisible() and not panel.capture_request
            key = request("b", "desktop_capture", {"source_id": "test-display"})
            window = windows[0]
            assert windows[1] is window and window.isVisible() and window.property("consentKey") == key
            approve = visual_item(window, "approveDecision")
            assert not panel.presented and not approve.isEnabled(), "approval enabled before paint"
            until = time.monotonic() + 3
            while panel.presented != key and time.monotonic() < until:
                QTest.qWait(10)
            assert panel.presented == key and approve.isEnabled(), "approval did not follow the actual frame"
            assert window.activeFocusItem() is visual_item(window, "declineDecision"), "approval was focused by default"
            click(window, "declineDecision")
            assert runtime.poll() and PanelReply.model_validate_json(runtime.recv_bytes()).error == "permission_denied"
            assert not window.isVisible()
            key = request("d", "desktop_capture", {"source_id": "test-display"})
            assert runtime.poll(), "a revoked request survived preparation"
            reply = PanelReply.model_validate_json(runtime.recv_bytes())
            assert reply.id == key and reply.error == "permission_denied"
            assert not panel.capture_request and not window.isVisible()

        # Command has its own lifecycle. A decision needs a newly presented
        # frame and both grants, whether the flight window is shown or hidden.
        write = "edgpt_engineering_plan_write"
        panel.grantPolicy("edgpt_game", "session")
        panel.grantPolicy(write, "session")
        command = panel.window.findChild(QQuickWindow, "flightCommandWindow")
        for letter, visible in (("e", False), ("f", True), ("1", False)):
            command.setVisible(visible)
            key = request(letter, write, {"title": "Создать", "details": "Тест G5\n" * 24})
            assert not panel.presented and not approve.isEnabled()
            until = time.monotonic() + 3
            while panel.presented != key and time.monotonic() < until:
                QTest.qWait(10)
            assert panel.presented == key and approve.isEnabled()
            if letter == "1":
                access.set_policy("edgpt_game", "denied")
            click(window, "approveDecision")
            assert runtime.poll()
            reply = PanelReply.model_validate_json(runtime.recv_bytes())
            assert reply.id == key and reply.error == ("permission_denied" if letter == "1" else None)
            assert not panel.capture_request and not window.isVisible()
    finally:
        panel.close()
        runtime.close()
        app.quit()


if __name__ == "__main__":
    if sys.argv[2:]:
        first_consent(sys.argv[1], sys.argv[2] == "--unavailable-consent")
    else:
        exercise(sys.argv[1])
