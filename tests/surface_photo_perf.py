"""Measure offscreen Command opening, species selection and full photograph load."""

import argparse
import gc
import json
from pathlib import Path

from encyclopedia_perf import Flight, FlightFixture, clock, item, measure, rss, stats
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_edgpt_science import example
from test_edgpt_surface import event

args = argparse.ArgumentParser()
args.add_argument("--long", action="store_true", help="Run 611 switches instead of 61")
count = 611 if args.parse_args().long else 61

app = QApplication([])
fixture = FlightFixture("marvin")
from marvin.ui.language import install
engine = QQmlApplicationEngine()
install("ru", engine)
engine.rootContext().setContextProperty("panel", fixture)
component = QQmlComponent(
    engine, QUrl.fromLocalFile(str(Path("src/marvin/ui/qml/FlightCommand.qml").resolve()))
)
win = component.create()
assert win, component.errors()
QObject.setParent(win, engine)
win.setProperty("availableWidth", 1651)
win.setProperty("availableHeight", 886)
win.show()
QTest.qWait(120)
f = Flight()
f.setUp()
f.append(
    *example(),
    event(
        "Analyse",
        Genus="$Codex_Ent_Cactoid_Genus_Name;",
        Species="$Codex_Ent_Cactoid_02_Name;",
        Variant="$Codex_Ent_Cactoid_02_N_Name;",
        Species_Localised="Cactoida lapis",
    ),
    event(
        "Log",
        Genus="$Codex_Ent_Electricae_Genus_Name;",
        Species="$Codex_Ent_Electricae_01_Name;",
        Variant="$Codex_Ent_Electricae_01_Tellurium_Name;",
        Species_Localised="Electricae pluma",
    ),
)
fixture.view = f.page()["flight"]
fixture.flightChanged.emit()
f.doCleanups()


def frame():
    app.processEvents()
    app.processEvents()
    assert not win.grabWindow().isNull()


def settle():
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    frame()
    photo = win.findChild(QObject, "organismPhoto")
    if photo:
        start = clock()
        while not photo.property("ready"):
            QTest.qWait(2)
            assert clock() - start < 5, photo.property("source")
        assert photo.property("source").isLocalFile()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        frame()


def read():
    return item(win, "scienceSpecies").property("text")


gc.collect()
base = rss()
times = []
for i in range(16):
    fixture.selectFlightSection("missions")
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    frame()
    t = clock()
    fixture.selectFlightSection("research")
    settle()
    times.append((clock() - t) * 1000)
    assert read() == "Electricae pluma", read()
measure("open_ms", times)
gc.collect()
stats["rss_after_open_delta_mib"] = round(rss() - base, 2)
times = []
for i in range(count):
    if i % 100 == 10:
        gc.collect()
        stats[f"rss_at_{i}_mib"] = round(rss(), 2)
        if i == 10:
            before = rss()
    prev = read()
    t = clock()
    panel = item(win, "scienceSpecies")
    while panel.property("species") is None:
        panel = panel.parentItem()
    panel.setProperty("species", 1 if i % 2 == 0 else 0)
    settle()
    times.append((clock() - t) * 1000)
    assert read() != prev
measure("next_ms", times)
gc.collect()
stats[f"rss_{count - 10}_switches_delta_mib"] = round(rss() - before, 2)
stats["rss_mib"] = round(rss(), 2)
print(json.dumps(stats))
win.hide()
engine.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
