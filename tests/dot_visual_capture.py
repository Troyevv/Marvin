"""Render full production QML windows with isolated acceptance fixtures."""

import os
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from control_center_capture import visual_item
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.dot.contracts import Preferences
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def capture(dest, width=1920, height=1080):
    app = QApplication([])
    now = datetime.now(UTC)

    def stamp(minutes):
        return (now + timedelta(minutes=minutes)).isoformat()

    events = [
        {
            "event_id": "ram-" + str(i),
            "category": "system",
            "kind": "memory",
            "received_at": stamp(-i),
            "observed_at": stamp(-i),
            "source": "local_monitor",
            "value": n,
            "revision": 1,
            "completeness": "complete",
            "source_state": "available",
            "freshness": "fresh" if i < 2 else "stale",
            "severity": "info",
            "summary": f"Оперативная память занята на {n}%",
        }
        for i, n in enumerate((76, 80, 68, 61, 58, 64, 49))
    ]
    report = {
        "briefing_id": "morning",
        "generated_at": stamp(-2),
        "valid_until": stamp(120),
        "timezone": "UTC",
        "cards": [
            {
                "category": "system",
                "title": "Память освобождается",
                "text": "Последнее наблюдение ниже порога предупреждения. В журнале доступны значения за последние семь минут.",
                "severity": "warning",
                "observed_at": stamp(-2),
                "provenance": "local_monitor",
                "availability": "available",
                "fresh_for_seconds": 3600,
            },
            {
                "category": "edgpt",
                "title": "Журнал игры доступен",
                "text": "Получено состояние источника Elite Dangerous.",
                "severity": "info",
                "observed_at": stamp(-3),
                "provenance": "edgpt",
                "availability": "available",
                "fresh_for_seconds": 3600,
            },
        ],
    }
    history = [
        {"id": "morning", "received": stamp(-1)},
        {"id": "previous", "received": stamp(-1450)},
    ]
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        access = LocalAccess()
        access.module("dot", True)
        panel = RuntimePanel(Mock(), access, Path(tmp), Mock(), Mock(), "")
        win = panel.window
        # Render the full-size evidence surface even on a smaller CI monitor.
        win.setMaximumWidth(8192)
        win.setMaximumHeight(8192)
        try:
            fail_read = False

            def respond(op, fields, callback=None, **kwargs):
                if op == "dot_panel":
                    if fields["action"] == "briefing_displayed":
                        assert fields["key"] == panel.dot_data["report"]["briefing_id"]
                        panel.dot_data["report"]["displayed_at"] = time.time()
                        return
                    if fail_read:
                        from concurrent.futures import Future

                        failed = Future()
                        failed.set_exception(OSError("runtime_unavailable"))
                        panel.finish("dot-read", failed, None)
                        return
                    callback(panel.dot_data)

            panel.request = respond
            win.setProperty("firstExposure", False)
            win.resize(width, height)
            win.show()
            win.resize(width, height)
            for profile in ("marvin", "covas"):
                panel.preference("assistant", profile)
                folder = dest / profile
                folder.mkdir(parents=True, exist_ok=True)

                def state(**extra):
                    panel.dot_read_failed = False
                    base = {
                        "preferences": Preferences().model_dump(),
                        "events": [],
                        "requests": [],
                        "history": [],
                        "shown": {},
                        "enabled": True,
                        "sources": {"system": "running", "edgpt": "unknown"},
                        "local_monitor": {"state": "waiting", "last_sample_at": None},
                    }
                    base.update(extra)
                    panel.dot_data = base
                    panel.display(
                        {
                            "pid": os.getpid(),
                            "modules": [
                                {"name": "system", "state": "running"},
                                {"name": "desktop", "state": "running"},
                                {"name": "edgpt", "state": "stopped"},
                                {
                                    "name": "dot",
                                    "state": "running"
                                    if base["enabled"]
                                    else "stopped",
                                },
                            ],
                        }
                    )
                    panel.dotChanged.emit()

                def shot(name, tab=None, scroll=False, folder=folder):
                    win.go(
                        "briefing" if tab is None else "modules",
                        "" if tab is None else "dot",
                        0,
                    )
                    QTest.qWait(120)
                    if tab is not None:
                        page = visual_item(win, "dotMonitoring")
                        page.setProperty("tab", tab)
                    win.setProperty("waitingBriefing", name.startswith("02-"))
                    if name.startswith(("04-", "05-")):
                        win.setProperty("selectedBriefing", "previous")
                    if name.startswith("04-"):
                        visual_item(win, "dailyBriefing").setProperty(
                            "allHistory", True
                        )
                    QTest.qWait(300)
                    if scroll:
                        page = visual_item(win, "pageScroll")
                        page.setProperty(
                            "contentY",
                            max(0, page.property("contentHeight") - page.height()),
                        )
                        QTest.qWait(120)
                    frame = win.grabWindow()
                    assert (frame.width(), frame.height()) == (width, height)
                    assert frame.save(str(folder / (name + ".png")))

                state(enabled=False)
                shot("01-briefing-empty")
                state()
                shot("02-briefing-waiting")
                state(report=report, history=history)
                shot("03-briefing-fresh")
                previous = dict(
                    report,
                    briefing_id="previous",
                    generated_at=stamp(-1451),
                    valid_until=stamp(-1200),
                    cards=[dict(c, observed_at=stamp(-1452)) for c in report["cards"]],
                )
                archive = history + [
                    {"id": f"prior-{day}", "received": stamp(-day * 1440)}
                    for day in range(2, 12)
                ]
                state(report=previous, history=archive)
                shot("04-briefing-history", scroll=True)
                state(report=previous, history=history)
                shot("05-briefing-stale")
                state(sources={"system": "stopped", "edgpt": "unknown"})
                shot("06-monitor-empty", 0)
                state(
                    events=events,
                    sources={"system": "running", "edgpt": "available"},
                    local_monitor={"state": "observing", "last_sample_at": now.timestamp()},
                    last_displayed=stamp(-4),
                )
                shot("07-monitor-active", 0)
                shot("08-monitor-journal", 0, True)
                state(
                    events=[
                        dict(
                            events[0],
                            source="edgpt",
                            kind="source_health",
                            severity="warning",
                            category="edgpt",
                            value=None,
                            summary="Источник недоступен",
                        )
                    ],
                    sources={"system": "degraded", "edgpt": "unavailable"},
                    local_monitor={"state": "unavailable", "last_sample_at": None},
                )
                shot("09-monitor-error", 0)
                state(report=report, history=history)
                shot("10-briefing-settings", 1)
                state()
                shot("11-access-closed", 2)
                state(preferences=Preferences(allowed=["system", "edgpt"]).model_dump())
                access.set_policy("dot_read", "session")
                panel.sync_grants()
                shot("12-access-selective", 2)
                access.set_policy("dot_read", "denied")
                panel.sync_grants()
                state()
                shot("13-requests-empty", 3)
                state(pending_url="https://events.example.org/marvin")
                shot("14-requests-consent", 3)
                for no, status in (
                    ("15", "sent"),
                    ("16", "answered"),
                    ("17", "failed"),
                    ("21", "pending"),
                    ("22", "cancelled"),
                    ("23", "expired"),
                    ("24", "interrupted"),
                ):
                    state(
                        subscribed=True,
                        receiver_host="events.example.org",
                        requests=[
                            {
                                "id": "audit-4b9e",
                                "state": status,
                                "question": "Как изменилось использование памяти?",
                                "answer": "Последнее наблюдение составляет 76%."
                                if status == "answered"
                                else None,
                                "expires": (now + timedelta(seconds=100)).timestamp(),
                            }
                        ],
                    )
                    shot(no + "-requests-" + status, 3)
                state(report=report, history=history)
                fail_read = True
                panel.dotAction("read", "", {})
                shot("18-briefing-read-error")
                fail_read = False
                state(report=report, history=history)
                win.go("overview", "", 0)
                passage = visual_item(win, "dotPassage")
                deadline = time.monotonic() + 4
                while passage.property("moving") and time.monotonic() < deadline:
                    QTest.qWait(20)
                assert win.property("page") == "overview" and not passage.property(
                    "moving"
                )
                win.setProperty("lateAfter", stamp(-3))
                QTest.qWait(350)
                frame = win.grabWindow()
                assert frame.size() == win.size()
                assert frame.save(str(folder / "19-overview-late.png"))
                win.setProperty("lateAfter", "")
                state(
                    preferences=Preferences(monitoring=False).model_dump(),
                    events=events,
                )
                shot("20-monitor-paused", 0)
                critical = dict(
                    events[0],
                    kind="rule",
                    event_id="alert-local",
                    severity="critical",
                    value=97,
                    summary="Оперативная память занята на 97% при пороге 95%.",
                )
                state(
                    events=[
                        critical,
                        dict(
                            events[0],
                            value=97,
                            summary="Оперативная память занята на 97%",
                        ),
                        *events[1:],
                    ],
                    sources={"system": "running", "edgpt": "available"},
                    local_monitor={"state": "observing", "last_sample_at": now.timestamp()},
                )
                shot("25-monitor-threshold", 0)
                state()
                win.go("modules", "", 0)
                QTest.qWait(350)
                frame = win.grabWindow()
                assert frame.size() == win.size()
                assert frame.save(str(folder / "26-catalog-dot.png"))
                win.go("overview", "", 0)
                win.setProperty("checkBriefing", True)
                QTest.qWait(250)
                frame = win.grabWindow()
                assert frame.size() == win.size()
                assert frame.save(str(folder / "27-reading-local.png"))
                win.setProperty("checkBriefing", False)
                for status in (
                    "pending",
                    "sent",
                    "running",
                    "answered",
                    "failed",
                    "disabled",
                ):
                    state(
                        enabled=status != "disabled",
                        requests=[] if status == "disabled" else [{"state": status}],
                    )
                    avatar = visual_item(win, "sharedDot")
                    expected = "error" if status == "failed" else status
                    QTest.qWait(180)  # Allow the updated activity to paint.
                    deadline = time.monotonic() + 3
                    while avatar.property("activity") != expected and time.monotonic() < deadline:
                        QTest.qWait(20)
                    actual = avatar.property("activity")
                    assert actual == expected, {
                        "profile": profile, "request": status, "expected": expected,
                        "avatar": actual, "shell": win.property("dotActivity"),
                        "page": win.property("page"), "waiting": win.property("waitingBriefing"),
                        "read_failed": panel.dot_read_failed, "requests": panel.dot_data.get("requests"),
                    }
                    assert win.grabWindow().save(
                        str(folder / ("overview-" + status + ".png"))
                    )

        finally:
            panel.close()
            app.processEvents()


if __name__ == "__main__":
    capture(Path(sys.argv[1]), *(int(n) for n in sys.argv[2:]))
