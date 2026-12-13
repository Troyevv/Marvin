"""Isolated X2 profile. Measure reads, not fixture ingest or producer sleeps."""

from statistics import median
from time import perf_counter

from test_edgpt_science import cockpit, example
from test_edgpt_surface import fix

f = cockpit.Flight()
try:
    f.setUp()
    f.append(*example())
    fix(f, 0, "Log")
    fix(f, 600, "Sample")
    for scenario in ("changed", "cached"):
        ms = []
        for i in range(201):
            if scenario == "changed":
                fix(f, 1026.5 + i)
            begin = perf_counter()
            packet = f.page(dashboard=False)
            ms.append((perf_counter() - begin) * 1000)
            assert packet["flight"]["science"]["bodies"][0]["separation"]["nearest_m"] == 426 + (
                i if scenario == "changed" else 200
            )
        print(scenario, *(round(v, 3) for v in (ms[0], median(ms[1:]), sorted(ms[1:])[189])))
finally:
    f.doCleanups()
