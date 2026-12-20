"""Render both R1.6 pages in production Qt Quick. Synthetic data lives only in this test."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class BriefingUITest(unittest.TestCase):
    def test_rich_category_navigation_and_source_links(self):
        for profile in ("marvin", "covas"):
            with self.subTest(profile=profile):
                run = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).with_name("dot_rich_evidence.py")),
                        profile,
                    ],
                    check=False,
                    env=os.environ
                    | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                    capture_output=True,
                    text=True,
                    timeout=40,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                for marker in (
                    "TypeError:",
                    "ReferenceError:",
                    "Cannot assign",
                    "Binding loop",
                ):
                    self.assertNotIn(marker, run.stderr)

    def test_open_overview_tracks_authenticated_research_and_delivery(self):
        import tempfile
        with tempfile.TemporaryDirectory() as output:
            child = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("dot_activity_capture.py")), output],
                env=os.environ | {"QT_QPA_PLATFORM": "windows" if os.name == "nt" else "offscreen", "QT_QUICK_BACKEND": "software", "PYTHONUTF8": "1"},
                capture_output=True, encoding='utf-8', timeout=110,
            )
            self.assertEqual(child.returncode, 0, child.stderr)
            for marker in ("TypeError:", "ReferenceError:", "Cannot assign", "Binding loop"):
                self.assertNotIn(marker, child.stderr)

    def test_pages_and_startup_policy(self):
        child = subprocess.run(
            [sys.executable, __file__],
            check=False,
            capture_output=True,
            text=True,
            timeout=35,
            env=os.environ
            | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        )
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn("TypeError:", child.stderr)
        self.assertNotIn("ReferenceError:", child.stderr)
        self.assertNotIn("Cannot assign", child.stderr)


def exercise():
    import tempfile
    import time
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    from unittest.mock import Mock, patch

    from control_center_capture import click, visual_item, close_panel
    from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from marvin.dot.contracts import Preferences
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    _app = QApplication([])
    real_tick = RuntimePanel.tick

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        panel = RuntimePanel(Mock(), LocalAccess(Path(tmp)), Path(tmp), Mock(), Mock(), "")
        window = panel.window
        try:
            # Keep actual QML slots and signals; replace only the management IPC.
            painted_briefings = []
            queued_swaps = set()
            approval_decisions = []
            decisions = []
            def reply(op, fields=None, callback=None, **kwargs):
                if op == "dot_panel":
                    if fields["action"] == "briefing_displayed":
                        edition = fields["key"]
                        painted_briefings.append(edition)
                        if edition in queued_swaps:
                            queued_swaps.remove(edition)
                            # The first real swap reached IPC. Dispatch a second queued swap
                            # before its handler returns, as when the GUI processes posted events.
                            assert QMetaObject.invokeMethod(window, "frameSwapped", Qt.QueuedConnection)
                            QCoreApplication.sendPostedEvents(window, QEvent.MetaCall)
                        return
                    if fields["action"].startswith("approve_") or fields["action"] == "reject_receiver":
                        decisions.append((fields["action"], fields["changes"]["proposal_token"]))
                    if fields["action"] == "approve_callback":
                        approval_decisions.append((fields["key"], fields["changes"]["proposal_token"]))
                    if fields["action"] == "settings":
                        panel.dot_data["preferences"].update(fields["changes"])
                        panel.dot_saving = False
                    callback(panel.dot_data)

            # Startup and a selection can precede IPC publication. A probe
            # nonce is not readiness, and subsequent status updates must not replay.
            panel.request = Mock()
            window.showNormal()
            panel.dotAction("read", "", {})
            panel.dotAction("read", "yesterday", {})
            panel.display({"nonce": "probe"})
            panel.request.assert_not_called()
            for _ in range(2):
                panel.display({"modules": [{"name": "dot", "state": "running"}]})
            panel.request.assert_called_once()
            assert panel.request.call_args.args[:2] == ("dot_panel", {
                "action": "read", "key": "yesterday", "changes": {}})
            panel.request = reply
            panel.dot_data = {
                "preferences": Preferences().model_dump(),
                "events": [],
                "history": [],
                "shown": {},
                "requests": [],
                "enabled": True,
            }
            # The runtime granted a right while the native panel was minimized.
            # Qt updates every dependent binding synchronously on accessChanged.
            panel.shutdown_event.is_set.return_value = False
            panel.focus_event.is_set.return_value = False
            panel.channel.poll.return_value = False
            panel.access.set_grant("read", True)
            ticket = panel.access.require("read")
            real_tick(panel)
            observed = []

            def concurrent_check():
                lock = panel.access.lock
                if not lock.acquire(False):
                    return "policy_locked"
                try:
                    return panel.access.require("read", ticket)
                finally:
                    lock.release()

            with ThreadPoolExecutor(max_workers=1) as runtime_thread:
                def bound_ui():
                    observed.append(runtime_thread.submit(concurrent_check).result(2))

                panel.accessChanged.connect(bound_ui)
                panel.access.set_grant("message", True)
                real_tick(panel)
                panel.accessChanged.disconnect(bound_ui)
                assert observed == [ticket], "Qt accessChanged held the runtime permission lock"

                editing, finish = Event(), Event()
                def edit():
                    with panel.access.lock:
                        panel.access.set_grant("message", False)
                        editing.set()
                        assert finish.wait(3), "The UI waited for another policy writer"

                pending = runtime_thread.submit(edit)
                assert editing.wait(2)
                try:
                    real_tick(panel)
                    assert next(row["enabled"] for row in panel.flags if row["name"] == "message")
                finally:
                    finish.set()
                pending.result(2)
                real_tick(panel)
                assert not next(row["enabled"] for row in panel.flags if row["name"] == "message")
            for profile, width in [("marvin", 1180), ("covas", 510)]:
                panel.preference("assistant", profile)
                window.resize(width, 740)
                window.go("modules", "dot", 0)
                QTest.qWait(60)
                page = visual_item(window, "dotMonitoring")
                assert page
                for tab in range(4):
                    page.setProperty("tab", tab)
                    QTest.qWait(25)
                # Keyboard toggles use the real grant/category UI. The categories
                # shown locally and those granted to MCP remain independent.
                page.setProperty("tab", 0)
                QTest.qWait(35)
                toggle = visual_item(window, "dotMonitorSteam")
                for expected in (True, False):
                    toggle.forceActiveFocus()
                    QTest.keyClick(window, Qt.Key.Key_Space)
                    QTest.qWait(35)
                    assert panel.dot_data["preferences"]["steam_briefing"] == expected
                page.setProperty("tab", 1)
                QTest.qWait(35)
                for category in ("steam", "system", "system"):
                    item = visual_item(window, "dotCategory-" + category)
                    item.forceActiveFocus()
                    QTest.keyClick(window, Qt.Key.Key_Space)
                    QTest.qWait(35)
                assert panel.dot_data["preferences"]["steam_briefing"]
                assert "steam" not in panel.dot_data["preferences"]["categories"]
                panel.access.module("steam", True)
                panel.sync_grants()
                assert not any(v["enabled"] for v in panel.grants if v["owner"] == "steam")

                def choose(grant, index):
                    name = "grant-" + grant
                    click(window, name)
                    QTest.qWait(60)
                    completed = []
                    def saved(key, future, _):
                        if key in (grant, "deny-" + grant):
                            completed.append(future)
                    panel.accessDone.connect(saved, Qt.QueuedConnection)
                    try:
                        click(window, name + "-option-" + str(index))
                        until = time.monotonic() + 5
                        while not completed and time.monotonic() < until:
                            QTest.qWait(10)
                        assert completed and not panel.access_pending, (grant, panel.access_pending)
                        completed[0].result()
                    finally:
                        panel.accessDone.disconnect(saved)
                    persisted = LocalAccess(Path(tmp))
                    persisted.restore_policy()
                    assert bool(persisted.permanent[grant].value) == (index == 2)
                    assert visual_item(window, name).property("currentIndex") == index

                choose("steam_library_read", 2)
                saved = LocalAccess(Path(tmp))
                saved.restore_policy()
                saved.module("steam", True)
                assert saved.grant_identity("steam_library_read") == panel.access.grant_identity("steam_library_read")
                choose("steam_library_read", 0)
                item = visual_item(window, "dotCategory-steam")
                item.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                QTest.qWait(35)
                assert not panel.dot_data["preferences"]["steam_briefing"]
                page.setProperty("tab", 2)
                QTest.qWait(35)
                item = visual_item(window, "dotCategory-system")
                item.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                QTest.qWait(35)
                assert panel.dot_data["preferences"]["allowed"] == ["system"]
                item = visual_item(window, "dotCategory-system")
                item.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                QTest.qWait(35)
                assert panel.dot_data["preferences"]["allowed"] == []
                assert "system" in panel.dot_data["preferences"]["categories"]
                page.setProperty("tab", 4)
                panel.dot_data["subscribed"] = True
                panel.dot_data["initiative"] = {"setup_request":{"state":"answered"}, "policy":{}}
                panel.access.module("dot", True)
                panel.access.set_grant("dot_notify", True)
                panel.sync_grants()
                for state, subscribed, stage in (
                    ("expired", False, "expired"), ("idle", False, "pending"),
                    ("challenge_failed", True, "challenge"), ("delivery_error", True, "delivery"),
                    ("registered", True, "ready"), ("pr_testing", False, "isolated"),
                ):
                    panel.dot_data["initiative"]["subscription"] = {"state":state, "subscribed":subscribed}
                    panel.dotChanged.emit()
                    QTest.qWait(50)
                    card = visual_item(window, "initiativeConnection")
                    assert card.property("stage") == stage, (state,card.property("stage"))
                    if stage == "isolated":
                        assert "PR Testing" in card.property("copyText").toVariant()[stage]
                panel.dot_data["initiative"]["policy"] = dict(level="active", sources=["steam"], categories=["games"])
                panel.dot_data["initiative"]["blocked"] = {"steam": ["steam_wishlist_read", "steam_news_read"]}
                panel.dotChanged.emit()
                window.setProperty("initiativeSection", 2)
                QTest.qWait(80)
                assert visual_item(window, "initiative-source-steam").property("checked")
                choose("steam_news_read", 1)
                assert panel.access.require("steam_news_read")
                assert not panel.access.live["steam_wishlist_read"].value
                choose("steam_news_read", 0)
                assert not panel.access.live["steam_news_read"].value
                choose("steam_wishlist_read", 2)
                assert panel.access.require("steam_wishlist_read")
                assert not panel.access.live["steam_news_read"].value
                choose("steam_wishlist_read", 0)
                assert not panel.access.live["steam_wishlist_read"].value
                window.setProperty("initiativeSection", 0)
                panel.dot_data.pop("initiative")
                panel.dot_data.pop("subscribed")
                panel.dotChanged.emit()
                click(window, "dotTab3")
                uri = "https://example.invalid/fixture"
                panel.dot_data.update(pending_url=uri, proposal_token="first")
                panel.dotChanged.emit()
                QTest.qWait(35)
                approval = visual_item(window, "approveManualReceiver")
                approval.forceActiveFocus()
                QTest.keyPress(window, Qt.Key.Key_Space)
                # A fresh registration for exactly the same address appears mid-click.
                panel.dot_data["proposal_token"] = "second"
                panel.dotChanged.emit()
                QTest.qWait(35)
                QTest.keyRelease(window, Qt.Key.Key_Space)
                assert approval_decisions.pop() == (uri, "first")
                approval.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                assert approval_decisions.pop() == (uri, "second")
                panel.dot_data.update(indefinite_token="until-revoked")
                panel.dotChanged.emit()
                QTest.qWait(35)
                option = visual_item(window, "approveManualReceiverIndefinite")
                assert option.isVisible() and not option.property("checked")
                option.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                approval.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Space)
                assert approval_decisions.pop() == (uri, "until-revoked")
                panel.dot_data.update(proposal_token="next", indefinite_token="another")
                panel.dotChanged.emit()
                QTest.qWait(35)
                assert not option.property("checked")
                panel.dot_data.update(pending_url="", proposal_token=None, indefinite_token=None)
                panel.dotChanged.emit()
                field = visual_item(window, "dotQuestion")
                field.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_A)
                click(window, "dotTab1")
                click(window, "dotTab3")
                assert visual_item(window, "dotQuestion").property("text") == "a"
                window.go("overview", "", 0)
                window.afterStartup()
                QTest.qWait(60)
                assert window.property("waitingBriefing")
                assert visual_item(window, "dailyBriefing")
                surface = visual_item(window, "dotSyncSurface")
                assert surface.property("phase") == "waiting"
                panel.preference("animations", False)
                assert not surface.property("animate")
                panel.preference("animations", True)

                window.go("overview", "", 0)
                assert not window.property("waitingBriefing")
            # No published edition and no pre-seeded Steam story. The tile must still open real source details.
            for profile in ("marvin", "covas"):
                panel.preference("assistant", profile)
                panel.dot_data["steam"] = {
                    "state": "partial",
                    "rows": [{"name": "library", "state": "fresh", "count": 244}],
                }
                panel.dotChanged.emit()
                window.go("briefing", "", 0)
                QTest.qWait(80)
                tile = visual_item(window, "category-steam")
                assert tile and tile.property("stateLabel") == "Сводки пока нет"
                tile.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_Return)
                QTest.qWait(60)
                assert visual_item(window, "dotSteamDetail")
                assert visual_item(window, "dotSteamCoverage").property("text") == "Часть данных"
                panel.dot_data["steam"] = {"state": "permission_denied"}
                panel.dotChanged.emit()
                QTest.qWait(45)
                assert visual_item(window, "category-steam").property("stateLabel") == "Нет прав чтения"
                window.go("overview", "", 0)
            panel.dot_data.pop("steam")
            panel.dot_data["preferences"]["frequency"] = "new"
            window.afterStartup()
            assert window.property("page") == "overview"
            t = datetime.now(UTC)
            window.hide()
            panel.dot_data["report"] = {
                "briefing_id": "fresh",
                "generated_at": t.isoformat(),
                "timezone": "UTC",
                "valid_until": (t + timedelta(hours=1)).isoformat(),
                "cards": [
                    {
                        "category": "system",
                        "title": "Measured",
                        "text": "Plain text <b>check</b>",
                        "observed_at": t.isoformat(),
                        "provenance": "test",
                        "severity": "warning",
                    },
                    {
                        "category": "steam",
                        "title": "Steam",
                        "text": "Игра · −20 % · 1000 KZT (≈ 175 RUB)",
                        "observed_at": t.isoformat(),
                        "provenance": "test",
                        "severity": "info",
                    },
                ],
            }
            panel.dot_data["history"] = [{"id": "fresh", "received": t.isoformat()}]
            panel.dot_data["generation"] = {"state": "expired", "created": t.timestamp() - 60}
            window.go("briefing", "", 0)
            panel.dotChanged.emit()
            QTest.qWait(60)
            assert not painted_briefings, "A hidden briefing cannot have a painted receipt"
            window.go("overview", "", 0)
            deadline = time.monotonic() + 3
            window.show()
            assert QTest.qWaitForWindowExposed(window, 3000), "The briefing window surface was not exposed"
            window.afterStartup()
            QTest.qWait(60)
            assert window.property("page") == "briefing"
            daily = visual_item(window, "dailyBriefing")
            assert daily and not daily.property("stale")
            assert daily.property("generationLabel") == ""
            while not painted_briefings and time.monotonic() < deadline:
                QTest.qWait(20)
            assert painted_briefings == ["fresh"], (
                f"First frame receipts={painted_briefings}, exposed={window.isExposed()}, "
                f"visibility={window.visibility()}, size={daily.width()}x{daily.height()}, "
                f"eligible={daily.property('paintEdition')}, prepared={daily.property('preparedEdition')}, "
                f"submitted={daily.property('submittedEdition')}"
            )
            # The queued read may still lack displayed_at while the write is completing.
            panel.dotAction("read", "", {})
            window.update()
            QTest.qWait(60)
            assert painted_briefings == ["fresh"], "A stale read repeated an in-flight frame receipt"
            failed_write = Future()
            failed_write.set_exception(ConnectionError())
            panel.finish("briefing-paint-fresh", failed_write, None)
            QTest.qWait(60)
            assert painted_briefings == ["fresh"]
            panel.dotAction("read", "", {})
            deadline = time.monotonic() + 3
            while len(painted_briefings) < 2 and time.monotonic() < deadline:
                QTest.qWait(20)
            assert painted_briefings == ["fresh", "fresh"], "A failed frame receipt was not retried"
            panel.dot_data["report"]["displayed_at"] = time.time()
            panel.dotChanged.emit()
            panel.dot_data["report"]["valid_until"] = (
                t - timedelta(seconds=2)
            ).isoformat()
            panel.dotChanged.emit()
            QTest.qWait(60)
            assert daily.property("stale")
            assert "истекло" in daily.property("generationLabel")
            panel.dot_data["shown"] = {"id": "fresh"}
            window.go("overview", "", 0)
            window.afterStartup()
            assert window.property("page") == "overview"
            # The Loader destroys the page on departure. A completed write can still
            # be followed by a read that predates it, including when browsing history.
            template = dict(panel.dot_data["report"], displayed_at=None,
                            valid_until=(t + timedelta(hours=1)).isoformat())
            for profile in ("marvin", "covas"):
                panel.preference("assistant", profile)
                editions = [profile + "-a", profile + "-b"]
                queued_swaps.add(editions[0])
                initial = len(painted_briefings)
                panel.dot_data["steam"] = {"state": "partial", "rows": [
                    {"name": "news", "state": "fresh"}, {"name": "wishlist", "state": "permission_denied"}
                ]}
                for visit, edition in enumerate((editions[0], editions[0], editions[1], editions[0]), 1):
                    window.go("overview", "", 0)
                    QTest.qWait(20)
                    panel.dot_data["history"] = [{"id": item, "received": t.isoformat()} for item in editions]
                    availability = ("available", "last_known", "unavailable", "available")[visit - 1]
                    steam_card = dict(template["cards"][1], availability=availability)
                    panel.dot_data["report"] = dict(template, briefing_id=edition,
                                                    cards=[template["cards"][0], steam_card])
                    panel.dotChanged.emit()
                    window.go("briefing", "", 0)
                    active = visual_item(window, "dailyBriefing")
                    assert active and active.property("edition") == edition
                    deadline = time.monotonic() + 3
                    while active.property("submittedEdition") != edition and time.monotonic() < deadline:
                        QTest.qWait(20)
                    assert active.property("submittedEdition") == edition
                    assert not panel.confirmBriefingFrame("another-edition")
                    tile = visual_item(window, "category-steam")
                    expected = {"available": "Наблюдение актуально", "last_known": "Наблюдение устарело",
                                "unavailable": "Источник недоступен"}[availability]
                    assert tile and tile.property("stateLabel") == expected, (profile, visit, tile.property("stateLabel"))
                    assert painted_briefings.count(edition) == 1, (profile, visit, edition, painted_briefings)
                assert painted_briefings[initial:] == editions
                assert not queued_swaps
            window.go("overview", "", 0)
            panel.dot_data.pop("steam")
            # Simultaneous offers stay available across navigation, hiding and refresh.
            for profile, width in (("marvin", 1180), ("covas", 510)):
                window.resize(width, 740)
                panel.preference("assistant", profile)
                decisions.clear()
                data = panel.dot_data
                data["briefing_subscription"] = {}
                data["initiative"] = {"subscription": {}}
                channels = [data, data["briefing_subscription"], data["initiative"]["subscription"]]
                for i, channel in enumerate(channels):
                    channel.update(event_name=str(i), pending_url=uri+str(i), proposal_token="token"+str(i),
                                   permanent_grant=True, proposal_expires_at=time.time()+300)
                window.hide()
                tray = panel.tray
                panel.tray = Mock()
                try:
                    event = dict(pending=None, message=None, dot_proposals={str(i): 200+i for i in range(3)})
                    panel.events(event)
                    panel.events(event)
                    panel.tray.showMessage.assert_called_once()
                    assert not window.isVisible()
                    window.go("settings", "", 0)
                    panel.open_tray_message()
                    QTest.qWait(70)
                    assert visual_item(window, "dotConsentAddress").property("text") == uri+"0"
                    window.hide()
                    window.go("overview", "", 0)
                    window.show()
                    panel.events(dict(event, dot_proposals={}))
                    panel.tray.showMessage.assert_called_once()
                finally:
                    panel.tray = tray
                QTest.qWait(70)
                for i, action in enumerate(("approve_callback", "reject_receiver", "approve_initiative")):
                    assert visual_item(window, "dotConsentAddress").property("text") == uri+str(i)
                    click(window, "rejectDotReceiver" if i == 1 else "allowDotReceiver")
                    assert decisions == [(action, "token"+str(i))], decisions
                    decisions.clear()
                    channels[i].update(proposal_token=None, pending_url="")
                    panel.dotChanged.emit()
                    QTest.qWait(45)
                window.go("overview", "", 0)
            # Both calls require a separate local decision. Only pixels carry the code.
            import base64
            from uuid import uuid4

            from marvin.mcp.window import PanelReply, PanelRequest

            codes = set()
            images = set()
            panel.access.module("dot", True)
            panel.access.set_grant("dot_image", True)
            for allow in (True, True, False):
                request = PanelRequest(
                    version=1,
                    id=uuid4().hex,
                    deadline=time.monotonic() + 5,
                    grant="dot_image",
                    epoch=panel.access.require("dot_image"),
                    payload=None,
                )
                panel.channel.poll.return_value = True
                panel.channel.recv_bytes.return_value = (
                    request.model_dump_json().encode()
                )
                panel.dispatch_capture()
                QTest.qWait(100)
                code = panel.fixture.property("code")
                assert len(code) == 12 and code not in codes
                codes.add(code)
                visible_png = panel.fixture.property("challengeImage").removeprefix(
                    "data:image/png;base64,"
                )
                panel.resolveCapture(allow)
                reply = PanelReply.model_validate_json(
                    panel.channel.send_bytes.call_args.args[0]
                )
                assert reply.id == request.id
                if allow:
                    assert (
                        reply.png == visible_png
                        and reply.metadata["source"] == "marvin_dot_synthetic_probe"
                    )
                    assert code not in str(reply.metadata), "metadata exposed the code"
                    assert reply.png not in images, (
                        "identical frames for distinct codes"
                    )
                    from marvin.ui.vision_probe import GLYPHS

                    image = QImage.fromData(base64.b64decode(reply.png), "PNG")
                    assert (image.width(), image.height()) == (480, 260)
                    decoded = []
                    for pos in range(12):
                        rows = []
                        for row in range(7):
                            bits = 0
                            for col in range(5):
                                x = 64 + (pos * 6 + col) * 5
                                bright = image.pixelColor(x, 112 + row * 5).red() > 200
                                bits = (bits << 1) | int(bright)
                            rows.append(bits)
                        decoded.append(
                            next(
                                c for c, glyph in GLYPHS.items() if glyph == tuple(rows)
                            )
                        )
                    assert "".join(decoded) == code, (
                        "displayed pixels encode the wrong challenge"
                    )
                    images.add(reply.png)
                else:
                    assert not reply.png and reply.error == "permission_denied"
        finally:
            close_panel(panel)
            QCoreApplication.processEvents()


if __name__ == "__main__":
    exercise()
