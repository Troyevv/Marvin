"""Public original game files, product UI over IPC, Jobs, watcher and HTTP MCP."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

from test_probe import WireHarness

# For each game: one existing original, then another published after startup.
# None means a known binary, never a converted fixture.
CASES = [
    (
        "eu4",
        "1.37.5.0",
        ["67.795", "10.002", 3, 1],
        "https://raw.githubusercontent.com/williamplancke/eu4-pve-collection-training/98d4236163367eb08c89685511ab151500880816/data/save_files/mp_Burgundy1500_01_07.eu4",
        3433329,
        "3f79b2143444796e77259bc3d081243c07c0ecd8ed1dadd9203876decdf79121",
    ),
    (
        "eu4",
        "1.37.5.0",
        ["78.161", "11.197", 5, 2],
        "https://raw.githubusercontent.com/williamplancke/eu4-pve-collection-training/98d4236163367eb08c89685511ab151500880816/data/save_files/mp_Venice1505_01_01.eu4",
        7174233,
        "9bfc5fc1c97d306be5e8cc14390981e6531d36594696d26d0931ddbf6d60b904",
    ),
    (
        "eu5",
        "1.0.0",
        ["1337.98997", 163, 851, 120],
        "https://cdn-dev.pdx.tools/eu5-saves/debug-1.0.eu5",
        115786251,
        "f3f331616e622bc7be8234206394128f9cab95c592a3b6d6d7d4d251d8f643cd",
    ),
    (
        "eu5",
        "1.4.9",
        ["11.73645", 12, 48, 128],
        "https://cdn-dev.pdx.tools/eu5-saves/debug-1.4.eu5",
        244080162,
        "ddee27d13c71417799def870cc07136b52171c24a52e652616f178b02908a155",
    ),
    (
        "eu5",
        "1.4.0",
        None,
        "https://cdn-dev.pdx.tools/eu5-saves/SP_MLO_1617_04_01_166d38a1-bffb-4182-9e37-9540b0c2ac4f.eu5",
        62119974,
        "dd9d5c1c55deb0e077fee04c9649047df5f3d9fe741c7478973d8f3ca0774e88",
    ),
    (
        "ck3",
        "1.0.2",
        ["Ivar", 9, 2943, 6],
        "https://cdn-dev.pdx.tools/ck3-saves/Jarl_Ivar_of_the_Isles_867_01_01.ck3",
        3418358,
        "b1b21150d904ae766943dbdcbc6470859cf1db861e533ddddbbf717115ed7215",
    ),
    (
        "ck3",
        "1.21.2",
        ["Murchad", 6, 5972, 4],
        "https://raw.githubusercontent.com/skonester/CK3-Continuum/ac1bcc26536dfacec2fb3e3e9f401c1893b35578/reference-saves/Petty_King_Murchad_of_Munster_1_21_2.ck3",
        12113173,
        "7fca54e471af062f9fa92787164fcdd2fd6e397b41d266c00e7a665b96d9e489",
    ),
    (
        "stellaris",
        "4.6.1",
        ["200", "200", 1, 9],
        "https://raw.githubusercontent.com/U-LF/Stellaris-Overseer/b32b91e88c2ad410d8300e896516d14cfca2fde9/tests/fixtures/early_2200_new_start.sav",
        2088031,
        "0cf92b3cd0d6efa5a0daf056108ea4c6ef78a52fd418a9f0166304c5c321c960",
    ),
    (
        "stellaris",
        "4.6.1",
        ["19202.87476", "10747.23608", 6, 195],
        "https://raw.githubusercontent.com/U-LF/Stellaris-Overseer/010616c8d203ef290852f2deba2078b49e5ac4ba/tests/fixtures/mid_2264_06_07.sav",
        4958775,
        "bac75cd1c19d4bf8737a02880d3a3e2d9d56472ddd588f5afde36e63616327d4",
    ),
    (
        "vic3",
        "1.1.2",
        ["198848.22379", "497210.32445", "1427.68548", 52],
        "https://cdn-dev.pdx.tools/vic3-saves/chile-debug.v3",
        61894494,
        "02f1f20c2f7d79d28c06e3932f97af8748302a5d7775ced5e147b40859d5837f",
    ),
    (
        "vic3",
        "1.3.2",
        ["2845898.11714", "13447949.05857", "-24829.87531", 52],
        "https://raw.githubusercontent.com/myeon9h/PlanRAG/0bf45ff05acbdc999c0d49f76fbe7ece156e6ef6/data/building/raw/raw1836.v3",
        62263827,
        "af6959e579127e1e99a3750811ff8ac94f0c7e35c22c642c8ab35f527aa4d476",
    ),
    (
        "vic3",
        "1.14.4",
        None,
        "https://raw.githubusercontent.com/MinecraftsholudbeModern/save-games/68fa0dc0fdbe92a423790f58ecfb9a019fc3132e/autosave.v3",
        28976114,
        "05cc4b0a4ecc275367f5e105188b799ccb7719f50499e7a9c971ac5718502c41",
    ),
    (
        "hoi4",
        "1.10.3",
        [74, "0.5", "0.15", 129],
        "https://cdn-dev.pdx.tools/hoi4-saves/1.10-normal-text.hoi4",
        18818621,
        "7e26056fb18ff7fc80850458ecf42dfc9d58b6df38ccfe147e24f0e51ed8ce59",
    ),
    (
        "hoi4",
        "1.19.3.0.c01a",
        [11, "0.6", "0.5", None],
        "https://cdn-dev.pdx.tools/hoi4-saves/MAN_1938.hoi4",
        55351305,
        "f5b03aabffc13eb94a30c2ecfdfeb9e2379134982811861ca81e41e6d57dc842",
    ),
]


def fetch(sample, cache):
    _, _, _, url, size, digest = sample
    path = cache / url.rsplit("/", 1)[1]
    if not path.exists():
        request = Request(
            url,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "Marvin-G10/1.0 (+https://github.com/Troyevv/Marvin)",
            },
        )
        with urlopen(request, timeout=50) as reader, path.open("xb") as writer:
            while chunk := reader.read(1024**2):
                if writer.tell() + len(chunk) > size:
                    raise ValueError("fixture too large")
                writer.write(chunk)
    with path.open("rb") as stream:
        if path.stat().st_size != size or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("fixture mismatch " + path.name)
    return path


def drive(profile, access, modules, pipe):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from marvin.ui.panel import RuntimePanel
    from test_gaming_ui import GamingUI

    app = QApplication([])
    case = GamingUI()
    if os.name == "nt":
        case.assertEqual(app.platformName(), "windows")
    panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "1" * 64)
    panel.timer.stop()
    try:
        panel.snapshot["modules"] = modules
        panel.changed.emit()
        panel.sync_grants(blocking=True)
        query, wait, visual, click = case.controls(panel, "marvin")
        panel.window.go("modules", "gaming", 0)
        wait(lambda: visual("gamingCatalog"), "catalogue")
        while True:
            while not pipe.poll():
                QTest.qWait(20)
            request = pipe.recv()
            if request is None:
                return
            action, expected = request
            if action == "allow":
                query("mainLoader.item.switchTab(2)")
                query(f"mainLoader.item.selectGame({json.dumps(expected)})")
                wait(lambda: query("mainLoader.item.game.game_id") == expected, "selected game")
                click("gamingAllowSuggested")
                wait(lambda: query("mainLoader.item.connected"), "access")
                query("mainLoader.item.switchTab(0)")
                pipe.send(query("mainLoader.item.sourceId"))
            elif action == "show":
                wait(lambda: query("mainLoader.item.dataSet.ref?.snapshot_id") == expected, "UI snapshot")
                wait(lambda: visual("gamingMetric-0"), "metric cards")
                QTest.qWait(80)
                for i in range(4):
                    case.assertEqual(
                        visual("gamingMetric-" + str(i)).property("text"),
                        query(f"mainLoader.item.showValue(mainLoader.item.stats.rows[0][{i}])"),
                    )
                pipe.send(json.loads(query("JSON.stringify(mainLoader.item.stats.rows[0])")))
            elif action == "detail":
                query("mainLoader.item.switchTab(1)")
                wait(
                    lambda: visual("gamingView") and query("mainLoader.item.dataSet.views?.length > 0"),
                    "views",
                )
                index = query(f"mainLoader.item.dataSet.views.findIndex(v=>v.id==={json.dumps(expected)})")
                case.assertGreaterEqual(index, 0)
                visual("gamingView").activated.emit(index)
                wait(
                    lambda: query("mainLoader.item.view.view_id") == expected and visual("gamingRow0"),
                    expected,
                )
                QTest.qWait(80)
                click("gamingRow0")
                wait(lambda: query("mainLoader.item.record") == 0, "open record")
                values = json.loads(query("JSON.stringify(mainLoader.item.dataSet.rows[0])"))
                query("mainLoader.item.switchTab(0)")
                wait(lambda: visual("gamingMetric-0"), "back to overview")
                pipe.send(values)
            elif action == "manual":
                wait(lambda: not query("mainLoader.item.activeJob"), "wait for publication")
                click("gamingSourceAction")
                wait(lambda: query("mainLoader.item.notice") == "Изменений файлов нет", "manual check")
                pipe.send(True)
            elif action == "binary":
                wait(
                    lambda: query("mainLoader.item.dataSet.limit_reason") == "binary_tokens", "binary refusal"
                )
                case.assertIn("Бинарный", visual("gamingImportDetail").property("text"))
                pipe.send(query("mainLoader.item.dataSet.ref.snapshot_id"))
    finally:
        panel.close()


class Originals(WireHarness):
    runtime_jobs = True

    async def analysis(self, key, peer, sid, snapshot, ask):
        async def rows(view, fields="", conditions=(), sort=None, limit=20):
            params = dict(
                source_id=sid,
                snapshot_id=snapshot,
                view_id=view,
                limit=limit,
                filters=[dict(field=f, op=op, value=v) for f, op, v in conditions],
            )
            if fields:
                params["columns"] = fields.split()
            if sort:
                params["sort"] = [dict(field=sort[0], direction=sort[1])]
            reply = await peer.call_tool("gaming_query_view", params)
            body = reply.structuredContent
            self.assertFalse(reply.isError, (key, view, body.get("code")))
            self.assertEqual(body["data"]["snapshot_id"], snapshot)
            result = []
            for item in body["data"]["items"]:
                if fields:
                    self.assertEqual([cell["field_id"] for cell in item["cells"]], fields.split())
                result.append([cell["value"] for cell in item["cells"]])
            return result

        detail = dict(
            x4="production",
            eu4="loans",
            eu5="taxes",
            ck3="succession",
            stellaris="colonies",
            vic3="industry",
            hoi4="reinforcements",
        )[key]
        self.assertEqual(await ask("detail", detail), (await rows(detail, limit=1))[0])
        if key == "x4":
            waiting = await rows(
                "production", "station_code module", [("state", "eq", "waitingforresources")], limit=50
            )
            self.assertEqual((len(waiting), len({r[0] for r in waiting})), (30, 5))
            self.assertTrue(await rows("constraints", "ware reason", [("module", "eq", waiting[0][1])]))
            self.assertEqual(
                len(await rows("station_budget", "station_code", [("above_minimum", "lte", -1)])), 2
            )
            failed = await rows("orders", "ship_code order", [("kind", "eq", "failed")], limit=50)
            self.assertEqual((len(failed), sum(r[1] == "MiningRoutine" for r in failed)), (20, 13))
        elif key == "eu4":
            self.assertEqual(await rows("country", "tag"), [["TUR"]])
            self.assertEqual(
                await rows("budget", "income expenses balance"), [["64.86", "122.414", "-57.554"]]
            )
            loans = await rows("loans", "amount expiry", sort=("expiry_order", "asc"), limit=50)
            self.assertEqual(
                (len(loans), sum(Decimal(r[0]) for r in loans), loans[0][1]), (50, 19823, "1505.2.1")
            )
        elif key == "eu5":
            self.assertEqual(
                await rows("taxes", "location control tax potential gap", sort=("gap", "desc"), limit=1),
                [["673", "0.51585", "0.04412", "0.08557", "0.04145"]],
            )
            self.assertEqual(
                await rows("economy", "income expense balance"), [["0.03246", "0.05096", "-0.0185"]]
            )
        elif key == "ck3":
            self.assertEqual(
                await rows("treasury", "gold income expenses balance"),
                [["116", "2.06317", "0.483", "1.58017"]],
            )
            self.assertEqual(
                await rows("succession", "id name house", [("position", "eq", 1)]),
                [["44258", "Brian", "11878"]],
            )
            self.assertIn(["confederate_partition_succession_law"], await rows("laws", "law"))
        elif key == "stellaris":
            ships = await rows(
                "ship_condition", "ship hull armor shield hull_loss", [("fleet", "eq", "3")], limit=50
            )
            self.assertEqual(len(ships), 20)
            self.assertIn(["3", "200", "320", "125", "0"], ships)
            goods = ("resource", "eq", "consumer_goods")
            deficits = await rows(
                "budget",
                "resource income expenses balance",
                [("period", "eq", "last_month"), ("balance", "lte", "0")],
                ("balance", "asc"),
            )
            self.assertIn(["consumer_goods", "107.48708", "156.19038", "-48.7033"], deficits)
            self.assertEqual(
                await rows(
                    "budget_items",
                    "category amount",
                    [goods, ("period", "eq", "last_month"), ("flow", "eq", "expenses")],
                    ("amount", "desc"),
                    1,
                ),
                [["pop_category_specialists", "40.9885"]],
            )
            self.assertEqual(await rows("resources", "amount", [goods]), [["2216.90958"]])
            worst = await rows("colony_resources", "colony profits", [goods], ("profits", "asc"), 1)
            self.assertEqual(worst, [["1526726656", "-102.87675"]])
            colony = await rows("colonies", "planet name stability", [("colony", "eq", worst[0][0])])
            self.assertEqual(colony, [["7", "NAME_Unity", "79.629"]])
            self.assertEqual(
                await rows("holdings", "system name", [("planet", "eq", colony[0][0])]),
                [["101", "NAME_Deneb"]],
            )
            self.assertIn(
                ["engineering", "tech_starbase_4", "3073.92014"],
                await rows("research", "area technology progress"),
            )
        elif key == "vic3":
            self.assertEqual(
                await rows("states", "id capacity usage spare", sort=("spare", "asc"), limit=1),
                [["359", "31.04796", "28", "3.04796"]],
            )
            self.assertEqual(
                await rows("industry", "state type inputs wages", [("id", "eq", "209")]),
                [["364", "building_government_administration", "11258.15112", "8199.18409"]],
            )
            self.assertIn(
                ["input", "14", "316.4"],
                await rows("goods_flows", "flow goods amount", [("building", "eq", "209")]),
            )
        elif key == "hoi4":
            needs = await rows("reinforcements", "division need", [("equipment", "eq", "infantry_equipment")])
            self.assertEqual((len(needs), sum(Decimal(r[1]) for r in needs)), (8, 121))
            self.assertIn(["51:2559", "17"], needs)
            self.assertEqual(
                await rows("divisions", "location organisation", [("id", "eq", "51:2559")]),
                [["12690", "55.71428"]],
            )
            self.assertEqual(
                await rows(
                    "equipment",
                    "variant amount",
                    [("division", "eq", "51:2559"), ("variant", "eq", "70:4922")],
                ),
                [["70:4922", "1"]],
            )
            self.assertEqual(
                await rows("production", "line active requested", [("variant", "eq", "70:4922")]),
                [["56:156", "1", "1"]],
            )
        print("G10 analysis", key, detail, "UI detail + MCP OK", flush=True)

    async def test_originals(self):
        from PySide6.QtCore import QCoreApplication
        from marvin.core import ipc
        from marvin.gaming import discovery
        from marvin.ui.formatting import module_rows

        self.qt = QCoreApplication.instance() or QCoreApplication([])
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        cache = Path(os.environ.get("MARVIN_G10_ORIGINALS", root))
        samples = {}
        # Fetch independent, pinned files in bounded parallelism. Keep the
        # original order for discovery, watcher updates and binary refusals.
        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=3) as pool:
            paths = await asyncio.gather(*(loop.run_in_executor(pool, fetch, case, cache) for case in CASES))
        for case, path in zip(CASES, paths, strict=True):
            samples.setdefault(case[0], []).append((case, path))
        # Optional public X4 reference from #288. Only use a private copy.
        if x4 := os.getenv("MARVIN_G10_X4"):
            with Path(x4).open("rb") as stream:
                self.assertEqual(
                    hashlib.file_digest(stream, "sha256").hexdigest(),
                    "35f6b221dcfab3eb183084064f018cd5759401af617875a36754002df7d1c0cc",
                )
            samples["x4"] = [(("x4", "9.00 · 611726", [245, 14, 7, 222705637]), Path(x4))]
        # Use the actual known folder only on a disposable GitHub runner.
        if os.name == "nt" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted":
            documents = discovery.known_folder("Documents")
            base = documents / "Paradox Interactive"
            base.mkdir()
            self.addCleanup(shutil.rmtree, base)
            if "x4" in samples:
                (documents / "Egosoft").mkdir()
                self.addCleanup(shutil.rmtree, documents / "Egosoft")
        else:
            documents = root / "Documents"
            self.enterContext(patch.object(discovery, "known_folder", return_value=documents))
        folders = {}
        # Independent of the discovery rules under test.
        names = dict(
            eu4="Europa Universalis IV",
            eu5="Europa Universalis V",
            ck3="Crusader Kings III",
            stellaris="Stellaris",
            vic3="Victoria 3",
            hoi4="Hearts of Iron IV",
        )
        for key, group in samples.items():
            first = group[0]
            dest = (
                documents / "Egosoft" / "X4" / "123" / "save"
                if key == "x4"
                else documents / "Paradox Interactive" / names[key] / "save games"
            )
            folders[key] = dest
            campaign = dest / "_-123456789"
            campaign.mkdir(parents=True)
            await asyncio.to_thread(
                shutil.copyfile, first[1], campaign / ("save.xml.gz" if key == "x4" else first[1].name)
            )

        game = self.registry.modules["gaming"]
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "jobs"})
        await asyncio.to_thread(game.discover)
        actions = []

        async def handler(command):
            if command.op != "gaming":
                return {}
            self.assertEqual(command.panel_token, "1" * 64)
            actions.append(command.action)
            return await asyncio.to_thread(game.command, command)

        server = ipc.Server(self.profile, handler)
        server.start()
        self.addAsyncCleanup(server.close)
        modules = module_rows([m.health() for m in self.registry.modules.values()])
        ctx = mp.get_context("spawn")
        pipe, child = ctx.Pipe()
        ui = ctx.Process(target=drive, args=(self.profile, self.access, modules, child))
        ui.start()
        child.close()

        async def ask(action, expected=None):
            pipe.send((action, expected))
            self.assertTrue(await asyncio.to_thread(pipe.poll, 35), action)
            return pipe.recv()

        try:
            async with self.connect() as peer:
                for key, group in samples.items():
                    self.assertIn(str(folders[key]), game.proposals[key])
                    actions.clear()
                    sid = await ask("allow", key)
                    source = game.get(sid)
                    self.assertEqual(source.root, folders[key])
                    for index, (case, path) in enumerate(group):
                        _, version, expected, *_ = case
                        if index:
                            previous = source.latest["snapshot_id"]
                            target = source.root / f"_campaign_{index}"
                            target.mkdir()
                            staging = target / "write.tmp"
                            await asyncio.to_thread(shutil.copyfile, path, staging)
                            staging.replace(target / path.name)
                            if os.name == "nt":
                                self.assertIsNotNone(source.watch)
                            else:
                                source.dirty = True  # Non-Windows development only.
                        async with asyncio.timeout(80):
                            while source.task or (
                                not source.failure
                                and (not source.latest or index and source.latest["snapshot_id"] == previous)
                            ):
                                await asyncio.sleep(0.1)
                        self.assertNotIn("refresh", actions)
                        reply = await peer.call_tool("gaming_get_overview", {"source_id": sid})
                        self.assertFalse(reply.isError, reply.structuredContent.get("code"))
                        data = reply.structuredContent["data"]
                        if expected is None:
                            self.assertEqual(
                                (source.failure, source.detail), ("unsupported_format", "binary_tokens")
                            )
                            self.assertEqual(data["snapshot"]["snapshot_id"], previous)
                            self.assertEqual(await ask("binary"), previous)
                            status = await peer.call_tool("gaming_get_source_status", {"source_id": sid})
                            self.assertEqual(
                                status.structuredContent["data"]["import"]["reason"], "unsupported_format"
                            )
                            self.assertIn("binary_tokens", status.structuredContent["meta"]["limitations"])
                        else:
                            self.assertIsNone(source.failure, (key, source.detail, source.detected))
                            self.assertEqual(data["snapshot"]["game_version"], version)
                            self.assertEqual(
                                [x["value"] for x in data["sections"][0]["rows"][0]["cells"]], expected
                            )
                            self.assertEqual(await ask("show", source.latest["snapshot_id"]), expected)
                            if index or key == "x4":
                                await self.analysis(key, peer, sid, source.latest["snapshot_id"], ask)
                            self.assertTrue(await ask("manual"))
                            self.assertEqual(actions.count("refresh"), 1)
                            actions.clear()
                        print(
                            "G10 original",
                            os.name,
                            key,
                            version,
                            "new" if index else "existing",
                            expected or "binary_tokens, retained",
                            "UI + MCP OK",
                            flush=True,
                        )
        finally:
            if ui.is_alive():
                pipe.send(None)
            await asyncio.to_thread(ui.join, 12)
            if ui.is_alive():
                ui.terminate()
                ui.join()
            pipe.close()
            self.assertEqual(ui.exitcode, 0)


if __name__ == "__main__":
    unittest.main()
