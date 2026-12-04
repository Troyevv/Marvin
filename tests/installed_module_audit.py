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
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QPointF
from PySide6.QtWidgets import QApplication
from marvin import runtime
from marvin.core.config import prepare_profile
from marvin.ui.panel import RuntimePanel

# Under installed Python -I, only test navigation helpers come from the checkout.
sys.path.append(str(Path(__file__).resolve().parent))
from control_center_capture import click, visual_item


def operate(channel, access, profile, focus, shutdown, token, opened=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened)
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

    try:
        w.setMaximumWidth(8192)
        w.setMaximumHeight(8192)
        w.showNormal()
        w.resize(1440, 1000)
        wait("runtime", lambda: panel.snapshot.get("modules"))
        for grant in ("jobs", "system_inventory", "system_network", "system_event_metadata",
                      "system_file_metadata", "system_app_inventory", "edgpt_read", "edgpt_game"):
            panel.grantPolicy(grant, "session")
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
