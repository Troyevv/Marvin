"""Compare the actual EDGPT HUD card with a package-supplied card under the same Qt."""
import hashlib
import json
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication, QImage, QColor
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

SRC = Path(__file__).resolve().parents[2] / "src/marvin/ui"
FIXTURE = {"category_name": "Навигация", "title": "Прыжок в Sirius", "current": 1, "total": 3,
    "instrument": {"kind": "route", "value": "8,6", "unit": "св. л.", "caption": "ДАЛЬНОСТЬ",
                   "destination": "Epsilon Eridani", "state": "В пути",
                   "nodes": [{"index": n, "x": x, "y": y, "final": n == 3} for n, (x, y)
                             in enumerate([(0, .6), (.35, .9), (.7, .1), (1, .4)])]}}


def render(imports, component, profile, record, target):
    view = QQuickView()
    view.engine().addImportPath(str(imports))
    view.rootContext().setContextProperty("panel", {"preferences": {"assistant": profile, "animations": False}})
    view.setColor(QColor("#15120f" if profile == "covas" else "#0c121a"))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setInitialProperties({"record": record, "overlay": True})
    view.resize(480, 200)
    view.setSource(QUrl.fromLocalFile(str(component)))
    if view.status() != QQuickView.Ready:
        raise ValueError([error.toString() for error in view.errors()])
    view.show()
    QTest.qWait(240)
    image = view.grabWindow().convertToFormat(QImage.Format_RGBA8888)
    hero = view.rootObject().findChild(QObject, "gameplayHeroValue")
    assert hero and hero.property("text") == record["instrument"]["value"]
    assert not image.isNull() and image.save(str(target))
    view.close()
    return image


def diff(a, b):
    assert a.size() == b.size()
    left, right = bytes(a.constBits()), bytes(b.constBits())
    assert len(set(left)) > 40
    return sum(left[i:i+4] != right[i:i+4] for i in range(0, len(left), 4))


def digest(folder):
    h = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            h.update(path.relative_to(folder).as_posix().encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def main(root):
    app = QGuiApplication([])
    out = root / "visual"
    out.mkdir(exist_ok=True)
    kit = out / "imports/Marvin/PilotUi"
    kit.mkdir(parents=True)
    for name in ("Theme", "Glyph", "Txt", "MarvinButton", "Badge"):
        shutil.copyfile(SRC / f"qml/{name}.qml", kit / f"{name}.qml")
    (kit / "qmldir").write_text("module Marvin.PilotUi\nsingleton Theme 1.0 Theme.qml\nGlyph 1.0 Glyph.qml\nTxt 1.0 Txt.qml\nMarvinButton 1.0 MarvinButton.qml\nBadge 1.0 Badge.qml\n")
    shutil.copytree(SRC / "qml/icons", kit / "icons")
    (kit.parent / "art").mkdir()
    shutil.copyfile(SRC / "art/edgpt-emblem.svg", kit.parent / "art/edgpt-emblem.svg")
    baseline = SRC / "qml/GameplayCard.qml"
    package = root / "installed/ui"
    v2 = out / "v2"
    shutil.copytree(package, v2)
    dial = v2 / "GameplayDial.qml"
    source = dial.read_text("utf-8")
    initial = "ring(x,y,7,0,2*Math.PI,bright,1)"
    assert initial in source
    dial.write_text(source.replace(initial, "ring(x,y,10,0,2*Math.PI,bright,2)"), encoding="utf-8")
    initial_kit = digest(kit.parent)
    counts = {}
    for profile in ("marvin", "covas"):
        items = []
        for label, component in (("original", baseline), ("package", package / baseline.name),
                                 ("updated", v2 / baseline.name), ("restored", package / baseline.name)):
            items.append(render(out / "imports", component, profile, FIXTURE, out / f"{profile}-{label}.png"))
        before, change, restored = (diff(items[0], image) for image in items[1:])
        assert before == restored == 0 and change > 0, (profile, before, change, restored)
        counts[profile] = {"original_vs_package": before, "v2_changed": change, "restored": restored}
    theme_difference = diff(QImage(str(out / "marvin-package.png")).convertToFormat(QImage.Format_RGBA8888),
                            QImage(str(out / "covas-package.png")).convertToFormat(QImage.Format_RGBA8888))
    assert theme_difference > 0 and digest(kit.parent) == initial_kit
    evidence = {"different_pixels": counts, "theme_difference": theme_difference,
                "kit_sha256": initial_kit, "qt_platform": app.platformName()}
    (root / "qml.json").write_text(json.dumps(evidence, indent=2))
    print(evidence)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
