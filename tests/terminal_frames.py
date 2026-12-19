"""Render #277 on the native Qt backend, without the designer's simulation.

terminal_frames.json contains the 31 presentation inputs recorded at snap()
in the approved checks.py (prototype SHA-256 c1b51e765ff092e96c53c6a7bf04b9854385ae56800e9d011120e59a4484c3be).
Repeated objects are referenced by index. Only the local photo root is relocated.
These comparisons concern layout. Journal and IPC tests use independent inputs.
"""
import json
from pathlib import Path
import platform
import os

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl, qVersion
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtTest import QTest

from marvin.ui.terminal import CORNERS, Terminal


def inputs():
    source = Path(__file__).with_suffix(".json")
    root = source.resolve().parents[1] / "src/marvin/edgpt/edexo/photos"
    data = json.loads(source.read_text(encoding="utf-8").replace("@photos", root.as_uri()))
    objects = []

    def resolve(x):
        if isinstance(x, list):
            return [resolve(v) for v in x]
        return objects[x["ref"]] if isinstance(x, dict) else x

    for obj in data["objects"]:
        objects.append({k:resolve(v) for k,v in obj.items()})
    return {name:resolve(obj) for name,obj in data["states"].items()}


class Settings(dict):
    def __getattr__(self, key):
        return self[key]


def capture_terminal(app, profile, output):
    from covas_visual import FlightFixture, click, item

    panel = FlightFixture(profile)
    panel.ui["section"] = "research"
    states = inputs()
    assert len(states) == 31
    panel.view.update(system=states["plan"]["system"], commander=states["plan"]["commander"])
    panel.prefs = Settings(panel.prefs, exoEnabled=True, exoScale=100, exoOpacity=95, exoCorner=0, exoSound=False)
    display = Terminal(panel)
    # The recorded projections are applied directly, without invoking IPC.
    panel.flightChanged.disconnect(display.update)
    display.update = lambda: None
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("panel", panel)
    engine.rootContext().setContextProperty("exo", display)
    directory = Path(__file__).resolve().parents[1] / "src/marvin/ui/qml"
    output.mkdir(parents=True, exist_ok=True)
    metadata = dict(os=platform.platform(), qt=qVersion(), font=app.font().family(), frames={})
    components = []
    for name in ("FlightCommand", "TerminalHud"):
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(directory / (name + ".qml"))))
        window = component.create()
        assert window, component.errors()
        QObject.setParent(window, engine)
        components.append(component)
        panel.windows[name] = window
    cmd, hud = panel.windows.values()
    try:
        for name, state in states.items():
            if os.environ.get("QT_SCALE_FACTOR","1") != "1" and name not in (
                    "plan-min", "search-min", "sample-min", "results-min", "sample", "sample-150", "hud-320"):
                continue
            window = hud if state["hud"] else cmd
            settings = state["settings"]
            panel.prefs.update(exoScale=settings["scale"], exoOpacity=settings["opacity"],
                               exoCorner=CORNERS.index(settings["corner"]))
            window.setProperty("availableWidth", state["width"])
            if window == cmd:
                window.setProperty("availableHeight", state["height"])
                window.setProperty("contentScale", state["scale"])
            display.tiles, display.model = state["rows"], state["model"]
            display.packet = dict(state["packet"], name=state["taxon"])
            display.hudSettingsChanged.emit()
            display.planetsChanged.emit()
            display.readingChanged.emit()
            display.changed.emit()
            window.show()
            QTest.qWait(170)
            dialog = None
            if name in ("photo", "pause-hud-settings"):
                photo = name == "photo"
                click(cmd, "terminalZoom" if photo else "terminalHudSettings")
                dialog = cmd.findChild(QObject, "terminalPhotoDialog" if photo else "terminalSettingsDialog")
                QTest.qWait(160)
                assert dialog.property("visible")
            if name in ("sample-min", "sample-150", "plan-min", "plan-150"):
                assert item(cmd, "terminalTrack" if name.startswith("plan") else "terminalFieldNext").isVisible()
            frame = window.grabWindow()
            assert not frame.isNull() and frame.save(str(output / f"{profile}-{name}.png"))
            metadata["frames"][name] = dict(width=window.width(), height=window.height(),
                dpi=window.screen().logicalDotsPerInch(), dpr=frame.devicePixelRatio(),
                scale=state["scale"] or settings["scale"]/100)
            if dialog:
                dialog.close()
                QTest.qWait(100)
            if window == hud:
                hud.hide()
        (output / f"{profile}.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    finally:
        for window in panel.windows.values():
            window.hide()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys
    capture_terminal(QApplication([]), sys.argv[1], Path(sys.argv[2]))
