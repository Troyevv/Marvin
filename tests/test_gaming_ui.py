"""Both product themes in the asynchronous Main loader, isolated synthetic transport."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer, Qt, QObject
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.gaming.decoder import decode
from marvin.gaming.imports import Budget
from marvin.gaming.read import capabilities
from marvin.gaming.profiles import load
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


class GamingUI(unittest.TestCase):
    def test_product_loader(self):
        if __name__ != "__main__":
            subprocess.run(
                [sys.executable, __file__],
                check=True,
                env=dict(os.environ, QT_QPA_PLATFORM="windows" if os.name == "nt" else "offscreen",
                         QT_QUICK_BACKEND="software"),
            )
            return
        from test_gaming import paradox_saves, save
        from marvin.gaming.paradox import decode as decode_paradox

        self.app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        projection = decode(io.BytesIO(save(222705637)), load(profile)[0]["x4"], 1)
        games = [
            dict(
                game_id=str(i),
                title=t,
                capabilities=capabilities(i == 0),
                installed=True,
                running=i == 0,
                profile_state="available" if i < 2 else "missing",
            )
            for i, t in enumerate(("X4: Foundations", "Greenhouse", "Test Game"))
        ]
        ref = dict(snapshot_id="abc", game_version="9.00 · 611726", saved_at="2026-11-06T23:26:18+00:00")
        data = dict(
            game=games[0],
            items=games,
            total=3,
            running=[games[0]["title"]],
            sources=[dict(id="example", folder="Documents / Games")],
            folder="Documents / Games",
            automatic=True,
            budget=Budget().model_dump(),
            effective=Budget().model_dump(),
            source=dict(source_id="example", state="ready", label="Сохранения X4"),
            ref=ref,
            latest_snapshot=ref,
            freshness="latest_known",
            sections=projection["sections"][:2],
            view=projection["views"][0],
            views=[dict(id="fleets", title="Флоты")],
            rows=projection["rows"]["fleets"],
            matches=2,
            choices=[],
        )
        data = json.loads(json.dumps(data))

        def request(panel, op, fields=None, callback=None, **kwargs):
            if op == "gaming":
                QTimer.singleShot(1, lambda: callback(data))

        self.enterContext(patch.object(RuntimePanel, "request", request))
        access = LocalAccess()
        access.module("gaming", True)
        access.configure({"gaming_read"})
        panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "a" * 64)
        self.addCleanup(panel.close)
        panel.timer.stop()
        panel.snapshot["modules"] = [dict(name="gaming", state="running", title="Gaming", icon="gaming")]
        panel.changed.emit()
        window = panel.window
        window.setProperty("firstExposure", False)
        window.setProperty("booting", False)
        panel.preference("animations", False)
        window.show()
        window.go("modules", "gaming", 0)

        def value(expr):
            q = QQmlExpression(qmlContext(window), window, expr)
            result, _ = q.evaluate()
            self.assertFalse(q.hasError(), q.error().toString())
            return result

        deadline = time.monotonic() + 8
        while not value("!!mainLoader.item && mainLoader.item.hasData") and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(value("!!mainLoader.item && mainLoader.item.hasData"))
        value("mainLoader.item.navigation.forceActiveFocus()")
        for key, index in ((Qt.Key_Right, 1), (Qt.Key_End, 2), (Qt.Key_Home, 0), (Qt.Key_Left, 2)):
            QTest.keyClick(window, key)
            self.assertEqual(value("mainLoader.item.tab"), index)

        # Returning to Data starts a fresh query even after retention evicted the old page.
        value('mainLoader.item.pinned="retired"')
        value("mainLoader.item.currentPage=2")
        value("mainLoader.item.switchTab(1)")
        self.assertEqual(value("mainLoader.item.pinned"), "")
        self.assertEqual(value("mainLoader.item.currentPage"), 0)

        def visual(item, name):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                found = visual(child, name)
                if found is not None:
                    return found

        # One native Qt process. Exercise the normal layout and the scrolling
        # edge at both enlarged scales, without generating a screenshot matrix.
        if os.name == "nt":
            self.assertEqual(self.app.platformName(), "windows")
        ready = data
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            for scale, width, height in ((100, 1032, 780), (125, 470, 350), (150, 470, 350)):
                panel.preference("scale", scale)
                window.resize(width, height)
                for index in range(3):
                    value("briefingScroll.contentY=0")
                    value(f"mainLoader.item.switchTab({index})")
                    if index == 2:
                        value("mainLoader.item.editing=true")
                    QTest.qWait(65)
                    self.assertTrue(value("mainLoader.item.width>0 && mainLoader.item.hasData"))
                    self.assertEqual(value("mainLoader.item.tab"), index)
                    if index == 1:
                        self.assertEqual(value("mainLoader.item.dataSet.rows.length"), 2)
                    name = ("gamingOverview", "gamingRow0", "gamingLimitmemory")[index]
                    control = visual(window.contentItem(), name)
                    self.assertTrue(control and control.isVisible(), name)
                    scroll = window.findChild(QObject, "pageScroll")
                    origin = control.mapToItem(scroll, 0, 0)
                    bottom = scroll.property("contentHeight") - scroll.height()
                    scroll.setProperty(
                        "contentY", max(0, min(bottom, scroll.property("contentY") + origin.y() - 4))
                    )
                    QTest.qWait(30)
                    point = control.mapToItem(scroll, 0, 0)
                    self.assertLess(point.y(), scroll.height(), name)
                    self.assertGreater(point.y() + control.height(), 0, name)
                    if index == 1 and scale == 100:
                        control.forceActiveFocus()
                        QTest.keyClick(window, Qt.Key_Space)
                        QTest.qWait(40)
                        self.assertEqual(value("mainLoader.item.record"), 0)
                        value(
                            "briefingScroll.contentY=Math.max(0,briefingScroll.contentHeight-briefingScroll.height)"
                        )
                        QTest.qWait(30)
                if scale == 100:
                    for state in ("empty", "indexing", "error", "ready"):
                        data = ready.copy()
                        if state == "empty":
                            for key in ("source", "ref", "latest_snapshot", "sections", "folder"):
                                data.pop(key)
                            data["sources"] = []
                            data["game"] = dict(data["game"], capabilities=capabilities(False))
                        elif state != "ready":
                            data["source"] = dict(data["source"], state=state)
                            data["freshness"] = "unknown"
                            data["import"] = dict(
                                progress_percent=47 if state == "indexing" else None,
                                reason="resource_limit" if state == "error" else None,
                            )
                            data["limit_reason"] = "expanded"
                            if state == "indexing":
                                data.update(import_stage="decoding", detected_version="8.00 · 580735")
                        value("mainLoader.item.switchTab(0)")
                        QTest.qWait(65)
                        self.assertEqual(value("mainLoader.item.activeJob"), state == "indexing")
                        self.assertEqual(value("mainLoader.item.hasData"), state != "empty")
                        self.assertEqual(value("mainLoader.item.stale"), state in ("indexing", "error"))
                    for reason, text, detail, code in (
                        ("unsupported_version", "Версия сохранения", "10.00 · 123456", None),
                        ("unsupported_format", "Формат сохранения", "GZIP", "invalid_gzip"),
                        ("unsupported_format", "Формат сохранения", "Бинарный", "binary_tokens"),
                        ("unsupported_format", "Формат сохранения", "ZIP", "invalid_zip"),
                    ):
                        data = ready.copy()
                        for key in ("ref", "latest_snapshot", "sections"):
                            data.pop(key)
                        data["game"] = dict(data["game"], installed=False, running=False)
                        data["source"] = dict(data["source"], state="error")
                        data["import"] = dict(reason=reason, progress_percent=None)
                        if reason == "unsupported_version":
                            data["detected_version"] = detail
                        else:
                            data["limit_reason"] = code
                        value("mainLoader.item.switchTab(0)")
                        QTest.qWait(80)
                        status = visual(window.contentItem(), "gamingImportStatus")
                        info = visual(window.contentItem(), "gamingImportDetail")
                        self.assertIn(text, status.property("text"))
                        self.assertIn(detail, info.property("text"))
                        self.assertFalse(value("mainLoader.item.hasData"))
                    data = ready
                    value("mainLoader.item.refresh()")
                    QTest.qWait(80)
                frame = window.grabWindow()
                self.assertFalse(frame.isNull())
                if width == 470:
                    self.assertEqual((window.width(), window.height()), (width, height))
                self.assertEqual(frame.deviceIndependentSize().toSize(), window.size())
        # The same page renders the actual descriptors of each new profile.
        profiles = load(profile)[0]
        for key, raw in paradox_saves().items():
            game = profiles[key]
            snapshot = decode_paradox(io.BytesIO(raw), game, 1)
            view = snapshot["views"][1]
            data = dict(ready, game=dict(games[0], game_id=key, title=game.title),
                        sections=snapshot["sections"], ref=dict(ref, game_version=snapshot["version"]),
                        view=view, views=[dict(id=view["view_id"], title=view["title"])],
                        rows=snapshot["rows"][view["view_id"]], matches=len(snapshot["rows"][view["view_id"]]))
            data = json.loads(json.dumps(data))
            value("mainLoader.item.switchTab(0)")
            QTest.qWait(80)
            self.assertEqual(value("mainLoader.item.focusSection.rows[0][0]"), snapshot["rows"]["campaign"][0][1])
            value("mainLoader.item.switchTab(1)")
            QTest.qWait(80)
            self.assertEqual(value("mainLoader.item.viewId"), view["view_id"])
            self.assertTrue(visual(window.contentItem(), "gamingRow0").isVisible())
        access.set_grant("gaming_read", False)
        panel.sync_grants()
        QTest.qWait(40)
        self.assertFalse(value("mainLoader.item.hasData"))


if __name__ == "__main__":
    unittest.main()
