"""An empty flank rejects the whole pair. Never turn a remaining tile into a spawn."""
from pathlib import Path
import re
root = Path(__file__).parent
trace = (root / "trace.txt").read_text()
uc = (root / "GRS1RelayAudit.uc").read_text()
assert "S1-03 event 1" in trace and "S1-03 targets 1" in trace
assert "S1-03 overrides 0" in trace and "S1DONE relay 6845 DestroyRelay" in trace
assert re.findall(r"S1-03 candidate ([AB]) (\d+ \d+ \d+)", trace) == [("B", "24 2 1")]
assert "S1-03 unverified 0 1" in trace
for s in ("CreateUnit(", "SpawnAllAliens(", "ModifyStateObject(", "CreateNewStateObject(",
          "SetControllingPlayer(", "SubmitGameState(", "SetTileBlockedByUnitFlag(",
          "SYNC_RAND", "SpawnVIP", "RemoveStateObject("):
    assert s not in uc
print("PASS N03 audit only. Two safe positions not established. No units authorized.")
