"""Public client, Jobs, Storage, admission and a second profile loaded as data."""

import asyncio
import gzip
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import jsonschema
from test_probe import WireHarness

from marvin.core.ipc import GamingRequest
from marvin.gaming.decoder import decode
from marvin.gaming.discovery import discover, roots
from marvin.gaming.imports import Budget
from marvin.gaming.profiles import load
from marvin.gaming.tools import TOOLS


def crashed_worker(*args):
    os._exit(7)


def memory_worker(*args):
    import time

    allocation = b"x" * (144 * 1024**2)
    time.sleep(8)
    del allocation


def save(money=30, *, version="900", build="611726"):
    return gzip.compress(
        f"""<savegame><info><game id="X4" version="{version}" build="{build}" time="42"/>
    <save date="1794007578"/><player money="{money}"/></info><universe>
    <component owner="player" class="ship_m" code="C" id="1"><fleet name="Fleet 1"/>
    <connections><connection connection="subordinates" id="a"><connected connection="b"/></connection></connections>
    <cargo><ware ware="ore" amount="22"/></cargo><prices><ware ware="ore" amount="78"/></prices></component>
    <component owner="player" class="ship_s" code="B" id="2">
    <connections><connection connection="commander" id="b"><connected connection="a"/></connection></connections>
    </component><component owner="player" class="ship_l" code="A" id="3"><fleet name="Fleet 1"/></component>
    <component owner="player" class="ship_xs" code="DRONE" id="4"/>
    <component owner="enemy" class="station" id="5" code="N"/>
    <component owner="player" class="station" id="6" code="P"><account id="x"/></component>
    </universe><missions><offer name="No"/><mission id="1" name="Test" active="1">
    <objective text="North"/></mission></missions></savegame>""".encode()
    )


def synthetic():
    return dict(
        schema_version=1,
        game_id="synthetic",
        title="Greenhouse",
        version="1",
        app_id=1234,
        binaries=["garden.exe"],
        folder="LocalLow",
        root=["Garden", "Saves"],
        suffix=".garden",
        temporary=["tmp"],
        decoder="xml-v1",
        compression="plain",
        metadata="garden/meta",
        version_path="garden/meta/version",
        versions=["7"],
        records=[
            dict(
                path="garden/beds/bed",
                fields={"crop": "@plant", "yield": "tons"},
                view=dict(
                    view_id="harvest",
                    title="Урожай",
                    fields=[
                        dict(field_id="crop", label="Культура"),
                        dict(
                            field_id="yield",
                            label="Масса",
                            type="decimal",
                            unit="т",
                            filter_ops=["gte", "lte", "eq"],
                        ),
                    ],
                ),
            )
        ],
    )


class DecoderTests(unittest.TestCase):
    def test_migration_and_forward_refusal(self):
        from contextlib import closing
        from marvin.core.storage import Store
        from marvin.gaming.descriptor import SCHEMA

        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve(strict=True)
            with closing(Store(root, "gaming", schemas={"gaming": (SCHEMA[0], SCHEMA[1][:1])})) as old:
                old.run(lambda db: db.execute("INSERT INTO installations VALUES('test','old')"))
            with closing(Store(root, "gaming")) as current:
                self.assertEqual(current.db.execute("SELECT root FROM installations").fetchone()[0], "old")
                self.assertTrue((root / "backups/before-v1/gaming.sqlite").is_file())
                current.db.execute("pragma user_version=999")
            with self.assertRaises(ValueError):
                Store(root, "gaming")

    def test_graph_accounts_and_physical_cargo(self):
        p = load(Path("absent"))[0]["x4"]
        data = decode(io.BytesIO(save()), p, 1)
        self.assertEqual(data["sections"][0]["rows"], [[3, 1, 2, 30]])
        self.assertEqual(data["rows"]["fleets"][0][2:4], (1, 1))
        self.assertEqual([r[1] for r in data["rows"]["fleets"]], ["C", "A"])
        self.assertIsNone(data["rows"]["finances"][1][2])
        self.assertEqual([r[2] for r in data["rows"]["cargo"]], [22])
        self.assertEqual(data["rows"]["missions"], [("Test", "North", True)])
        for body in (
            b"<!DOCTYPE savegame><savegame/>",
            b"<savegame/>",
            gzip.decompress(save()).replace(b"X4", b"X3"),
            gzip.decompress(save()).replace(b"900", b"bad"),
            gzip.decompress(save()).replace(b' version="900"', b""),
            gzip.decompress(save()).replace(b'build="611726"', b'build="bad"'),
            gzip.decompress(save()).replace(b"<player", b"<pilot"),
            gzip.decompress(save()).replace(b"universe", b"other"),
            gzip.decompress(save()).replace(b"<player", b"<player/><player"),
        ):
            with self.assertRaisesRegex(ValueError, "^unsupported_format$"):
                decode(io.BytesIO(gzip.compress(body)), p, 1)
        with self.assertRaises(EOFError):
            decode(io.BytesIO(save()[:-6]), p, 1)
        with self.assertRaisesRegex(ValueError, "resource_limit"):
            decode(io.BytesIO(save()), p, 0)

    def test_station_queues_are_not_stock(self):
        profile = load(Path("absent"))[0]["x4"]
        factory = b"""<component class="production" id="7" macro="refinery">
            <production state="waitingforresources" cycle="4"><queue ware="metals">
            <shortage><ware ware="ore" amount="993441"/></shortage></queue></production></component>"""
        body = gzip.decompress(save()).replace(
            b'<account id="x"/>', b'<account id="x" amount="18" min="23" max="90"/>' + factory
        )
        body = body.replace(b'code="N"/>', b'code="N">' + factory + b"</component>")
        body = body.replace(
            b'<fleet name="Fleet 1"/>', b'<orders><failed order="MiningRoutine" time="21.00"/></orders>', 1
        )
        rows = decode(io.BytesIO(gzip.compress(body)), profile, 1)["rows"]
        self.assertEqual(rows["station_budget"], [("P", 18, 23, 90, -5)])
        self.assertEqual(
            rows["constraints"], [("P", "7", "metals", "waitingforresources", "shortage", "ore")]
        )
        self.assertEqual(
            rows["production"][0][:7], ("P", "7", "refinery", "metals", None, "waitingforresources", 4)
        )
        self.assertEqual(rows["orders"], [("C", "failed", "MiningRoutine", None, "21", None)])
        self.assertEqual([r[2] for r in rows["cargo"]], [22])

    def test_verified_x4_versions(self):
        profile = load(Path("absent"))[0]["x4"]
        previous = decode(io.BytesIO(save(version="800", build="580735")), profile, 1)
        current = decode(io.BytesIO(save()), profile, 1)
        self.assertEqual(previous["version"], "8.00 · 580735")
        self.assertEqual(current["version"], "9.00 · 611726")
        self.assertEqual(previous["rows"], current["rows"])
        self.assertTrue(previous["version_verified"] and current["version_verified"])
        for version in ("700", "801", "1000"):
            other = decode(io.BytesIO(save(version=version)), profile, 1)
            self.assertFalse(other["version_verified"])
            self.assertEqual(other["rows"], current["rows"])
        no_wallet = gzip.decompress(save()).replace(b' money="30"', b"")
        partial = decode(io.BytesIO(gzip.compress(no_wallet)), profile, 1)
        self.assertIsNone(partial["sections"][0]["rows"][0][3])
        self.assertIn(
            "wallet_missing", next(v for v in partial["views"] if v["view_id"] == "finances")["limitations"]
        )

    def test_installations_without_adapter_and_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve(strict=True)
            procs = []
            for n, app, folder in [(0, 392160, "X4"), (1, 111, "Another")]:
                lib = root / str(n) / "steamapps"
                game = lib / "common" / folder
                game.mkdir(parents=True)
                (lib / f"appmanifest_{app}.acf").write_text(
                    f'{{\n"appid" "{app}"\n"installdir" "{folder}"\n"name" "Local  title {app}"\n"StateFlags" "4"\n}}'
                )
                proc = Mock(pid=42 + n)
                name = "launcher.exe" if not n else "play.exe"
                proc.exe.return_value = str(game / name)
                proc.name.return_value = name
                proc.create_time.return_value = 10
                parent = Mock()
                parent.name.return_value = "steam.exe"
                proc.parents.return_value = [parent]
                procs.append(proc)
            profiles = load(root)[0]
            args = profiles, {}, [root / "0", root / "1"], procs
            games, live = discover(*args)
            self.assertEqual(games["steam:111"]["title"], "Local title 111")
            self.assertEqual(games["x4"]["title"], profiles["x4"].title)
            self.assertTrue(games["steam:111"]["running"])
            self.assertFalse(games["x4"]["running"])
            procs[0].name.return_value = "X4.exe"
            procs[0].exe.return_value = str(root / "0" / "steamapps" / "common" / "X4" / "X4.exe")
            self.assertTrue(discover(*args)[0]["x4"]["running"])
            procs[0].exe.return_value = str(root / "X4.exe")
            self.assertFalse(discover(*args)[0]["x4"]["running"])

    def test_manual_games_without_steam_and_trusted_folder_names(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve(strict=True)
            data = synthetic()
            for field in ("app_id", "folder", "root"):
                data.pop(field)
            (root / "manual.json").write_text(json.dumps(data))
            (root / "saved.json").write_text(json.dumps(
                data | dict(game_id="another", folder="SavedGames", root=["Garden"])
            ))
            profiles, errors = load(root)
            self.assertEqual(errors, [])
            self.assertIsNone(profiles["synthetic"].app_id)
            self.assertEqual(roots(profiles["synthetic"]), [])
            (root / "Garden").mkdir()
            with patch("marvin.gaming.discovery.known_folder", return_value=root):
                self.assertEqual(roots(profiles["another"]), [str(root / "Garden")])
            exe = root / "garden.exe"
            exe.touch()
            proc = Mock(pid=81)
            proc.exe.return_value = str(exe)
            proc.name.return_value = exe.name
            proc.create_time.return_value = 10
            proc.parents.return_value = []
            unrelated = Mock()
            unrelated.name.return_value = "editor.exe"
            with patch.dict("sys.modules", {"marvin.steam.activity": None}):
                games, live = discover(profiles, {"synthetic": root}, [], [proc, unrelated])
            unrelated.exe.assert_not_called()
            self.assertTrue(games["synthetic"]["installed"])
            self.assertEqual(live, {("synthetic", 81, 10)})
            self.assertFalse(games["another"]["installed"])

    def test_profile_and_budget_limits(self):
        with tempfile.TemporaryDirectory() as d:
            for change in (
                dict(root=[".."]),
                dict(decoder="python"),
                dict(folder="Unknown"),
                dict(folder=None),
                dict(folder="SavedGames", root=[]),
                dict(memory=500),
                dict(schema_version=2),
                dict(save_depth=4),
            ):
                (Path(d).resolve(strict=True) / "invalid.json").write_text(json.dumps(synthetic() | change))
                self.assertEqual(load(Path(d).resolve(strict=True))[1], ["invalid.json"])
        for key, (lo, hi) in dict(
            compressed=(64, 512), expanded=(256, 3072), memory=(128, 512), timeout=(15, 180)
        ).items():
            for value in (lo, hi):
                Budget(**{key: value})
            for value in (lo - 1, hi + 1, True, lo + 0.5):
                with self.assertRaises(ValueError):
                    Budget(**{key: value})


class GamingWire(WireHarness):
    runtime_jobs = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.g = self.registry.modules["gaming"]
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        p = self.profile / "gaming-profiles"
        p.mkdir()
        (p / "synthetic.json").write_text(json.dumps(synthetic()))
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "jobs"})
        await asyncio.to_thread(self.g.discover)

    async def command(self, action, **args):
        return await asyncio.to_thread(
            self.g.command, GamingRequest(op="gaming", panel_token="1" * 64, action=action, **args)
        )

    async def allow(self, game="x4", name="first"):
        folder = self.root / name
        folder.mkdir()
        result = await self.command("allow", game_id=game, folder=str(folder))
        return self.g.get(result["source_id"])

    async def wait_for(self, test):
        async with asyncio.timeout(15):
            while not test():
                await asyncio.sleep(0.075)

    async def test_x4_existing_grant_reconsiders_rejected_save_without_installation(self):
        with patch("marvin.gaming.discovery.libraries", return_value=[]):
            s = await self.allow()
            other = await self.allow(name="other")
            old = s.profile.model_copy(update={"version": "1.0", "versions": ["900"], "save_depth": 0})
            await self.command("budget", source_id=s.id, budget={"memory": 192})
            await self.registry.change("gaming", False)
            path = s.root / "manual.xml.gz"
            path.write_bytes(save(version="800", build="580735"))
            stamp = s.candidate()[1].model_dump_json()
            self.g.repo.execute(
                "UPDATE sources SET profile=?, rejected=?, failure='unsupported_version' WHERE id=?",
                old.fingerprint, stamp, s.id,
            )
            changed = old.model_copy(update={"suffix": ".other"})
            self.g.repo.execute("UPDATE sources SET profile=? WHERE id=?", changed.fingerprint, other.id)
            await self.registry.change("gaming", True)
            self.access.configure({"gaming_read", "jobs"})
            await asyncio.to_thread(self.g.discover)
            self.assertNotIn(other.id, self.g.sources)
            restored = self.g.get(s.id)
            await self.wait_for(lambda: restored.latest and not restored.task)
            self.assertEqual(restored.counts["decode"], 1)
            self.assertEqual(restored.budget.memory, 192)
            self.assertFalse(restored.remote)
            self.assertEqual(restored.stamp, stamp)
            with patch.object(self.g.repo, "projection", side_effect=AssertionError("full save read on live tab")):
                panel = await self.command("read", game_id="x4", source_id=s.id)
                connection = await self.command("read", game_id="x4", source_id=s.id, tab=2)
            self.assertEqual(connection["ref"], restored.latest)
            self.assertEqual(panel["ref"], restored.latest)
            saved = await self.command("read", game_id="x4", source_id=s.id, tab=1)
            self.assertEqual(saved["ref"], panel["ref"])
            self.assertIn("sections", saved)
            self.assertFalse(panel["game"]["installed"])
            self.assertFalse(panel["game"]["running"])
            self.assertEqual(panel["ref"]["game_version"], "8.00 · 580735")
            async with self.connect() as peer:
                result = await peer.call_tool("gaming_get_overview", {"source_id": s.id})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent["data"]["snapshot"], restored.latest)

    async def test_local_profile_revision_cannot_change_selection_or_reenable_automation(self):
        source = await self.allow("synthetic")
        await self.command("automatic", source_id=source.id, enabled=False)
        await self.registry.change("gaming", False)
        profile = self.profile / "gaming-profiles" / "synthetic.json"
        revised = synthetic() | dict(version="2", versions=["7", "8"])
        profile.write_text(json.dumps(revised))
        profiles, errors = load(profile.parent)
        self.assertFalse(errors)
        restored = self.g.repo.restore(profiles)[source.id]
        self.assertEqual(restored.root, source.root)
        self.assertEqual(restored.profile.version, "2")
        self.assertFalse(restored.automatic)
        self.assertFalse(restored.remote)
        profile.write_text(json.dumps(revised | dict(suffix=".other")))
        self.assertNotIn(source.id, self.g.repo.restore(load(profile.parent)[0]))

    async def test_import_error_codes_from_worker_to_gateway(self):
        source = await self.allow()
        args = {"source_id": source.id}
        path = source.root / "manual.xml.gz"
        corrupt = save()
        async with self.connect() as peer:
            for body, reason, detail, version in (
                (
                    gzip.compress(gzip.decompress(save(version="1000")).replace(b"universe", b"old")),
                    "unsupported_format",
                    None,
                    "10.00 · 611726",
                ),
                (b"not gzip", "unsupported_format", "invalid_gzip", None),
                (gzip.compress(b"<savegame><info></savegame>"), "unsupported_format", "invalid_xml", None),
                (corrupt[:-8] + bytes(8), "unsupported_format", "invalid_gzip", None),
            ):
                path.write_bytes(body)
                await self.command("refresh", **args)
                await self.wait_for(lambda: not source.task)
                self.assertEqual(source.failure, reason)
                panel = await self.command("read", game_id="x4", **args)
                self.assertEqual(panel["detected_version"], version)
                self.assertEqual(panel["limit_reason"], detail)
                restored = self.g.repo.restore(self.g.profiles)[source.id]
                self.assertEqual(
                    (restored.failure, restored.detail, restored.detected), (reason, detail, version)
                )
                self.assertIsNone(source.latest)
                self.assertEqual(self.g.refresh(source, automatic=True)["reason"], reason)
                status = await peer.call_tool("gaming_get_source_status", args)
                self.assertEqual(status.structuredContent["data"]["import"]["reason"], reason)
                result = await peer.call_tool("gaming_get_overview", args)
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["code"], reason)

    async def test_nested_campaigns_and_structural_compatibility(self):
        samples = paradox_saves(newer=True) | {"x4": save(version="801")}
        async with self.connect() as peer:
            for game, data in samples.items():
                with self.subTest(game=game):
                    if game == "eu4":
                        data = data.replace(b"treasury", b"absent")
                    source = await self.allow(game, game)
                    folder = source.root / "_-123456789"
                    folder.mkdir()
                    path = folder / ("2200.01.01" + source.profile.suffix)
                    path.write_bytes(data)
                    (folder / ("auto_tmp" + source.profile.suffix)).write_bytes(b"unfinished")
                    if os.name != "nt":
                        source.dirty = True
                    await self.wait_for(lambda: not source.task and (source.latest or source.rejected))
                    self.assertIsNone(source.failure, (game, source.detail))
                    self.assertTrue(source.changed({folder.name}))
                    self.assertTrue(source.changed(None))
                    self.assertFalse(source.changed({"/".join(["a"] * (1 + source.profile.save_depth))}))
                    reply = await peer.call_tool("gaming_get_overview", dict(source_id=source.id))
                    self.assertFalse(reply.isError)
                    ref = reply.structuredContent["data"]["snapshot"]
                    self.assertIn("version_unverified", ref["limitations"])
                    status = await self.command("read", game_id=game, source_id=source.id)
                    self.assertEqual(status["ref"], ref)
                    if game == "eu4":
                        self.assertIsNone(status["sections"][0]["rows"][0][0])
                        self.assertIn("missing.country.treasury", ref["limitations"])
                        self.assertIn("Казна", status["missing_fields"])
                    if game == "stellaris":
                        self.assertEqual(ref["game_version"], "4.6.2")
                    self.assertEqual(
                        (await self.command("refresh", source_id=source.id))["disposition"], "unchanged"
                    )
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(source.counts["decode"], 1)

    async def test_stellaris_automatic_history_and_no_bridge(self):
        source = None
        root = self.root / "stellaris" / "example"
        root.mkdir(parents=True)
        target = root / "autosave.sav"
        registry = self.g.connections
        registry.stellaris.connect = Mock(side_effect=ValueError("unsupported_version"))
        live = await self.command("connect", adapter="stellaris_live")
        await self.wait_for(lambda: registry.health.get(live["source_id"]) == "incompatible")
        for date, expected in (("2210.01.01", 1), ("2211.01.01", 2), ("2209.01.01", 1)):
            meta = f'version="Corona Borealis v4.6.2" date="{date}" '
            state = meta + """
            player={{country=0}} galaxy={name=alpha}
            country={0={name={key=Test} owned_planets={7}
                modules={standard_economy_module={resources={food=11}}}
                budget={last_month={expenses={jobs={food=2} army={food=3} jobs={food=2}} balance={jobs={food=-2}}}}
                traditions={discovery} active_policies={{policy=war selected=liberation}}
                relations_manager={relation={owner=0 country=1 contact=yes}
                                   relation={owner=0 country=2 communications=yes trust=9}}}
                1={name={key=Hidden}} 2={name={key=Neighbour}}}
            war={1={start_date="2205.03.01" attackers={{country=0}} defenders={{country=2}}}
                 2={attackers={{country=2}} defenders={{country=1}}}}
            """
            previous = source.latest if source else None
            target.write_bytes(archive(meta=meta, gamestate=state))
            if source is None:
                result = await self.command("allow", game_id="stellaris", folder=str(root.parent))
                source = self.g.get(result["source_id"])
            else:
                await self.command("refresh", source_id=source.id)
            await self.wait_for(lambda: source.latest and source.latest != previous and not source.task)
            _, info, guard = self.g.assistant_context("stellaris.exe", 55)
            self.assertEqual(info["source_type"], "save")
            guard()
            _, projection = self.g.repo.projection(source.id, info["snapshot_id"])
            rows = projection["rows"]
            self.assertEqual(len(rows["chronicle"]), expected)
            self.assertEqual(rows["chronicle"][-1][0], date)
            self.assertEqual(rows["deficits"], [["food", "-2", "11", 5, "jobs", "4"]])
            self.assertEqual(rows["contacts"][0][1], "Neighbour")
            self.assertNotIn("Hidden", str(rows))
            self.assertEqual([r[3] for r in rows["wars"]], ["0", "2"])
            self.assertEqual(rows["policies"], [["war", "liberation"]])
            self.assertEqual(rows["traditions"], [["traditions", "discovery"]])

    async def test_campaign_boundary_and_existing_grant(self):
        source = await self.allow("stellaris")
        await self.registry.change("gaming", False)
        legacy = source.profile.model_copy(update={"save_depth": 0, "versions": ["4.0.1"]})
        self.g.repo.execute("UPDATE sources SET profile=? WHERE id=?", legacy.binding, source.id)
        source = self.g.repo.restore(self.g.profiles)[source.id]
        path = source.root / "campaign" / "branch" / "too-deep"
        path.mkdir(parents=True)
        (path / "latest.sav").write_bytes(b"excluded")
        self.assertIsNone(source.candidate())
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "save.sav").write_bytes(b"outside")
        if os.name != "nt":
            (source.root / "link").symlink_to(outside, target_is_directory=True)
            self.assertIsNone(source.candidate())
        os.link(outside / "save.sav", path.parent / "hard.sav")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            source.candidate()

    async def test_assistant_published_stock_and_ambiguity(self):
        source = await self.allow()
        (source.root / "save_001.xml.gz").write_bytes(save())
        await self.command("refresh", source_id=source.id)
        await self.wait_for(lambda: source.latest and not source.task)
        _, facts, guard = self.g.assistant_context("x4.exe", 1)
        self.assertIn("cargo", facts["views"])
        self.assertNotIn("ore", json.dumps(facts))
        self.assertIn("gaming_query_view", facts["tools"])
        self.assertEqual(source.latest["snapshot_id"], facts["snapshot_id"])
        self.assertNotIn(str(source.root), facts)
        await self.allow(name="second")
        self.assertIsNone(self.g.assistant_context("x4.exe", 1))
        self.access.configure(set())
        with self.assertRaises(ValueError):
            guard()

    async def test_real_gateway_catalogue_pages_and_revocation(self):
        s = await self.allow()
        args = dict(source_id=s.id)
        path = s.root / "save_001.xml.gz"
        path.write_bytes(save())
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.latest and not s.task)
        async with self.connect() as peer:
            tools = {t.name: t for t in (await peer.list_tools()).tools if t.name.startswith("gaming_")}
            self.assertEqual(set(tools), set(TOOLS))
            path_schema = Path(__file__).resolve().parents[1] / "docs/integration/Marvin-Gaming/tools-v1.json"
            published = json.loads(path_schema.read_text(encoding="utf-8"))
            self.assertEqual(set(tools), set(published))
            for name, tool in tools.items():
                entry = published[name]
                self.assertEqual(entry["inputSchema"], tool.inputSchema)
                self.assertEqual(entry["outputSchema"], tool.outputSchema)
                jsonschema.validate(entry["example"], tool.inputSchema)
                TOOLS[name][0].model_validate(entry["example"])

            async def call(name, params, error=None):
                tool = "gaming_" + name
                if not error:
                    jsonschema.validate(params, tools[tool].inputSchema)
                result = await peer.call_tool(tool, params)
                body = result.structuredContent
                self.assertNotIn(str(s.root), str(body))
                if error:
                    self.assertTrue(result.isError, body)
                    self.assertEqual(body["code"], error)
                    return
                self.assertFalse(result.isError, body)
                jsonschema.validate(body, tools[tool].outputSchema)
                return body["data"]

            await call("list_games", {})
            await call("list_games", {"limit": True}, "invalid_argument")
            await call("get_source_status", args)
            old = (await call("get_overview", args))["snapshot"]
            self.assertEqual(old["game_elapsed_seconds"], 42)
            self.assertEqual(
                {v["view_id"] for v in (await call("list_views", args))["views"]},
                {
                    "fleets",
                    "ships",
                    "stations",
                    "finances",
                    "cargo",
                    "missions",
                    "station_budget",
                    "production",
                    "constraints",
                    "trade",
                    "orders",
                },
            )
            query = dict(**args, view_id="ships", limit=1, sort=[dict(field="ship_code", direction="asc")])
            page = await call("query_view", query)
            self.assertEqual(page["items"][0]["cells"][1]["value"], "A")
            refresh = dict(**args, idempotency_key="test")
            await call("request_refresh", refresh, "permission_denied")
            await self.command("remote", enabled=True, **args)
            self.assertEqual((await call("request_refresh", refresh))["disposition"], "unchanged")
            await call("request_refresh", dict(**refresh, budget={}), "invalid_argument")
            path.write_bytes(save(400))
            await call("request_refresh", dict(**args, idempotency_key="next"))
            await self.wait_for(lambda: s.latest["snapshot_id"] != old["snapshot_id"])
            second = dict(**query, cursor=page["next_cursor"])
            self.assertEqual((await call("query_view", second))["snapshot_id"], old["snapshot_id"])
            self.assertNotEqual((await call("query_view", query))["snapshot_id"], old["snapshot_id"])
            await call("query_view", second | {"limit": 2}, "cursor_expired")
            await call("query_view", query | {"columns": ["no"]}, "invalid_argument")
            self.assertEqual((await call("request_refresh", refresh))["disposition"], "unchanged")
            await self.command("revoke", **args)
            await call("query_view", second, "permission_denied")

    async def test_second_profile_same_core_multiple_scopes(self):
        from marvin.gaming.read import read

        self.assertEqual(self.g.errors, [])
        self.assertIn("synthetic", self.g.profiles)
        a = await self.allow("synthetic")
        b = await self.allow("synthetic", "other")
        (a.root / "file.garden").write_text(
            "<garden><meta><version>7</version></meta><beds>"
            '<bed plant="corn"><tons>10.1</tons></bed><bed plant="rye"><tons>2</tons></bed></beds></garden>'
        )
        await self.command("refresh", source_id=a.id)
        await self.wait_for(lambda: a.latest)
        query, output, _ = TOOLS["gaming_query_view"]
        result = read(
            self.g,
            "gaming_query_view",
            query(source_id=a.id, view_id="harvest", filters=[dict(field="yield", op="gte", value="3")]),
            output,
            delivery=False,
        )
        self.assertEqual([r.cells[0].value for r in result.data.items], ["corn"])
        panel = await self.command("read", game_id="synthetic", source_id=a.id, tab=1, view_id="harvest")
        self.assertEqual(panel["view"]["title"], "Урожай")
        self.assertEqual(panel["rows"][0], ["corn", "10.1"])
        async with self.connect() as peer:
            response = await peer.call_tool(
                "gaming_query_view", dict(source_id=a.id, view_id="harvest", limit=1)
            )
            self.assertFalse(response.isError)
            self.assertEqual(response.structuredContent["data"]["items"][0]["cells"][0]["value"], "corn")
        self.assertIsNone(b.latest)
        self.assertEqual(len((await self.command("read", game_id="synthetic"))["sources"]), 2)
        with self.assertRaises(ValueError):
            self.g.repo.projection(b.id, a.latest["snapshot_id"])

    async def test_partial_write_replacement_dedup_and_restart(self):
        s = await self.allow()
        path = s.root / "auto.xml.gz"
        tmp = s.root / "auto.xml.gz.tmp"
        tmp.write_bytes(save())
        self.assertIsNone(s.candidate())
        path.write_bytes(save()[:26])
        await self.command("refresh", source_id=s.id)
        await self.wait_for(lambda: s.failure == "incomplete" and not s.task)
        self.assertIsNone(s.latest)
        tmp.replace(path)
        if os.name != "nt":
            s.dirty = True
        await self.wait_for(lambda: s.latest and not s.task)
        old = s.latest
        (s.root / "other.xml.gz").write_bytes(path.read_bytes())
        await asyncio.gather(*(self.command("refresh", source_id=s.id) for _ in range(5)))
        await self.wait_for(lambda: not s.task)
        self.assertEqual(s.counts["decode"], 2)
        self.assertEqual(s.counts["publish"], 1)
        await self.command("budget", source_id=s.id, budget={"memory": 128})
        await self.registry.change("gaming", False)
        await self.registry.change("gaming", True)
        self.access.configure({"gaming_read"})
        restored = self.g.get(s.id)
        self.assertEqual(restored.budget.memory, 128)
        self.assertEqual(restored.latest, old)
        self.assertEqual((await self.command("refresh", source_id=s.id))["disposition"], "unchanged")
        self.assertFalse(restored.counts)

    async def test_latest_slot_wins_after_concurrent_refresh(self):
        import threading
        from marvin.gaming.module import run_decoder

        s = await self.allow()
        args = dict(source_id=s.id)
        await self.command("remote", enabled=True, **args)
        path = s.root / "save_001.xml.gz"
        entered, release = threading.Event(), threading.Event()

        def hold(*values):
            entered.set()
            assert release.wait(10)
            return run_decoder(*values)

        with patch("marvin.gaming.module.run_decoder", hold):
            path.write_bytes(save(1))
            try:
                await asyncio.gather(
                    self.command("refresh", **args), asyncio.to_thread(self.g.refresh, s, "next")
                )
                await self.wait_for(entered.is_set)
                self.assertEqual(
                    (await asyncio.to_thread(self.g.refresh, s, "after"))["disposition"], "already_running"
                )
                path.write_bytes(save(2))
                path.write_bytes(save(3))
                self.assertIsNone(s.latest)
            finally:
                release.set()
            await self.wait_for(lambda: s.latest and not s.task)
        self.assertEqual(s.counts["publish"], 1)
        self.assertEqual(
            self.g.repo.projection(s.id, s.latest["snapshot_id"])[1]["sections"][0]["rows"][0][-1], 3
        )

    async def test_cancel_revoke_resources_and_retry(self):
        import threading
        import time

        s = await self.allow()
        args = dict(source_id=s.id)
        path = s.root / "manual.xml.gz"
        path.write_bytes(save())
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.latest and not s.task)
        first = s.latest
        await self.command("automatic", enabled=False, **args)
        path.write_bytes(save(501))
        entered = threading.Event()

        def blocked(source, path, check):
            entered.set()
            while True:
                check()
                time.sleep(0.01)

        with patch("marvin.gaming.module.run_decoder", blocked):
            await self.command("refresh", **args)
            await self.wait_for(entered.is_set)
            self.assertEqual((await self.command("read", game_id="x4", **args))["import_stage"], "decoding")
            active = s.active
            await self.command("budget", **args, budget={"memory": 128})
            self.assertEqual(s.active, active)
            started = time.monotonic()
            await self.command("cancel", **args)
            await self.wait_for(lambda: not s.task)
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(s.latest, first)
            self.assertFalse(list(self.profile.glob("gaming-stage-*")))
        with patch("marvin.gaming.module.run_decoder", side_effect=ValueError("resource_limit")):
            await self.command("refresh", **args)
            await self.wait_for(lambda: not s.task)
            self.assertEqual(s.failure, "resource_limit")
            self.assertEqual((await self.command("refresh", **args))["disposition"], "deferred")
            self.assertEqual(s.latest, first)
        await self.command("budget", **args, budget={})
        self.assertEqual((await self.command("refresh", **args))["disposition"], "queued")
        await self.wait_for(lambda: not s.task)
        self.assertNotEqual(s.latest, first)
        path.write_bytes(save(502))
        entered.clear()
        with patch("marvin.gaming.module.run_decoder", blocked):
            await self.command("remote", enabled=True, **args)
            await asyncio.to_thread(self.g.refresh, s, "revoke")
            await self.wait_for(entered.is_set)
            task = s.task
            await self.command("revoke", **args)
            await self.wait_for(lambda: self.jobs.get(task)["state"] not in ("queued", "running"))
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.jobs.get(task, remote=True)
            self.assertFalse(self.g.repo.execute("SELECT id FROM snapshots WHERE source=?", s.id))

    async def test_worker_crash_memory_limit_and_cleanup(self):
        s = await self.allow()
        args = dict(source_id=s.id)
        await self.command("automatic", enabled=False, **args)
        path = s.root / "manual.xml.gz"
        path.write_bytes(save())
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.latest and not s.task)
        first = s.latest
        await self.command("budget", **args, budget={"memory": 128})
        for i, (worker, expected) in enumerate(
            ((crashed_worker, "source_unavailable"), (memory_worker, "resource_limit"))
        ):
            path.write_bytes(save(200 + i))
            with patch("marvin.gaming.imports.worker", worker):
                await self.command("refresh", **args)
                await self.wait_for(lambda: not s.task)
            self.assertEqual(s.failure, expected)
            self.assertEqual(first, s.latest)
            self.assertFalse(list(self.profile.glob("gaming-stage-*")))
        self.assertEqual(s.detail, "memory")
        await self.command("budget", **args, budget={})
        await self.command("refresh", **args)
        await self.wait_for(lambda: not s.task)
        self.assertNotEqual(first, s.latest)

    async def test_restore_cannot_reinstate_access(self):
        s = await self.allow()
        second = await self.allow(name="second")
        await self.command("remote", source_id=s.id, enabled=True)
        (s.root / "manual.xml.gz").write_bytes(save())
        await self.command("refresh", source_id=s.id)
        await self.wait_for(lambda: s.latest and not s.task)
        archive = self.root / "backup.sqlite"
        self.g.store.backup(archive)
        await self.command("revoke", source_id=second.id)
        await self.registry.change("gaming", False)
        self.g.store.restore(archive)
        restored = self.g.repo.restore(self.g.profiles)
        self.assertEqual(list(restored), [s.id])
        self.assertEqual(restored[s.id].latest, s.latest)
        self.assertFalse(restored[s.id].automatic)
        self.assertFalse(restored[s.id].remote)

    async def test_scope_identity_and_corrupt_budget(self):
        s = await self.allow()
        other = self.root / "outside"
        other.write_bytes(save())
        path = s.root / "manual.xml.gz"
        os.link(other, path)
        with self.assertRaises(ValueError):
            s.candidate()
        path.unlink()
        await self.registry.change("gaming", False)
        self.g.repo.execute("UPDATE sources SET budget='broken' WHERE id=?", s.id)
        self.assertEqual(self.g.repo.restore(self.g.profiles)[s.id].budget, Budget())
        self.g.repo.execute("UPDATE sources SET backup='broken' WHERE id=?", s.id)
        self.assertIsNone(self.g.repo.restore(self.g.profiles)[s.id].budget)
        s.root.rename(self.root / "old")
        s.root.mkdir()
        (s.root / "manual.xml.gz").write_bytes(save())
        with self.assertRaises(ValueError):
            self.g.repo.restore(self.g.profiles)[s.id].candidate()

    async def test_paradox_cancel_and_binary_refusal_keep_last_snapshot(self):
        s = await self.allow("eu4")
        args = dict(source_id=s.id)
        path = s.root / "sample.eu4"
        data = paradox_saves()["eu4"]
        path.write_bytes(data)
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.latest and not s.task)
        ref = s.latest
        path.write_bytes(b"EU4bin\xff\xff")
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.failure and not s.task)
        self.assertEqual((s.failure, s.detail), ("unsupported_format", "binary_tokens"))
        path.write_bytes(data + b" unseen={" + b"1 " * 4000000 + b"}")
        await self.command("refresh", **args)
        await self.wait_for(lambda: s.stage == "decoding")
        await self.command("cancel", **args)
        await self.wait_for(lambda: not s.task)
        self.assertEqual(s.latest, ref)
        self.assertEqual(s.counts["publish"], 1)
        self.assertFalse(list(self.g.repo.directory.glob("gaming-stage-*")))

    async def test_paradox_gateway_and_panel(self):
        from gaming_measurements import exercise_g10

        folder = os.getenv("MARVIN_G10_CORPUS")
        await exercise_g10(self, Path(folder) if folder else None)

    @unittest.skipUnless(
        os.name == "nt" and os.getenv("MARVIN_TEST_LIVE_DOWNLOAD"), "Windows online measurements"
    )
    async def test_paradox_windows_budgets(self):
        from gaming_measurements import exercise_g10, fetch_g10

        await asyncio.to_thread(fetch_g10, self.root)
        await exercise_g10(self, self.root, heavy_only=True)


def archive(**members):
    import zipfile

    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as output:
        for name, value in members.items():
            output.writestr(name, value)
    return stream.getvalue()


def sav(meta, state, *, zipped=False):
    data = meta.encode()
    header = f"SAV01{2 if zipped else 0:02x}00000000{len(data):08x}\n".encode()
    return header + data + (archive(gamestate=data + state.encode()) if zipped else state.encode())


def paradox_saves(*, newer=False):
    stellar = 'version="Corona Borealis v4.6.1" date="2264.06.07" '
    if newer:
        stellar = stellar.replace("4.6.1", "4.6.2")
    samples = {
        "eu4": (
            b'EU4txt\ndate=1528.7.1 player="ITA" savegame_version={ first=1 second=29 third=6 forth=0 } '
            b"campaign_id=alpha provinces={-1={name=Rome owner=ITA base_tax=4 base_production=4 base_manpower=3}} "
            b"countries={ ITA={ treasury=1202.387 manpower=19.491 stability=1 "
            b"ledger={lastmonthincome=50.419 lastmonthexpense=23.281} "
            b"army={id={type=54 id=11} name=A location=1 regiment={} regiment={}} "
            b"army={id={type=54 id=12} name=B location=1 regiment={}} "
            b"navy={id={type=54 id=13} name=C location=5 ship={}} } } "
            b'active_war={ name="war one" original_attacker=ZIM original_defender=ZAN '
            b'history={ "1528.6.1"={add_attacker=ZIM} } }'
        ),
        "eu5": sav(
            'metadata={date=1337.4.1 version="1.0.0" playthrough_id=alpha} ',
            "countries={tags={7=FRA} database={7={definition=FRA currency_data={gold=1337.98997 stability=1}}}} "
            "locations={locations={764={owner=7 market=8 rank=town raw_material=wheat development=28 "
            "population={pops={1825}}}}} population={database={1825={type=nobles size=0.19134}}} "
            "market_manager={database={8={center=1 food=2 capacity=3 population=4}}} "
            "war_manager={database={0={original_attacker=7 original_defenders={8 9} "
            "war_name={name=WAR} start_date=1336.1.1}}} played_country={country=7}",
        ),
        "ck3": sav(
            'meta_data={meta_date=867.1.1 version="1.0.2" meta_player_name=Ivar meta_title_name=Isles} '.replace(
                "1.0.2", "1.0.3" if newer else "1.0.2"
            ),
            "date=867.1.1 living={6437={first_name=Ivar birth=820.2.7}} "
            "landed_titles={landed_titles={370={key=d_western_isles holder=6437}}} "
            "wars={active_wars={0={name=test start_date=867.1.1 casus_belli={attacker=6437 defender=22}}}} "
            "played_character={character=6437} currently_played_characters={6437}",
            zipped=True,
        ),
        "stellaris": archive(
            meta=stellar,
            gamestate=stellar
            + "player={{country=0}} galaxy={name=alpha} country={0={name={key=Test} owned_planets={7} "
            "fleets_manager={owned_fleets={{fleet=1}}} modules={standard_economy_module={resources={energy=19202.87476}}}}} "
            "galactic_object={101={name={key=Deneb} planet=1 planet=7}} fleet={1={ships={1 2} ship_class=base}}",
        ),
        "vic3": sav(
            'meta_data={version="1.7.1" name="Great Qing" game_date=1836.1.1} ',
            "date=1836.1.1 playthrough_id=alpha country_manager={database={155={definition=CHI market=51 "
            "budget={money=1 credit=2 balance_trend={current=-1} current_price_report={goods={7=16.26590}}}}}} "
            "market_manager={database={51={owner=155}}} player_manager={database={0={country=155}}}",
        ),
        "hoi4": (
            b'HOI4txt\r\nplayer=FRA date=1936.1.1.12 version="Collie v1.10.3 (aa89)" game_unique_id=alpha '
            b"countries={FRA={capital=16 units={division={id={id=621 type=51} id={id=621 type=51} "
            b"location=11502 organisation=50.909 strength=227.200}}} "
            b"ITA={diplomacy={active_relations={ETH={war_relation={first=ITA second=ETH start_date=1936.1.1.12}}}}}}"
        ),
    }

    if newer:
        for key, before, after in [
            ("eu4", b"third=6", b"third=7"),
            ("eu5", b"1.0.0", b"1.0.1"),
            ("vic3", b"1.7.1", b"1.7.2"),
            ("hoi4", b"1.10.3", b"1.10.4"),
        ]:
            samples[key] = samples[key].replace(before, after)
    return samples


class ParadoxTests(unittest.TestCase):
    def setUp(self):
        self.profiles = load(Path("absent"))[0]

    def project(self, game, data, **kwargs):
        from marvin.gaming.paradox import decode as read_save

        return read_save(io.BytesIO(data), self.profiles[game], 1, **kwargs)

    def test_six_profiles_and_domains(self):
        expected = {
            "eu4": ("armies", ("54:11", "A", "1", 2)),
            "eu5": ("population", ("1825", "764", "nobles", "0.19134")),
            "ck3": ("titles", ("370", "d_western_isles", "6437")),
            "stellaris": ("holdings", ("7", "101", "Deneb")),
            "vic3": ("prices", ("7", "16.2659", "51", "CHI")),
            "hoi4": ("divisions", ("51:621", "11502", None, "50.909", "227.2")),
        }
        for game, data in paradox_saves().items():
            with self.subTest(game=game):
                rows = self.project(game, data)["rows"]
                view, first = expected[game]
                self.assertEqual(rows[view][0], first)
                self.assertEqual(rows["campaign"][0][0], game)
                self.assertNotIn("alpha", repr(rows))
        self.assertEqual(
            [r[3] for r in self.project("eu5", paradox_saves()["eu5"])["rows"]["wars"]], ["8", "9"]
        )

    def test_colony_identity_and_resource_flows(self):
        meta = 'version="Corona Borealis v4.6.1" date="2264.06.07" '
        state = (
            meta
            + """
            player={{country=0}} galaxy={name=alpha}
            fleet={5={ships={40 41}}} ships={40={fleet=5 hitpoints=95 max_hitpoints=100} 41={fleet=7 hitpoints=88}}
            country={0={name={key=Test} owned_planets={7 8} fleets_manager={owned_fleets={{fleet=5}}}
                budget={last_month={income={jobs={food=1.1} trade={food=0.2}}
                    expenses={ships={food=1.5}} balance={jobs={food=1.1} trade={food=0.2} ships={food=-1.5}}}}}
                1={budget={last_month={income={trade={food=99}}}}}}
            colony={7={stability=80 profits={food=-0.2}} 8={stability=55}}
            planets={planet={7={owner=1} 9={colony=7 owner=0 name={key=Home}} 10={colony=8 owner=1}}}
            galactic_object={101={name={key=HomeSystem} planet=9} 201={planet=7 planet=10}}
        """
        )
        data = self.project("stellaris", archive(meta=meta, gamestate=state))
        rows = data["rows"]
        self.assertEqual(
            rows["ship_condition"], [("5", "40", None, "95", "100", None, None, None, None, "5")]
        )
        self.assertEqual(rows["budget"], [("last_month", "food", "1.3", "1.5", "-0.2")])
        self.assertEqual(rows["holdings"], [("9", "101", "HomeSystem"), (None, None, None)])
        self.assertEqual(rows["colonies"][0][:3], ("7", "9", "Home"))
        self.assertEqual(rows["colony_resources"], [("7", "food", None, None, "-0.2")])
        self.assertIn(
            "unresolved_colony", next(v for v in data["views"] if v["view_id"] == "holdings")["limitations"]
        )

    def test_missing_values_do_not_win_top_queries(self):
        from marvin.gaming.models import Query
        from marvin.gaming.paradox.stellaris import Stellaris
        from marvin.gaming.read import filtered

        view = next(v for v in Stellaris.views if v.view_id == "budget")
        values = [("last_month", "a", None, None, b) for b in (None, "12", "2", "-1")]
        for direction, order in [("asc", [3, 2, 1, 0]), ("desc", [1, 2, 3, 0])]:
            query = Query(
                source_id="source", view_id="budget", sort=[dict(field="balance", direction=direction)]
            )
            self.assertEqual([i for i, _ in filtered(view, values, query)[1]], order)

    def test_extended_envelope_and_vacant_slots(self):
        header, body = paradox_saves()["eu5"].split(b"\n", 1)
        body = body.replace(b"database={1825=", b"database={1=none 1825=")
        for revision in (b"02", b"03"):
            data = b"SAV" + revision + header[5:] + b"00000000\r\n" + body
            rows = self.project("eu5", data)["rows"]
            self.assertEqual(rows["world"], [(1, 1, 1)])
            self.assertEqual(rows["population"][0][0], "1825")
            with self.assertRaisesRegex(ValueError, "missing_fields"):
                self.project("eu5", data.replace(b"1=none", b"1=unknown"))
            with self.assertRaisesRegex(ValueError, "unsupported_version"):
                self.project("eu5", data.replace(b"00000000\r", b"00000001\r"))

    def test_refusals(self):
        eu4 = paradox_saves()["eu4"]
        for game, data in (
            ("eu4", b"EU4bin\xff\xff"),
            ("hoi4", b"HOI4bin\x00"),
            ("ck3", b"SAV01030000000000000002\n\xc3\x29"),
            ("eu5", b"SAV0303000000000000000200000000\n\xff\xff"),
            ("vic3", b"SAV01050000000000000000\n"),
        ):
            with self.assertRaisesRegex(ValueError, "binary_tokens"):
                self.project(game, data)
        for data, reason in (
            (eu4.replace(b"player=", b"unknown="), "missing_fields"),
            (eu4.replace(b"19.491", b"NaN"), "unsupported_format"),
            (eu4.replace(b"first=1", b"first=1 first=2"), "unsupported_format"),
            (eu4 + b"x={" * 129 + b"}" * 129, "resource_limit"),
            (eu4 + b"x=1" * 400000, "resource_limit:expanded"),
            (archive(meta=eu4, gamestate=b"0" * 1100000), "resource_limit:expanded"),
            (archive(meta=eu4, gamestate=eu4, **{"../ai": ""}), "invalid_zip"),
            (archive(meta=eu4, gamestate=eu4)[:-5], "invalid_zip"),
        ):
            with self.assertRaisesRegex(ValueError, reason):
                self.project("eu4", data)
        detected = []
        with self.assertRaisesRegex(ValueError, "unsupported_version"):
            self.project("eu5", paradox_saves()["eu5"].replace(b"SAV01", b"SAV99"))
        newer = self.project("eu4", eu4.replace(b"second=29", b"second=60"), detected=detected.append)
        self.assertFalse(newer["version_verified"])
        self.assertEqual(detected, ["1.60.6.0"])
        with self.assertRaises(EOFError):
            self.project("eu4", eu4[:-1])
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.project("eu4", eu4, progress=Mock(side_effect=ValueError("cancelled")))

    def test_container_integrity_and_incomplete_identity(self):
        data = paradox_saves()
        header, state = data["eu4"].split(b"countries=", 1)
        body = b"EU4txt\ncountries=" + state
        bundle = archive(meta=header, gamestate=body, ai=b"EU4txt\nai={}")
        self.assertEqual(self.project("eu4", bundle)["rows"]["country"][0][1], "1202.387")
        bad = bytearray(bundle)
        bad[bad.index(b"gamestate") + len(b"gamestate") + 5] ^= 0x40
        with self.assertRaises((ValueError, EOFError)):
            self.project("eu4", bad)
        missing = self.project("eu4", data["eu4"].replace(b"campaign_id=", b"missing="))
        self.assertIsNone(missing["rows"]["campaign"][0][-1])
        self.assertIn("campaign_id_missing", missing["views"][-1]["limitations"])
        with self.assertRaisesRegex(ValueError, "missing_fields"):
            self.project("hoi4", data["hoi4"].replace(b"id=621", b"id=211", 1))
        no_id = self.project("hoi4", data["hoi4"].replace(b"id=621", b"legacy=621"))
        self.assertIsNone(no_id["rows"]["divisions"][0][0])
        self.assertIn("missing.divisions.id", no_id["views"][1]["limitations"])
        with self.assertRaisesRegex(ValueError, "missing_fields"):
            self.project("eu4", header + b"countries={ITA={future_field=1}}")
        missing = self.project("vic3", data["vic3"].replace(b"goods=", b"other="))
        self.assertFalse(missing["rows"]["prices"])
        self.assertIsNone(missing["sections"][0]["rows"][0][-1])
        self.assertIn("missing.metrics.goods", missing["views"][0]["limitations"])
        with self.assertRaisesRegex(ValueError, "missing_fields"):
            self.project("eu5", data["eu5"].replace(b"played_country=", b"unused="))
        with self.assertRaisesRegex(ValueError, "missing_fields"):
            self.project("stellaris", archive(meta="date=2210.1.1", gamestate="country={}"))
        with self.assertRaisesRegex(ValueError, "missing_fields"):
            self.project(
                "ck3", sav("meta_data={meta_date=867.1.1 version=1.0.2}", "date=867.1.1", zipped=True)
            )

    def test_stream_boundaries_and_launcher(self):
        from marvin.gaming.paradox.text import tokens

        data = b'# comment\nx={word="a\\"{b}" duplicate=0 duplicate=1}'
        reference = [
            b"x",
            b"=",
            b"{",
            b"word",
            b"=",
            b'"a\\"{b}"',
            b"duplicate",
            b"=",
            b"0",
            b"duplicate",
            b"=",
            b"1",
            b"}",
        ]
        for i in range(len(data)):
            self.assertEqual(list(tokens([data[:i], data[i:]])), reference)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "dowser.exe").touch()
            profile = self.profiles["eu5"]
            self.assertFalse(profile.has_binary(root))
            exe = root / "binaries" / "eu5.exe"
            exe.parent.mkdir()
            exe.touch()
            proc = Mock(pid=91)
            proc.create_time.return_value = 10
            for binary, live in ((root / "dowser.exe", False), (exe, True)):
                proc.exe.return_value = str(binary)
                proc.name.return_value = binary.name
                games, _ = discover(self.profiles, {"eu5": root}, [], [proc])
                self.assertTrue(games["eu5"]["installed"])
                self.assertEqual(games["eu5"]["running"], live)
