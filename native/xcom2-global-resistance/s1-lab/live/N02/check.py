"""Check the recorded transactions. Does not launch XCOM or simulate a month."""
from pathlib import Path
import re


def check():
    log = Path(__file__).with_name("trace.txt").read_text(encoding="utf-8")
    runs = dict(re.findall(r"^\[(\w+)\]\n(.*?)(?=^\[\w+\]\n|\Z)", log, re.M | re.S))

    def event(tag, name):
        return [tuple(map(int, row.split())) for row in
                re.findall(r" S1A " + name + r" ([0-9 ]+)$", runs[tag], re.M)]

    first = (1, 47, 1, 181)
    start = first + (152, 76, 0, 424)
    assert "S1A input 150 20 0.2500 135 0 135" in runs["chargezero"]
    assert event("chargezero", "PreEndOfMonth") == [(1, 47, 1, 135, 120, 62, 0, 424)]
    assert runs["chargezero"].splitlines()[0] == runs["charge2"].splitlines()[0]
    assert "S1A input 150 20 0.2500 135 52 181" in runs["charge2"]
    assert event("charge2", "PreEndOfMonth") == [start]
    for name in ("pickup", "pickupclean", "scans"):
        assert event(name, "S1ColdLoad") == [start]
        assert runs[name].splitlines()[0] == runs["pickup"].splitlines()[0]
        assert event(name, "PreEndOfMonth") == []
    assert event("scans", "ResourceCacheSupplies") == [
        first + (76, 76, 1, 500), first + (0, 76, 2, 576), first + (0, 0, 3, 652)]
    for name in ("pickup", "pickupclean"):
        assert event(name, "ResourceCacheSupplies") == [first + (152, 76, 0, 652)]
    assert "S1T closing eAlert_InstantResourceCache" in runs["pickupclean"]
    for name, cache in (("verifyinst", (152, 76, 0)), ("cleancold", (0, 0, 0)),
                        ("scancold", (0, 0, 3))):
        assert event(name, "S1ColdLoad") == [first + cache + (424 + 47 + 181,)]
        assert "needsScan 0" in runs[name]
        assert not event(name, "ResourceCacheSupplies")
        assert not event(name, "PreEndOfMonth")
    for source in ("modifiers.txt", "matrix.txt"):
        tests = Path(__file__).with_name(source).read_text(encoding="utf-8")
        runs.update(re.findall(r"^\[(\w+)\]\n(.*?)(?=^\[\w+\]\n|\Z)", tests, re.M | re.S))
    for name in ("early11", "late50", "skip225", "basezero"):
        assert runs[name].splitlines()[0] == runs["charge2"].splitlines()[0]
        if name != "early11":
            assert "S1A input" not in runs[name]
    assert event("early11", "PreEndOfMonth") == [(1, 47, 1, 195, 160, 82, 0, 424)]
    assert "S1A input 161 20 0.2500 145 56 195" in runs["early11"]
    assert "external in 2 0 0" in runs["late50"]
    assert "external out 2 0 50" in runs["late50"]
    assert "external out 3 1 225" in runs["skip225"]
    for name in ("late50", "skip225"):
        assert event(name, "PreEndOfMonth") == [(1, 47, 0, 0, 150, 77, 0, 424)]
    assert event("basezero", "PreEndOfMonth") == [(1, 47, 0, 0, 30, 17, 0, 424)]
    for base, rates in [(160, (0, 10, -10, -30)), (600, (0, 10, -10, 30, -30))]:
        for rate in rates:
            name = f"m{base}{'x' if rate < 0 else 'p'}{abs(rate)}"
            assert runs[name].splitlines()[0] == runs["charge2"].splitlines()[0]
            assert "exit 0 done" in runs[name]
            delta = base * rate // 100
            assert f"S1A input {base} 0 0.0000 {base} {delta} {base + delta}" in runs[name]
            ((month, old, valid, drop, rest, first_portion, count, wallet),) = event(name, "PreEndOfMonth")
            assert (month, old, valid, drop, count, wallet) == (1, 0, 1, base + delta, 0, 424)
            assert rest + first_portion == drop
    print("S1: monthly receipt, cache pickup and cold-load samples match")


if __name__ == "__main__":
    check()
