"""Retain the existing EDGPT history/card visual regression with synthetic facts.

The native HUD/Command channel is exercised by cockpit_windows/covas_visual.
"""

import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from control_center_capture import visual_item
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_edgpt_cockpit import Flight

from marvin.edgpt.live_cards import route_card
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def capture(profile, output):
    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        p = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        try:
            p.preference("assistant", profile)
            p.preference("animations", False)
            stamp = datetime.now(UTC).isoformat()
            card = route_card(
                {
                    "StarSystem": "Sirius",
                    "status": "en_route",
                    "jump_index": 2,
                    "total_jumps": 5,
                    "JumpDist": 8.6,
                    "flown_ly": 18.4,
                    "remaining_jumps": 3,
                    "remaining_route_ly": 26.7,
                    "direct_to_destination_ly": 17.8,
                    "route_length_ly": 45.1,
                    "FuelLevel": 12.3,
                    "stops": [
                        {"StarSystem": name, "StarPos": pos}
                        for name, pos in [
                            ("Sol", [0, 0, 0]),
                            ("Ross 128", [3, 2, 0]),
                            ("Sirius", [5, 4, 0]),
                            ("Procyon", [7, 1, 0]),
                            ("Altair", [10, 3, 0]),
                            ("Epsilon Eridani", [13, 2, 0]),
                        ]
                    ],
                    "destination": {"StarSystem": "Epsilon Eridani"},
                },
                jump=True,
            ).wire(
                {
                    "id": "fixture",
                    "scope": "fixture",
                    "session": "fixture",
                    "revision": 1,
                    "provenance": {
                        "source_time": stamp,
                        "observed_at": stamp,
                        "event": "FSDJump",
                    },
                    "journal": None,
                    "live_eligible": True,
                }
            )
            p.display(
                {"modules": [{"name": "edgpt", "state": "running", "collecting": True}]}
            )
            p.gameplay.dashboard = {
                "commander": "Тестовый командир",
                "system": "Sirius",
                "fresh": True,
                "route": card,
                "history": [card],
                "missions": [],
                "target": "Epsilon Eridani",
            }
            p.gameplayChanged.emit()
            p.window.resize(1920, 1080)
            p.window.go("modules", "edgpt", 7)
            QTest.qWait(250)
            detail = visual_item(p.window, "moduleDetail")
            detail.setProperty("tab", 7)
            QTest.qWait(250)
            assert visual_item(p.window, "gameplayPage").isVisible()
            assert p.gameplay.open
            # This legacy component remains the existing tracker/history view.
            # Production flight admission now goes through the unified FlightState.
            p.notification.presentGame(card, 10000)
            p.place_overlay()
            QTest.qWait(300)
            notice = p.notification
            assert notice.isVisible() and notice.property("isGame")
            assert notice.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
            assert notice.flags() & Qt.WindowType.WindowTransparentForInput
            assert 160 < notice.height() < 520, notice.height()
            for name, window in (("overlay", notice), ("tracker", p.window)):
                image = window.grabWindow()
                assert not image.isNull()
                assert image.save(str(output / f"{profile}-{name}.png"))
            p.window.resize(860, 700)
            QTest.qWait(180)
            assert p.window.grabWindow().save(
                str(output / f"{profile}-tracker-narrow.png")
            )
            flight = Flight("runTest")
            try:
                flight.setUp()
                examples = [
                    (
                        "mission",
                        "missions",
                        (
                            "MissionAccepted",
                            {
                                "MissionID": 71,
                                "LocalisedName": "Патруль в системе Sol",
                                "KillCount": 8,
                                "TargetType": "Пират",
                                "TargetFaction": "Raiders",
                                "Reward": 540000,
                            },
                        ),
                    ),
                    (
                        "combat",
                        "combat",
                        ("Bounty", {"VictimFaction": "Raiders", "TotalReward": 125400}),
                    ),
                    (
                        "stock",
                        "inventory",
                        ("MaterialCollected", {"Name": "Ванадий", "Count": 3}),
                    ),
                    (
                        "fuel",
                        "warnings",
                        (
                            "FSDJump",
                            {
                                "StarSystem": "Sirius",
                                "SystemAddress": 2,
                                "JumpDist": 8.6,
                                "FuelLevel": 1.4,
                            },
                        ),
                    ),
                    (
                        "hull",
                        "warnings",
                        ("HullDamage", {"Health": 0.36, "PlayerPilot": True}),
                    ),
                    ("rank", "commander", ("Promotion", {"Explore": 6})),
                    (
                        "scan",
                        "exploration",
                        (
                            "ScanOrganic",
                            {
                                "ScanType": "Analyse",
                                "Species": "Aleoida",
                                "Species_Localised": "Алеоиды",
                                "SystemAddress": 2,
                                "Body": 1,
                            },
                        ),
                    ),
                    (
                        "dock",
                        "station",
                        (
                            "Docked",
                            {
                                "StationName": "Patterson Enterprise",
                                "MarketID": 33,
                                "StarSystem": "Sirius",
                                "SystemAddress": 2,
                            },
                        ),
                    ),
                    ("session", "commander", ("Shutdown", {})),
                ]
                for slug, category, event in examples:
                    flight.append(event)
                    sample = next(
                        c for c in flight.page()["cards"] if c["category"] == category
                    )
                    notice.presentGame(sample, 5000)
                    QTest.qWait(120)
                    if sample["instrument"]["value"]:
                        hero = visual_item(notice, "gameplayHeroValue")
                        assert (
                            not hero.property("truncated")
                            and hero.width() >= hero.property("contentWidth") - 2
                        ), (slug, hero.width(), hero.property("contentWidth"))
                    assert 85 < notice.height() <= 360, (slug, notice.height())
                    assert notice.grabWindow().save(
                        str(output / f"{profile}-{slug}.png")
                    )
            finally:
                flight.doCleanups()
            p.preference("gameplayQuiet", True)
            assert not notice.isVisible()
        finally:
            p.close()
            app.processEvents()


if __name__ == "__main__":
    capture(sys.argv[1], Path(sys.argv[2]))
