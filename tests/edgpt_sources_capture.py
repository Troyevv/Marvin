"""Render the production QML with actual status snapshots from a temporary runtime."""

import argparse
import json
import os
import socket
import subprocess
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtGui import QFont, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from control_center_capture import visual_item
from marvin.core import ipc
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


# The collector needs a full one-second activity interval before the
# intermediate frame, even on a fast hosted disk.
EVENTS_PER_FILE = 2401


def sample(folder):
    folder.mkdir()
    when = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
    kinds = (
        "Location",
        "StartJump",
        "FSDJump",
        "FSSDiscoveryScan",
        "Scan",
        "FSSSignalDiscovered",
        "FuelScoop",
        "ShipTargeted",
    )
    for number in range(48):
        start = when + timedelta(minutes=45 * number)
        with (folder / f"Journal.{start:%Y-%m-%dT%H%M%S}.01.log").open("w") as out:
            for i in range(EVENTS_PER_FILE):
                name = kinds[i % len(kinds)] if i else "Fileheader"
                entry = {
                    "timestamp": (start + timedelta(seconds=i)).isoformat(),
                    "event": name,
                }
                if not i:
                    entry["gameversion"] = "4.2"
                out.write(json.dumps(entry) + "\n")
            if number == 0:
                out.write("{invalid}\n")
    for name in (
        "Status",
        "Cargo",
        "NavRoute",
        "Market",
        "ModulesInfo",
        "Shipyard",
        "Outfitting",
    ):
        (folder / f"{name}.json").write_text(
            json.dumps({"timestamp": datetime.now(UTC).isoformat(), "event": name})
        )


def states(root):
    folder = root / "Elite Dangerous"
    sample(folder)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    profile = root / "runtime"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "marvin",
            "--headless",
            "--profile",
            str(profile),
            "--port",
            str(port),
        ],
        env=os.environ | {"ELITE_JOURNAL_DIR": str(folder)},
        stdout=subprocess.DEVNULL,
    )
    captured = {}
    progress = {}
    appended = None
    live_events = (
        "StartJump",
        "SupercruiseExit",
        "ApproachBody",
        "DockingGranted",
        "Docked",
    )
    try:
        until = time.monotonic() + 160
        while time.monotonic() < until:
            try:
                data = ipc.request(profile, "status")
            except (OSError, ValueError, RuntimeError):
                if proc.poll() is not None:
                    raise RuntimeError("runtime exited")
                time.sleep(0.05)
                continue
            c = next(m["collector"] for m in data["modules"] if m["name"] == "edgpt")
            progress = {key: c.get(key) for key in ("total", "done", "complete", "records", "damaged")}
            if c.get("total") == 48 and 22 <= c["done"] < 45 and c["damaged"] == 1 and c["activity"] and not c["complete"]:
                captured.setdefault("import", data)
            if c.get("complete") and c["records"] == 48 * EVENTS_PER_FILE and appended is None:
                with max(folder.glob("*.log")).open("a", encoding="utf-8") as out:
                    for event in live_events:
                        out.write(
                            json.dumps(
                                {
                                    "timestamp": datetime.now(UTC).isoformat(),
                                    "event": event,
                                }
                            )
                            + "\n"
                        )
                appended = time.monotonic()
            if (
                appended is not None
                and time.monotonic() - appended >= 2
                and c["records"] == 48 * EVENTS_PER_FILE + len(live_events)
            ):
                assert [e["event"] for e in c["recent_events"]] == list(
                    reversed(live_events)
                )
                captured["live"] = data
                break
            # The live events are appended by this driver. Once the intermediate
            # frame is captured, polling the entire runtime 14 times/s competes
            # with SQLite ingestion without yielding any additional evidence.
            time.sleep(.5 if "import" in captured else .07)
        if set(captured) != {"import", "live"}:
            raise RuntimeError(f"Missing EDGPT phases: captured={list(captured)}, last={progress}, appended={appended is not None}")
        uri = (profile / "edgpt.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            for data in captured.values():
                c = next(
                    m["collector"] for m in data["modules"] if m["name"] == "edgpt"
                )
                args = (c["revision"],)
                predicate = " FROM observations WHERE kind='event' AND seq<=?"
                assert (
                    db.execute("SELECT count(*)" + predicate, args).fetchone()[0]
                    == c["records"]
                )
                last = db.execute(
                    "SELECT seq,event" + predicate + " ORDER BY seq DESC LIMIT 5", args
                ).fetchall()
                assert last == [(e["seq"], e["event"]) for e in c["recent_events"]]
                assert c["damaged"] == 1 and c["activity"]
        return captured
    finally:
        if proc.poll() is None:
            try:
                ipc.request(profile, "shutdown")
            finally:
                proc.wait(timeout=20)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    family = "Segoe UI" if sys.platform == "win32" else "Liberation Sans"
    face = QRawFont.fromFont(QFont(family, 15))
    if not face.isValid() or not all(
        face.supportsCharacter(ord(c)) for c in "ЖурналEDGPT0123456789"
    ):
        raise RuntimeError(f"Недоступны глифы {family} в Qt {app.platformName()}")
    with tempfile.TemporaryDirectory(prefix="Marvin-EDGPT-") as tmp:
        root = Path(tmp)
        states_by_phase = states(root)
        with patch.object(RuntimePanel, "tick", lambda self: None):
            p = RuntimePanel(Mock(), LocalAccess(), root, Mock(), Mock(), "")
            try:
                w = p.window
                # Render the full-size evidence surface even on a smaller CI monitor.
                w.setMaximumWidth(8192)
                w.setMaximumHeight(8192)
                w.show()
                app.processEvents()
                w.finishStartup()
                w.setMinimumWidth(1920)
                w.setMinimumHeight(1080)
                w.setMaximumWidth(1920)
                w.setMaximumHeight(1080)
                w.resize(1920, 1080)
                for phase, data in states_by_phase.items():
                    p.display(data)
                    for profile in ("marvin", "covas"):
                        p.preference("assistant", profile)
                        w.go("modules", "edgpt", 0)
                        QTest.qWait(150)
                        detail = visual_item(w, "moduleDetail")
                        detail.setProperty("tab", 5)
                        QTest.qWait(400)
                        page = visual_item(w, "pageScroll")
                        page.setProperty("contentY", 0)
                        QTest.qWait(120)
                        shot = w.grabWindow()
                        assert (shot.width(), shot.height()) == (1920, 1080), (shot.size(), w.size(), w.devicePixelRatio())
                        assert shot.save(str(args.out / f"{profile}-{phase}.png"))
                        if phase == "live":
                            page.setProperty(
                                "contentY",
                                max(0, page.property("contentHeight") - page.height()),
                            )
                            QTest.qWait(200)
                            assert w.grabWindow().save(
                                str(args.out / f"{profile}-snapshots.png")
                            )
                print(
                    [
                        (
                            k,
                            next(
                                m["collector"]["records"]
                                for m in d["modules"]
                                if m["name"] == "edgpt"
                            ),
                        )
                        for k, d in states_by_phase.items()
                    ]
                )
            finally:
                p.close()


if __name__ == "__main__":
    main()
