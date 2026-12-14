"""Build the compact CC BY-NC-SA 3.0 table from a local EDEXO checkout.
Run manually when updating the pinned revision. No runtime dependency on the checkout.
"""

import json
import re
import sys
from pathlib import Path

REVISION = "571ee1ab76da473b820116492e155d82621e59ce"


def extract(data, tokens):
    aliases = {"Sinuous Tubers": "Sinuous Tuber", "Amphora Plant": "Amphora", "Brain Tree": "Brain Trees"}
    names = {
        aliases.get(n, n): t for t, n in re.findall(r'(\$Codex_\w+): "([^"]+)"', tokens.read_text("utf8"))
    }
    prices = json.loads((data / "price-list.json").read_text("utf8"))["species_prices"]
    prices = {k.casefold(): v for k, v in prices.items()}
    english = json.loads((data / "codex/game-english-names.json").read_text("utf8"))
    tokens_by_name = {}
    for token, name in (english["edsm"] | english["game"]).items():
        if name == "Amphora Plants":
            name = "Amphora plant"
        for group in ("Brain Tree", "Sinuous Tubers"):
            if name.endswith(" " + group):
                name = group + " " + name.removesuffix(" " + group)
        tokens_by_name.setdefault(name.casefold(), []).append("$" + token + ";")
    previous = json.loads(Path(__file__).with_name("species.json").read_text("utf8"))
    hints = {s["id"]: {key: s[key] for key in ("appearance_ru", "appearance_en")} for g in previous["genera"].values() for s in g["species"]}
    rows = {}
    for path in sorted(data.glob("species/*/*_new.json")):
        d = json.loads(path.read_text("utf8"))
        genus = d["genus"]
        if genus not in names:
            continue
        meta = d["meta"]
        general = meta.get("genusWideRequirements") or {}
        species = []
        for s in d["species"]:
            rules = {k: v for k, v in s["conditions"].items() if v is not None and k != "matchContextNotes"}
            for key in ("planet_types", "max_gravity", "required_atmosphere_type"):
                if general.get(key):
                    rules.setdefault(key, general[key])
            if isinstance(general.get("temperature_K"), (list, dict)):
                rules.setdefault("temperature_K", general["temperature_K"])
            if "min_temperature_K" in general:
                rules.setdefault("temperature_K", [general["min_temperature_K"], None])
            species.append(
                dict(
                    id=s["id"],
                    name=s["displayName"],
                    base_cr=prices[s["displayName"].casefold()],
                    distance_m=rules.pop("min_sample_distance_m", meta["minSampleDistanceM"]),
                    conditions=rules,
                    tokens=sorted(tokens_by_name.get(s["displayName"].casefold(), [])),
                    **hints.get(s["id"], {}),
                )
            )
        rows[names[genus] + ";"] = dict(name=genus, species=species)
    assert len(rows) == len(names) == 21
    return dict(revision=REVISION, license="CC BY-NC-SA 3.0", genera=rows, photos=previous["photos"])


if __name__ == "__main__":
    root = Path(sys.argv[1])
    content = extract(root / "data", root / "src/shared/codexGenusNames.ts")
    Path(__file__).with_name("species.json").write_text(
        json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
