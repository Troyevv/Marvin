"""Capture Codex in the native control center with isolated, reproducible task states."""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control_center_capture import visual_item
from test_codex import AdapterTests

from marvin.codex.module import Codex
from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Store
from marvin.ui.panel import RuntimePanel


class Capture(AdapterTests):
    async def runTest(self):
        module = self.module
        destination = Path(os.environ["MARVIN_CODEX_CAPTURES"])
        destination.mkdir(parents=True, exist_ok=True)
        other_modules = [m.health() for m in Registry(self.jobs.stores, EventBus()).modules.values()]
        snapshots = []
        (self.root / "visual-quota").touch()

        async def collect(label):
            snap = await module.page()
            details = {
                r["id"]: await module.status(r["id"], local=True) for r in snap["tasks"]
            }
            snapshots.append((label, module.health(), snap, details))

        await module.stop()
        await collect("01-off")
        module.state = "running"
        if real_signed_out:
            snapshots.append(real_signed_out)
        else:
            self.scenario = "logged_out"
            await module.inspect()
            await collect("02-sign-in")
            self.scenario = "normal"
        await module.inspect()
        await collect("03-empty")
        self.scenario = "wait"
        ticket = await module.submit("capture-active", "Тест потока")
        await self.pending()
        await module.cancel(ticket["task_id"])
        await self.finish(ticket)
        self.scenario = "visual-stream"
        ticket = await module.submit(
            "capture-stream",
            "Сравни формулировки «Разрешите передачу изображения OpenAI Codex» и "
            "«Разрешите передачу изображения PNG OpenAI Codex».",
        )
        await self.pending()
        await collect("04-active")
        (self.root / "finish-stream").touch()
        await self.finish(ticket)
        await collect("05-completed")
        self.scenario = "crash"
        await self.finish(
            await module.submit(
                "capture-interrupt",
                "Тест потери соединения",
                session=ticket["session_id"],
            )
        )
        await collect("06-interrupted")
        self.scenario = "quota"
        await self.finish(await module.submit("capture-quota", "Тест лимита"))
        await collect("07-error")

        def save(win, profile, label):
            shot = win.grabWindow()
            self.assertEqual((shot.width(), shot.height()), (1920, 1080))
            self.assertTrue(shot.save(str(destination / f"{profile}-{label}.png")))

        for label, health, snap, details in snapshots:

            def respond(
                _panel,
                command,
                args=None,
                callback=None,
                *,
                snapshot=snap,
                results=details,
                **_,
            ):
                if command == "codex_page" and callback:
                    callback(snapshot)
                elif command == "codex_task" and callback:
                    callback(results[args["id"]])

            with (
                patch.object(RuntimePanel, "tick", lambda self: None),
                patch.object(RuntimePanel, "request", respond),
            ):
                self.access.module("codex", health["state"] == "running")
                if health["state"] == "running":
                    self.access.configure({"codex", "image"})
                p = RuntimePanel(Mock(), self.access, self.root, Mock(), Mock(), "")
                try:
                    p.display({"modules": [health, *other_modules], "pid": os.getpid()})
                    win = p.window
                    width = round(1920 / win.devicePixelRatio())
                    height = round(1080 / win.devicePixelRatio())
                    win.setMinimumWidth(width)
                    win.setMaximumWidth(width)
                    win.setMinimumHeight(height)
                    win.setMaximumHeight(height)
                    for profile in ("marvin", "covas"):
                        p.preference("assistant", profile)
                        win.resize(
                            round(1920 / win.devicePixelRatio()),
                            round(1080 / win.devicePixelRatio()),
                        )
                        win.go("modules", "codex", 0)
                        QTest.qWait(260)
                        page = visual_item(win, "codexPage")
                        # Deliver an IPC refresh as on the panel's next polling tick.
                        page.load()
                        QTest.qWait(250)
                        save(win, profile, label)
                        if label == "03-empty":
                            route = visual_item(win, "codexRouteDetails")
                            route.setProperty("expanded", True)
                            QTest.qWait(240)
                            save(win, profile, "09-route")
                            route.setProperty("expanded", False)
                            win.go("modules", "", 0)
                            QTest.qWait(260)
                            save(win, profile, "10-catalog")
                        if label == "07-error":
                            diagnostic = visual_item(win, "codexTaskDetails")
                            diagnostic.setProperty("expanded", True)
                            QTest.qWait(240)
                            save(win, profile, "08-diagnostics")
                            diagnostic.setProperty("expanded", False)
                finally:
                    p.close()


async def official_snapshot():
    if not os.environ.get("MARVIN_CODEX_EXECUTABLE"):
        return None
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"CODEX_HOME": tmp}),
    ):
        root = Path(tmp)
        stores = {name: Store(root, name) for name in ("core", "codex")}
        try:
            module = Codex(stores["codex"], Jobs(stores, root), None)
            module.state = "running"
            await module.inspect()
            snap = await module.page()
            assert snap.get("auth") == "signed_out", snap.get("reason")
            return "02-sign-in", module.health(), snap, {}
        finally:
            for store in stores.values():
                store.close()


if __name__ == "__main__":
    app = QApplication([])
    real_signed_out = asyncio.run(official_snapshot())
    result = unittest.TextTestRunner().run(unittest.TestSuite([Capture("runTest")]))
    sys.exit(not result.wasSuccessful())
