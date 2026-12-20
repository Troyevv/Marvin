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


# These fixtures stay outside the repository. Hosted measurements use the
# existing online-test switch, pin content and never extract or run downloads.
HEAVY = {
    "eu5": ("debug-1.0.eu5", 115786251, "f3f331616e622bc7be8234206394128f9cab95c592a3b6d6d7d4d251d8f643cd"),
    "vic3": (
        "egalitarian_melted4.v3",
        92837720,
        "7173228efe0bc8562eb8324e8731775786b75300e1b53a442b19a148c9a23fb0",
    ),
}


def fetch_g10(directory):
    import hashlib
    from urllib.request import Request, urlopen

    for game, (name, size, digest) in HEAVY.items():
        check = hashlib.sha256()
        request = Request(
            f"https://cdn-dev.pdx.tools/{game}-saves/{name}",
            headers={"User-Agent": "Marvin-G10/1.0 (+https://github.com/Troyevv/Marvin)"},
        )
        with urlopen(request, timeout=40) as response:
            with (directory / name).open("xb") as target:
                while chunk := response.read(1024**2):
                    size -= len(chunk)
                    if size < 0:
                        raise ValueError("G10 size")
                    check.update(chunk)
                    target.write(chunk)
        if size or check.hexdigest() != digest:
            raise ValueError("G10 digest")


async def exercise_g10(case, corpus=None, heavy_only=False):
    """Read immutable public samples or small synthetic equivalents via Jobs and MCP."""
    from decimal import Decimal
    import shutil
    import psutil
    from test_gaming import paradox_saves

    samples = {
        "eu4": ("ita2.eu4.melt", "country", "treasury", "1202.387"),
        "eu5": (HEAVY["eu5"][0], "population", "size", "0.19134"),
        "ck3": ("Jarl_Ivar_of_the_Isles_867_01_01.ck3", "titles", "key", "d_western_isles"),
        "stellaris": ("mid.sav", "resources", "amount", "19202.87476"),
        "vic3": (HEAVY["vic3"][0], "prices", "price", "16.2659"),
        "hoi4": ("1.10-normal-text.hoi4", "divisions", "id", "51:621"),
    }
    synthetic = paradox_saves()

    async def publish(source, name, data):
        path = source.root / ("sample" + source.profile.suffix)
        staged = source.root / "sample.tmp"
        if corpus:
            await asyncio.to_thread(shutil.copyfile, corpus / name, staged)
        else:
            staged.write_bytes(data)
        os.utime(staged, (1704067200, 1704067200))
        existing = set(psutil.Process().children())
        staged.replace(path)
        old = source.latest
        start = clock()
        await case.command("refresh", source_id=source.id)
        peak = 0
        async with asyncio.timeout(80):
            while source.task or (source.latest == old and not source.failure):
                if source.stage == "decoding":
                    for child in set(psutil.Process().children()) - existing:
                        try:
                            info = child.memory_info()
                            peak = max(peak, getattr(info, "peak_wset", info.rss))
                        except psutil.Error:
                            pass
                await asyncio.sleep(0.075)
        case.assertIsNone(source.failure, (name, source.failure, source.detail))
        case.assertNotEqual(source.latest, old)
        case.assertEqual(source.latest["saved_at"], "2024-01-01T00:00:00+00:00")
        print(
            "G10",
            name if corpus else source.profile.game_id,
            source.latest["game_version"],
            "publish_s",
            round(clock() - start, 2),
            "sampled_child_MiB",
            round(peak / 1024**2, 1),
            flush=True,
        )
        return dict(source_id=source.id, snapshot_id=source.latest["snapshot_id"])

    async with case.connect() as peer:

        async def call(name, **args):
            result = await peer.call_tool("gaming_" + name, args)
            case.assertFalse(result.isError, result.structuredContent)
            return result.structuredContent["data"]

        async def rows(ref, view, **kwargs):
            result = await call("query_view", **ref, view_id=view, **kwargs)
            case.assertEqual(result["snapshot_id"], ref["snapshot_id"])
            return [{cell["field_id"]: cell["value"] for cell in row["cells"]} for row in result["items"]]

        async def compare(first, second):
            left, right = [(await rows(ref, "campaign"))[0] for ref in (first, second)]
            if not left["comparison_key"] or left["comparison_key"] != right["comparison_key"]:
                raise ValueError("incompatible_campaign")
            a, b = [(await rows(ref, "country"))[0] for ref in (first, second)]
            case.assertEqual(a["tag"], b["tag"])
            case.assertEqual(Decimal(b["treasury"]) - Decimal(a["treasury"]), Decimal("27.319"))
            before, after = [await rows(ref, "wars", limit=50) for ref in (first, second)]
            added = [war for war in after if war["id"] not in {w["id"] for w in before}]
            case.assertEqual(len(added), 1)
            if corpus:
                case.assertEqual(
                    (added[0]["attacker"], added[0]["defender"], added[0]["start"]),
                    ("ZIM", "ZAN", "1528.7.2"),
                )
            print("G10 EU4", left["date"], right["date"], "treasury +27.319, wars +1", flush=True)

        for game, (name, view, field, value) in samples.items():
            if heavy_only and game not in HEAVY:
                continue
            source = await case.allow(game, game)
            ref = await publish(source, name, synthetic[game])
            listed = (await call("list_games", game_id=game))["items"][0]
            case.assertIn(source.id, [s["source_id"] for s in listed["sources"]])
            case.assertTrue((await call("get_overview", **ref))["sections"])
            case.assertIn(view, [v["view_id"] for v in (await call("list_views", **ref))["views"]])
            condition = dict(field=field, op="eq", value=value)
            result = await rows(ref, view, filters=[condition])
            case.assertEqual(result[0][field], value)
            panel = await case.command("read", game_id=game, **ref, tab=1, view_id=view, condition=condition)
            case.assertEqual(panel["matches"], len(result))
            case.assertTrue(panel["rows"] and panel["sections"])
            if game == "eu4":
                changed = synthetic[game].replace(b"1202.387", b"1229.706").replace(b"1528.7.1", b"1528.8.1")
                changed += b" active_war={name=second original_attacker=ABC original_defender=ITA history={1528.7.2={add_attacker=ABC}}}"
                later = await publish(source, "ita2_later.eu4.melt", changed)
                await compare(ref, later)
                other = await publish(source, "eng-txt.eu4", changed.replace(b"alpha", b"beta"))
                with case.assertRaisesRegex(ValueError, "incompatible_campaign"):
                    await compare(later, other)
            elif game == "eu5" and corpus:
                case.assertEqual(
                    (await rows(ref, "world"))[0], dict(countries=2264, locations=28578, groups=94722)
                )
            elif game == "vic3" and corpus:
                case.assertEqual((await rows(ref, "market"))[0], dict(id="51", owner="155"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(measure(Path(tmp)))
