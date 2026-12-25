"""Both product themes in the asynchronous Main loader, local IPC and synthetic saves."""

import asyncio
import io
import multiprocessing as mp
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


def gaming_runtime(profile, access, pipe):
    # As in production, the Qt IPC listener and panel must have independent interpreters.
    from PySide6.QtCore import QCoreApplication

    _app = QCoreApplication.instance() or QCoreApplication([])
    asyncio.run(serve_gaming(profile, access, pipe))


async def serve_gaming(profile, access, pipe):
    from marvin.core import ipc
    from marvin.core.jobs import Jobs
    from marvin.core.modules import EventBus, Registry
    from marvin.core.storage import Store
    from marvin.ui.formatting import module_rows

    stores = {name: Store(profile, name) for name in ("core", "gaming")}
    jobs = Jobs(stores, profile)
    registry = Registry(stores, EventBus(), access, jobs)
    gaming = registry.modules["gaming"]
    actions = []
    folders = []

    async def handle(command):
        if command.op != "gaming":
            return {}
        if command.panel_token != "1" * 64:
            raise ValueError("permission_denied")
        actions.append(command.action)
        return await asyncio.to_thread(gaming.command, command)

    def discovery(profiles, manual):
        items = {
            key: dict(game_id=key, title=p.title, installed=False, running=False)
            for key, p in profiles.items()
        }
        for i in range(215):
            key = "steam:" + str(11000 + i)
            items[key] = dict(game_id=key, title=f"Game {i}", installed=True, running=i == 10)
        return items, set()

    def roots(profile):
        return folders.copy() if profile.game_id == "eu4" else []

    # Exercise the local installer on a disposable directory and PE header only.
    from marvin.gaming.stellaris_live.install import Deployment, BUILD
    game = profile/"Stellaris"
    game.mkdir()
    (game/"launcher-settings.json").write_text("{}")
    (game/"stellaris.exe").write_bytes(b"MZ" + bytes(58) + (64).to_bytes(4,"little") +
                                      b"PE\0\0\x64\x86\x01\0" + BUILD.to_bytes(4,"little"))
    await jobs.start()
    server = ipc.Server(profile, handle)
    server.start()
    try:
        with (
            patch("marvin.gaming.discovery.discover", discovery),
            patch("marvin.gaming.discovery.roots", roots),
            patch.object(Deployment, "game", return_value=game),
            patch.object(Deployment, "location", return_value=profile/"TestKit"),
        ):
            pipe.send(module_rows([m.health() for m in registry.modules.values()]))
            while (step := await asyncio.to_thread(pipe.recv)) is not None:
                if step == "enable":
                    await registry.change("gaming", True)
                    pipe.send(
                        (
                            module_rows([m.health() for m in registry.modules.values()]),
                            len(gaming.profiles) + 215,
                        )
                    )
                elif step == "state":
                    pipe.send((len(gaming.sources), actions))
                else:
                    folders.append(str(step))
                    await asyncio.to_thread(gaming.discover)
                    pipe.send(True)
    finally:
        await server.close()
        await registry.change("gaming", False)
        await jobs.stop()
        for store in stores.values():
            store.close()


class GamingUI(unittest.TestCase):
    def verify_access(self, theme):
        from PySide6.QtCore import QUrl

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        profile = root / "marvin"
        profile.mkdir()
        access = LocalAccess(profile)
        ctx = mp.get_context("spawn")
        pipe, child = ctx.Pipe()
        runtime = ctx.Process(target=gaming_runtime, args=(profile, access, child))
        runtime.start()
        child.close()

        def end():
            if runtime.is_alive():
                pipe.send(None)
            runtime.join(10)
            if runtime.is_alive():
                runtime.terminate()
                runtime.join()
            pipe.close()
            self.assertEqual(runtime.exitcode, 0)

        self.addCleanup(end)
        from test_gaming import paradox_saves

        def receive(step=None):
            if step is not None:
                pipe.send(step)
            self.assertTrue(pipe.poll(15), step)
            return pipe.recv()

        modules = receive()
        panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "1" * 64)
        self.addCleanup(panel.close)
        panel.timer.stop()
        window = panel.window

        def update():
            panel.snapshot["modules"] = modules
            panel.changed.emit()
            panel.sync_grants(blocking=True)

        update()
        query, wait, visual, click = self.controls(panel, theme)
        window.go("overview", "", 0)
        click("overview-modules")
        wait(lambda: query("mainLoader.item?.shown !== undefined"), "overview catalogue")
        first = query("mainLoader.item.shown.map(m=>m.name).join(',')")
        self.assertIn("gaming", first.split(","))
        click("nav-overview")
        wait(lambda: visual("overview-modules"), "return")
        click("nav-modules")
        wait(lambda: query("mainLoader.item?.shown !== undefined"), "sidebar catalogue")
        self.assertEqual(first, query("mainLoader.item.shown.map(m=>m.name).join(',')"))
        self.assertEqual(query("shell.modules.find(m=>m.name==='gaming').icon"), "gaming")
        modules, total = receive("enable")
        update()
        window.go("modules", "gaming", 0)
        wait(lambda: visual("grant-gaming_read"), "permission")
        grant = visual("grant-gaming_read")
        wait(lambda: grant.isEnabled() and query("mainLoader.item.shown===true"), "visible grant")
        click("grant-gaming_read")
        click("grant-gaming_read-option-1")
        wait(lambda: visual("gamingCatalog"), "load catalogue")
        wait(lambda: visual("gamingCatalog").property("count") == total, "all IPC chunks")
        self.assertTrue(query("mainLoader.item.catalog.some(g=>g.running && g.profile_state==='missing')"))
        self.assertTrue(
            query("mainLoader.item.catalog.some(g=>!g.detected && g.profile_state==='available')")
        )
        grid = visual("gamingCatalog")
        self.assertGreater(grid.property("contentHeight"), grid.height())
        grid.setProperty("contentY", grid.property("contentHeight") - grid.height())
        QTest.qWait(60)
        self.assertTrue(grid.property("atYEnd"))
        self.assertGreater(grid.property("contentY"), 0)
        click("gamingCatalogSearch")
        QTest.keyClick(window, Qt.Key_E)
        QTest.keyClick(window, Qt.Key_U)
        QTest.keyClick(window, Qt.Key_4)
        wait(lambda: grid.property("count") == 1, "search")
        click("gamingGame-eu4")
        wait(lambda: query("mainLoader.item.game.game_id==='eu4'"), "selection")
        click("gamingSourceAction")
        picker = window.findChild(QObject, "gamingFolderDialog")
        wait(lambda: picker.property("visible"), "folder dialog")
        QTest.qWait(80)
        picker.reject()
        wait(lambda: not picker.property("visible"), "cancel")
        self.assertEqual(receive("state")[0], 0)
        folder = root / ("Сохранения #1 " + theme)
        folder.mkdir()
        (folder / "test.eu4").write_bytes(paradox_saves()["eu4"])
        query("mainLoader.item.switchTab(2)")
        click("gamingSourceAction")
        wait(lambda: picker.property("visible"), "folder dialog on Sources")
        QTest.qWait(80)
        picker.setProperty("selectedFolder", QUrl.fromLocalFile(str(folder)))
        picker.accept()
        wait(lambda: query("mainLoader.item.hasData"), "automatic import")
        self.assertEqual(query("mainLoader.item.dataSet.folder"), str(folder))
        self.assertEqual(query("mainLoader.item.stats.rows[0][0]"), "1202.387")
        count, actions = receive("state")
        self.assertEqual(count, 1)
        self.assertNotIn("refresh", actions)
        click("gamingRevoke")
        click("gamingConfirmRevoke")
        wait(lambda: query("!mainLoader.item.ticket && !mainLoader.item.connected"), "remove source")
        suggestion = root / ("Пустая папка " + theme)
        suggestion.mkdir()
        self.assertEqual(receive("state")[0], 0)
        self.assertTrue(receive(suggestion))
        query("mainLoader.item.refresh()")
        wait(lambda: visual("gamingAllowSuggested"), "suggestion")
        self.assertTrue(query("mainLoader.item.game.detected && !mainLoader.item.game.installed"))
        click("gamingAllowSuggested")
        wait(lambda: query("mainLoader.item.connected"), "suggested folder")
        self.assertEqual(query("mainLoader.item.dataSet.folder"), str(suggestion))
        # Connect a real local journal while a save folder remains selected.
        file = root / "telemetry.jsonl"
        file.write_text(json.dumps(dict(version=1, producer="example", game="eu4", stream="main",
            campaign="world", branch="line", session="game", stream_epoch=1, revision=1, through=1,
            complete=True, snapshot=True, records=[dict(version=1,position=1,kind="measurement",
                subject="population",unit="people",value=125,occurred_ms=None)]))+"\n")
        click("gamingConnectToggle")
        stream_game = visual("gamingStreamGame")
        hint = visual("gamingStreamLocationHint")
        adapter = visual("gamingAdapter")
        index = query("mainLoader.item.dataSet.adapters.findIndex(a=>a.id==='stellaris_live')")
        self.assertGreater(index, 0)
        adapter.setProperty("currentIndex", index)
        self.assertIn("Yidhar", hint.property("text"))
        self.assertIsNone(visual("gamingLocation"))
        self.assertTrue(visual("gamingConnect").isEnabled())
        adapter.setProperty("currentIndex", 0)
        stream_game.setProperty("text", "steam:268500")
        self.assertIn("Launch.log", hint.property("text"))
        stream_game.setProperty("text", "eu4")
        self.assertIn("JSONL", hint.property("text"))
        visual("gamingProducer").setProperty("text", "example")
        visual("gamingLocation").setProperty("text", str(file))
        click("gamingConnect")
        wait(lambda: query("mainLoader.item.dataSet.connections?.[0]?.facts?.[0]?.value===125"), "journal")
        with file.open("a") as out:
            out.write(json.dumps(dict(version=1, producer="example", game="eu4", stream="main",
                campaign="world", branch="line", session="game", stream_epoch=1, revision=2, through=2,
                snapshot=False, complete=True, records=[dict(version=1,position=2,kind="entity",subject="stock",
                occurred_ms=None,data=dict(schema_id="inventory.stock.v1",item="ore",location="dock",
                                            count=42,reserved=False))]))+"\n")
            out.flush()
            wait(lambda: query("mainLoader.item.dataSet.connections?.[0]?.facts?.[1]?.value.includes('42')"), "stock")
        click("gamingPermit-external")
        wait(lambda: query("mainLoader.item.dataSet.connections?.[0]?.rights.external===true"), "external")
        click("gamingPermit-local")
        wait(lambda: query("mainLoader.item.dataSet.connections?.[0]?.facts.length===0"), "local withdrawal")
        self.assertEqual(query("mainLoader.item.dataSet.folder"), str(suggestion))
        query("mainLoader.item.selectGame('stellaris','')")
        wait(lambda: visual("stellarInstall") and visual("stellarInstall").isEnabled(), "compatible build")
        click("stellarInstall")
        wait(lambda: visual("stellarLaunch") and visual("stellarRemove"), "managed kit installed")
        self.assertIn("проверены", visual("stellarVersion").property("text"))
        click("stellarRemove")
        wait(lambda: visual("stellarInstall"), "kit removed")
        access.set_grant("gaming_read", False)
        panel.sync_grants(blocking=True)
        wait(lambda: query("!mainLoader.item.connected && !mainLoader.item.catalog.length"), "revocation")
        print(
            "Gaming access",
            theme,
            self.app.platformName(),
            f"{total} games, IPC, picker, EU4 snapshot, journal, typed stock, rights, revoke, suggestion OK",
            flush=True,
        )

    def controls(self, panel, theme):
        window = panel.window

        def query(expr):
            q = QQmlExpression(qmlContext(window), window, expr)
            value, _ = q.evaluate()
            self.assertFalse(q.hasError(), q.error().toString())
            return value

        def wait(predicate, label):
            deadline = time.monotonic() + 12
            while not predicate():
                if time.monotonic() >= deadline:
                    self.fail((label, window.property("page"), query("mainLoader.item?.notice")))
                QTest.qWait(8)

        def visual(name, item=None):
            item = item or window.contentItem()
            if item.objectName() == name and item.isVisible():
                return item
            for child in item.childItems():
                if child.isVisible() and (result := visual(name, child)) is not None:
                    return result

        def click(name):
            wait(lambda: visual(name), name)
            QTest.qWait(40)
            control = visual(name)
            scroll = visual("pageScroll")
            if scroll and not name.startswith("nav-") and "-option-" not in name:
                point = control.mapToItem(scroll, 0, 0)
                if point.y() < 0 or point.y() + control.height() > scroll.height():
                    scroll.setProperty(
                        "contentY",
                        min(
                            scroll.property("contentHeight") - scroll.height(),
                            scroll.property("contentY") + point.y() - 15,
                        ),
                    )
                    QTest.qWait(40)
            center = control.mapToScene(control.boundingRect().center()).toPoint()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center)
            QTest.qWait(30)

        window.setProperty("firstExposure", False)
        window.setProperty("booting", False)
        panel.preference("animations", False)
        window.resize(1150, 850)
        window.show()
        window.requestActivate()
        panel.preference("assistant", theme)
        self.assertEqual(panel.prefs.assistant, theme)
        QTest.qWait(120)
        return query, wait, visual, click

    @staticmethod
    def run_isolated(test, timeout, **env):
        # A script entry point makes spawn reload the entire Qt/MCP test
        # module in every decoder. unittest.__main__ leaves workers lean.
        paths = [str(Path(__file__).resolve().parent)]
        if os.getenv("PYTHONPATH"):
            paths.append(os.environ["PYTHONPATH"])
        subprocess.run(
            [sys.executable, "-m", "unittest", test],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths),
                     QT_QPA_PLATFORM="windows" if os.name == "nt" else "offscreen",
                     QT_QUICK_BACKEND="software", **env),
            check=True,
            timeout=timeout,
        )

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_TEST_LIVE_DOWNLOAD"), "Windows originals")
    def test_originals(self):
        self.run_isolated("gaming_originals.Originals.test_originals", 540)

    def test_access(self):
        if "GAMING_TEST_THEME" not in os.environ:
            for theme in ("marvin", "covas"):
                self.run_isolated("test_gaming_ui.GamingUI.test_access", 90, GAMING_TEST_THEME=theme)
            return
        QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
        self.app = QApplication.instance() or QApplication([])
        if os.name == "nt":
            self.assertEqual(self.app.platformName(), "windows")
        self.verify_access(os.environ["GAMING_TEST_THEME"])

    def test_product_loader(self):
        if __name__ != "__main__":
            subprocess.run(
                [sys.executable, __file__, "GamingUI.test_product_loader"],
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
                detected=True,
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
            catalog_revision="sample",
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
                        ("unsupported_version", "Версия контейнера", "SAV99", None),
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
        data = dict(ready, game=dict(games[0], game_id="x4"),
                    x4=dict(testing=True, root="", paths=["D:/Games/X4"], status="Расширение не установлено"))
        for theme, width in (("marvin", 1120), ("covas", 620)):
            panel.preference("assistant", theme)
            panel.preference("scale", 100)
            window.resize(width, 840)
            value("mainLoader.item.switchTab(2)")
            QTest.qWait(120)
            block = visual(window.contentItem(), "gamingX4")
            install = visual(window.contentItem(), "x4Install")
            self.assertTrue(block.isVisible() and install.isVisible())
            self.assertLessEqual(install.width(), block.width())
            scroll = window.findChild(QObject, "pageScroll")
            scroll.setProperty("contentY", scroll.property("contentY") + block.mapToItem(scroll, 0, 0).y() - 8)
            QTest.qWait(60)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             install.mapToScene(install.boundingRect().center()).toPoint())
            QTest.qWait(60)
            self.assertEqual(block.property("confirm"), "install")
            self.assertEqual(block.property("targetPath"), "D:/Games/X4")
            if target := os.getenv("MARVIN_X4_RENDER"):
                window.grabWindow().save(str(Path(target) / (theme + ".png")))
            block.setProperty("confirm", "")
        # The same page renders the actual descriptors of each new profile.
        profiles = load(profile)[0]
        for key, raw in paradox_saves(newer=True).items():
            game = profiles[key]
            snapshot = decode_paradox(io.BytesIO(raw), game, 1)
            view = snapshot["views"][1]
            data = dict(
                ready,
                game=dict(games[0], game_id=key, title=game.title),
                sections=snapshot["sections"],
                ref=dict(
                    ref,
                    game_version=snapshot["version"],
                    limitations=["version_unverified"],
                    completeness="partial",
                ),
                view=view,
                views=[dict(id=view["view_id"], title=view["title"])],
                rows=snapshot["rows"][view["view_id"]],
                matches=len(snapshot["rows"][view["view_id"]]),
            )
            data = json.loads(json.dumps(data))
            value("mainLoader.item.switchTab(0)")
            QTest.qWait(80)
            self.assertFalse(snapshot["version_verified"])
            compatibility = visual(window.contentItem(), "gamingCompatibility")
            self.assertIn("структура совместима", compatibility.property("text"))
            self.assertIn(snapshot["version"], compatibility.property("text"))
            self.assertEqual(
                value("mainLoader.item.focusSection.rows[0][0]"), snapshot["rows"]["campaign"][0][1]
            )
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
