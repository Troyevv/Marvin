"""Deterministic surface tests. No game session or remote services required."""

import json
import math
import os
import unittest
from datetime import timedelta

from test_edgpt_science import BACT, FONT, cockpit, example, survey
from test_edgpt_stations import ipc

from marvin.edgpt.atlas import local_body
from marvin.edgpt.edexo import catalogue, matches
from marvin.edgpt.galaxy import GalaxySearch
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import rebuild
from marvin.edgpt.queries import Queries


class Reference(unittest.TestCase):
    def match(self, name, **fields):
        row = next(s for g in catalogue()["genera"].values() for s in g["species"] if s["name"] == name)
        scan = (
            survey()[0][1]
            | dict(
                PlanetClass="Rocky body",
                Atmosphere="thin carbon dioxide atmosphere",
                AtmosphereType="CarbonDioxide",
                SurfaceTemperature=190,
            )
            | fields
        )
        return matches(row["conditions"], local_body(scan, None), scan)

    def test_edexo_edges(self):
        self.assertTrue(
            self.match(
                "Tubus rosarium",
                AtmosphereType="Ammonia",
                Atmosphere="thin ammonia atmosphere",
                SurfaceGravity=1.5,
            )
        )
        self.assertFalse(
            self.match(
                "Tubus rosarium",
                AtmosphereType="Ammonia",
                Atmosphere="thin ammonia atmosphere",
                SurfaceGravity=1.51,
            )
        )
        self.assertTrue(self.match("Frutexa acus", SurfaceTemperature=195.4))
        self.assertTrue(self.match("Frutexa acus", SurfaceTemperature=199, SurfaceGravity=0.4))
        self.assertFalse(self.match("Frutexa acus", SurfaceTemperature=199, SurfaceGravity=1))
        self.assertFalse(self.match("Frutexa acus", SurfacePressure=11000))

    def test_gas_and_vents(self):
        self.assertFalse(self.match("Recepta umbrux"))
        self.assertTrue(self.match("Fungoida gelata", AtmosphereType="Ammonia", Volcanism="water geysers"))
        self.assertFalse(self.match("Fungoida gelata", AtmosphereType="Ammonia", Volcanism="No volcanism"))
        self.assertFalse(self.match("Clypeus speculumi", DistanceFromArrivalLS=3900))
        self.assertTrue(
            self.match("Clypeus speculumi", Parents=[{"Star": 0}], SemiMajorAxis=3000 * 299792458)
        )
        for pct, expected in [(0.99, False), (1, True)]:
            self.assertEqual(
                self.match(
                    "Recepta umbrux", AtmosphereComposition=[{"Name": "SulphurDioxide", "Percent": pct}]
                ),
                expected,
            )
        self.assertTrue(self.match("Fumerola aquatis", Volcanism="minor water geysers", GeologicalSignals=1))
        self.assertFalse(self.match("Fumerola aquatis", Volcanism="minor water geysers", GeologicalSignals=0))


def event(stage, **fields):
    return "ScanOrganic", dict(
        SystemAddress=1,
        Body=2,
        Genus=FONT,
        Species="$Codex_Ent_Fonticulus_06_Name;",
        Species_Localised="Фонтикула Дигитос",
        Variant="$Codex_Ent_Fonticulus_06_M_Name;",
        ScanType=stage,
    ) | fields


def replace_status(temp, path):
    # Windows MoveFileEx (Path.replace) rejects an open destination even
    # with FILE_SHARE_DELETE. ReplaceFileW allows the in-flight reader to
    # finish on the old snapshot. After simulated loss there is no target.
    if os.name != "nt" or not path.exists():
        temp.replace(path)
        return
    import ctypes

    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    if not replace(str(path), str(temp), None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def fix(f, metres, stage=None, *, taxon=None, **extra):
    stamp = (f.clock + timedelta(seconds=1)).isoformat()
    data = (
        dict(
            event="Status",
            timestamp=stamp,
            BodyName=survey()[0][1]["BodyName"],
            Flags=1 << 21,
            Flags2=17,
            Latitude=0,
            Longitude=math.degrees(metres / 1000000),
            PlanetRadius=1000000,
        )
        | extra
    )
    f.module.source.write_text(json.dumps(data))
    f.append(*([event(stage, **(taxon or {}))] if stage else []))


class Surface(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = cockpit.Flight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.append(*example())
        self.f.page()

    def body(self, bid="2"):
        return next(b for b in self.f.page()["flight"]["science"]["bodies"] if b["body_id"] == bid)

    def test_cycle(self):
        f = self.f
        fix(f, 0, "Log")
        self.assertEqual(self.body()["cycles"][0]["progress"], 1)
        fix(f, 600, "Sample")
        fix(f, 173.5)
        b = self.body()
        (c,) = b["cycles"]
        self.assertEqual(
            (c["name"], c["progress"], c["distance_m"], c["base_cr"]), ("Fonticulua digitos", 2, 500, 1804100)
        )
        self.assertEqual(b["separation"]["distances_m"], [173, 426])
        self.assertEqual(b["separation"]["nearest_m"], 173)
        f.module.game = GameData(f.store)
        self.assertEqual(self.body(), b)
        q = Queries(f.module.game).page("exploration", "", None, 10, view="science")
        self.assertIn("Fonticulua digitos", json.dumps(q))
        self.assertNotIn("Latitude", json.dumps(q))
        self.assertNotIn("Longitude", json.dumps(q))
        f.clock += timedelta(seconds=6)
        self.assertEqual(self.body()["separation"], dict(reason="stale_status"))
        fix(f, 1250, "Sample")
        self.assertEqual(self.body()["cycles"][0]["state"], "collecting")
        f.append(event("Analyse"), event("Analyse"))
        f.append(event("Analyse"))
        (c,) = self.body()["cycles"]
        self.assertEqual((c["progress"], c["state"], len(c["steps"])), (3, "complete", 4))
        rebuild(f.store)
        self.assertEqual(self.body()["cycles"], [c])

    def test_partial_switch_and_ledger(self):
        f = self.f
        f.append(event("Sample"), event("Sample"))
        self.assertIsNone(self.body()["cycles"][0]["progress"])
        f.append(event("Log", Genus=BACT, Species="$unknown;"))
        a, b = self.body()["cycles"]
        self.assertEqual(a["state"], "interrupted")
        self.assertIsNone(b["distance_m"])
        f.append(event("Log", Body=3))
        self.assertFalse(any(c["current"] for c in self.body()["cycles"]))
        self.assertEqual(self.body("3")["cycles"][0]["progress"], 1)
        f.append(("LeaveBody", dict(SystemAddress=1, BodyID=3)))
        self.assertFalse(self.body("3")["cycles"][0]["current"])
        f.append(("FSDJump", dict(SystemAddress=2, StarSystem="Other")))
        self.assertFalse(f.page()["flight"]["science"]["bodies"])
        f.append(("FSDJump", dict(SystemAddress=1, StarSystem="Back")))
        self.assertFalse(self.body("3")["cycles"][0]["current"])

    def test_no_coordinates_or_mismatched_body(self):
        f = self.f
        f.append(event("Log"), event("Log"), event("Sample"), event("Sample"))
        f.clock += timedelta(seconds=3)
        fix(f, 801)
        b = self.body()
        self.assertEqual(b["cycles"][0]["progress"], 2)
        self.assertEqual(b["separation"]["reason"], "missing_sample_position")
        self.assertEqual(b["cycles"][0]["distance_m"], 500)

    def test_equal_timestamp_prefers_last_fix_before_scan_and_dateline(self):
        from marvin.edgpt.surface import distance

        self.assertAlmostEqual(
            distance((0, math.radians(179.9), 1000000), (0, math.radians(-179.9), 1000000)),
            math.radians(0.2) * 1000000,
            places=5,
        )
        f = self.f
        stamp = (f.clock + timedelta(seconds=2)).isoformat()
        fix(f, 4, timestamp=stamp)
        fix(f, 0, "Log", timestamp=stamp)
        fix(f, 1.5, timestamp=stamp)
        fix(f, 535.5)
        self.assertEqual(self.body()["separation"]["nearest_m"], 535)

    def test_scan_between_two_fixes_keeps_preceding_position_in_srv(self):
        f = self.f
        fix(f, 0)
        f.append(event("Log"))
        fix(f, 1.7)
        self.assertEqual(self.body()["separation"]["nearest_m"], 1)
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"]["nearest_m"], 535)
        rebuild(f.store)
        self.assertEqual(self.body()["separation"]["nearest_m"], 535)
        fix(f, 485.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"]["nearest_m"], 485)

    def test_closer_later_fix_beats_earlier_fix(self):
        f = self.f
        fix(f, 0)
        f.clock += timedelta(seconds=1)
        f.append(event("Log"))
        fix(f, 2)
        fix(f, 535.5)
        self.assertEqual(self.body()["separation"]["nearest_m"], 533)

    def test_same_time_codex_entry_cannot_move_sample_across_threshold(self):
        f = self.f
        stamp = (f.clock + timedelta(seconds=2)).isoformat()
        fix(f, 0, timestamp=stamp)
        scan = event("Log")
        entry = dict(SystemAddress=1, BodyID=2, Name=scan[1]["Variant"],
                     Latitude=0, Longitude=math.degrees(3 / 1000000))
        f.append(("CodexEntry", entry), scan)
        initial = self.body()["separation"]["nearest_m"]
        fix(f, 501.5)
        packet = f.page()["flight"]["exobiology"]
        self.assertEqual((initial, packet["nearest_m"], packet["ready"], packet["remaining_m"]),
                         (0, 501, True, 0))

    def test_codex_entry_alone_cannot_locate_sample(self):
        f = self.f
        scan = event("Log")
        entry = dict(SystemAddress=1, BodyID=2, Name=scan[1]["Variant"], Latitude=0, Longitude=0)
        f.append(("CodexEntry", entry), scan)
        fix(f, 501.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"], {"reason": "missing_sample_position"})

    def test_scan_with_sparse_status_prefers_nearest_fix_over_matching_codex(self):
        f = self.f
        fix(f, 0)
        f.clock += timedelta(seconds=8)
        scan = event("Log")
        entry = dict(SystemAddress=1, BodyID=2, Name=scan[1]["Variant"],
                     Latitude=0, Longitude=math.degrees(5 / 1000000))
        f.append(("CodexEntry", entry), scan)
        f.clock += timedelta(seconds=6)
        fix(f, 14)
        self.assertEqual(self.body()["separation"]["nearest_m"], 0)
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"]["nearest_m"], 521)
        rebuild(f.store)
        self.assertEqual(self.body()["separation"]["nearest_m"], 521)

    def test_sparse_status_without_matching_codex_uses_nearest_fix(self):
        f = self.f
        fix(f, 0)
        f.clock += timedelta(seconds=8)
        scan = event("Log")
        entry = dict(SystemAddress=1, BodyID=2, Name=scan[1]["Variant"],
                     Latitude=0, Longitude=math.degrees(5 / 1000000))
        wrong = (dict(BodyID=3), dict(SystemAddress=2), dict(Name="other"), dict(Latitude=91))
        f.append(*[("CodexEntry", entry | change) for change in wrong], scan)
        f.clock += timedelta(seconds=6)
        fix(f, 14)
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"]["nearest_m"], 521)

    def test_first_field_can_start_while_stationary_and_survive_second_scan(self):
        from datetime import datetime
        from unittest.mock import Mock, patch
        from marvin.edgpt.terminal import publish

        f = self.f
        m = f.module
        m.game_process, m.flight_feed = Mock(), Mock()
        m.collector, m.last_field = f.collector, None
        fix(f, 0)
        first = f.clock.isoformat()
        f.clock += timedelta(seconds=20)
        f.append(event("Log"))

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return f.clock

        with patch("datetime.datetime", Clock):
            publish(m)
            self.assertEqual(m.last_field["nearest_m"], 0)
            self.assertEqual(m.last_field["source_time"], first)
            # The next on-foot observation is at the next sampling site.
            f.clock += timedelta(minutes=2)
            fix(f, 535.5)
            publish(m)
            self.assertEqual(m.last_field["nearest_m"], 535)
            f.clock += timedelta(seconds=78)
            f.scan()
            publish(m)
            self.assertEqual((m.last_field["quality"], m.last_field["nearest_m"]), ("held", 535))
            f.append(event("Sample"))
            publish(m)
            self.assertEqual([p["metres"] for p in m.last_field["distances_m"]], [535, 0])
            fix(f, 545.75, Flags=(1 << 21) | (1 << 26), Flags2=0)
            publish(m)
            self.assertEqual(m.last_field["nearest_m"], 10)

    def test_nearest_eligible_fix_ignores_invalid_and_other_body(self):
        f = self.f
        fix(f, 0)
        fix(f, 4, "Log", BodyName="Other")
        fix(f, 5, Flags=0)
        fix(f, 535.5)
        self.assertEqual(self.body()["separation"]["nearest_m"], 535)

    def test_position_validation(self):
        f = self.f
        fix(f, 0, "Log")
        for change in [
            dict(BodyName="Other"),
            dict(BodyID=1),
            dict(Flags=0),
            dict(PlanetRadius=-1),
            dict(Latitude=True),
            dict(Longitude=181),
            dict(SystemAddress=2),
        ]:
            fix(f, 100, **change)
            self.assertNotIn("nearest_m", self.body()["separation"])
        fix(f, 550.5)
        self.assertEqual(self.body()["separation"]["nearest_m"], 550)

    async def test_private_marks(self):
        g = GalaxySearch(self.f.module)
        fields = dict(pilot=self.f.page()["flight"]["context"], body_id="2", system_address="1")
        for genus in [BACT, "", BACT]:
            await g.command(ipc("mark", **fields, genus=genus, skipped=True))
        rebuild(self.f.store)
        self.f.module.game = GameData(self.f.store)
        self.assertEqual(self.body()["skipped_genera"], [BACT])
        self.assertTrue(self.body()["skipped"])
        self.assertFalse(self.body("3")["skipped"])
        for bad in [
            dict(pilot="f" * 64),
            dict(body_id="7"),
            dict(genus="$invalid;"),
            dict(system_address="3"),
        ]:
            with self.assertRaises(ValueError):
                await g.command(ipc("mark", **(fields | bad), skipped=True))
        for genus in ["", BACT]:
            await g.command(ipc("mark", **fields, genus=genus, skipped=False))
        self.assertFalse(self.body()["skipped"])
        self.assertFalse(self.body()["skipped_genera"])

    def test_sampling_hud_and_threshold(self):
        from marvin.ui.flight_state import FlightState

        f = self.f
        state = FlightState()

        def render(reset=False):
            page = f.page()
            now = f.clock.timestamp()
            state.accept(page["flight"], now=now, reset=reset)
            state.admit(page["cards"], now=now, duration=5)
            return state.view(now)["primary"]

        render()
        fix(f, 0, "Log")
        card = render()
        self.assertEqual(card["level"], 2)
        self.assertEqual(card["instrument"]["value"], "1 / 3")
        self.assertIn("500", card["instrument"]["state"])
        fix(f, 426.5)
        self.assertIn("74 м", render()["instrument"]["state"])
        fix(f, 505)
        self.assertIn("Порог", render()["instrument"]["state"])
        fix(f, 510, Flags=0)
        self.assertIsNone(render())
        fix(f, 600, "Sample")
        self.assertEqual(render()["instrument"]["value"], "2 / 3")
        fix(f, 1120)
        self.assertIsNone(render(reset=True))
        self.assertIsNone(render())
        f.append(event("Analyse"))
        self.assertEqual(render()["instrument"]["value"], "3 / 3")

    def test_reference_catalogue_and_article_allowlist(self):
        from marvin.edgpt.edexo import article, identify, photographs

        for genus, g in catalogue()["genera"].items():
            for species in g["species"]:
                self.assertTrue(species["appearance_ru"] and species["tokens"])
                for symbol in species["tokens"]:
                    self.assertIs(identify(dict(genus=genus, species=symbol.upper())), species)
        self.assertIsNone(
            identify(
                dict(genus=FONT, species="$Codex_Ent_NotInReference_Name;", species_name="Fonticulua digitos")
            )
        )
        self.assertEqual(article(FONT), "https://canonn.science/codex/fonticulua/")
        self.assertIsNone(article("https://example.invalid"))
        self.assertFalse(photographs(FONT, "fonticulua_fonticulua_fluctus", ""))
        self.assertFalse(photographs(FONT, "electricae_electricae_pluma", ""))
        self.assertFalse(photographs(FONT, "", ""))
        self.assertFalse(photographs(FONT, "../photos/gec-74-059.jpg", ""))

    def test_exact_species_and_colour(self):
        from marvin.edgpt.edexo import photographs

        genus = "$Codex_Ent_Fungoids_Genus_Name;"
        species = "fungoida_fungoida_gelata"
        mulberry = "$Codex_Ent_Fungoids_04_Molybdenum_Name;"
        direct, *examples = photographs(genus.lower(), species, mulberry)
        self.assertTrue(direct["exact"])
        self.assertEqual(direct["colour"], "Mulberry")
        self.assertEqual(len(examples), 3)
        self.assertFalse(any(p["exact"] for p in examples))
        green = photographs(genus, species, "$Codex_Ent_Fungoids_04_Niobium_Name;")
        self.assertTrue(green[0]["exact"])
        self.assertEqual(green[0]["author"], "CMDR Falrenica")
        self.assertEqual(green[0]["colour"], "Green")
        self.assertFalse(any(p["exact"] for p in photographs(genus, species, "unknown")))
        self.f.append(event("Log", Genus=genus, Species="$Codex_Ent_Fungoids_04_Name;", Variant=mulberry))
        cycle = self.body()["cycles"][0]
        self.assertEqual(cycle["id"], species)
        self.assertEqual(photographs(cycle["genus"], cycle["id"], cycle["variant"])[0], direct)
        mcp = Queries(self.f.module.game).page("exploration", "", None, 10, view="science")
        for value in (self.body(), mcp):
            self.assertNotIn("file:", json.dumps(value))
            self.assertNotIn("gec-", json.dumps(value))
            self.assertNotIn("edexo-", json.dumps(value))

    def test_bundled_photographs(self):
        from hashlib import sha256
        from pathlib import Path

        from PySide6.QtGui import QImageReader

        from marvin.edgpt import edexo

        directory = Path(edexo.__file__).with_name("photos")
        sources = catalogue()["photos"]
        self.assertEqual(sum(len(g["species"]) for g in catalogue()["genera"].values()), 117)
        self.assertEqual(len({p["species_id"] for p in sources}), 83)
        self.assertEqual(len([p for p in sources if p["file"].startswith("gec-")]), 33)
        added = [p for p in sources if p["file"].startswith("edexo-")]
        self.assertEqual(len(added), 157)
        self.assertEqual(len({p["species_id"] for p in added}), 75)
        by_name = {p["file"]: p for p in added}
        self.assertEqual(
            by_name["edexo-sinuous-tubers-prasinum.jpg"]["species_id"],
            "sinuous_tuber_sinuous_tubers_prasinum",
        )
        self.assertEqual(
            by_name["edexo-rubeum-bioluminescent-anemone.jpg"]["species_id"], "anemone_rubeum_bioluminescent"
        )
        self.assertEqual(len({p["original_sha256"] for p in added}), 157)
        self.assertEqual(len({p["variant_token"] for p in added if p["colour"]}), 150)
        self.assertEqual(len({p["file"] for p in sources}), len(sources))
        self.assertEqual(len({p["sha256"] for p in sources}), len(sources))
        self.assertEqual({p.name for p in directory.iterdir()}, {p["file"] for p in sources})
        for row in sources:
            name = row["file"]
            with self.subTest(name=name):
                genus = row["genus_token"]
                species = next(
                    s for s in catalogue()["genera"][genus]["species"] if s["id"] == row["species_id"]
                )
                variant = row["variant_token"]
                if variant:
                    self.assertTrue(
                        any(variant.startswith(t.removesuffix("name;")) for t in species["tokens"])
                    )
                files = edexo.photographs(genus, species["id"], variant or "")
                path = directory / name
                self.assertIn(path.as_uri(), [p["file"] for p in files])
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), row["sha256"])
                if name.startswith("gec-"):
                    self.assertTrue(row["source_url"].startswith("https://edastro.com/gec/view/"))
                    self.assertTrue(row["original"].startswith("https://edastro.com/"))
                    self.assertEqual(row["permission"], "CC BY-NC-SA 3.0")
                else:
                    self.assertTrue(name.startswith("edexo-"))
                    self.assertEqual(row["collection"], "EDEXO · Bahuckel")
                    self.assertEqual(row["author"], "CMDR Falrenica")
                    self.assertEqual(row["source_url"], "https://bahuckel.com/projects/edexo-compare")
                    self.assertTrue(row["original"].startswith("CMDR Falrenica - Bahuckel/"))
                    self.assertRegex(row["original_sha256"], r"^[0-9a-f]{64}$")
                    self.assertEqual(row["permission"], "С разрешения автора для Marvin")
                    self.assertEqual(bool(variant), bool(row["colour"]))
                    self.assertLessEqual(QImageReader(str(path)).size().width(), 1600)
                self.assertTrue(row["author"] and row["title"])
                self.assertFalse(QImageReader(str(path)).read().isNull())

    def test_partial_log_and_scan_only_body_zero(self):
        self.f.append(event("Analyse", Body=0, SystemAddress=23))
        self.f.append(("FSDJump", dict(SystemAddress=23, StarSystem="Other")))
        self.f.append(event("Log", Body=0, SystemAddress=23))
        b = self.body("0")
        self.assertEqual(b["cycles"][0]["state"], "complete")
        self.assertIsNone(b["name"])

    def test_no_live_distance_on_wrong_profile(self):
        f = self.f
        fix(f, 0, "Log")
        fix(f, 700.5)
        self.assertEqual(self.body()["separation"]["nearest_m"], 700)
        f.store.run(
            lambda db: db.execute(
                "UPDATE observations SET commander='other' WHERE seq=(SELECT max(seq) FROM observations WHERE kind='event')"
            )
        )
        self.assertNotIn("nearest_m", self.body()["separation"])

    def test_measurement_unknown_when_not_on_planet(self):
        fix(self.f, 0, "Log", Flags2=1)
        # No eligible on-foot fix in the scan window. The SRV can only
        # supply the current position.
        fix(self.f, 700, Flags=(1 << 21) | (1 << 26), Flags2=0)
        self.assertEqual(self.body()["separation"]["reason"], "missing_sample_position")

    def test_status_does_not_recalculate_planet_rules(self):
        from unittest.mock import patch

        fix(self.f, 0, "Log")
        self.body()
        with patch("marvin.edgpt.science.estimate", side_effect=AssertionError("unexpected recalculation")):
            fix(self.f, 625.5)
            self.assertEqual(self.body()["separation"]["nearest_m"], 625)


class Upgrade(unittest.TestCase):
    def test_v6_backup_private_marks_and_downgrade(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import pysqlite3

        from marvin.core.storage import Store
        from marvin.edgpt.descriptor import SCHEMA

        root = Path(self.enterContext(TemporaryDirectory()))
        old = {"edgpt": (SCHEMA[0], SCHEMA[1][:6])}
        with closing(Store(root, "edgpt", schemas=old)) as store:
            store.run(
                lambda db: db.execute("INSERT INTO knowledge_galaxy VALUES(1,'s','favorite','k','{}','t')")
            )
        with closing(Store(root, "edgpt")) as store:
            self.assertEqual(store.db.execute("SELECT kind FROM knowledge_galaxy").fetchone()[0], "favorite")
            store.run(lambda db: db.execute("INSERT INTO knowledge_surface VALUES('s','1','0','')"))
        with closing(Store(root, "edgpt")) as store:
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM knowledge_surface WHERE scope='s'").fetchone()[0], 1
            )
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM knowledge_surface WHERE scope='t'").fetchone()[0], 0
            )
        with closing(pysqlite3.connect(root / "backups/before-v6/edgpt.sqlite")) as backup:
            self.assertEqual(backup.execute("pragma user_version").fetchone()[0], 6)
        with self.assertRaises(ValueError):
            Store(root, "edgpt", schemas=old)


class TerminalPages(unittest.TestCase):
    def setUp(self):
        self.f = cockpit.Flight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.append(*example())
        self.context = self.f.page()["flight"]["context"]

    def read(self, view="planets", **fields):
        cmd = self.f.cmd.model_copy(update=dict(view=view, context=self.context, **fields))
        return self.f.tracker.read(cmd, self.f.clock)

    def test_explicit_zero_unknown_and_large_paging(self):
        self.f.append(*(survey(i)[0] for i in range(10, 68)))
        row = survey(10)[1][1]
        row["Signals"][0]["Count"] = 0
        self.f.append(("FSSBodySignals", row))
        first = self.read()
        second = self.read(offset=first["cursor"], page_revision=first["revision"])
        rows = {b["id"]:b for b in first["rows"] + second["rows"]}
        self.assertEqual(len(rows), 61)
        self.assertEqual(rows["10"]["bio"], 0)
        self.assertIsNone(rows["11"]["bio"])
        self.assertIsNone(first["system"]["progress"])
        self.assertIsNone(rows["11"]["forecast"]["upper"])
        self.f.append(("SAAScanComplete", dict(SystemAddress=1, BodyID=11)))
        self.assertEqual(self.read(page_revision=first["revision"])["error"], "stale_page")
        self.context = "different"
        self.assertEqual(self.read()["error"], "scope_changed")

    def test_distinct_footfall_and_visits(self):
        def planet():
            return next(b for b in self.read()["rows"] if b["id"] == "2")
        body = dict(SystemAddress=1, BodyID=2)
        self.f.append(survey(2, WasFootfalled=True)[0], ("Touchdown", dict(body, PlayerControlled=False)),
                      ("Disembark", dict(body, OnStation=True, OnPlanet=True)))
        p = planet()
        self.assertEqual((p["first_footfall"],p["landed"],p["foot"]), (True,"absent","absent"))
        self.f.append(("Disembark", dict(body, OnPlanet=True, SRV=True)))
        self.assertEqual(planet()["foot"], "seen")
        self.assertEqual(planet()["landed"], "absent")
        self.f.append(("Touchdown", dict(body, PlayerControlled=True)))
        self.f.module.game = GameData(self.f.store)
        self.assertEqual(planet()["landed"], "seen")
        self.assertIn("Disembark", [e["event"] for e in self.read("journal")["rows"]])

    def test_boundaries_and_same_body(self):
        f = self.f
        fix(f, 0, "Log")
        f.append(("ApproachBody", dict(SystemAddress=1, BodyID=2)))
        for d, ready, left in [(412.5,False,88), (499.99,False,1), (500,True,0), (500.01,True,0), (0,False,500)]:
            fix(f, d)
            packet = f.page()["flight"]["exobiology"]
            self.assertEqual((packet["ready"], packet["remaining_m"]), (ready,left))
            self.assertEqual(packet["nearest_probe_id"], packet["distances_m"][0]["probe_id"])
            self.assertNotIn("Latitude", json.dumps(packet))
        fix(f, 600, "Sample")
        fix(f, 700)
        p = f.page()["flight"]["exobiology"]
        self.assertEqual(p["nearest_probe_id"],p["distances_m"][1]["probe_id"])
        fix(f, 1200, "Sample")
        self.assertEqual(f.page()["flight"]["exobiology"]["quality"],"analysis")
        self.assertEqual(self.read("sets")["expedition_summary"]["partial_samples"],3)
        f.append(event("Analyse"))
        self.assertIsNone(f.page()["flight"].get("exobiology"))
        self.assertEqual(self.read("sets")["expedition_summary"]["aboard"],1804100)

    def test_movement_does_not_wait_for_journal_inventory(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock, patch
        from marvin.edgpt.terminal import position_observed, publish

        f = self.f
        f.clock = datetime.now(UTC) - timedelta(seconds=3)
        f.module.flight_feed = Mock()
        f.module.collector = f.collector
        f.module.last_field = None
        f.collector.on_status = lambda db, seq: position_observed(f.module, db, seq)
        fix(f, 0, "Log")
        publish(f.module)
        self.assertEqual(f.module.last_field["count"], 1)
        f.module.flight_feed.reset_mock()
        from marvin.edgpt import collector
        read = collector.sidecar
        discover = f.collector.discover

        def before_commit(db, source, path, owner, retry_partial=False):
            result = read(db, source, path, owner, retry_partial)
            if path.name == "Status.json":
                self.assertTrue(db.in_transaction)
                f.module.flight_feed.send.assert_called_once()
            return result

        def inventory(db, *args):
            # An unrelated directory traversal can take longer than a frame
            # budget. The new fix must already be public before that work.
            f.module.flight_feed.send.assert_called_once()
            packet, stamp = f.module.flight_feed.send.call_args.args
            self.assertEqual(stamp, f.collector.received_ns)
            self.assertEqual((packet["nearest_m"], packet["remaining_m"]), (412, 88))
            return discover(db, *args)

        with patch.object(collector, "sidecar", before_commit), patch.object(f.collector, "discover", inventory):
            fix(f, 412.5)
        publish(f.module)
        f.module.flight_feed.send.assert_called_once()

    def test_field_slot_contention_and_pending_journal(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock
        from marvin.edgpt.terminal import position_observed, publish

        f = self.f
        f.clock = datetime.now(UTC) - timedelta(seconds=3)
        f.module.flight_feed = Mock()
        send = f.module.flight_feed.send
        f.module.collector = f.collector
        f.module.last_field = None
        f.collector.on_status = lambda db, seq: position_observed(f.module, db, seq)
        fix(f, 0, "Log")
        send.assert_not_called()  # A Status alone cannot start a cycle.
        publish(f.module)
        cycle = f.module.last_field["cycle_id"]
        send.reset_mock()
        send.side_effect = [False, True]
        fix(f, 413.5)
        self.assertFalse(send.call_args.kwargs["wait"])
        self.assertEqual(f.module.last_field["nearest_m"], 0)
        publish(f.module)
        self.assertTrue(send.call_args.kwargs["wait"])
        self.assertEqual(f.module.last_field["nearest_m"], 413)
        self.assertEqual(f.module.last_field["cycle_id"], cycle)
        send.reset_mock(side_effect=True)
        with f.file.open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(dict(event="LeaveBody", SystemAddress=1, BodyID=2,
                                          timestamp=f.clock.isoformat())) + "\n")
        while f.collector.tick(0):
            pass
        fix(f, 600)
        send.assert_not_called()  # Unprojected LeaveBody must win.
        publish(f.module)
        self.assertIsNone(send.call_args.args[0])
        self.assertIsNone(f.module.last_field)

    def test_held_position_requires_continuous_source_and_process(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock, patch
        from marvin.edgpt.terminal import publish

        f = self.f
        m = f.module
        m.game_process, m.flight_feed = Mock(), Mock()
        m.collector, m.last_field = f.collector, None
        f.clock = datetime.now(UTC) - timedelta(seconds=3)
        fix(f, 0, "Log")
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        publish(m)
        first = m.last_field
        self.assertEqual((first["nearest_m"], first["quality"]), (535, "fresh"))
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)
        publish(m)
        latest = m.last_field
        self.assertEqual(latest["position_changed_at"], first["position_changed_at"])
        self.assertNotEqual(latest["source_time"], first["source_time"])

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return f.clock + timedelta(seconds=7)

        with patch("datetime.datetime", Later):
            f.scan()
            publish(m)
            self.assertEqual(m.last_field["quality"], "held")
            self.assertEqual(m.last_field["observation_seq"], latest["observation_seq"])
            self.assertEqual(m.last_field["nearest_m"], 535)
            self.assertTrue(m.last_field["ready"])
            m.game_process.is_running.return_value = False
            publish(m)
            self.assertIsNone(m.last_field)
            m.game_process.is_running.return_value = True
            publish(m)
            self.assertEqual(m.last_field["quality"], "stale")
            self.assertIsNone(m.last_field["ready"])

    def test_status_replacement_during_collector_read(self):
        from marvin.edgpt.collector import open_snapshot

        path = self.f.module.source
        temp = path.with_suffix(".tmp")
        previous = b'{"event":"Status","Longitude":1}'
        current = b'{"event":"Status","Longitude":2}'
        path.write_bytes(previous)
        temp.write_bytes(current)
        with open_snapshot(path) as reader:
            replace_status(temp, path)
            self.assertEqual(path.read_bytes(), current)
            self.assertEqual(reader.read(), previous)
            self.assertFalse(temp.exists())

    def test_science_and_hud_hold_the_same_fix_only_while_confirmed(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock
        from marvin.core.modules import EventBus
        from marvin.edgpt.module import EDGPT
        from marvin.edgpt.terminal import publish

        f = self.f
        m = EDGPT(f.store, EventBus(), f.logs)
        m.game_running, m.game_process = True, Mock()
        m.collector, m.flight_feed = f.collector, Mock()
        f.clock = datetime.now(UTC) - timedelta(minutes=2)
        fix(f, 0, "Log")
        fix(f, 535.5, Flags=(1 << 21) | (1 << 26), Flags2=0)

        def verify(expected):
            publish(m)
            page = m.queries.page("exploration", "", None, 10, view="science")
            body = next(r["value"] for r in page["rows"] if r["key"] == "2")
            self.assertEqual(body["separation"].get("nearest_m"), expected)
            self.assertEqual(m.last_field["nearest_m"], expected)

        verify(535)
        f.collector.checked_ns -= 10_000_000_000
        verify(None)
        f.scan()
        verify(535)
        m.source.unlink()
        f.scan()
        verify(None)

    def test_inflight_status_read_does_not_block_game_deletion(self):
        from marvin.edgpt.collector import open_snapshot

        path = self.f.module.source
        path.write_bytes(b'{"event":"Status"}')
        with open_snapshot(path) as stream:
            path.unlink()
            self.assertEqual(stream.read(), b'{"event":"Status"}')
        self.assertFalse(path.exists())

    def test_status_and_projection_share_a_single_durable_commit(self):
        from marvin.edgpt.projections import advance_page
        f = self.f
        fix(f, 0, "Log")
        path = f.module.source
        data = json.loads(path.read_bytes())
        path.write_text(json.dumps(dict(data, Longitude=0.024)))
        trace = []
        f.store.db.set_trace_callback(trace.append)
        try:
            self.assertFalse(f.collector.read_status(advance_page))
        finally:
            f.store.db.set_trace_callback(None)
        self.assertEqual(trace.count("COMMIT"), 1)
        with f.store.reader() as db:
            rev, latest = db.execute(
                "SELECT revision, (SELECT max(seq) FROM observations) FROM projection_control"
            ).fetchone()
        self.assertEqual(rev, latest)
        self.assertEqual(rev, f.collector.continuous_seq)

    def test_status_notification_during_truncate_never_resets_arc(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock, patch
        from marvin.edgpt.collector import parse
        from marvin.edgpt.terminal import publish

        f = self.f
        m = f.module
        m.collector, m.last_field = f.collector, None
        m.game_process, m.flight_feed = Mock(), Mock()
        f.clock = datetime.now(UTC) - timedelta(seconds=3)
        fix(f, 0, "Log")
        fix(f, 426.5)
        publish(m)
        f.collector.on_status = Mock()
        next_fix = json.loads(m.source.read_bytes())
        next_fix.update(Longitude=math.degrees(430.5 / 1000000), timestamp=datetime.now(UTC).isoformat())

        def finish_write(raw):
            if not raw:
                m.source.write_text(json.dumps(next_fix))
            return parse(raw)

        m.source.write_bytes(b"")
        with patch("marvin.edgpt.collector.parse", finish_write):
            f.scan()
        publish(m)
        self.assertEqual((m.last_field["quality"], m.last_field["nearest_m"]), ("fresh", 430))
        f.collector.on_status.assert_called_once()
        m.source.write_bytes(b"{")
        f.scan()
        publish(m)
        self.assertEqual(m.last_field["quality"], "missing")
        self.assertIsNone(m.last_field["ready"])

    def test_rewriting_old_bytes_does_not_verify_stationary_position(self):
        from datetime import UTC, datetime
        from unittest.mock import Mock
        from marvin.edgpt.terminal import publish

        f = self.f
        m = f.module
        m.game_process, m.flight_feed = Mock(), Mock()
        m.collector, m.last_field = f.collector, None
        f.clock = datetime.now(UTC) - timedelta(seconds=3)
        fix(f, 0, "Log")
        fix(f, 535.5)
        publish(m)
        seq = m.last_field["observation_seq"]
        self.assertIsNotNone(m.last_field["checked_ns"])
        replacement = m.source.with_suffix(".tmp")
        replacement.write_bytes(m.source.read_bytes())
        replacement.replace(m.source)
        f.scan()
        publish(m)
        self.assertEqual(m.last_field["observation_seq"], seq)
        self.assertNotIn("checked_ns", m.last_field)
        self.assertIsNone(f.collector.continuous_seq)
        fix(f, 545, Flags=0)
        publish(m)
        self.assertEqual(m.last_field["quality"], "invalid")
        self.assertIsNone(m.last_field["ready"])

    def test_bullaris_late_sample_and_unattributed_cargo_on_replay(self):
        from test_edgpt_expedition import SALE, scan

        f = self.f
        taxon = dict(Genus=BACT, Species="$Codex_Ent_Bacterial_10_Name;",
                     Species_Localised="Bacterium Bullaris", Variant="$Codex_Ent_Bacterial_10_A_Name;")
        fix(f, 0, "Log", taxon=taxon)
        self.assertEqual(f.page()["flight"]["exobiology"]["threshold_m"], 500)
        fix(f, 612, "Sample", taxon=taxon)
        f.append(event("Analyse", **taxon))
        f.append(event("Sample", **taxon))
        self.assertIsNone(f.page()["flight"].get("exobiology"))
        ledger = self.read("sets")["expedition_summary"]
        public = Queries(f.module.game).page("exploration", "", None, 50, view="expedition")
        summary = next(r["value"] for r in public["rows"] if r["kind"] == "expedition_summary")
        self.assertEqual((ledger["aboard_base_cr"], ledger["unfinished_sets"]), (1152500, 0))
        self.assertEqual((summary["base_cr"], summary["maximum_cr"]), (ledger["aboard"], 5762500))

        f.append(scan(body=3), scan(body=4))
        f.append(("SellOrganicData", dict(MarketID=11, BioData=[SALE])))
        ledger = self.read("sales")["expedition_summary"]
        self.assertEqual((ledger["sold"], ledger["aboard"], ledger["aboard_unknown"]), (12077500, 1152500, 2))
        self.assertIsNone(ledger["aboard_base_cr"])
        f.append(("Died", {}))
        ledger = self.read("sets")["expedition_summary"]
        self.assertEqual((ledger["sold"], ledger["aboard"], ledger["aboard_unknown"]), (12077500, None, 3))
        rebuild(f.store)
        f.module.game = GameData(f.store)
        self.assertEqual(self.read("sets")["expedition_summary"], ledger)

    def test_receipt_with_no_lines_does_not_confirm_zero(self):
        self.f.append(("SellOrganicData", dict(MarketID=11, BioData=[])))
        page = self.read("sales")
        summary = page["expedition_summary"]
        self.assertEqual(summary["sold_unknown"], 1)
        self.assertIsNone(summary["sold"])
        self.assertIsNone(summary["earned_cr"])
        self.assertIsNone(summary["bonus"])
        self.assertFalse(page["rows"])

    def test_receipt_identity_partial_bonus_and_gap(self):
        from test_edgpt_expedition import SALE
        receipt = ("SellOrganicData",dict(MarketID=11, BioData=[SALE]))
        self.f.append(receipt, receipt)
        partial = dict(SALE)
        del partial["Bonus"]
        self.f.append(("SellOrganicData",dict(MarketID=12, BioData=[partial])))
        page = self.read("sales")
        self.assertEqual(len(page["rows"]), 2)
        summary = page["expedition_summary"]
        self.assertEqual((summary["sold"],summary["sold_unknown"]), (SALE["Bonus"]+SALE["Value"],1))
        self.assertIsNone(summary["earned_cr"])
