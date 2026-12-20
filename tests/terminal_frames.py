"""Render #277 on the native Qt backend, without the designer's simulation.

terminal_frames.json contains the 31 presentation inputs recorded at snap()
in the approved checks.py (prototype SHA-256 c1b51e765ff092e96c53c6a7bf04b9854385ae56800e9d011120e59a4484c3be).
Repeated objects are referenced by index. Relocate the local photo root and
make the prototype's implicit FSS evidence explicit for the production view.
These comparisons concern layout. Journal and IPC tests use independent inputs.
"""
import json
from pathlib import Path
import platform
import os

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QUrl, qVersion
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtTest import QTest
from PySide6.QtQuick import QQuickItem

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
        # In the approved deck state(), an unmapped planet has an FSS scan.
        # This is a property of the reference scenes only, never a game default.
        if obj.get("mapped") is False:
            obj["fss"] = True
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
    # Scene-space bounds from the approved QML, identical across themes.
    # Text.boundingRect() is native glyph ink, compared separately by font.
    reference = json.loads(Path(__file__).with_name("terminal_anchors.json").read_text())
    assert len(states) == 31 and states.keys() == reference.keys()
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
    metadata = dict(os=platform.platform(), qt=qVersion(), font=app.font().family(),
                    family="Segoe UI" if platform.system()=="Windows" else "Liberation Sans",
                    digits="Bahnschrift" if platform.system()=="Windows" else "Liberation Sans", frames={})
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
            if window == cmd:
                QTest.mouseMove(cmd, QPoint(3,3))
            QTest.qWait(170)
            if (window == cmd and state["model"].get("stage") in ("samples","search")
                    and state["model"].get("current", {}).get("photos")):
                picture = item(cmd, "terminalSpecimenPhoto")
                for _ in range(150):
                    if picture.property("ready"):
                        break
                    QTest.qWait(20)
                assert picture.property("ready"), name
                QTest.qWait(60)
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
                scale=state["scale"] or settings["scale"]/100, anchors={})
            for key in ("Planet", "PlanetBelt", "Track", "SpecimenPhoto", "Dial", "FieldNext",
                        "Ring", "Profit", "Ledger", "FieldArc", "HudMeasure", "HudCount"):
                for node in window.findChildren(QQuickItem, "terminal"+key):
                    if node.isVisible():
                        rect = node.mapRectToScene(node.boundingRect())
                        metadata["frames"][name]["anchors"][key] = [
                            round(v, 2) for v in (rect.x(), rect.y(), rect.width(), rect.height())]
                        break
            if os.environ.get("QT_SCALE_FACTOR", "1") == "1":
                for key, expected in reference[name].items():
                    actual = metadata["frames"][name]["anchors"][key]
                    assert max(abs(a-b) for a,b in zip(actual, expected)) <= 2, (profile,name,key,expected,actual)
            if dialog:
                dialog.close()
                QTest.qWait(100)
            if window == hud:
                hud.hide()
        (output / f"{profile}.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        gallery(profile, metadata, output)
    finally:
        for window in panel.windows.values():
            window.hide()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def gallery(profile, metadata, output):
    base = "https://marvin-exobiology-review-277.rustyburl2.chatgpt.site/terminal/frames/"
    sections = []
    for name, info in metadata["frames"].items():
        key = f"{profile}-{name}"
        caption = f'{name} · {info["width"]} × {info["height"]} · DPR {info["dpr"]} · {info["dpi"]} DPI'
        sections.append(f'<section><h2>{caption}</h2><div>'
                        f'<a href="{base}{key}.webp">Эталон<img loading="lazy" src="{base}{key}.webp"></a>'
                        f'<a href="{key}.png">Сборка<img loading="lazy" src="{key}.png"></a></div></section>')
    page = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="referrer" content="no-referrer">
    <title>EDGPT · {profile.upper()}</title>
    <style>body{{margin:2%;background:#0c121a;color:#e9ecf2;font:16px system-ui}}
    a{{color:#a6d4ff}}img{{display:block;max-width:100%;margin:1em auto}}
    div{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}section{{margin:3em 0}}</style>
    <h1>EDGPT · {profile.upper()} · Qt {metadata["qt"]}</h1>
    <p>{metadata["os"]} · {metadata["family"]} / {metadata["digits"]}</p>
    <p>Эталоны загружаются с сайта проекта. Для просмотра в исходном размере нажмите на кадр.</p>
    {''.join(sections)}</html>"""
    (output / f"{profile}-review.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys
    capture_terminal(QApplication([]), sys.argv[1], Path(sys.argv[2]))
