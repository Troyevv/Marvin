"""Cross-check extracted WotC trace lines. No save parser or game launch."""
from pathlib import Path
import re


def records(filename):
    text = Path(__file__).with_name(filename).read_text(encoding="utf-8")
    return dict(re.findall(r"^\[(\w+)\]\n(.*?)(?=^\[\w+\]\n|\Z)", text, re.S | re.M))


def rows(run, tag):
    return [s.split(tag + " ", 1)[1] for s in run.splitlines() if tag + " " in s]


def check_pair(before, after, simulated):
    departure, = rows(before, 'S1-04 depart')
    key = departure.split()[:4]
    assert key[:3] == ["6845", "20", "6847"]
    assert (int(key[3]) == 0) == simulated
    commit, = rows(before, 'S1-04 committed')
    assert commit.split()[:4] == key
    assert commit.split()[4:] == (["0", "0", "1", "1"] if simulated else ["1"] * 4)
    assert rows(after, 'S1-04 reload') == [commit]
    assert len(rows(before, 'S1-04 cleanup')) == 1
    assert not rows(after, 'S1-04 cleanup') and not rows(after, 'S1-04 committed')
    stamp = rows(before, 'S1-04 local / expiry / neighbor')[0]
    assert stamp.startswith("6 8 8 2035 3 22 ")
    for run in (before, after):
        assert "exit 0 done" in run
        assert set(rows(run, 'S1-04 local / expiry / neighbor')) == {stamp}
        clock = rows(run, "S1-04 clock")
        assert clock and all(row.split()[-2:] == ["0", "604800"] for row in clock)
    assert rows(before, 'S1T return') == rows(after, 'S1T returned') == ["0 175 0 0 0 0 424"]


real = records("return.txt")
check_pair(real["tacreal"], real["taccold"], False)
assert rows(real["tacreal"], "S1T scripted goal") == ["6845 1"]
assert rows(real["tacreal"], "S1-04 before-cleanup") == ["6845 20 6847 -1449691811 1 1 0 1"]
sim = records("sim.txt")
check_pair(sim["simclock"], sim["clockcold"], True)
assert not rows(sim["simbaseline"], "S1-04 committed")
for name, run in sim.items():
    expected = 1 if name == "clockcold" else 2
    assert rows(run, "S1T sim queue") == ["-1 8"] * expected
    assert rows(run, "S1T sim state") == ["1 0 1 1 1 6845 424 0"] * expected
print("PASS N04 tactical transfer, SimCombat control, one receipt and stable expiry")
