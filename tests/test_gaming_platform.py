"""Platform contracts on disposable profiles. No game installation or external delivery."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from marvin.core.ipc import GamingRequest
from marvin.core.storage import Store
from marvin.gaming.protocol.connections import Connections
from marvin.gaming.descriptor import SCHEMA
from marvin.mcp.access import LocalAccess


def command(action, **kwargs):
    return GamingRequest(op="gaming", panel_token="a" * 64, action=action, **kwargs)


class Transition(unittest.TestCase):
    def test_existing_rows_backup_and_rollback(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        schemas = {"gaming": (SCHEMA[0], SCHEMA[1][:3])}
        with closing(Store(root, "gaming", schemas=schemas)) as old:
            old.db.execute("""INSERT INTO sources(id,game,root,identity,profile,budget,backup,latest)
                              VALUES('old','x4','folder','[]','p','{}','{}','good')""")
            old.db.execute("INSERT INTO snapshots VALUES('good','old','hash','{}','[]')")
            old.db.commit()
        with closing(Store(root, "gaming")) as current:
            self.assertEqual(list(map(tuple, current.db.execute("SELECT * FROM gaming_registry"))),
                             [("old", "x4", "save", "p")])
            self.assertEqual(current.db.execute("SELECT digest FROM snapshots").fetchone()[0], "hash")
        with closing(Store(root / "backups/before-v3", "gaming", schemas=schemas)) as old:
            self.assertEqual(old.db.execute("SELECT latest FROM sources").fetchone()[0], "good")


class Profile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "profile").mkdir()
        self.store = self.enterContext(closing(Store(self.root / "profile", "gaming")))
        self.access = LocalAccess()
        self.access.module("gaming", True)
        self.access.configure({"gaming_read"})
        from marvin.system.file_scope import FileScope
        from marvin.gaming.module import open_journal
        self.registry = Connections(self.store, self.access, file_scope=FileScope)
        self.registry.open_file = open_journal

    def bind(self, adapter="journal", producer="peer", **kw):
        file = self.root / (producer + ".jsonl")
        file.touch()
        result = self.registry.configure(command("connect", adapter=adapter, producer=producer,
            game_id="example", folder=kw.get("folder", str(file))))
        return self.registry.items[result["source_id"]]

    def grant(self, item, right="external", enabled=True):
        self.registry.configure(command("permit", source_id=item.id, right=right, enabled=enabled))
        return self.registry.items[item.id]


class Rights(Profile):
    def test_delivery_epoch_and_outbox(self):
        from marvin.core.observations import drain_outbox, Receipt
        sink = []
        def accept(event):
            self.registry.check_event(event.kind, event.subject_id)
            sink.append(event)
            return Receipt(status="accepted", event_id="b"*32)
        self.registry.publisher = accept
        item = self.grant(self.grant(self.bind(), "external"), "notify")
        generation = self.registry.authorize(item, "collect")
        ingest(self.registry,item,generation,batch())
        self.assertEqual(drain_outbox(self.store,accept), 2)
        ingest(self.registry,item,generation,batch())
        self.assertFalse(drain_outbox(self.store,accept))
        ingest(self.registry,item,generation,batch(3,1))
        self.grant(item, "external", False)
        self.assertFalse(drain_outbox(self.store,accept))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.registry.check_event(sink[0].kind,sink[0].subject_id)

    def test_restore_cannot_grant(self):
        a = self.bind()
        b = self.grant(self.bind("api"))
        with self.assertRaises(ValueError):
            self.registry.authorize(a, "external")
        backup = self.root / "copy"
        self.store.backup(backup)
        self.registry.configure(command("disconnect", source_id=a.id))
        self.grant(b, "external", False)
        with self.assertRaises(ValueError):
            self.registry.authorize(b, "external")
        self.store.restore(backup)
        restored = Connections(self.store, self.access)
        self.assertEqual(list(restored.items), [b.id])
        self.assertFalse(any(restored.items[b.id].permit.model_dump().values()))


import asyncio
import json
from unittest.mock import patch

from marvin.gaming.protocol.collect import lines
from marvin.gaming.protocol.live_tools import Query, History, execute
from marvin.gaming.protocol.stream import Batch, current, ingest, replay
from test_probe import WireHarness


def batch(end=2, count=2, **changes):
    values = dict(version=1, producer="peer", stream="main", game="example", campaign="world",
                  branch="one", session="run", stream_epoch=1, revision=end,
                  through=end, snapshot=False, complete=True, records=[
                      dict(version=1, subject=f"k{n}", position=n, occurred_ms=None,
                           kind="transition", value=n, unit="count")
                      for n in range(end-count+1, end+1)])
    return Batch(**(values | changes))


class Flow(Profile):
    def test_bad_json_line_does_not_skip_delta_or_hide_gap(self):
        for adapter in ("journal", "telemetry"):
            with self.subTest(adapter=adapter):
                item = self.bind(adapter, producer=adapter)
                path = Path(item.target.location)
                read = lambda: lines(self.registry, item, self.registry.authorize(item, "collect"))
                def row(n):
                    return batch(n, 1, producer=adapter).model_dump_json().encode() + b"\n"
                path.write_bytes(row(1) + b"{bad}\n" + row(2) + b"{}\n" + row(4))
                self.assertTrue(read())
                self.assertTrue(read())
                old = current(self.registry, item)
                self.assertEqual((old.position, old.offset), (2, len(row(1) + b"{bad}\n" + row(2))))
                with self.assertRaisesRegex(ValueError, "gap"):
                    read()
                self.assertEqual(current(self.registry, item), old)

    def test_partial_rotation_gap_and_branch(self):
        item = self.grant(self.bind())
        file = Path(item.target.location)
        generation = self.registry.authorize(item, "collect")
        read = lambda: lines(self.registry, item, generation)
        file.write_text(batch().model_dump_json())
        self.assertFalse(read())
        self.assertIsNone(current(self.registry, item))
        with file.open("a") as out:
            out.write("\n")
            out.flush()
            self.assertTrue(read())
        old = current(self.registry, item)
        file.rename(file.with_suffix(".old"))
        file.write_text(batch().model_dump_json()+"\n")
        read()
        self.assertEqual(current(self.registry, item).view_revision, old.view_revision)
        with self.assertRaisesRegex(ValueError, "gap"):
            ingest(self.registry, item, generation, batch(5))
        ingest(self.registry, item, generation, batch(5, snapshot=True, branch="two"))
        self.assertTrue(current(self.registry, item).gap)
        with self.assertRaises(ValueError):
            ingest(self.registry, item, generation, batch(6,1))
        history = execute(self.registry, History(source_id=item.id, branch="one"), delivery=False)
        self.assertEqual([r.position for r in history.items], [1,2])
        self.assertEqual(set(replay(self.store.db, item.id)), {"k4","k5"})

    def test_transaction_replay_and_delivery(self):
        self.registry.publisher = lambda obs: None
        item = self.grant(self.grant(self.bind()), "notify")
        generation = self.registry.authorize(item, "collect")
        write = lambda b: ingest(self.registry, item, generation, b)
        with patch("marvin.gaming.protocol.stream.compact", side_effect=ValueError("crash")), self.assertRaises(ValueError):
            write(batch())
        self.assertIsNone(current(self.registry, item))
        self.assertEqual(replay(self.store.db, item.id), {})
        self.assertEqual(write(batch()), write(batch()))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM observation_outbox").fetchone()[0], 2)
        changed = batch()
        changed.records[0] = changed.records[0].model_copy(update={"value":42})
        with self.assertRaisesRegex(ValueError, "conflict"):
            write(changed)
        with patch("marvin.gaming.protocol.stream.WINDOW", 3):
            self.grant(item, "notify", False)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                write(batch(4))
            item = self.registry.items[item.id]
            write(batch(4))
            self.assertEqual(len(replay(self.store.db, item.id)), 4)
            self.assertEqual(current(self.registry, item).earliest, 2)


def xcom_frame(step, *, campaign="10000000-0000-0000-0000-000000000001",
               session="20000000-0000-0000-0000-000000000001", magnetic=False):
    def formation(identifier):
        return dict(id=identifier, strength=10, experience=step, losses=0, recruits=0)

    def region(name, slot):
        return dict(region=name, control=15 - 30 * slot, conflict=0, round=0, advantage=0,
                    resistance_initiated=False, last_conflict=0, last_winner=0, resistance=formation(slot * 2 + 1),
                    advent=formation(slot * 2 + 2))

    data = dict(version=1, campaign=campaign, session=session, step=step, magnetic=magnetic,
                regions=[region("WorldRegion_US", 0), region("WorldRegion_EastUS", 1)])
    return data, "[0123.12] MarvinGlobalResistance: MARVIN_GR_V1 " + json.dumps(data) + "\n"


class ResistancePackage(unittest.TestCase):
    """Packaging and wire contracts only. WotC runs GRTestRules in the SDK profile."""

    root = Path(__file__).parents[1] / "native/xcom2-global-resistance/MarvinGlobalResistance"

    def test_project_includes_all_sources_and_both_locales(self):
        import configparser
        import xml.etree.ElementTree as ET

        project = ET.parse(self.root / "MarvinGlobalResistance.x2proj")
        included = [node.get("Include").replace("\\", "/") for node in project.findall(".//{*}Content")]
        expected = {p.relative_to(self.root).as_posix() for directory in ("Src", "Config", "Localization")
                    for p in (self.root / directory).rglob("*") if p.is_file()}
        self.assertCountEqual(included, expected)

        def keys(lang):
            strings = configparser.ConfigParser(interpolation=None)
            strings.optionxform = str
            strings.read(self.root / f"Localization/MarvinGlobalResistance.{lang}", encoding="utf-8")
            return {(section, key) for section in strings for key, value in strings[section].items()
                    if value.strip('" ')}

        self.assertIn(("GRCommand", "MusterLimitGR"), keys("rus"))
        self.assertEqual(keys("int"), keys("rus"))

    def test_campaign_rules_and_native_labels(self):
        import configparser
        import re

        config = configparser.ConfigParser()
        config.read(self.root / "Config/XComMarvinGlobalResistance.ini", encoding="utf-8")
        options = config["MarvinGlobalResistance.GRInfluence"]
        for key, low, high in (("ContactPct", 20, 35), ("IntelSharePct", 30, 60),
                               ("FacilityHoldPct", 25, 30), ("SabotageHoldPct", 15, 25),
                               ("SignalReliefPct", 0, 50), ("FailureSteps", 16, 28)):
            self.assertIn(options.getint(key), range(low, high + 1))
        self.assertGreaterEqual(options.getint("IntelLocalSteps"), 14 * 4)
        self.assertGreaterEqual(options.getint("IntelGlobalSteps"), 7 * 4)
        self.assertLessEqual(options.getint("EvacPct"), options.getint("FailurePct"))
        self.assertLessEqual(options.getint("EvacSteps"), options.getint("FailureSteps"))
        self.assertTrue(options.getboolean("bLocalChannels"))

        script = self.root / "Src/MarvinGlobalResistance/Classes/GRCommand.uc"
        fields = {key.strip() for declaration in re.findall(
            r"var localized string ([^;]+);", script.read_text(encoding="utf-8")
        ) for key in declaration.split(",")}
        for lang in ("rus", "int"):
            strings = configparser.ConfigParser(interpolation=None)
            strings.optionxform = str
            strings.read(self.root / f"Localization/MarvinGlobalResistance.{lang}", encoding="utf-8")
            self.assertFalse(fields - set(strings["GRCommand"]))

    def test_start_profile_fits_full_world_and_fog_of_war(self):
        import configparser
        from marvin.gaming.protocol import xcom2

        config = configparser.ConfigParser()
        config.read(self.root / "Config/XComMarvinGlobalResistance.ini", encoding="utf-8")
        options = config["MarvinGlobalResistance.X2DownloadableContentInfo_MarvinGlobalResistance"]
        for key in ("bExportToGameLog", "bEnableExistingCampaign", "bTraceAcceptance"):
            self.assertFalse(options.getboolean(key))
        rules = config["MarvinGlobalResistance.GRFronts"].getint
        cell, reserve, garrison = rules("CellStrength"), rules("UndergroundReserve"), rules("StartingStrength")
        self.assertEqual((cell, reserve, garrison), (3, 1, 8))
        self.assertLessEqual(rules("OccupationControl"), -25)
        ids = xcom_frame(1)[0]
        contacts = []
        for i in range(16):
            forces = [[4*i+j, count, count, 0] for j, count in enumerate((cell, reserve, garrison, garrison), 1)]
            contacts.append(dict(region=f"WorldRegion_{i}", control=rules("OccupationControl"),
                                 conflict=0, round=0, advantage=0, forces=forces))
        frame = dict(version=2, campaign=ids["campaign"], session=ids["session"], revision=1, step=0,
                     capacity=rules("FormationCapacity"), weapon=0, armor=0, force_level=1, supply_pct=0,
                     regions=contacts)
        raw = json.dumps(frame, separators=(",", ":"))
        self.assertLess(len(raw), 4090)
        war = xcom2.FrameV2.model_validate_json(raw)
        self.assertEqual([sum(f[1] for r in war.regions for f in r.forces[start:start+2])
                          for start in (0, 2)], [64, 256])
        contacts[-1] = dict(region="WorldRegion_15", as_of=0, band=-1, resistance_min=0,
                            advent_min=15, fighting=False)
        estimate = xcom2.FrameV2.model_validate_json(json.dumps(frame)).regions[-1]
        self.assertIsInstance(estimate, xcom2.Estimate)
        self.assertNotIn("forces", estimate.model_dump())
        contacts[-1]["forces"] = contacts[0]["forces"]
        with self.assertRaises(ValueError):
            xcom2.FrameV2.model_validate_json(json.dumps(frame))


class XcomJournal(Profile):
    def test_stage_two_reads_only_committed_player_visible_data(self):
        from marvin.gaming.protocol import xcom2

        path = self.root / "Launch.log"
        path.touch()
        result = self.registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                                game_id="steam:268500", folder=str(path)))
        item = self.grant(self.registry.items[result["source_id"]])
        generation = self.registry.authorize(item, "collect")
        ids = xcom_frame(1)[0]
        front = dict(region="WorldRegion_EastAF", control=100, conflict=15, round=1, advantage=6,
                     forces=[[1, 12, 12, 9], [33, 8, 8, 0], [2, 3, 3, 34], [34, 8, 8, 0]])
        report = dict(region="WorldRegion_NorthAF", as_of=56, band=0,
                      resistance_min=20, advent_min=15, fighting=False)
        frame = dict(version=2, campaign=ids["campaign"], session=ids["session"], revision=1, step=56,
                     capacity=12, weapon=1, armor=0, force_level=2, supply_pct=0, regions=[front, report])

        def emit():
            with path.open("a") as out:
                out.write("[0016.62] MarvinGlobalResistance: MARVIN_GR_V2 " + json.dumps(frame) + "\n")
            return lines(self.registry, item, generation)

        self.assertTrue(emit())
        state = execute(self.registry, Query(source_id=item.id, schema_id="xcom2.global_resistance.war.v2"),
                        delivery=False)
        self.assertEqual(len(state.items), 1)
        war = state.items[0].data
        self.assertEqual(war.regions[0].forces[2], [2, 3, 3, 34])
        self.assertNotIn("control", war.regions[1].model_dump())
        with self.assertLogs("marvin.gaming.protocol", "WARNING"):
            for invalid in [dict(report, control=25), dict(report, as_of=57), front]:
                frame["regions"][1] = invalid
                self.assertFalse(emit())
        frame["regions"][1] = report
        front["forces"][0][2] = 13
        with self.assertRaises(ValueError):
            xcom2.FrameV2.model_validate_json(json.dumps(frame))
        self.assertEqual(current(self.registry, item).revision, 1)
        docs = Path(__file__).parents[1] / "docs/integration/Marvin-Gaming"
        self.assertEqual(json.loads((docs / "xcom2-frame-v2.json").read_text(encoding="utf-8")),
                         xcom2.FrameV2.model_json_schema())

    def test_bad_prefix_and_failed_commit_are_retryable(self):
        path = self.root / "Launch.log"
        path.write_bytes(b"MARVIN_GR_V1 \xff\n")
        sid = self.registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                                game_id="steam:268500", folder=str(path)))["source_id"]
        item = self.registry.items[sid]
        generation = self.registry.authorize(item, "collect")
        read = lambda: lines(self.registry, item, generation)
        with self.assertLogs("marvin.gaming.protocol", "WARNING"):
            self.assertFalse(read())
        self.assertIsNone(current(self.registry, item))
        with path.open("ab") as out:
            out.write(xcom_frame(1)[1].encode() + b"MARVIN_GR_V1 {}\n" + xcom_frame(2)[1].encode())
        self.assertTrue(read())
        old = current(self.registry, item)
        with patch("marvin.gaming.protocol.collect.suffix", side_effect=OSError("read failure")):
            with self.assertRaisesRegex(OSError, "read failure"):
                read()
        with patch("marvin.gaming.protocol.stream.compact", side_effect=ValueError("commit failed")):
            with self.assertRaisesRegex(ValueError, "commit failed"):
                read()
        self.assertEqual(current(self.registry, item), old)
        self.assertTrue(read())
        self.assertEqual(current(self.registry, item).position, 2)
        self.grant(item, "collect", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            read()

    def test_bad_between_good_restart_and_unfinished_tail(self):
        path = self.root / "Launch.log"
        def good(n):
            return xcom_frame(n)[1].encode()
        bad = b"MARVIN_GR_V1 private-invalid\n"
        prefix = good(1) + bad + good(2)
        tail = bad * 20 + b"MARVIN_GR_V1 " + b"x" * 4097 + b"\r\n"
        path.write_bytes(prefix + tail + good(3)[:-1])
        sid = self.registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                                game_id="steam:268500", folder=str(path)))["source_id"]
        def read(reg):
            item = reg.items[sid]
            return lines(reg, item, reg.authorize(item, "collect"))
        item = self.registry.items[sid]
        self.assertTrue(read(self.registry))
        with self.assertLogs("marvin.gaming.protocol", "WARNING") as logs:
            self.assertTrue(read(self.registry))
            second = current(self.registry, item)
            self.assertEqual((second.position, second.revision, second.offset), (2, 4, len(prefix)))
            self.assertFalse(read(self.registry))
            saved = current(self.registry, item)
            self.assertEqual(saved.offset, len(prefix + tail))
            self.assertEqual(saved.view_revision, second.view_revision)
            self.assertFalse(read(self.registry))
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("private-invalid", logs.output[0])
        self.assertNotIn(str(path), logs.output[0])
        self.store.close()
        with closing(Store(self.root / "profile", "gaming")) as store:
            restored = Connections(store, self.access, file_scope=self.registry.file_scope)
            restored.open_file = self.registry.open_file
            with self.assertNoLogs("marvin.gaming.protocol", "WARNING"):
                self.assertFalse(read(restored))
            self.assertEqual(current(restored, restored.items[sid]), saved)
            with path.open("ab") as out:
                out.write(b"\n" + good(3))
            self.assertTrue(read(restored))
            self.assertTrue(read(restored))
            self.assertFalse(read(restored))
            point = current(restored, restored.items[sid])
            self.assertEqual((point.position, point.revision, point.offset), (3, 6, path.stat().st_size))
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM live_facts").fetchone()[0], 3)

    def test_partial_duplicate_reload_rotation_and_revocation(self):
        path = self.root / "Launch.log"
        path.write_text("[0000.50] Log: unrelated\n")
        result = self.registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                                game_id="steam:268500", folder=str(path)))
        item = self.registry.items[result["source_id"]]
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            execute(self.registry, Query(source_id=item.id), delivery=False)
        item = self.grant(item)
        generation = self.registry.authorize(item, "collect")
        read = lambda: lines(self.registry, item, generation)
        first = xcom_frame(6)[1]
        with path.open("a") as out:
            out.write(first.rstrip("\n"))
        self.assertFalse(read())
        self.assertIsNone(current(self.registry, item))
        with path.open("a") as out:
            out.write("\n" + first)
        self.assertTrue(read())
        self.assertTrue(read())
        older = current(self.registry, item)
        self.assertEqual(older.position, 1)
        self.assertEqual(older.revision, 12)

        with path.open("a") as out:
            out.write(xcom_frame(6, magnetic=True)[1])
        self.assertTrue(read())
        state = execute(self.registry, Query(source_id=item.id, schema_id="xcom2.global_resistance.v1"), delivery=False)
        self.assertEqual(len(state.items), 1)
        self.assertTrue(state.items[0].data.magnetic)
        self.assertIsNone(state.items[0].occurred_ms)

        session = "20000000-0000-0000-0000-000000000002"
        rolled_back = xcom_frame(2, session=session)[1]
        path.rename(self.root / "Launch-previous.log")
        path.write_text(first + rolled_back)
        self.assertTrue(read())
        active = current(self.registry, item)
        self.assertEqual(active.position, 3)
        self.assertEqual(active.revision, 4)
        self.assertNotEqual(active.branch, older.branch)
        self.assertEqual(active.campaign, older.campaign)
        self.assertEqual(replay(self.store.db, item.id).keys(), {"war"})
        history = execute(self.registry, History(source_id=item.id, branch=older.branch), delivery=False)
        self.assertEqual({row.position for row in history.items}, {1, 2})

        restored = Connections(self.store, self.access, file_scope=self.registry.file_scope)
        restored.open_file = self.registry.open_file
        restored_item = restored.items[item.id]
        self.assertEqual(current(restored, restored_item), active)
        self.assertFalse(lines(restored, restored_item, restored.authorize(restored_item, "collect")))
        self.grant(item, enabled=False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            execute(self.registry, Query(source_id=item.id), delivery=False)

    def test_invalid_frame_preserves_projection_and_log_scope(self):
        from marvin.gaming.protocol import xcom2
        path = self.root / "Launch.log"
        example, frame = xcom_frame(1)
        path.write_text(frame)
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            self.registry.configure(command("connect", adapter="journal", producer="peer",
                                            game_id="steam:268500", folder=str(path)))
        result = self.registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                                game_id="steam:268500", folder=str(path)))
        item = self.registry.items[result["source_id"]]
        generation = self.registry.authorize(item, "collect")
        self.assertTrue(lines(self.registry, item, generation))
        original = current(self.registry, item)
        example["version"] = 2
        with path.open("a") as out:
            out.write("MARVIN_GR_V1 " + json.dumps(example) + "\n")
        with self.assertLogs("marvin.gaming.protocol", "WARNING"):
            self.assertFalse(lines(self.registry, item, generation))
        updated = current(self.registry, item)
        self.assertEqual(updated.offset, path.stat().st_size)
        self.assertEqual(updated.model_copy(update=dict(offset=original.offset, prefix=original.prefix)), original)
        docs = Path(__file__).parents[1] / "docs/integration/Marvin-Gaming"
        self.assertEqual(json.loads((docs / "xcom2-frame-v1.json").read_text(encoding="utf-8")),
                         xcom2.Frame.model_json_schema())


class LiveWire(WireHarness):
    runtime_jobs = True

    async def test_xcom_snapshot_through_gateway(self):
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "jobs"})
        registry = self.registry.modules["gaming"].connections
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        file = folder / "Launch.log"
        file.write_text("ScriptLog: unrelated user data\n" + xcom_frame(7, magnetic=True)[1])
        sid = registry.configure(command("connect", adapter="journal", producer="global_resistance",
                                         game_id="steam:268500", folder=str(file)))["source_id"]
        async with self.connect() as peer:
            reply = await peer.call_tool("marvin_gaming_list_sources", {})
            self.assertEqual(reply.structuredContent["data"]["items"], [])
            registry.configure(command("permit", source_id=sid, right="external", enabled=True))
            async with asyncio.timeout(6):
                while not current(registry, registry.items[sid]):
                    await asyncio.sleep(.05)
            reply = await peer.call_tool("marvin_gaming_query_state",
                                         dict(source_id=sid, schema_id="xcom2.global_resistance.v1"))
            self.assertFalse(reply.isError, reply.content)
            data = reply.structuredContent["data"]
            self.assertEqual(data["origin"]["actions"], [])
            self.assertEqual(data["items"][0]["data"]["step"], 7)
            self.assertTrue(data["items"][0]["data"]["magnetic"])
            self.assertNotIn(str(file), json.dumps(data))
            self.assertNotIn("unrelated", json.dumps(data))
            registry.configure(command("permit", source_id=sid, right="external", enabled=False))
            self.assertTrue((await peer.call_tool("marvin_gaming_query_state", dict(source_id=sid))).isError)

    async def test_stream(self):
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "jobs"})
        registry = self.registry.modules["gaming"].connections
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        file = folder / "test.jsonl"
        file.write_text(batch(snapshot=True).model_dump_json()+"\n")
        sid = registry.configure(command("connect", adapter="journal", producer="peer",
                                  game_id="example", folder=str(file)))["source_id"]
        metrics = folder / "metrics.ndjson"
        metrics.write_text(batch(8,1,snapshot=True,producer="sensor").model_dump_json()+"\n")
        sensor = registry.configure(command("connect",adapter="telemetry",producer="sensor",
                                    game_id="example",folder=str(metrics)))["source_id"]
        async with self.connect() as peer:
            async def call(name, **args):
                reply = await peer.call_tool("marvin_gaming_"+name,args)
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent["data"]
            self.assertFalse((await call("list_sources"))["items"])
            registry.configure(command("permit",source_id=sid,right="external",enabled=True))
            registry.configure(command("permit",source_id=sensor,right="external",enabled=True))
            async with asyncio.timeout(6):
                while not all(current(registry,registry.items[k]) for k in (sid,sensor)):
                    await asyncio.sleep(.05)
            both = await call("list_sources",campaign="world",branch="one")
            self.assertEqual({r["source_id"]:r["position"] for r in both["items"]},{sid:2,sensor:8})
            self.assertEqual((await call("query_state",source_id=sensor))["items"][0]["value"],8)
            first = await call("query_state",source_id=sid,limit=1)
            self.assertEqual(first["items"][0]["value"], 1)
            self.assertNotIn(str(folder), json.dumps(first))
            item = registry.items[sid]
            ingest(registry,item,registry.authorize(item,"collect"),batch(3,1))
            self.assertTrue((await peer.call_tool("marvin_gaming_query_state",
                dict(source_id=sid,limit=1,cursor=first["next_cursor"]))).isError)
            self.assertEqual(len((await call("query_history",source_id=sid,after_position=2))["items"]),1)
            registry.configure(command("disconnect",source_id=sid))
            self.assertEqual([r["source_id"] for r in (await call("list_sources"))["items"]],[sensor])
            self.assertTrue((await peer.call_tool("marvin_gaming_query_state",dict(source_id=sid))).isError)


class Contract(unittest.TestCase):
    def test_adapter_declarations_are_portable(self):
        # Compile an extra trusted descriptor in an isolated interpreter before
        # composing any wire models. No plugin path or dynamic product loading.
        import subprocess
        import sys
        subprocess.run([sys.executable, "-c", """
import sys
from typing import Literal
from marvin.core.config import Model
from marvin.gaming.protocol import adapters as a

class Meter(Model):
    schema_id: Literal["test.meter.v1"]
    available: bool

class Params(Model):
    enabled: bool

class SetMeter(Model):
    effect: Literal["set_meter"]
    subject: str
    arguments: Params

class Reading(Model):
    schema_id: Literal["test.reading.v1"]
    origin: str

def label(row):
    return str(row.available)

a.ADAPTERS["sample"] = a.Adapter("Test","private", {Meter:label}, (Reading,),
    {"set_meter":(SetMeter,"Test",lambda step: str(step.arguments.enabled))})
a.ADAPTERS["feed"] = a.Adapter("Test","api", {Meter:label}, game="sample", producer="provider",
    feeds={"main":a.Feed("Test","https://example.invalid/values",30)}, update=lambda *args: False)
a.ENTITIES,a.EVENTS,a.EFFECTS = a.compile_catalogue(a.ADAPTERS)
from marvin.gaming.protocol import domain, collect, actions
from marvin.gaming.protocol.stream import Batch
from marvin.gaming.protocol.connections import Connections

assert not any(n=="marvin.server" or n.startswith("marvin.server.") for n in sys.modules)
item=Connections.bind(None,"","feed")
assert item.game=="sample" and item.driver.feeds[item.target.stream].seconds==30
assert any(c["id"]=="feed" for c in a.choices())
assert "test.meter.v1" in str(Batch.model_json_schema())
assert "test.reading.v1" in str(Batch.model_json_schema())
assert "set_meter" in str(collect.ActionRequest.model_json_schema())
step=domain.EFFECT.validate_python({"effect":"set_meter","subject":"a","arguments":{"enabled":True}})
assert domain.describe(step).endswith("True")
assert isinstance(actions.Prepare(source_id="a",view_revision="1"*32,idempotency_key="k",
                                  **step.model_dump()).arguments,Params)
"""], check=True, timeout=30)

    def test_adapter_rejects_duplicate_or_unsafe_registration(self):
        from marvin.gaming.protocol.adapters import ADAPTERS, Adapter, Feed, compile_catalogue
        from marvin.gaming.protocol.standard import Stock
        from typing import Literal
        from marvin.core.config import Model
        class Duplicate(Model):
            schema_id: Literal["inventory.stock.v1"]
            other: bool
        with self.assertRaisesRegex(ValueError,"schema_conflict"):
            compile_catalogue(ADAPTERS | {"other":Adapter("test","lines",{Duplicate:str})})
        with self.assertRaisesRegex(ValueError,"invalid_adapter"):
            compile_catalogue({"other":Adapter("test","api",game="x",producer="peer",
                feeds={"main":Feed("test","http://example.invalid",10)},update=lambda *args:False)})
        with self.assertRaisesRegex(ValueError,"action_conflict"):
            compile_catalogue({"other":Adapter("test","private",commands={"external":(Stock,"Test",str)})})


    def test_exchange(self):
        import jsonschema
        from marvin.gaming.protocol.collect import REQUESTS, Hello
        from marvin.gaming.protocol.actions import Receipt

        def load(name):
            path = Path(__file__).parents[1] / "docs/integration/Marvin-Gaming" / (name+"-v1.json")
            return json.loads(path.read_text(encoding="utf-8"))

        examples = load("exchange")
        schemas = load("requests")
        self.assertEqual(schemas,{name:model.model_json_schema() for name,model in REQUESTS.items()})
        for name, request in REQUESTS.items():
            reply = {"hello": Hello, "snapshot": Batch, "changes": Batch}.get(name, Receipt)
            schema = load(reply.__name__.lower())
            self.assertEqual(schema,reply.model_json_schema())
            jsonschema.validate(examples["requests"][name],schemas[name])
            jsonschema.validate(examples[name],schema)
            request.model_validate(examples["requests"][name])
            reply.model_validate(examples[name])


class Domain(Profile):
    def test_multiple_streams_typed_history_and_withdrawal(self):
        from marvin.gaming.protocol.live_tools import Catalogue
        r = self.registry
        opts = dict(adapter="producer", producer="peer", game_id="example",
                    folder="https://example.invalid", streams=["inventory","events"])
        sid = r.configure(command("connect", **opts))["source_id"]
        with self.assertRaisesRegex(ValueError, "conflict"):
            r.configure(command("connect", **(opts | {"streams":["new","events"]})))
        self.assertEqual(len(r.items),2)
        with self.assertRaisesRegex(ValueError,"invalid_argument"):
            execute(r,Query(source_id=sid),delivery=False)
        for name in opts["streams"]:
            r.configure(command("permit",source_id=sid,stream=name,right="external",enabled=True))
        stock = dict(version=1,position=1,subject="crate",kind="entity",occurred_ms=None,
            data=dict(schema_id="inventory.stock.v1",item="ore",location="dock",count=12,reserved=False))
        moved = dict(version=1,position=1,subject="crate",kind="event",occurred_ms=1234,
            data=dict(schema_id="inventory.transfer.v1",item="ore",origin="dock",destination="ship",quantity=3))
        for name, row in zip(opts["streams"], (stock,moved)):
            item = r.resolve(sid,name)
            data = batch(1,1,snapshot=name=="inventory",stream=name,records=[row])
            ingest(r,item,r.authorize(item,"collect"),data)
        rows = execute(r,Catalogue(),delivery=False).items
        self.assertEqual({(i.source_id,i.stream,i.position) for i in rows},{(sid,n,1) for n in opts["streams"]})
        hist = History(source_id=sid,stream="events",kind="event",schema_id="inventory.transfer.v1")
        self.assertEqual(execute(r,hist,delivery=False).items[0].data.destination,"ship")
        self.assertEqual(execute(r,Query(source_id=sid,stream="events"),delivery=False).items,[])
        self.assertEqual(replay(self.store.db,r.resolve(sid,"events").id),{})
        for change in (dict(schema_id="inventory.stock.v2"),dict(count=True),dict(raw="secret")):
            with self.assertRaises(ValueError):
                batch(1,1,records=[stock | {"data":stock["data"] | change}])
        r.configure(command("permit",source_id=sid,stream="events",right="external",enabled=False))
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            execute(r,hist,delivery=False)
        restored = Connections(self.store,self.access)
        self.assertEqual(execute(restored,Query(source_id=sid,stream="inventory"),delivery=False).items[0].data.count,12)
        restored.configure(command("disconnect",source_id=sid))
        self.assertFalse(restored.items)
        self.assertFalse(self.store.db.execute("SELECT 1 FROM live_facts").fetchone())

    def test_match_and_market(self):
        from marvin.gaming.protocol.gw2 import update
        r = self.registry
        sid = r.configure(command("connect",adapter="api",streams=["market","wvw"]))["source_id"]
        teams = dict(red=101,green=103,blue=121)
        node = dict(id="38-20",type="Tower",owner="Red",points_capture=25,
                    last_flipped=None,claimed_by="private")
        match = dict(id="2-1",start_time="2026-01-01T10:00:00Z",end_time="2026-01-08T10:00:00Z",
            worlds=teams,scores=teams,kills=teams,deaths=teams,victory_points=teams,maps=[dict(id=38,objectives=[node])])
        for stream in ("market","wvw"):
            r.configure(command("permit",source_id=sid,stream=stream,right="external",enabled=True))
        def publish(stream,data):
            item=r.resolve(sid,stream)
            return update(r,item,r.authorize(item,"collect"),json.dumps(data).encode())
        self.assertTrue(publish("wvw",match))
        self.assertFalse(publish("wvw",match))
        node["owner"]="Blue"
        self.assertTrue(publish("wvw",match))
        result=execute(r,History(source_id=sid,stream="wvw",schema_id="match.objective.v1"),delivery=False)
        self.assertEqual([row.data.owner for row in result.items],["Red","Blue"])
        self.assertNotIn("private",result.model_dump_json())
        market = [dict(id=k,whitelisted=True,buys=dict(quantity=3,unit_price=4),
                   sells=dict(quantity=9,unit_price=7)) for k in (19721,19750,19701)]
        self.assertTrue(publish("market",market))
        with self.assertRaisesRegex(ValueError,"stale_target"):
            publish("market",market[:-1])
        quotes=execute(r,Query(source_id=sid,stream="market"),delivery=False)
        self.assertEqual(quotes.items[0].data.sells.unit_price,7)
        self.assertEqual((quotes.origin.position,result.origin.position),(3,5))


class Network(Profile):
    def test_signed_private_reader_version_and_target(self):
        import hashlib
        import hmac
        import os
        import httpx
        from marvin.gaming.protocol.collect import private, retry_after
        key = "a"*32
        self.enterContext(patch.dict(os.environ, MARVIN_GAMING_peer=key))
        item = self.bind("producer", folder="https://example.invalid")
        exchange = json.loads((Path(__file__).parents[1] / "docs/integration/Marvin-Gaming/exchange-v1.json").read_text())
        requests = []
        def respond(request):
            route = request.url.path.split("/")[-1]
            data = json.loads(request.content)
            requests.append((route, data.get("ack")))
            body = json.dumps(exchange[route]).encode()
            def signature(direction, content):
                return hmac.digest(key.encode(), f"{direction}\n{route}\n{data['nonce']}\n".encode()+content,
                                   hashlib.sha256).hex()
            self.assertEqual(request.headers["X-Gaming-Signature"],signature("request",request.content))
            return httpx.Response(200,headers={"X-Gaming-Signature":signature("response",body)},
                                  stream=httpx.ByteStream(body))

        async def run():
            reg = self.registry
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                for _ in range(2):
                    self.assertTrue(await private(client,reg,item,reg.authorize(item,"collect")))
                self.assertEqual(requests[-1],("changes",2))
                before = current(reg, item)
                self.assertEqual(reg.offered[item.id][0], ["priority"])
                exchange["hello"]["actions"] = []
                exchange["changes"] = batch(3, 0).model_dump()
                self.assertFalse(await private(client,reg,item,reg.authorize(item,"collect")))
                self.assertEqual(reg.offered[item.id][0], [])
                self.assertEqual(current(reg, item), before)
                exchange["hello"]["last"] = 4
                exchange["changes"] = batch(4, 1, snapshot=True, branch="alternate", revision=1).model_dump()
                self.assertTrue(await private(client,reg,item,reg.authorize(item,"collect")))
                self.assertEqual(current(reg,item).branch,"alternate")
                exchange["hello"]["schemas"] = ["inventory.stock.v2"]
                with self.assertRaisesRegex(ValueError, "unsupported_version"):
                    await private(client,reg,item,reg.authorize(item,"collect"))
                exchange["hello"]["schemas"] = []
                exchange["hello"]["version"] = 2
                with self.assertRaisesRegex(ValueError, "unsupported_version"):
                    await private(client,reg,item,reg.authorize(item,"collect"))
                exchange["hello"].update(version=1,producer="other")
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    await private(client,reg,item,reg.authorize(item,"collect"))
        asyncio.run(run())
        self.assertEqual(retry_after("73"), 73)
        with self.assertRaises(ValueError):
            self.bind("producer", folder="http://example.invalid")

    def test_concurrent_registry(self):
        self.store.db.execute("""INSERT INTO sources(id,game,root,identity,profile,budget,backup)
                                VALUES('old','example','folder','[]','p','{}','{}')""")
        self.bind("journal")
        self.bind("telemetry","metrics")
        self.bind("api")
        self.bind("producer",folder="http://127.0.0.1:8089")
        self.assertEqual({row[0] for row in self.store.db.execute("SELECT adapter FROM gaming_registry")},
                         {"save","journal","telemetry","api","producer"})


class ActionWire(WireHarness):
    runtime_jobs = True

    async def test_owner_and_receipt(self):
        import hmac
        import os
        from marvin.gaming.protocol.live_tools import SPECS
        from marvin.gaming.protocol.actions import ACTIONS
        import jsonschema
        key = "x"*32
        self.enterContext(patch.dict(os.environ,MARVIN_GAMING_peer=key))
        exchange = json.loads((Path(__file__).parents[1] / "docs/integration/Marvin-Gaming/exchange-v1.json").read_text())
        exchange["hello"].update(last=2,actions=["priority","dispatch","unknown"])
        payloads = []
        exchange["changes"] = batch(2,0).model_dump()
        effects = []
        receipts = {}

        async def handler(reader, writer):
            try:
                head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
                route = head[0].split()[1].split("/")[-1]
                headers = dict(line.lower().split(": ",1) for line in head[1:] if line)
                body = await reader.readexactly(int(headers["content-length"]))
                params = json.loads(body)
                def sign(side, data):
                    return hmac.digest(key.encode(),f"{side}\n{route}\n{params['nonce']}\n".encode()+data,"sha256").hex()
                if sign("request",body) != headers["x-gaming-signature"]:
                    return
                if route == "action":
                    if params["revision"] != 2 or params["session"] != "run" or params["branch"] != "one":
                        return
                    effects.append(params["operation_id"])
                    payloads.append(params["effect"])
                    receipts[effects[-1]] = dict(operation_id=effects[-1], digest=params["digest"],
                                                 status="applied", revision=3)
                    return  # Drop the response after the effect.
                result = receipts[params["operation_id"]] if route == "receipt" else exchange[route]
                raw = json.dumps(result).encode()
                writer.write(("HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n"
                              f"X-Gaming-Signature: {sign('response',raw)}\r\nContent-Length: {len(raw)}\r\n\r\n").encode()+raw)
                await writer.drain()
            finally:
                writer.close()
        server = await asyncio.start_server(handler,"127.0.0.1",0)
        self.addCleanup(server.close)
        await self.registry.change("gaming", True)
        self.addAsyncCleanup(self.registry.change, "gaming", False)
        self.access.configure({"gaming_read", "operations", "jobs"})
        registry = self.registry.modules["gaming"].connections
        sid = registry.configure(command("connect", adapter="producer", producer="peer",
            game_id="example", folder="http://127.0.0.1:"+str(server.sockets[0].getsockname()[1])))["source_id"]
        for right in ("priority","dispatch","external"):
            registry.configure(command("permit",source_id=sid,right=right,enabled=True))
        async with asyncio.timeout(8):
            while registry.health.get(sid) != "ready":
                await asyncio.sleep(.05)
        async with self.connect() as peer:
            contract = {}
            for tool in (await peer.list_tools()).tools:
                if tool.name.startswith("marvin_gaming_"):
                    suffix = tool.name.removeprefix("marvin_gaming_")
                    sample = {"source_id":"a"*32}
                    if suffix == "list_sources":
                        sample = {}
                    if suffix == "prepare_action":
                        sample.update(effect="priority", subject="zone",value=4,view_revision="b"*32,idempotency_key="demo")
                    if suffix == "get_action":
                        sample.update(operation_id="c"*32)
                    jsonschema.validate(sample, tool.inputSchema)
                    (SPECS | ACTIONS)[suffix][0].model_validate(sample)
                    contract[tool.name] = dict(inputSchema=tool.inputSchema, outputSchema=tool.outputSchema, example=sample)
            self.assertEqual(len(contract), 7)
            path = Path(__file__).parents[1] / "docs/integration/Marvin-Gaming/tools-live-v1.json"
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),contract)
            async def call(name, **args):
                reply = await peer.call_tool("marvin_gaming_"+name,dict(source_id=sid,**args))
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent["data"]
            listed = await call("list_actions")
            offer = listed["origin"]
            self.assertEqual(offer["actions"],["dispatch","priority"])
            self.assertEqual([c["effect"] for c in listed["capabilities"]],offer["actions"])
            args = dict(effect="priority",subject="zone",value=4,view_revision=offer["view_revision"],idempotency_key="apply")
            plan = await call("prepare_action",**args)
            self.assertEqual(plan,await call("prepare_action",**args))
            self.assertFalse(effects)
            oid = plan["operation_id"]
            self.assertEqual(self.ops.pending()["plan"]["operation_id"],oid)
            with self.assertRaises(ValueError):
                self.ops.decide(oid,"0"*64,True)
            self.ops.decide(oid,plan["digest"],True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(oid).state in ("approved","running"):
                    await asyncio.sleep(.05)
            result = await call("get_action",operation_id=oid)
            self.assertEqual(result["state"],"succeeded",result)
            self.assertEqual(result["receipt"]["revision"],3)
            self.assertEqual(effects,[oid])
            self.assertEqual((await call("prepare_action",**args))["operation_id"],oid)
            shipment = dict(effect="dispatch",subject="ore",arguments=dict(destination="port",quantity=25))
            jsonschema.validate(shipment,json.loads(listed["capabilities"][0]["arguments_schema"]))
            base = dict(view_revision=offer["view_revision"],idempotency_key="shipment")
            for bad in (dict(quantity=0),dict(unlisted=True)):
                invalid = shipment | dict(arguments=shipment["arguments"] | bad)
                self.assertTrue((await peer.call_tool("marvin_gaming_prepare_action",
                    dict(source_id=sid,**base,**invalid))).isError)
            shipment_plan=await call("prepare_action",**base,**shipment)
            self.assertEqual(shipment_plan["effect"],shipment)
            other=shipment_plan["operation_id"]
            self.ops.decide(other,shipment_plan["digest"],True)
            self.jobs.wake.set()
            async with asyncio.timeout(8):
                while self.ops.get(other).state in ("approved","running"):
                    await asyncio.sleep(.05)
            self.assertEqual(self.ops.get(other).state,"succeeded")
            self.assertEqual(payloads[-1],shipment)
            cancel = await call("prepare_action", **(args | {"idempotency_key":"cancel"}))
            registry.configure(command("permit",source_id=sid,right="priority",enabled=False))
            with self.assertRaises(ValueError):
                self.ops.decide(cancel["operation_id"],cancel["digest"],True)
            self.assertEqual(effects,[oid,other])
