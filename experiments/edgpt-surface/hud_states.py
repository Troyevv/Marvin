"""Compare complete card captures against the existing mission, combat and HUD sources."""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication, QColor, QImage
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "experiments/edgpt"), str(REPO / "src"), str(REPO / "tests")]
from render import diff
from test_edgpt_cockpit import Flight


def capture(path, root, profile, record):
    view = QQuickView()
    view.engine().addImportPath(str(root / "visual/imports"))
    view.rootContext().setContextProperty("panel", {"preferences": {"assistant": profile, "animations": False}})
    view.setColor(QColor("#15120f" if profile == "covas" else "#0c121a"))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setInitialProperties({"record": record, "overlay": True})
    view.resize(480, 200)
    view.setSource(QUrl.fromLocalFile(str(path)))
    assert view.status() == QQuickView.Ready, view.errors()
    view.show()
    QTest.qWait(120)
    view.resize(480, round(view.rootObject().implicitHeight()))
    QTest.qWait(120)
    image = view.grabWindow().convertToFormat(QImage.Format_RGBA8888)
    view.close()
    return image


def compare(root):
    app = QGuiApplication([])
    out = root / "hud-states"
    out.mkdir()
    flight = Flight("runTest")
    results = {}
    try:
        flight.setUp()
        cases = [
            ("mission", "missions", "MissionAccepted", {"MissionID": 71, "LocalisedName": "Патруль в Sol",
                "KillCount": 8, "TargetType": "Пират", "TargetFaction": "Raiders", "Reward": 540000}),
            ("combat", "combat", "Bounty", {"VictimFaction": "Raiders", "TotalReward": 125400}),
            ("stock", "inventory", "MaterialCollected", {"Name": "Ванадий", "Count": 3}),
            ("fuel", "warnings", "FSDJump", {"StarSystem": "Sirius", "SystemAddress": 2, "JumpDist": 8.6, "FuelLevel": 1.4}),
            ("hull", "warnings", "HullDamage", {"Health": .36, "PlayerPilot": True}),
            ("rank", "commander", "Promotion", {"Explore": 6})
        ]
        for slug, category, event, fields in cases:
            flight.append((event, fields))
            record = next(c for c in flight.page()["cards"] if c["category"] == category)
            for profile in ("marvin", "covas"):
                original = capture(REPO / "src/marvin/ui/qml/GameplayCard.qml", root, profile, record)
                package = capture(root / "installed/ui/GameplayCard.qml", root, profile, record)
                changed = diff(original, package)
                key = profile + "-" + slug
                assert changed == 0, (key, changed)
                assert package.save(str(out / (key + ".png")))
                results[key] = {"height": package.height(), "width": package.width(), "different_pixels": changed}
    finally:
        flight.doCleanups()
    (out / "comparison.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results))


if __name__ == "__main__":
    compare(Path(sys.argv[1]).resolve())
