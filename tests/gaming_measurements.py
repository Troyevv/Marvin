"""Opt-in Windows measurements with real Jobs, Qt and synthetic data in a temporary profile."""

import asyncio
import gzip
import json
import os
from pathlib import Path
import statistics
import tempfile
from time import perf_counter as clock
from unittest.mock import Mock, patch


async def measure(root, idle=600, stress=300):
    from PySide6.QtCore import Qt
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from marvin.core.ipc import GamingRequest
    from marvin.core.jobs import Jobs
    from marvin.core.modules import EventBus, Registry
    from marvin.core.storage import Store
    from marvin.mcp.access import LocalAccess
    from marvin.gaming.read import read
    from marvin.gaming.tools import TOOLS
    from marvin.ui.panel import RuntimePanel
    from test_gaming import save

    # A runner may supply TEMP in DOS 8.3 form. Only normalize our own new fixture,
    # leaving the product's rejection of path aliases and links unchanged.
    root = root.resolve(strict=True)
    profile, folder = root / "marvin", root / "saves"
    profile.mkdir()
    folder.mkdir()
    path = folder / "auto.xml.gz"
    app = QApplication.instance() or QApplication([])
    stores = {name: Store(profile, name) for name in ("core", "gaming")}
    jobs = Jobs(stores, profile)
    access = LocalAccess(profile)
    registry = Registry(stores, EventBus(), access, jobs)
    g = registry.modules["gaming"]
    await jobs.start()
    panel = None

    async def until(predicate, seconds=30):
        async with asyncio.timeout(seconds):
            while not predicate():
                app.processEvents()
                await asyncio.sleep(0.01)

    async def command(action, **data):
        cmd = GamingRequest(op="gaming", panel_token="1" * 64, action=action, **data)
        return await asyncio.to_thread(g.command, cmd)

    try:
        start = clock()
        await registry.change("gaming", True)
        access.set_grant("gaming_read", True)
        path.write_bytes(save())
        sid = (await command("allow", game_id="x4", folder=str(folder)))["source_id"]
        source = g.get(sid)
        await until(lambda: source.latest and not source.task)
        print("cold snapshot ms", round(1000 * (clock() - start)), flush=True)
        counters = source.counts.copy()
        await asyncio.sleep(idle)
        print("idle seconds / counters", idle, dict(source.counts - counters), flush=True)
        assert counters == source.counts

        def write(number):
            with gzip.open(folder / "new.tmp", "wb", compresslevel=1) as stream:
                stream.write(gzip.decompress(save(number))[:-11])
                block = b'<object x="42"/>' * 20000
                for _ in range(300):
                    stream.write(block)
                stream.write(b"</savegame>")
            (folder / "new.tmp").replace(path)

        async def submit(number):
            await asyncio.to_thread(write, number)
            if os.name != "nt":
                await command("refresh", source_id=sid)
            await until(lambda: source.progress and source.progress > 0)

        await submit(1)
        start = clock()
        await command("cancel", source_id=sid)
        await until(lambda: not source.task)
        delay = clock() - start
        print("cancel ms", round(1000 * delay), flush=True)
        assert delay < 2 and source.failure == "cancelled" and not list(profile.glob("gaming-stage-*"))

        # Only the panel transport is replaced, keeping real request validation and the product loader.
        pending = set()

        def request(panel, op, fields=None, callback=None, **kwargs):
            if op != "gaming":
                return

            async def answer():
                result = await command(**fields)
                callback(json.loads(json.dumps(result)))

            task = asyncio.create_task(answer())
            pending.add(task)
            task.add_done_callback(pending.discard)

        with patch.object(RuntimePanel, "request", request):
            panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "1" * 64)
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
                assert not q.hasError(), q.error().toString()
                return result

            await until(lambda: value("!!mainLoader.item && mainLoader.item.hasData"))
            page = value("mainLoader.item")

            def sample():
                for name in timings:
                    kind, output, _ = TOOLS[name]
                    args = {"source_id": sid}
                    if name == "gaming_query_view":
                        args["view_id"] = "ships"
                    t = clock()
                    read(g, name, kind(**args), output, delivery=False)
                    timings[name].append((clock() - t) * 1000)

            async def action(samples):
                value("mainLoader.item.navigation.forceActiveFocus()")
                index = (page.property("tab") + 1) % 3
                t = clock()
                QTest.keyClick(window, Qt.Key_Right)
                await until(lambda: page.property("tab") == index and not page.property("ticket"), 5)
                app.processEvents()
                assert page.property("hasData")
                samples.append(1000 * (clock() - t))

            baseline, loaded = [], []
            timings = {
                name: [] for name in ("gaming_get_overview", "gaming_query_view", "gaming_get_source_status")
            }
            for _ in range(60):
                await action(baseline)
            stop = clock() + stress
            number = 2
            while clock() < stop:
                if not source.task:
                    await submit(number)
                    number += 1
                await action(loaded)
                await asyncio.to_thread(sample)
                await asyncio.sleep(0.12)
            await until(lambda: not source.task)
            await asyncio.gather(*pending)

            def p95(series):
                return round(statistics.quantiles(series, n=100)[94], 2)

            timings.update(qt_idle=baseline, qt_loaded=loaded)
            print("duration seconds / counters", stress, dict(source.counts), flush=True)
            print("count / p95 ms", {k: (len(v), p95(v)) for k, v in timings.items()}, flush=True)
            assert source.counts["publish"] > 1 and not source.failure
            assert p95(loaded) - p95(baseline) <= 50
            assert all(p95(timings[k]) <= 500 for k in timings if k.startswith("gaming_"))
    finally:
        if panel:
            panel.close()
        await registry.change("gaming", False)
        await jobs.stop()
        for store in stores.values():
            store.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(measure(Path(tmp)))
