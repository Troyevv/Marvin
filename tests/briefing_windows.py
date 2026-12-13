"""Record startup, waiting, and a real gateway publication on a disposable Windows runner."""

import os
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psutil
import pysqlite3
from first_open_windows import record
from PIL import ImageGrab
from PySide6.QtCore import QCoreApplication
import win32api
import win32con
import win32gui

from marvin.core.storage import Store
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess


def during_open(profile, port, hwnd, target, assistant):
    time.sleep(11)
    ImageGrab.grab().save(target / (assistant + "-waiting.png"))
    memory = psutil.virtual_memory().percent
    moment = datetime.now(UTC)
    report = {
        "version": 1,
        "briefing_id": "ci-briefing",
        "generated_at": moment.isoformat(),
        "valid_until": (moment + timedelta(hours=1)).isoformat(),
        "timezone": "UTC",
        "cards": [
            {
                "category": "system",
                "title": "Использование памяти",
                "text": f"На устройстве занято {memory:g}% оперативной памяти.",
                "observed_at": moment.isoformat(),
                "provenance": "Локальный замер Windows CI",
                "severity": "info",
            }
        ],
    }
    with httpx.Client(trust_env=False) as client:
        reply = client.post(
            f"http://127.0.0.1:{port}/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "dot_publish_briefing",
                    "arguments": {"report": report},
                },
            },
        )
        reply.raise_for_status()
        assert (
            reply.json()["result"]["structuredContent"]["briefing_id"] == "ci-briefing"
        )
    deadline = time.monotonic() + 12
    with closing(
        pysqlite3.connect((profile / "dot.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        # "shown" tracks startup navigation. Verify the separate durable receipt for the
        # exact edition painted in the native window before the operator presses Escape.
        while not db.execute(
            """SELECT 1 FROM briefings WHERE id='ci-briefing' AND displayed_at IS NOT NULL
               AND EXISTS (SELECT 1 FROM settings WHERE name='shown'
                           AND json_extract(value,'$.id')='ci-briefing')"""
        ).fetchone():
            if time.monotonic() > deadline:
                raise AssertionError("QML did not display the late publication")
            time.sleep(0.2)
    time.sleep(2)
    ImageGrab.grab().save(target / (assistant + "-briefing-ready.png"))
    # pywinauto.set_focus also moves the desktop cursor, which belongs to
    # another logon. Send the actual key only to our verified foreground panel.
    if win32gui.GetForegroundWindow() != hwnd:
        win32gui.SetForegroundWindow(hwnd)
    assert win32gui.GetForegroundWindow() == hwnd
    win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
    win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(2)
    ImageGrab.grab().save(target / (assistant + "-overview.png"))


if __name__ == "__main__":
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Disposable Windows runner required")
    app = QCoreApplication([])
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    for profile_name in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with (
                closing(Store(directory, "core")) as core,
                closing(Store(directory, "dot")) as store,
            ):
                core.run(
                    lambda db: db.execute("INSERT INTO module_policy VALUES ('dot',1)")
                )
                Service(store, core).configure(
                    {"allowed": ["system"], "wait_seconds": 15}
                )
            access = LocalAccess(directory)
            access.module("dot", True)
            access.set_policy("dot_publish", "always")
            record(directory, dest, profile_name, during_open)
