"""Synthetic journal read benchmark. Run with PYTHONPATH=src:tests."""
import json
from statistics import median
import time

from test_edgpt_cockpit import Flight
from test_edgpt_expedition import scan
from test_edgpt_stations import ipc
from marvin.edgpt import expedition


def main():
    f = Flight()
    try:
        f.setUp()
        f.append(scan("Log"), scan("Sample"), scan(), ("SellOrganicData", {"BioData": []}))
        scope = f.initial["flight"]["scope"]

        def populate(db):
            # Other actions are intentionally irrelevant and should stay off the read path.
            base = db.execute("SELECT active FROM projection_control").fetchone()[0]
            db.executemany("INSERT INTO game_history VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                (base,scope,"bench",100+i,str(i),"inventory","test","MaterialCollected","{}",0,100+i)
                for i in range(100000)))
        f.store.run(populate)
        timings = []
        cmd = ipc("expedition")
        with f.module.game.read() as (db, c):
            for _ in range(21):
                start = time.perf_counter()
                book = expedition.read(db,c,scope)
                page = expedition.panel(book,cmd)
                size = len(json.dumps(page).encode())
                timings.append(1000*(time.perf_counter()-start))
            print(dict(first=round(timings[0],2), median=round(median(timings[1:]),2),
                       p95=round(sorted(timings[1:])[-2],2), bytes=size))
    finally:
        f.doCleanups()


def long_journal():
    """Exercise the actual local panel handler, including scope checks and serialization."""
    from test_game_projections import journal
    from test_edgpt_expedition import SALE
    from marvin.edgpt.galaxy import GalaxySearch
    from unittest.mock import patch

    f = Flight()
    try:
        f.setUp()
        pilot = f.initial["flight"]["context"]
        search = GalaxySearch(f.module)
        with patch("marvin.edgpt.knowledge.now", return_value="2026-08-05T00:00:10+00:00"):
            search.expedition(ipc("begin_expedition", pilot=pilot, trip_name="Synthetic"))
        events = []
        for address in range(2, 1002):
            system = dict(SystemAddress=address, StarSystem=f"Test {address}")
            events.append(("FSDJump", system))
            for body in (1, 2):
                events.append(("SAASignalsFound", dict(system, BodyID=body, BodyName=f"Test {address} {body}")))
                for stage in ("Log", "Sample", "Analyse"):
                    events.append(scan(stage, body, SystemAddress=address,
                                       **({} if body == 1 else {"Species": "unknown"})))
            events.append(("SellOrganicData", dict(MarketID=address, BioData=[SALE])))
        with f.file.open("a", encoding="utf-8") as out:
            out.write(journal(events, start=11))
        f.scan()

        def run(**fields):
            start = time.perf_counter()
            page = search.expedition(ipc("expedition", pilot=pilot, **fields))
            json.dumps(page)
            return page, (time.perf_counter() - start) * 1000

        from marvin.edgpt.game import GameData
        cold = []
        for _ in range(5):
            f.module.game = GameData(f.store)
            page, first = run()
            cold.append(round(first, 2))
        assert page["systems"] == 1000, page["systems"]
        print("long journal, cold", cold, "median", median(cold), flush=True)
        for label, args in (
            ("open", lambda i: {}),
            ("tab", lambda i: dict(journal_tab="sales" if i%2 else "samples")),
            ("stop", lambda i: dict(stop_id=page["stops"][i%4]["id"])),
            ("page", lambda i: dict(journal_tab="samples", offset=i*8)),
        ):
            values = [run(**args(i))[1] for i in range(20)]
            print(label, round(median(values), 2), round(sorted(values)[-2], 2), flush=True)
    finally:
        f.doCleanups()


if __name__ == "__main__":
    main()
    long_journal()
