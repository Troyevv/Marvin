"""Full-size native UI evidence from the isolated Windows Gateway acceptance profile."""

import asyncio
import json
import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from marvin.desktop.service import DesktopCapture
from marvin.mcp.desktop_tools import MCPRecipient


@contextmanager
def observe_stages(directory):
    """Hold only transient phases until the native panel has painted its evidence."""
    capture = DesktopCapture.acquire
    deliver = MCPRecipient.deliver

    async def await_paint(stage):
        async with asyncio.timeout(6):
            while not (directory / (stage + ".painted")).exists():
                await asyncio.sleep(0.035)

    async def capture_after_paint(service, *args):
        await await_paint("capturing")
        return await capture(service, *args)

    async def transfer_after_paint(recipient, *args):
        await await_paint("delivering")
        return await deliver(recipient, *args)

    with (
        patch.object(DesktopCapture, "acquire", capture_after_paint),
        patch.object(MCPRecipient, "deliver", transfer_after_paint),
    ):
        yield


def run(panel, out, spin, wait, remote, click, visual_item):
    profile = os.environ["MARVIN_DESKTOP_VISUAL"]
    win = panel.window
    panel.preference("assistant", profile)
    win.resize(1920, 1080)
    win.show()
    wait(lambda: any(m["name"] == "desktop" for m in panel.snapshot.get("modules", [])))

    def shot(name, surface=None):
        surface = surface or win
        spin(0.16)
        image = surface.grabWindow()
        assert not image.isNull()
        if surface is win:
            assert (image.width(), image.height()) == (1920, 1080), (image.size(), win.size(), win.devicePixelRatio())
        assert image.save(str(out / (name + ".png")))

    win.go("modules", "", 0)
    shot("00-catalog")
    win.go("modules", "desktop", 0)
    wait(lambda: panel.desktop_inventory_state == "ready")
    shot("01-empty")
    panel.grant("desktop_metadata", True)
    panel.grant("desktop_capture", True)
    panel.showCaptureFixture()
    panel.fixture.requestActivate()
    spin(0.4)
    panel.refreshDesktop()
    wait(
        lambda: any(r["label"] == "Тестовое окно Marvin" for r in panel.desktop_targets)
    )
    target = next(
        r for r in panel.desktop_targets if r["label"] == "Тестовое окно Marvin"
    )
    monitor = next(r for r in panel.desktop_targets if r["kind"] == "display")
    click(win, "display-" + monitor["id"])
    assert panel.desktop_filter == monitor["id"]
    shot("02-monitor")
    window_rows = [r for r in panel.desktop_targets if r["kind"] == "window"]
    index = window_rows.index(target)
    view = visual_item(win, "desktopWindowList")
    view.positionViewAtIndex(index, 3)  # ListView.Contain
    spin()
    click(win, "window-" + target["id"])
    assert panel.desktop_filter == target["id"]
    shot("03-window")

    def request():
        job = remote(
            "desktop_get_screenshot",
            {"target": {"kind": "window", "window_id": target["id"]}},
        )
        wait(
            lambda: (
                job.done()
                or (panel.dialog.get("kind") == "capture" and panel.presented)
            )
        )
        assert not job.done()
        return job

    job = request()
    wait(lambda: panel.desktop_info.get("phase") == "consent")
    shot("fixture-original", panel.fixture)
    shot("04-consent")
    shot("consent-original", panel.consent)
    click(panel.consent, "approveDecision")
    for number, stage in ((5, "capturing"), (6, "delivering")):
        wait(
            lambda: (
                panel.desktop_info.get("phase") == stage
                and panel.desktop_info.get("current", {}).get("source_id")
                == target["id"]
            )
        )
        shot(f"0{number}-{stage}")
        (out / (stage + ".painted")).touch()
    wait(job.done)
    assert not job.result()["isError"]
    wait(
        lambda: (
            panel.desktop_info["history"]
            and panel.desktop_info["history"][0]["status"] == "prepared"
        )
    )
    shot("07-complete")
    denied = request()
    QTest.keyClick(panel.consent, Qt.Key.Key_Escape)
    wait(denied.done)
    assert denied.result()["isError"]
    wait(lambda: panel.desktop_info["history"][0]["status"] == "permission_denied")
    shot("08-denied")
    lost = request()
    panel.fixture.close()
    panel.fixture.destroy()
    click(panel.consent, "approveDecision")
    wait(lost.done)
    assert lost.result()["structuredContent"]["code"] == "stale_target"
    panel.refreshDesktop()
    wait(
        lambda: (
            panel.desktop_info["history"][0]["status"] == "stale_target"
            and panel.desktop_inventory_state == "ready"
        )
    )
    shot("09-stale")
    scroll = visual_item(win, "pageScroll")
    scroll.setProperty(
        "contentY", max(0, scroll.property("contentHeight") - scroll.height())
    )
    shot("10-history")
    win.go("settings", "", 1)
    shot("11-access")
    # Local-only collection facts. No image content or window titles in this manifest.
    (out / "observations.json").write_text(
        json.dumps(
            {
                "profile": profile,
                "width": win.width(),
                "height": win.height(),
                "native_display_count": sum(
                    r["kind"] == "display" for r in panel.desktop_targets
                ),
                "class_icons": sum(bool(r.get("icon")) for r in panel.desktop_targets),
                "history": [r["status"] for r in panel.desktop_info["history"]],
            },
            indent=2,
        )
    )
