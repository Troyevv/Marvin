"""Production QML with a disposable profile. No desktop data or live service requests."""
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import Mock, patch

from PySide6.QtCore import QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import visual_item, click
from marvin.core.activity import Activity
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.ui.pets.controller import NAMES


def wait_for(predicate):
    end = time.monotonic() + 4
    while not predicate():
        assert time.monotonic() < end, predicate
        QTest.qWait(5)


def rect(item):
    return item.mapRectToScene(QRectF(0, 0, item.width(), item.height()))


def matrix(panel, theme):
    w = panel.window
    # The preceding landing test deliberately shrinks the window. At high
    # DPR that leaves the dock entirely below the fold (no Loader by design).
    w.resize(900, 760)
    panel.preference("assistant", theme)
    panel.preference("petPresentation", "pet")
    panel.preference("animations", True)
    scroll = visual_item(w, "pageScroll")
    slot = visual_item(w, "assistantWaveSlot")

    def reveal():
        QTest.qWait(0)
        origin = slot.mapToItem(scroll, slot.boundingRect().center())
        scroll.setProperty("contentY", min(max(0, scroll.property("contentHeight") - scroll.height()),
                             max(0, scroll.property("contentY") + origin.y() - scroll.height()/2)))
        return visual_item(w, "petSurface")

    stage = reveal()
    rows = []
    for name in NAMES:
        start = time.monotonic()
        panel.preference("petCharacter", name)
        wait_for(lambda: stage.property("ready") and panel.pets.selected == name)
        first = round(1000 * (time.monotonic()-start), 2)
        life = panel.pets.life
        for width, height in ((470, 650), (900, 760), (1360, 960)):
            w.resize(width, height)
            QTest.qWait(10)
            # Window resize can destroy and recreate the texture loader.
            # The active resident and work must survive this transition.
            stage = reveal()
            wait_for(lambda: stage.property("ready"))
            sprite = visual_item(w, "petSprite")
            status = visual_item(w, "assistantActivity")
            # The entire page translates during entry. Measure status relative to the dock.
            baseline = rect(status).y() - rect(slot).y()
            for size in (96, 144, 192):
                panel.setNumber("petSize", size)
                QTest.qWait(1)
                assert panel.prefs.petSize == size and panel.pets.life is life, (
                    theme, name, width, w.size(), size, panel.prefs.petSize, panel.pets.selected, panel.pets.exposed)
                assert rect(stage).adjusted(-1, -1, 1, 1).contains(rect(sprite)), (rect(stage), rect(sprite))
                assert abs(rect(status).y() - rect(slot).y() - baseline) < 1
                assert abs(rect(sprite).width() - sprite.width()*size/192*w.property("zoom")) < 1
                rows.append([name, theme, width, size, w.devicePixelRatio(), first])
    return rows


def lifecycle(p):
    w = p.window
    c = p.pets
    w.resize(900, 500)
    assert c.life is None and not c.timer.isActive()
    w.setProperty("firstExposure", False)
    w.show()
    wait_for(lambda: c.life is not None)
    w.go("settings", "", 5)
    wait_for(lambda: c.life is None)
    assert not c.timer.isActive() and not c.fields()
    click(w, "pet-sei")
    click(w, "pet-size-144")
    assert (p.prefs.petCharacter, p.prefs.petSize) == ("sei", 144)
    button = visual_item(w, "pet-iva")
    button.forceActiveFocus(Qt.TabFocusReason)
    QTest.keyClick(w, Qt.Key_Space)
    assert p.prefs.petCharacter == "iva"
    w.go("overview", "", 0)
    wait_for(lambda: c.life is not None)
    for name in NAMES:
        p.preference("petCharacter", name)
    stage = visual_item(w, "petSurface")
    wait_for(lambda: stage.property("ready") and c.life is not None and c.life.name == "sei")
    facts = Activity()
    c.accept({"activity": facts.since(None, 0)})
    c.notice("briefing", "old")
    assert not c.life.pending
    facts.record("request", "a", "received")
    c.accept({"activity": facts.since(c.events.epoch, c.events.sequence)})
    assert c.life.pending[0] == "request"
    c.notice("briefing", "old")
    assert c.life.pending[0] == "request"
    c.notice("briefing", "new")
    assert c.life.pending[0] == "briefing"
    previous = c.life
    scroll = visual_item(w, "pageScroll")
    scroll.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
    QTest.qWait(20)
    assert not c.selected, (rect(scroll), scroll.property("contentY"))
    wait_for(lambda: not c.timer.isActive())
    scroll.setProperty("contentY", 0)
    wait_for(lambda: c.timer.isActive())
    assert c.life is previous and not c.life.pending
    stage = visual_item(w, "petSurface")
    p.preference("animations", False)
    wait_for(lambda: stage.property("ready"))
    assert not c.timer.isActive() and c.life is None and not c.fields()
    p.preference("petPresentation", "waveform")
    assert visual_item(w, "liveAssistant") and not c.timer.isActive()
    p.preference("petPresentation", "off")
    assert not c.selected and not c.fields()
    p.preference("animations", True)
    p.preference("petPresentation", "pet")
    wait_for(lambda: c.timer.isActive())
    w.showMinimized()
    wait_for(lambda: not c.timer.isActive())
    w.showNormal()
    wait_for(lambda: c.timer.isActive())
    w.hide()
    wait_for(lambda: not c.timer.isActive())
    p.preference_worker.submit(lambda: None).result()
    data = json.loads(c.path.read_bytes())
    assert {"koda", "sei"} <= set(data["residents"])


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda p: None):
        p = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        try:
            lifecycle(p)
        finally:
            p.close()
