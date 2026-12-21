"""Validate native formatter logs against both staged locale files."""
from pathlib import Path
import hashlib
import re

root = Path(__file__).parent
text = (root / "trace.txt").read_text(encoding="utf-8")
for lang, name, wallet in (("rus", "viewru", 424), ("int", "viewint", 652)):
    src = root.parents[2] / "N02-B" / ("GRS1Cash." + lang)
    table = src.read_text(encoding="utf-8")
    # WotC lab languages use a little-endian BOM.
    assert hashlib.sha256(b"\xff\xfe"+table.replace("\n","\r\n").encode("utf-16le")).hexdigest().upper() in text
    lengths = " ".join(str(len(v)) for v in re.findall(r'="([^"]+)"', table))
    run = text.split("[" + name + "]")[1].split("\n[view")[0]
    assert run.count(f"S1B text 135 181 46 +§181 1 {lengths} {wallet}") == 2
    assert "PreEndOfMonth" not in run and "ResourceCacheSupplies" not in run
    assert run.count("S1A S1ColdLoad 1 47 1 181") == 1
print("PASS N02-B RU and EN formatter, two reads each. Scaleform not exercised.")
