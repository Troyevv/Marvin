"""Cold read then 200 unchanged polls, using the real cockpit and an isolated synthetic Journal."""

from test_edgpt_cockpit import Flight
import time, statistics

f = Flight()
f.setUp()
f.append(
    ("FSSDiscoveryScan", dict(SystemAddress=1, BodyCount=80, Progress=0.1)),
    *[
        (
            "Scan",
            dict(
                BodyID=i,
                BodyName="A " + str(i),
                SystemAddress=1,
                PlanetClass="Icy body",
                Landable=True,
                SurfaceGravity=1.5,
                Atmosphere="thin methane atmosphere",
                AtmosphereType="Methane",
                SurfaceTemperature=110,
                DistanceFromArrivalLS=i * 110,
                Parents=[dict(Planet=1)],
            ),
        )
        for i in range(80)
    ],
    *[
        (
            "FSSBodySignals",
            dict(
                SystemAddress=1,
                BodyID=i,
                BodyName="A " + str(i),
                Signals=[dict(Type="$SAA_SignalType_Biological;", Count=2)],
            ),
        )
        for i in range(3, 15)
    ],
)
for dashboard in [False, True]:
    v = []
    for i in range(201):
        t = time.perf_counter()
        d = f.page(dashboard=dashboard)
        v.append(round((time.perf_counter() - t) * 1000, 3))
    print(
        dashboard,
        v[0],
        statistics.median(v[1:]),
        sorted(v[1:])[189],
        len(str(d)),
        len(d["flight"].get("science", {}).get("bodies", [])),
    )
f.doCleanups()
