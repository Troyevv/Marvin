"""Test driver for a full dev runtime and its separately spawned production UI."""

import json
import os
import sys
import time
import traceback
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest, QSignalSpy
from PySide6.QtWidgets import QApplication
from marvin import runtime
from marvin.core import tunnel
from marvin.core.config import atomic_write
import psutil
from marvin.ui.panel import RuntimePanel
from control_center_capture import click, visual_item


def skip_demo(w, wait):
    preview = visual_item(w, "profilePreview")
    button = next(item for item in preview.childItems() if item.objectName() == "skipStartup")
    clicked = QSignalSpy(button.clicked)
    phase = "start"
    try:
        click(w, "sample-boot")
        wait(lambda: preview.property("mode") == preview.property("shownMode") == "boot")
        phase = "skipStartup"
        wait(lambda: button.isVisible() and button.isEnabled() and button.width() > 0 and button.height() > 0)
        click(w, "skipStartup", item=button)
        phase = "idle"
        wait(lambda: clicked.count() == 1 and preview.property("mode") == preview.property("shownMode") == "idle")
    except Exception as error:
        error.add_note(f"demo={phase} mode={preview.property('mode')} shown={preview.property('shownMode')} "
                       f"visible={button.isVisible()} enabled={button.isEnabled()} clicks={clicked.count()}")
        raise


def drive_panel(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    app = QApplication([])
    p = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    w = p.window
    root = Path(os.environ["MARVIN_RELAUNCH_DIR"])
    stage = os.environ["MARVIN_RELAUNCH_STAGE"]

    def wait(predicate, timeout=22):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            QTest.qWait(35)
            if predicate():
                return
        edgpt = next((m for m in p.snapshot.get("modules", []) if m["name"] == "edgpt"), {})
        raise AssertionError(
            f"Timeout {stage}: {p.problem}, busy={p.busy!r}, pending={sorted(p.pending)}, "
            f"edgpt={edgpt.get('state')}, enabled={p.access.enabled('edgpt')}, "
            f"ui_pid={os.getpid()} channel={w.property('channel')} "
            f"outcome={p.snapshot.get('tunnel', {}).get('last_remote_outcome')} "
            f"setup={p.snapshot.get('tunnel', {}).get('setup_check')}"
        )

    def timing(label):
        trace = p.connection_trace
        assert trace["click"] <= trace["runtime"] <= trace["finished"] <= trace["ui"], trace
        assert trace["gateway_initialize_count"] == trace["gateway_tools_count"] == 1, trace
        if label == "reuse":
            assert trace["gateway_begin"] <= trace["gateway_end"] <= trace["reused"], trace
            assert "reused" in trace and "spawned" not in trace and "disconnect_ms" not in trace, trace
        else:
            assert trace["spawned"] <= trace["remote"] <= trace["published"], trace
            assert trace["gateway_end"] <= trace["published"], trace
        if target := os.environ.get("MARVIN_TEST_CAPTURE_CONNECTION"):
            directory = Path(target)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"timing-{label}.json").write_text(json.dumps(trace), encoding="utf8")

    def capture(state):
        target = os.environ.get("MARVIN_TEST_CAPTURE_CONNECTION")
        if target and stage == "restore":
            directory = Path(target)
            directory.mkdir(parents=True, exist_ok=True)
            QTest.qWait(230)
            assert w.grabWindow().save(str(directory / (state + ".png")))

    try:
        wait(lambda: p.snapshot.get("settings"))
        if stage == "pending":
            # Simulate an unrelated, slow runtime response occupying the normal IPC queue.
            p.schedule("pending-ipc", lambda: time.sleep(6))
            assert p.preferences["width"] == 402
            p.setNumber("width", 611)
            assert p.preference_timer.isActive()
            (root / "ready-pending").touch()
            app.exec()
            return
        w.resize(1272, 880)
        w.go("settings", "", 0)
        def route_visible():
            try:
                return visual_item(w, "connection-port").isVisible()
            except AssertionError:
                return False

        wait(route_visible)
        assert visual_item(w, "connection-tunnelId").property("text") == (
            "tunnel_" + "1" * 32
        )
        assert (
            visual_item(w, "connection-port").property("text")
            == os.environ["MARVIN_RELAUNCH_PORT"]
        )
        assert visual_item(w, "connection-key").property("text") == ""
        assert not any(row["enabled"] for row in p.grants), (
            "A session grant survived a full restart"
        )
        if stage == "restore":
            expected = json.loads((root / "expected.json").read_text(encoding="utf8"))
            assert p.preferences == expected
            assert p.prefs.assistant == "covas" and w.title().startswith("COVAS")
            assert round(w.property("zoom") * 100) == expected["scale"] == 110
            assert not p.access.enabled("edgpt")
            assert p.snapshot["retention"] == {"messages": 90, "audit": 365}
            edgpt = next(m for m in p.snapshot["modules"] if m["name"] == "edgpt")
            assert Path(edgpt["source_directory"]) == root / "journals"
            p.previewLongAnswer()
            wait(p.overlay.isExposed)
            assert p.overlay.width() == expected["width"]
            assert p.overlay.height() == round(
                p.app.primaryScreen().availableGeometry().height()
                * expected["maxHeightPercent"]
                / 100
            )
            w.go("settings", "", 2)
            QTest.qWait(100)
            click(w, "overlayDetails-toggle")
            QTest.qWait(240)
            assert (
                round(visual_item(w, "overlay-maxHeightPercent").property("value"))
                == expected["maxHeightPercent"]
            )
            p.closeAnswer("dismissed")
        w.go("settings", "", 0)
        QTest.qWait(80)
        if stage == "restore":
            # No test command has been enqueued for this process.
            wait(
                lambda: (
                    p.snapshot["tunnel"].get("last_transport_poll")
                    and w.property("channel") == "connected"
                )
            )
            assert not p.snapshot["tunnel"].get("last_remote_request")
            capture("ready-before-first-call")
            directory = os.environ.get("MARVIN_TEST_CAPTURE_CONNECTION")
            if directory:
                data = p.snapshot["tunnel"]
                report = {
                    key: data.get(key)
                    for key in (
                        "client_version",
                        "process",
                        "pid",
                        "phase",
                        "proxy",
                        "client_readiness",
                        "admin_probe",
                        "control_plane",
                        "channel_source",
                        "last_transport_poll",
                        "last_remote_request",
                    )
                }
                (Path(directory) / "before-first-call.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
                )
            original_pid = p.snapshot["tunnel"]["pid"]
            psutil.Process(original_pid).kill()
            wait(
                lambda: (
                    p.snapshot["tunnel"].get("pid") not in (original_pid, None)
                    and p.snapshot["tunnel"].get("last_transport_poll")
                    and w.property("channel") == "connected"
                ),
                timeout=35,
            )
            assert not p.snapshot["tunnel"].get("last_remote_request")
        # Loader readiness is not data readiness: ServerConnection keeps the
        # route controls disabled until its real catalogue request completes.
        # Wait for the existing enablement boundary, not a fixed layout delay.
        wait(lambda: visual_item(w, "connection-route-socks5").isEnabled())
        # The original handler covered only the inner layout, leaving its margins inert.
        before = p.snapshot["tunnel"].get("pid")
        for mode, x, y in [("socks5", 0.03, 0.5), ("direct", 0.5, 0.75), ("http", 0.5, 0.3)]:
            card = visual_item(w, "connection-route-" + mode)
            click(w, card.objectName(), item=card, x=x, y=y)
            assert card.property("selected"), mode
            p.changed.emit()
            assert card.property("selected"), mode
        assert p.snapshot["tunnel"].get("pid") == before
        assert not p.busy
        previous = p.snapshot["tunnel"].get("pid")
        saved = []
        p.connectionSaved.connect(lambda: saved.append(True))
        selected = str(Path(os.environ["MARVIN_TEST_TUNNEL_CLIENT"]).resolve())
        if stage == "write":
            click(w, "saveConnection")
            wait(lambda: p.snapshot.get("connection_check", {}).get("state") == "error" and not p.busy)
            assert not saved
            assert p.snapshot["settings"]["route"]["mode"] == "socks5"
            assert visual_item(w, "connection-route-http").property("selected")
            assert p.snapshot["tunnel"]["process"] == "stopped"
            p.selectedFile.emit(selected)
        else:
            assert p.snapshot["settings"]["client_path"] == selected
            assert p.snapshot["settings"]["route"]["mode"] == "http"
        click(w, "saveConnection")
        wait(
            lambda: (
                p.snapshot.get("settings", {}).get("connect_at_start")
                and saved
                and not p.busy
                and p.snapshot["tunnel"].get("process") == "running"
                and p.connection_trace
            )
        )
        wait(
            lambda: (
                p.snapshot["tunnel"].get("last_transport_poll")
                and p.snapshot["tunnel"].get("client_readiness") == "ready"
                and w.property("channel") == "connected"
            )
        )
        assert saved == [True]
        assert p.snapshot["settings"]["client_path"] == selected
        assert p.snapshot["settings"]["route"]["mode"] == "http"
        if stage == "restore":
            assert p.snapshot["tunnel"]["pid"] == previous
            timing("reuse")
        else:
            assert p.snapshot["tunnel"]["pid"] != previous
            timing("cold")
        assert p.snapshot["tunnel"]["last_remote_request"] is None
        p.setupStep("test", "visit")
        wait(lambda: p.snapshot.get("tunnel", {}).get("setup_armed"))
        (root / ("ready-" + stage)).write_text(
            json.dumps(
                {
                    k: p.snapshot["tunnel"].get(k)
                    for k in (
                        "client_version",
                        "pid",
                        "process",
                        "proxy",
                        "client_readiness",
                        "channel",
                    )
                }
            )
        )
        wait(
            lambda: (
                p.snapshot.get("tunnel", {}).get("last_remote_outcome") == "permission_denied"
                and p.snapshot["tunnel"].get("setup_check") == "permission_denied"
                and w.property("channel") in ("recent_activity", "connected")
            )
        )
        assert (
            p.snapshot["tunnel"]["last_remote_request"]
            and not p.snapshot["tunnel"]["last_remote_call"]
        )
        assert p.snapshot["tunnel"]["setup_check"] == "permission_denied"
        status_id = p.snapshot["tunnel"]["last_remote_request_id"]
        assert visual_item(w, "lastRemoteRequest").property("text") != "—"
        capture("permission-denied")
        click(w, "connectionNextAction")
        def wait_enabled(name):
            def available():
                try:
                    return visual_item(w, name).isEnabled()
                except AssertionError:
                    return False
            wait(available)

        for name in ("grant-read", "grant-read-option-1"):
            wait_enabled(name)
            click(w, name)
        wait(lambda: any(row["name"] == "read" and row["enabled"] for row in p.grants))
        atomic_write(root / ("granted-" + stage), status_id.encode())
        # A failed status poll temporarily clears the panel snapshot. Keep the
        # panel open until it observes the authenticated call, or the real deadline.
        wait(
            lambda: (
                p.snapshot.get("tunnel", {}).get("last_remote_call")
                and w.property("channel") in ("connected", "recent_activity")
            )
        )
        assert (
            p.snapshot["tunnel"]["proxy"] == "reachable"
            and p.snapshot["mcp"] == "listening"
        )
        assert p.snapshot["tunnel"]["setup_check"] == "permission_denied"
        (root / ("unrelated-" + stage)).touch()
        wait(lambda: p.snapshot.get("tunnel", {}).get("setup_check") == "succeeded")
        # End the simulated panel flow explicitly. Human chat confirmation is a separate acceptance case.
        revision = p.snapshot["onboarding"]["revision"]
        p.setupStep("ready", "confirm")
        # On relaunch the saved mode may already be connected while confirm is still pending.
        wait(lambda: not p.action and p.snapshot.get("onboarding", {}).get("mode") == "connected"
             and p.snapshot["onboarding"]["revision"] > revision)
        if stage == "write":
            journal = root / "journals"
            journal.mkdir()
            with patch(
                "marvin.ui.panel.QFileDialog.getExistingDirectory",
                return_value=str(journal),
            ):
                p.chooseJournal()
            p.keepDays("messages", 14)
            p.keepDays("messages", 90)
            p.keepDays("audit", 365)
            # Changing the journal folder stops and restarts the live collector.
            # Observe that operation before requesting the opposite lifecycle change.
            wait(lambda: any(m["name"] == "edgpt" and m.get("source_directory") == str(journal)
                             for m in p.snapshot.get("modules", []))
                 and not any(key.startswith(("journal-", "retention-")) for key in p.pending)
                 and p.snapshot.get("retention") == {"messages": 90, "audit": 365}
                 and not p.busy)
            p.module("edgpt", False)
            wait(lambda: not p.access.enabled("edgpt") and not p.busy)
            w.go("settings", "", 2)
            QTest.qWait(100)
            click(w, "overlayDetails-toggle")
            QTest.qWait(240)
            for name in (
                "width",
                "maxHeightPercent",
                "font",
                "opacity",
                "offset",
                "duration",
            ):
                item = visual_item(w, "overlay-" + name)
                item.forceActiveFocus()
                QTest.keyClick(w, Qt.Key.Key_Left)
                QTest.keyClick(w, Qt.Key.Key_Left)
            w.go("settings", "", 5)
            QTest.qWait(180)
            click(w, "profile-covas")
            click(w, "profile-sound")
            for control, expected in (("volume", 35), ("intensity", 80)):
                slider = visual_item(w, "profile-" + control)
                slider.forceActiveFocus()
                delta = expected - round(slider.property("value"))
                for _ in range(abs(delta)):
                    QTest.keyClick(
                        w, Qt.Key.Key_Left if delta < 0 else Qt.Key.Key_Right
                    )
            assert (
                p.prefs.sound and p.prefs.volume == 35 and p.prefs.effectIntensity == 80
            )
            skip_demo(w, wait)
            w.go("settings", "", 2)
            QTest.qWait(120)
            p.preference("heightMode", "fixed")
            p.setNumber("maxHeightPercent", 30)
            click(w, "overlay-animations")
            click(w, "overlay-dnd")
            # Closing through the actual UI immediately after the last edit
            # exercises the debounce and the parent/child shutdown order.
            w.go("settings", "", 4)
            QTest.qWait(70)
            p.setNumber("scale", 110)
            p.preference("hotkey", "Ctrl+Alt+F12")
            p.preference("startHidden", True)
            p.setNumber("width", 518)
            assert p.preference_timer.isActive()
            (root / "expected.json").write_text(
                p.prefs.model_dump_json(), encoding="utf8"
            )
        else:
            w.go("settings", "", 0)
            # ServerConnection disables the entire form during its initial
            # catalogue read, even after the onboarding action has finished.
            wait_enabled("disconnectTunnel")
            capture("succeeded")
            observed = p.snapshot["tunnel"]["last_remote_request"]
            previous_pid = p.snapshot["tunnel"]["pid"]
            click(w, "disconnectTunnel")
            wait(lambda: w.property("channel") == "disconnected" and not p.action)
            assert not any(row["enabled"] for row in p.grants)
            assert observed == p.snapshot["tunnel"]["last_remote_request"]
            capture("disconnected")
            click(w, "saveConnection")
            wait(
                lambda: (
                    p.snapshot["tunnel"].get("pid") not in (None, previous_pid)
                    and not p.action and p.connection_trace and "spawned" in p.connection_trace
                )
            )
            timing("restart")
            assert p.snapshot["tunnel"]["channel_source"] != "delivered_request"
            assert p.snapshot["tunnel"]["last_remote_request"] == observed
            w.go("settings", "", 4)
            QTest.qWait(80)
        click(w, "quitRuntime")
        wait(shutdown.is_set)
        (root / ("done-" + stage)).write_text(str(os.getpid()))
    except BaseException:
        report = traceback.format_exc()
        (root / ("failure-" + stage)).write_text(report, encoding="utf8")
        if target := os.getenv("MARVIN_TEST_CAPTURE_CONNECTION"):
            Path(target).mkdir(exist_ok=True, parents=True)
            (Path(target) / f"relaunch-{stage}.txt").write_text(report, encoding="utf8")
        p.quitRuntime()
    finally:
        p.close()


if __name__ == "__main__":
    original = tunnel.launch_spec

    def local_backend(*args):
        cmd, env = original(*args)
        env["CONTROL_PLANE_BASE_URL"] = "http://marvin-control.invalid"
        return cmd, env

    with (
        patch("marvin.core.onboarding.user_profile", return_value=True),
        patch.object(runtime, "run_panel", drive_panel),
        patch.object(tunnel, "launch_spec", local_backend),
    ):
        runtime.main()
