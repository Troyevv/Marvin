"""Reconstruction of the X1 portion of #123. No personal logs or real replay attached."""

import unittest

import test_edgpt_cockpit as cockpit
from marvin.edgpt.edexo import catalogue
from marvin.edgpt.live import Cockpit
from marvin.edgpt.projections import rebuild
from marvin.edgpt.queries import Queries

SYSTEM = "Plaa Eurk WO-I d9-15"
FONT = "$Codex_Ent_Fonticulus_Genus_Name;"
BACT = "$Codex_Ent_Bacterial_Genus_Name;"


def signals(n):
    return [dict(Type="$SAA_SignalType_Biological;", Count=n)]


def survey(bid=2, dss=False, **extra):
    site = dict(SystemAddress=1, BodyName=SYSTEM + " B 1 " + chr(97 + bid), BodyID=bid)
    scan = dict(
        site,
        PlanetClass="Icy body",
        Landable=True,
        SurfaceGravity=0.980665,
        SurfaceTemperature=107,
        DistanceFromArrivalLS=117100 + bid,
        Atmosphere="thin methane atmosphere",
        AtmosphereType="Methane",
        WasFootfalled=False,
        WasDiscovered=True,
        Parents=[dict(Planet=1)],
    )
    rows = [("Scan", scan | extra), ("FSSBodySignals", dict(site, Signals=signals(2)))]
    if dss:
        rows.append(
            (
                "SAASignalsFound",
                dict(
                    site,
                    Signals=signals(2),
                    Genuses=[
                        dict(Genus=FONT, Genus_Localised="Фонтикула"),
                        dict(Genus=BACT),
                        dict(Genus=FONT),
                    ],
                ),
            )
        )
    return rows


def example():
    return [
        ("Location", dict(SystemAddress=1, StarSystem=SYSTEM)),
        ("FSSDiscoveryScan", dict(BodyCount=24, Progress=0.29, SystemAddress=1)),
        ("Scan", dict(BodyID=0, StarType="G", SystemAddress=1, BodyName=SYSTEM)),
        *[
            ("Scan", dict(BodyID=i, PlanetClass="Rocky body", SystemAddress=1, BodyName=SYSTEM + str(i)))
            for i in (1, 5, 6)
        ],
        *survey(2, True),
        *survey(3),
        *survey(4),
    ]


class Science(unittest.TestCase):
    def setUp(self):
        self.f = cockpit.Flight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def read(self):
        return self.f.page()["flight"]["science"]

    def test_stages_and_units(self):
        self.assertEqual(self.read()["state"], "unobserved")
        self.f.append(
            ("FSSDiscoveryScan", dict(SystemAddress=1, BodyCount=2, NonBodyCount=3, Progress=0.5)),
            ("Scan", dict(BodyID=0, StarType="G", SystemAddress=1, BodyName="A")),
            ("Scan", dict(BodyID=6, BodyName="Belt Cluster 1", SystemAddress=1)),
        )
        p = self.read()
        self.assertEqual((p["scanned"], p["state"], p["signals"]), (1, "partial", None))
        self.f.append(("FSSAllBodiesFound", dict(SystemAddress=1, Count=2)))
        self.assertEqual(self.read()["state"], "empty")
        self.f.append(*survey(), *survey())
        (b,) = self.read()["bodies"]
        self.assertAlmostEqual(b["gravity_g"], 0.1)
        self.assertEqual(
            (b["arrival_ls"], b["landable"], b["discovered"], b["mapped"], b["footfalled"]),
            (117102, True, True, None, False),
        )
        self.assertEqual(b["signals"], 2)

    def test_replay_dss_switch_and_mcp(self):
        self.f.append(*example())
        result = self.f.page()
        p = result["flight"]["science"]
        self.assertEqual((p["scanned"], p["total"], p["signals"]), (7, 24, 6))
        self.assertEqual(len([c for c in result["cards"] if c["category"] == "exploration"]), 1)
        b = p["bodies"][0]
        self.assertEqual(b["siblings"], ["3", "4"])
        self.assertEqual(len(b["genera"]), 2)
        self.assertEqual(b["genera"][0]["localized"], "Фонтикула")
        self.assertIn("Fonticulua digitos", [s["name"] for s in b["estimate"]["candidates"]])
        self.assertEqual(b["observations"], [])
        q = Queries(self.f.module.game)
        page = q.page("exploration", "", None, 1, view="science")
        self.assertEqual(page["rows"][0]["kind"], "science_summary")
        self.f.tracker = Cockpit(self.f.module)
        self.assertEqual(p, self.read())
        rebuild(self.f.store)
        self.assertEqual(p, self.read())
        self.f.append(("FSDJump", dict(StarSystem="Elsewhere", SystemAddress=2)), *survey(9))
        self.assertEqual(self.read()["bodies"], [])
        rows = q.page("exploration", "", page["next_cursor"], 10, view="science")["rows"]
        self.assertEqual(rows[0]["value"], b)

    def test_unknown_and_observed(self):
        self.f.append(
            *survey(2, True, AtmosphereType=None, Landable=None),
            ("SAAScanComplete", dict(BodyID=2, SystemAddress=1, ProbesUsed=3, EfficiencyTarget=5)),
        )
        (b,) = self.read()["bodies"]
        self.assertIsNone(b["estimate"])
        self.assertEqual((b["probes"], b["efficiency_target"]), (3, 5))
        organic = dict(
            SystemAddress=1,
            Body=2,
            Genus=FONT,
            Species="$s;",
            Species_Localised="Fonticulua Digitos",
            Variant="$v;",
            Variant_Localised="Blue",
        )
        self.f.append(
            *survey(),
            ("ScanOrganic", dict(organic, ScanType="Sample")),
            ("ScanOrganic", dict(organic, ScanType="Analyse")),
        )
        (b,) = self.read()["bodies"]
        (obs,) = b["observations"]
        self.assertEqual((obs["genus"], obs["species"], obs["variant"]), (FONT, "$s;", "$v;"))
        self.assertTrue(any(i["observed"] for i in b["estimate"]["candidates"]))

    def test_reference(self):
        genera = catalogue()["genera"]
        self.assertEqual(len(genera), 21)
        rows = {s["name"]: s for g in genera.values() for s in g["species"]}
        self.assertEqual(len(rows), 117)
        self.assertEqual(rows["Fonticulua digitos"]["base_cr"], 1804100)
        self.assertEqual(rows["Fonticulua digitos"]["distance_m"], 500)
        self.assertEqual(rows["Stratum tectonicas"]["base_cr"], 19010800)

    def test_science_hud_dedup_selection_and_suppression(self):
        from marvin.ui.flight_state import FlightState

        state = FlightState()
        state.restrict({"exploration", "navigation", "warnings"})

        def accept():
            reply = self.f.page()
            stamp = self.f.clock.timestamp()
            state.accept(reply["flight"], now=stamp)
            state.admit(reply["cards"], duration=5, now=stamp)
            return state.view(stamp)["primary"]

        self.f.append(*example())
        card = accept()
        self.assertIn("/dss/", card["semantic_key"])
        state.presented(card["semantic_key"], now=self.f.clock.timestamp())
        before = next(iter(state.transients.values())).until
        self.f.append(survey(2, True)[-1])
        accept()
        self.assertEqual(next(iter(state.transients.values())).until, before)
        state.select_body("2", "2")
        self.assertFalse(state.science_pending)
        state.select_body("1", "2")
        state.return_to_game(5)
        self.assertEqual(state.view()["primary"]["selected_body"], "2")
        state.restrict(set())
        self.f.append(*survey(6))
        self.assertIsNone(accept())
        state.restrict({"exploration", "warnings"})
        self.assertIsNone(accept())
        self.f.append(("Touchdown", dict(SystemAddress=1, BodyID=2, PlayerControlled=True)))
        self.assertIn("/Touchdown/", accept()["semantic_key"])
        self.f.append(("FSDJump", dict(SystemAddress=22, StarSystem="B")))
        self.assertIsNone(accept())
        self.assertNotIn("science_body", state.ui)

    def test_range_one_per_genus_and_unsupported_conditions(self):
        self.f.append(*survey(2, True, SurfaceGravity=5.9))
        (b,) = self.read()["bodies"]
        self.assertFalse(any(i["genus"] == FONT for i in (b["estimate"] or {}).get("candidates", [])))
        self.f.append(*survey(2, True, AtmosphereType="Argon", Atmosphere="thin argon atmosphere"))
        (b,) = self.read()["bodies"]
        self.assertFalse(any(i["genus"] == FONT for i in (b["estimate"] or {}).get("candidates", [])))
        self.f.append(
            *survey(
                2,
                True,
                AtmosphereType="Argon",
                Atmosphere="thin argon atmosphere",
                AtmosphereComposition=[dict(Name="Argon", Percent=55)],
            )
        )
        (b,) = self.read()["bodies"]
        self.assertIn("Fonticulua campestris", [i["name"] for i in b["estimate"]["candidates"]])
        self.f.append(
            *survey(
                8,
                False,
                PlanetClass="High metal content body",
                AtmosphereType="CarbonDioxide",
                Atmosphere="thin carbon dioxide atmosphere",
                SurfaceTemperature=179,
                AtmosphereComposition=[dict(Name="CarbonDioxide", Percent=98), dict(Name="SulphurDioxide", Percent=2)],
            ),
            ("FSSBodySignals", dict(SystemAddress=1, BodyID=8, Signals=signals(7))),
        )
        b = next(b for b in self.read()["bodies"] if b["body_id"] == "8")
        estimate = b["estimate"]
        self.assertEqual(estimate["slots"], 7)
        prices = {}
        for item in estimate["candidates"]:
            prices.setdefault(item["genus"], []).append(item["base_cr"])
        self.assertGreater(len(prices), 7)
        self.assertEqual(estimate["covered"], 7)
        self.assertEqual(estimate["max_cr"], sum(sorted(max(p) for p in prices.values())[-7:]))
        self.assertEqual(estimate["min_cr"], sum(sorted(min(p) for p in prices.values())[:7]))

    def test_iris_late_signals_dss_without_count_and_return(self):
        self.f.append(
            ("FSSDiscoveryScan", dict(SystemAddress=1, BodyCount=5)),
            (
                "FSSBodySignals",
                dict(SystemAddress=1, BodyID=42, BodyName="Iris Sector DL-Y d9 B 1 a", Signals=signals(7)),
            ),
        )
        (b,) = self.read()["bodies"]
        self.assertIsNone(b["landable"])
        self.assertIsNone(b["estimate"])
        self.f.append(
            ("SAASignalsFound", dict(SystemAddress=1, BodyID=42, Genuses=[dict(Genus="$unknown;")])),
            survey(42)[0],
        )
        (b,) = self.read()["bodies"]
        self.assertEqual(b["signals"], 7)
        self.assertIsNone(b["genera"][0]["name"])
        self.assertIsNone(b["estimate"])
        self.f.append(("FSDJump", dict(SystemAddress=22, StarSystem="Elsewhere")))
        self.assertEqual(self.read()["state"], "unobserved")
        self.f.append(("FSDJump", dict(SystemAddress=1, StarSystem="A")))
        p = self.read()
        self.assertTrue(p["bodies"][0]["previous_visit"])
        self.assertIsNone(p["total"])
        self.f.append(*survey(42))
        (returned,) = self.read()["bodies"]
        self.assertFalse(returned["dss"])
        self.assertFalse(returned["previous_visit"])
        self.assertEqual(returned["signals"], 2)

    def test_telemetry_uncertainty_and_synced_cache(self):
        self.f.append(
            ("FSSAllBodiesFound", dict(SystemAddress=1, Count=20)),
            ("FSSBodySignals", dict(SystemAddress=1, BodyID=10, Signals=signals(None))),
        )
        p = self.read()
        self.assertIsNone(p["signals"])
        self.assertIn("incomplete_signal_record", p["limitations"])
        self.assertNotEqual(p["state"], "empty")
        self.f.append(*survey(10))
        self.assertEqual(self.read()["signals"], 2)
        self.f.append(
            (
                "Scan",
                dict(BodyName="A 10", BodyID=10, SystemAddress=1, PlanetClass="Icy body", Landable=False),
            )
        )
        self.assertIsNone(self.read()["bodies"][0]["estimate"])

    def test_damaged_planet_class_does_not_break_cockpit(self):
        for unexpected in ({"value": "Icy body"}, "a" * 129):
            self.f.append(*survey(PlanetClass=unexpected))
            (body,) = self.read()["bodies"]
            self.assertIsNone(body["estimate"])
            self.assertEqual(body["signals"], 2)

    def test_science_dss_pair_and_autonomous_touchdown(self):
        self.f.append(*survey())
        self.f.page()
        self.f.append(("SAAScanComplete", dict(SystemAddress=1, BodyID=2, ProbesUsed=3)))
        from marvin.ui.flight_state import FlightState

        state = FlightState()
        first_page = self.f.page()
        (first,) = first_page["cards"]
        now = self.f.clock.timestamp()
        state.accept(first_page["flight"], now=now)
        state.admit([first], duration=5, now=now)
        self.assertIsNone(state.view(now + 0.5)["primary"])
        self.assertIn("/dss/", first["semantic_key"])
        self.assertEqual(first["instrument"]["value"], "2")
        self.f.append(survey(2, True)[-1])
        (second,) = self.f.page()["cards"]
        state.admit([second], duration=5, now=now + 1)
        self.assertIn("Фонтикула", state.view(now + 1)["primary"]["instrument"]["state"])
        self.assertEqual(len(state.transients), 1)
        self.f.append(("Touchdown", dict(SystemAddress=1, BodyID=2, PlayerControlled=False)))
        self.assertFalse(self.f.page()["cards"])
