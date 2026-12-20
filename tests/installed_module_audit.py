"""Operate the actual Qt panel and runtime on a fresh profile with the installed interpreter."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import traceback
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QPointF, QUrl
from PySide6.QtQml import QQmlComponent
from PySide6.QtWidgets import QApplication
from marvin import runtime
from marvin.core.config import prepare_profile
from marvin.ui.panel import RuntimePanel

# Under installed Python -I, only test navigation helpers come from the checkout.
sys.path.append(str(Path(__file__).resolve().parent))
from control_center_capture import click, visual_item


def operate(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    w = panel.window
    out = Path(os.environ["MARVIN_AUDIT_OUTPUT"])
    journal = os.environ.get("MARVIN_AUDIT_JOURNAL")
    proof = {}

    def spin(seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.008)

    def wait(label, condition, timeout=60):
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            spin(.08)
            if condition():
                return
        raise AssertionError("Ожидание " + label)

    def data(item, key):
        value = item.property(key)
        return value.toVariant() if hasattr(value, "toVariant") else value

    def labels(item):
        if not item.isVisible():
            return []
        text = item.property("text")
        return ([text] if isinstance(text, str) else []) + [
            s for child in item.childItems() for s in labels(child)
        ]

    def capture(name):
        spin(.2)
        assert w.grabWindow().save(str(out / (name + ".png")))

    def measured_bars(item):
        for child in item.childItems():
            if not child.isVisible():
                continue
            if child.objectName() == "equipmentHealthBar":
                yield child
            else:
                yield from measured_bars(child)

    def equipment_bounds(deck, group):
        bars = list(measured_bars(deck))
        values = [r["health"] for r in group["items"] if isinstance(r.get("health"), (int, float))]
        assert sorted(b.property("value") for b in bars) == sorted(values)
        bounds = []
        for bar in bars:
            x = bar.mapToScene(QPointF(0, 0)).x()
            width = bar.width()
            assert width > 0
            label = next(c for c in bar.parentItem().childItems() if isinstance(c.property("text"), str))
            label_right = label.mapToScene(QPointF(label.width(), 0)).x()
            assert abs(label_right - x - width) <= 1
            bounds.append((round(x, 1), round(x + width, 1)))
        return bounds

    def inspect_equipment(theme):
        deck = visual_item(w, "shipEquipment")
        scroll = visual_item(w, "pageScroll")
        groups = data(deck, "groups")
        for width, height in ((1440, 1000), (820, 780)):
            w.resize(width, height)
            spin(.2)
            bounds = []
            for index, group in enumerate(groups):
                button = visual_item(w, "equipmentGroup-" + group["title"])
                if deck.property("expandedGroup") != group["title"]:
                    click(w, button.objectName())
                    spin(.2)
                assert deck.property("expandedGroup") == group["title"]
                bounds.extend(equipment_bounds(deck, group))
                y = scroll.property("contentY") + button.mapToScene(QPointF(0, 0)).y() - 115
                scroll.setProperty("contentY", min(max(0, y), max(0, scroll.property("contentHeight") - scroll.height())))
                capture(f"{theme}-equipment-{index}-{width}")
            assert not bounds or len(set(bounds)) == 1, (width, sorted(set(bounds)))
            proof[f"equipment-{theme}-{width}"] = dict(groups=len(groups), readings=len(bounds),
                                                       bounds=bounds[:1], stacked=deck.property("stacked"))
        if groups:
            deck.setProperty("expandedGroup", groups[0]["title"])
        w.resize(1440, 1000)
        scroll.setProperty("contentY", 0)
        spin(.2)

    try:
        w.setMaximumWidth(8192)
        w.setMaximumHeight(8192)
        w.showNormal()
        w.resize(1440, 1000)
        wait("runtime", lambda: panel.snapshot.get("modules"))
        for grant in ("jobs", "system_inventory", "system_network", "system_event_metadata",
                      "system_file_metadata", "system_app_inventory", "edgpt_read", "edgpt_game"):
            panel.grantPolicy(grant, "session")
        if os.environ.get("MARVIN_AUDIT_COMMANDER") == "1":
            w.go("modules", "edgpt", 0)
            spin(.3)
            detail = visual_item(w, "moduleDetail")
            def cards():
                return data(detail, "projection").get("sections", {}).get("commander", {}).get("cards", [])
            wait("звания командира", lambda: any(r.get("kind") == "rank" for r in cards()))
            assert not any(r.get("kind") == "stat" for r in cards())
            # Append the actual Statistics observation while the overview remains open.
            with Path(os.environ["ELITE_JOURNAL_DIR"], "Journal.audit.log").open("ab") as stream:
                stream.write(Path(journal).read_bytes().splitlines(keepends=True)[-1])
            wait("статистика в открытом профиле", lambda: any(r.get("kind") == "stat" for r in cards()))
            commander = visual_item(w, "section-commander")
            displayed = labels(commander)
            for row in cards():
                assert row["detail"] in displayed, row["kind"]
                if row.get("progress") is not None:
                    assert row["foot"] in displayed
            assert displayed.count("Статистика пилота") == 1
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                for width, height in ((1090, 780), (1440, 1000)):
                    w.resize(width, height)
                    spin(.2)
                    scroll = visual_item(w, "pageScroll")
                    start = scroll.property("contentY") + commander.mapToScene(QPointF(0, 0)).y() - 85
                    scroll.setProperty("contentY", min(start, max(0, scroll.property("contentHeight") - scroll.height())))
                    capture(f"{theme}-commander-{width}")
                    if width == 1090:
                        scroll.setProperty("contentY", max(0, scroll.property("contentHeight") - scroll.height()))
                        capture(f"{theme}-commander-stats-{width}")
            # Exercise installed Qt geometry separately from the measured commander profile.
            # Fixture names stress wrapping; they are never written to its journal or screenshots.
            from marvin.edgpt.outfitting import GROUPS
            from marvin.ui.panel import QML

            component = QQmlComponent(panel.engine, QUrl.fromLocalFile(str(QML / "ShipEquipment.qml")))
            groups = [dict(title=name, icon=icon, items=[
                dict(title=label, health=health, slot=str(i), rating="6A")
                for i, (label, health) in enumerate((("Модуль", 100), ("Модуль с длинным названием " * 5, 100),
                                                      ("Повреждённый модуль", 24), ("Нет наблюдения", None)))])
                for name, icon in GROUPS.values()]
            test_deck = component.createWithInitialProperties({"groups": groups})
            assert test_deck, component.errorString()
            test_deck.setParentItem(w.contentItem())
            try:
                for theme in ("marvin", "covas"):
                    panel.preference("assistant", theme)
                    for width in (510, 1090):
                        test_deck.setWidth(width)
                        all_bounds = []
                        for group in groups:
                            test_deck.setProperty("expandedGroup", group["title"])
                            spin(.08)
                            all_bounds.extend(equipment_bounds(test_deck, group))
                        assert len(set(all_bounds)) == 1
                        assert test_deck.property("stacked") == (width == 510)
            finally:
                test_deck.setParentItem(None)
                test_deck.deleteLater()
            proof.update(equipment_layout_regression=True, scenario="commander", ranks=sum(r["kind"] == "rank" for r in cards()),
                         stats=sum(r["kind"] == "stat" for r in cards()), live_refresh=True)
            (out / "verified.json").write_text(json.dumps(proof), encoding="utf-8")
            return
        if os.name == "nt":
            # The Start menu contains real installed application shortcuts and is outside Marvin's profile.
            folder = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu"
            panel.request("file_folder", {"path":str(folder)}, trusted=True)
            wait("область меню Пуск", lambda: any(m.get("file_scopes") for m in panel.snapshot.get("modules",[])))
            wait("телеметрия дисков", lambda: panel.hardware.get("disks"))
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            for module in ("system", "edgpt"):
                w.go("modules", module, 0)
                spin(.25)
                for tab in range(8):
                    click(w, "tab-" + str(tab))
                    spin(.25)
                    detail = visual_item(w, "moduleDetail")
                    assert detail.property("tab") == tab
                    if module == "system" and os.name == "nt":
                        if tab in (2, 5):
                            life = visual_item(w, "lifecyclePage")
                            wait("инвентаризация Windows", lambda: data(life, "page").get("items"))
                            proof["processes" if tab == 2 else "applications"] = len(data(life, "page")["items"])
                        category = detail.property("activeCategory")
                        if category and tab not in (2, 5):
                            browser = visual_item(w, "section-storage" if tab == 1 else "section-" + category)
                            if tab == 1:
                                # Use the drive that actually contains the selected Start menu.
                                detail.setProperty("selectedDisk", folder.anchor)
                            if theme == "marvin" and tab == 1:
                                wait("доступность сбора " + category, lambda: visual_item(w, "collect-" + category).isEnabled())
                                click(w, "collect-" + category)
                            wait("результат " + category, lambda: data(browser,"result").get("state") == "ready", 120)
                            result = data(browser, "result")
                            if tab == 1:
                                assert result["summary"]["logical_bytes"] > 0 and result["items"]
                                assert result["items"][0]["path"] in labels(browser)
                            proof[category] = len(result["items"])
                    if module == "edgpt" and journal and tab <= 5:
                        if tab == 4:
                            # The preserved archive may predate both short period presets.
                            detail.setProperty("period", 0)
                            detail.readGame()
                        wait("проекция " + str(tab), lambda: bool(data(detail,"projection").get("stats"))
                             if tab == 5 else data(detail,"projection").get("state") == "ready")
                        projection = data(detail,"projection")
                        if tab == 5:
                            assert projection["stats"]["records"] > 0
                        else:
                            assert projection["last_known"] and projection["observed_at"]
                            sections = projection["sections"]
                            actual = (sections["location"]["value"] if tab == 0 else
                                      sections["loadout"]["value"] if tab == 1 else
                                      sections["materials"]["rows"][0][0] if tab == 2 else
                                      sections["missions"]["missions"][0]["title"] if tab == 3 else
                                      sections["sessions"]["rows"][0][0])
                            assert actual and actual in labels(detail), ("projection not painted", tab)
                            proof["game_tab_" + str(tab)] = projection["revision"]
                    capture(f"{theme}-{module}-{tab}")
                    if module == "edgpt" and journal:
                        scroll = visual_item(w, "pageScroll")
                        for width, height in ((1090, 780), (1440, 1000)):
                            w.resize(width, height)
                            spin(.15)
                            if tab == 7:
                                flight = visual_item(w, "gameplayPage")
                                for section in (0, 1, 2):
                                    flight.setProperty("section", section)
                                    spin(.2)
                                    scroll.setProperty("contentY", min(max(0, scroll.property("contentHeight")-scroll.height()),
                                        max(0, scroll.property("contentY")+flight.mapToScene(QPointF(0,0)).y()-88)))
                                    capture(f"{theme}-flight-{section}-{width}")
                            else:
                                capture(f"{theme}-page-{tab}-{width}")
                                if tab in (0, 1, 2, 4):
                                    scroll.setProperty("contentY", min(max(0,scroll.property("contentHeight")-scroll.height()),scroll.property("contentY")+height*.65))
                                    capture(f"{theme}-details-{tab}-{width}")
                            scroll.setProperty("contentY",0)
                        if tab == 1:
                            inspect_equipment(theme)
            w.go("settings", "", 1)
            spin(.2)
            heading = visual_item(w, "fileScopeHeading")
            scroll = visual_item(w, "pageScroll")
            scroll.setProperty("contentY", min(max(0, scroll.property("contentHeight") - scroll.height()),
                                               max(0, scroll.property("contentY") + heading.mapToScene(QPointF(0,0)).y() - 150)))
            capture(theme + "-file-access")
        if journal:
            # Resume the same authentic stream while its overview stays open.
            w.go("modules","edgpt",0)
            spin(.4)
            detail = visual_item(w, "moduleDetail")
            wait("архив", lambda: data(detail,"projection").get("revision"))
            previous = data(detail,"projection")["revision"]
            with Path(os.environ["ELITE_JOURNAL_DIR"], "Journal.audit.log").open("ab") as log:
                log.write(Path(journal).read_bytes().splitlines(keepends=True)[-1])
            wait("обновление открытой вкладки", lambda: data(detail,"projection").get("revision", 0) > previous)
            proof["live_refresh"] = True
        (out / "verified.json").write_text(json.dumps(proof), encoding="utf-8")
    except Exception:
        (out / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        panel.quitRuntime()
        spin(.8)
        panel.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--journal", type=Path)
    options = parser.parse_args()
    out = options.output.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        raise ValueError("Evidence directory must be empty")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        logs = base / "journals"
        logs.mkdir()
        os.environ.update(MARVIN_AUDIT_OUTPUT=str(out), ELITE_JOURNAL_DIR=str(logs))
        if options.journal:
            source = options.journal.resolve()
            lines = source.read_bytes().splitlines(keepends=True)
            # A separately authorised minimal capture contains just these three event
            # types and no identity or timestamps. The disposable profile supplies
            # its own stream identity and clock. Displayed values remain verbatim.
            observations = [json.loads(line) for line in lines]
            if [r.get("event") for r in observations] == ["Rank", "Progress", "Statistics"]:
                context = [
                    {"event": "Fileheader", "part": 1, "gameversion": "4.0", "Odyssey": True},
                    {"event": "Commander", "FID": "QA-LOCAL", "Name": "Локальный профиль"},
                    {"event": "LoadGame", "FID": "QA-LOCAL", "Commander": "Локальный профиль"},
                ]
                start = datetime.now(UTC) - timedelta(minutes=1)
                lines = [(json.dumps(dict(row, timestamp=(start + timedelta(seconds=i)).isoformat())) + "\n").encode()
                         for i, row in enumerate(context + observations)]
                source = base / "commander-stream.jsonl"
                source.write_bytes(b"".join(lines))
                os.environ["MARVIN_AUDIT_COMMANDER"] = "1"
            (logs / "Journal.audit.log").write_bytes(b"".join(lines[:-1]))
            os.environ["MARVIN_AUDIT_JOURNAL"] = str(source)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        app = QCoreApplication([])
        profile = base / "profile"
        prepare_profile(profile)
        with patch.object(runtime, "run_panel", operate):
            asyncio.run(runtime.run(profile, False, port))
        assert app is not None
    if not (out / "verified.json").is_file():
        raise AssertionError((out / "failure.txt").read_text(encoding="utf-8")
                             if (out / "failure.txt").exists() else "Panel exited before verification")


if __name__ == "__main__":
    main()
