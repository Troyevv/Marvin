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

    def test_verified_x4_versions(self):
        profile = load(Path("absent"))[0]["x4"]
        previous = decode(io.BytesIO(save(version="800", build="580735")), profile, 1)
        current = decode(io.BytesIO(save()), profile, 1)
        self.assertEqual(previous["version"], "8.00 · 580735")
        self.assertEqual(current["version"], "9.00 · 611726")
        self.assertEqual(previous["rows"], current["rows"])
        for version in ("700", "801", "1000"):
            with self.assertRaisesRegex(ValueError, "^unsupported_version$"):
                decode(io.BytesIO(save(version=version)), profile, 1)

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
            old = s.profile.model_copy(update={"version": "1.0", "versions": ["900"]})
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
            panel = await self.command("read", game_id="x4", source_id=s.id)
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
                (save(version="1000"), "unsupported_version", None, "10.00 · 611726"),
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
                self.assertEqual((restored.failure, restored.detail, restored.detected), (reason, detail, version))
                self.assertIsNone(source.latest)
                self.assertEqual(self.g.refresh(source, automatic=True)["reason"], reason)
                status = await peer.call_tool("gaming_get_source_status", args)
                self.assertEqual(status.structuredContent["data"]["import"]["reason"], reason)
                result = await peer.call_tool("gaming_get_overview", args)
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["code"], reason)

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
            self.assertEqual(len((await call("list_views", args))["views"]), 6)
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
