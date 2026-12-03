"""Read the approved straight-line SVG contours without reinterpreting the marks."""

import json
import re
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

ASSETS = Path(__file__).with_name("identity_assets")
if not ASSETS.is_dir():
    ASSETS = Path(__file__).resolve().parents[3] / "docs/design/r1.4/identity/approved"


@lru_cache(maxsize=2)
def contours(profile):
    if profile not in {"marvin", "covas"}:
        raise ValueError("Unknown assistant")
    lines = []
    for kind, suffix in (("mark", "icon"), ("word", "wordmark")):
        group = ElementTree.parse(ASSETS / f"{profile}-{suffix}.svg").getroot()[0]
        for path in group:
            tokens = iter(
                re.findall(r"[MLHVZ]|[-+]?(?:\d*\.\d+|\d+)", path.attrib["d"])
            )
            parts = []
            for op in tokens:
                if op in {"M", "L"}:
                    x, y = float(next(tokens)), float(next(tokens))
                elif op == "H":
                    x = float(next(tokens))
                elif op == "V":
                    y = float(next(tokens))
                elif op == "Z":
                    x, y = parts[-1][0]
                if op == "M":
                    parts.append([])
                parts[-1].append([x, y])
            lines.append(
                dict(
                    kind=kind,
                    parts=parts,
                    width=float(path.get("stroke-width", group.get("stroke-width"))),
                    opacity=float(path.get("opacity", "1")),
                )
            )
    return json.dumps(lines)
