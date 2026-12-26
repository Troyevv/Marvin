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
from marvin.ui.pets.controller import NAMES, now
from marvin.ui.pets.life import PetLife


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


def series(panel):
    """Measure visible swaps and resource release on the native scene graph."""
    import psutil
    from PySide6.QtCore import QEventLoop, QTimer
    from pets_measure import sample, stats
    process = psutil.Process()
    w = panel.window
    w.resize(900, 760)
    stage = visual_item(w, "petSurface")
    swapped = []
    loop = QEventLoop()
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)

    def frame():
        if stage.property("ready"):
            swapped.append(time.perf_counter())
            loop.quit()

    w.frameSwapped.connect(frame, Qt.QueuedConnection)
    cycles = []
    try:
        for cycle in range(2):
            elapsed = []
            for index in range(100):
                name = NAMES[(cycle*100 + index) % len(NAMES)]
                # Polling with qWait can consume the first swap. Observe
                # normal presentation without forcing an additional repaint.
                swapped.clear()
                deadline.start(4000)
                start = time.perf_counter()
                panel.preference("petCharacter", name)
                loop.exec()
                deadline.stop()
                assert swapped and panel.pets.selected == name, name
                elapsed.append((swapped[0]-start)*1000)
            QTest.qWait(500)
            cycles.append(dict(first_frame_ms=stats(elapsed),
                               private_mib=round(process.memory_full_info().uss / 2**20, 3)))
    finally:
        w.frameSwapped.disconnect(frame)
    results = dict(cycles=cycles, mixed=[], hidden=[])
    for trial in range(3):
        for mode in ("off", "pet", "waveform"):
            w.go("overview", "", 0)
            panel.preference("petPresentation", mode)
            QTest.qWait(400)
            results["mixed"].append(dict(mode=mode, trial=trial+1, **sample(panel, 5, mixed=True)))
    w.go("overview", "", 0)
    panel.preference("petPresentation", "pet")
    wait_for(lambda: panel.pets.timer.isActive())
    w.hide()
    for mode in ("pet", "off"):
        panel.preference("petPresentation", mode)
        QTest.qWait(800)
        assert not panel.pets.timer.isActive() and not panel.pets.selected
        results["hidden"].append(dict(mode=mode, **sample(panel, 12)))
    return results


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
    w.resize(470, 350)
    QTest.qWait(50)
    view = visual_item(w, "pageScroll")
    visual_item(w, "profile-covas").forceActiveFocus(Qt.TabFocusReason)
    for name in ("presentation-pet", "presentation-waveform", "presentation-off",
                 *("pet-" + item for item in NAMES), "pet-size-96", "pet-size-144", "pet-size-192"):
        QTest.keyClick(w, Qt.Key_Tab)
        button = visual_item(w, name)
        assert button.hasActiveFocus() and rect(view).contains(rect(button)), (name, rect(button), rect(view))
        if name == "pet-iva":
            QTest.keyClick(w, Qt.Key_Space)
            assert p.prefs.petCharacter == "iva"
    QTest.keyClick(w, Qt.Key_Backtab, Qt.ShiftModifier)
    assert visual_item(w, "pet-size-144").hasActiveFocus()
    w.resize(900, 500)
    w.go("overview", "", 0)
    wait_for(lambda: c.life is not None)
    for name in NAMES:
        p.preference("petCharacter", name)
    stage = visual_item(w, "petSurface")
    wait_for(lambda: stage.property("ready") and c.life is not None and c.life.name == "sei")
    # Changes on the production status line reach the resident without
    # converting an initial sample or a fast reconnect into a celebration.
    def link(state):
        p.snapshot = dict(server_connected=True, server_state=state, pid=1)
        p.changed.emit()
        QTest.qWait(1)  # let deferred QML bindings settle

    link("connected")
    assert c.connected and not c.life.pending
    link("offline")
    assert c.life.pending[0] == "lost"
    link("connected")
    assert not c.life.pending
    link("offline")
    c.life.advance(c.life.hold)
    assert c.life.reaction == "lost" and c.life.clip == "think"
    c.life.advance(6000)
    link("connected")
    assert c.life.pending[0] == "back"
    p.preference("petCharacter", "rin")
    wait_for(lambda: stage.property("ready") and c.life and c.life.name == "rin")
    p.preference("petCharacter", "sei")
    wait_for(lambda: stage.property("ready") and c.life and c.life.name == "sei")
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


def travel_surface(p):
    w, c = p.window, p.pets
    w.resize(900, 760)
    w.show()
    marks = set()
    for name in NAMES:
        p.preference("petCharacter", name)
        wait_for(lambda: c.life and c.life.name == name and visual_item(w, "petSurface").property("ready"))
        stage = visual_item(w, "petSurface")
        life = c.life = PetLife(c.life.pack)
        actor = visual_item(w, "petSprite")
        body = visual_item(w, "petPixels")
        baseline = (actor.width(), actor.height())
        for index in range(2):
            desk = visual_item(w, f"petDesk{index}")
            wait_for(lambda: desk.property("progress") == 1)
            assert rect(stage).contains(rect(desk))

        def check_pose():
            c.publish()
            c.timer.stop()
            wait_for(lambda: actor.property("pose") == life.pose)
            page, x, y, width, height, anchor, row_h, row_w = life.pack["frames"][life.pose]
            current, = [v for v in body.childItems() if v.isVisible()]
            assert (actor.width(), actor.height()) == baseline
            assert current.property("page") == page
            assert current.property("smooth")
            assert [v for v in actor.childItems() if v.isVisible()] == [body]
            assert actor.opacity() == body.opacity() == current.opacity() == 1
            sx, sy = 113 / row_w, 113 / row_h
            assert abs(current.x() + x * sx) < .001
            assert abs(current.y() + y * sy) < .001
            assert abs(body.width() - width * sx) < .001
            assert abs(body.height() - height * sy) < .001
            assert abs(body.x() + anchor * sx - 58) < .001
            assert abs(body.y() + body.height() + stage.property("lift") - 121) < .001
            assert abs(current.width() - life.pack["pages"][page]["width"] * sx) < .001
            assert abs(current.height() - life.pack["pages"][page]["height"] * sy) < .001

        # Expose every drawing of the greeting, including the switch to a
        # different page and back. The previous pose must never show through.
        for pose, ms in life.pack["clips"]["hello"]:
            life.still("rest", ms, pose)
            check_pose()

        for key in life.hobbies:
            life.begin(life.hobbies[key])
            life.cue("setup", life.job.hobby["setup"]["clip"])
            life.advance(next(ms for _, ms in life.track))
            check_pose()
            assert actor.property("job") == key
            if key in ("chart", "archive", "plans", "data", "console", "beat", "tea"):
                life.cue("activity", f"life_{key}_beat{int(key != 'tea')}")
                life.advance(sum(ms for _, ms in life.track) // 2)
                check_pose()
                assert actor.property("pose") != 0

        life = c.life = PetLife(c.life.pack)
        life.begin(life.hobbies[{"rin": "beat", "koda": "console"}.get(name, life.pack["hobbies"][0]["id"])])
        life.arrive()
        life.advance(sum(ms for _, ms in life.track) + 230)
        check_pose()
        moment = visual_item(w, "petMoment")
        assert moment.isVisible() and 0 <= moment.property("tick") < 124
        tick = moment.property("tick")
        wait_for(lambda: moment.property("tick") != tick)
        if name == "orbi":
            c.last_tick = now()
            QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, rect(actor).center().toPoint())
            assert life.pending and life.pending[0] == "tap"
            flash = visual_item(w, "petTap")
            assert flash.isVisible()
            assert not c.interact("tap", False)
            wait_for(lambda: not flash.isVisible())
            c.timer.stop()
        life = c.life = PetLife(c.life.pack)
        check_pose()
        c.last_tick = now()
        QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, rect(actor).center().toPoint())
        mark = visual_item(w, "petTap").property("mark").toVariant()
        assert mark and tuple(mark) not in marks
        marks.add(tuple(mark))
        wait_for(lambda: bool(life.aside))
        bubble = visual_item(w, "petAside")
        wait_for(lambda: bubble.opacity() > .5)
        assert bubble.property("line") == life.aside and rect(stage).contains(rect(bubble))
        assert not rect(bubble).intersects(rect(body)), (name, rect(bubble), rect(body))
        assert stage.property("residentName") == life.pack["name"]
        wait_for(lambda: actor.property("pose") == life.pose and life.pose > 0)
        assert life.pack["frames"][life.pose][0] == len(life.pack["pages"]) - 1
        c.timer.stop()
        if name == "koda":
            interaction = visual_item(w, "petInteraction")
            interaction.forceActiveFocus(Qt.TabFocusReason)
            assert interaction.hasActiveFocus()
            life.advance(3500)
            life.still("rest", 900)
            c.last_tick = now()
            QTest.keyClick(w, Qt.Key_Space)
            wait_for(lambda: life.aside_index.get("tap") == 2)
            wait_for(lambda: bubble.property("line") == life.aside and bubble.opacity() > .5)
            c.timer.stop()
        life = c.life = PetLife(life.pack)
        for kind, clip in (("lost", "think"), ("tap", "touch"), ("notice", "gazeLeft")):
            life.reaction = kind
            life.cue("reaction", clip)
            life.advance(int(sum(ms for _, ms in life.track) * .45))
            check_pose()
            assert actor.property("reaction") == kind
            assert not moment.isVisible()

        life.reaction = ""
        life.cue("sleepBreath", "rest_sleepLoop")
        check_pose()
        life.still("rest", 1200)
        check_pose()
        assert actor.property("pose") == 0
        # The time between two painted poses drives the movement and effects.
        life.reaction = "lost"
        life.cue("reaction", "think")
        check_pose()
        start = actor.property("t")
        wait_for(lambda: actor.property("t") > start + .04)
        assert life.index == 0
        life.reaction = ""
        life.walk(1)
        while life.phase == "rise":
            life.advance(life.hold)
        c.publish()
        c.timer.stop()
        if name in ("iva", "sol"):
            check_pose()
            assert life.step and not stage.property("lift")
        else:
            deck = visual_item(w, "petDeck")
            assert not stage.property("step")
            assert rect(stage).adjusted(-1, -1, 1, 1).contains(rect(deck))
        while life.phase in ("travel", "settle"):
            check_pose()
            if life.step:
                assert life.pose in {f for f, _ in life.pack["clips"]["walkRight"]}
                assert body.property("mirror")
                assert stage.property("position") == life.x
                assert not stage.property("lift")
            life.advance(life.hold)
        c.publish()
        assert stage.property("position") == 91
        assert not stage.property("step") and not stage.property("lift")
        if name in ("iva", "sol"):
            life.walk(0)
            while life.phase in ("rise", "travel", "settle"):
                check_pose()
                assert not body.property("mirror")
                assert stage.property("position") == life.x
                life.advance(life.hold)
    w.hide()
    wait_for(lambda: not c.timer.isActive())


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda p: None):
        p = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        try:
            lifecycle(p)
            travel_surface(p)
        finally:
            p.close()
            p.preference_worker.shutdown(wait=True)
