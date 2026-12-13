"""Local Encyclopedia reference. Adapted from EDEXO 571ee1a, codexGenusNames.ts,
matchSpecies.ts and exoPayoutRange.ts. PolyForm Noncommercial 1.0.0, see LICENSE.
Required Notice: Copyright (c) 2026 bahuckel (https://bahuckel.com/projects/edexo-compare)
Data adaptation: CC BY-NC-SA 3.0, see LICENSE-DATA.txt and NOTICE.md.
"""

from collections import defaultdict
from functools import cache
import json
from pathlib import Path
from typing import TypedDict


class Photograph(TypedDict):
    genus_token: str
    species_id: str | None
    variant_token: str | None
    file: str
    author: str
    source_url: str
    permission: str


@cache
def catalogue():
    return json.loads(Path(__file__).with_name("species.json").read_text("utf8"))


def normalized(name):
    return "".join(c for c in name.casefold().replace(" (thin)", "") if c.isalnum())


def within(value, bounds):
    if isinstance(bounds, dict):
        bounds = bounds.get("min"), bounds.get("max")
    lo, hi = bounds
    return value is not None and (lo is None or value >= lo) and (hi is None or value <= hi)


SUPPORTED = {
    "planet_types",
    "atmosphere",
    "atmospherePressureCategory",
    "max_gravity",
    "temperature_K",
    "required_atmosphere_type",
    "atmosphere_gas_share_pct",
    "volcanism",
    "presence_any_of",
    "whenAtmosphereLinkedAtmosphereAnyOf",
    "whenAtmosphereLinkedMinTempK",
    "whenAtmosphereLinkedMaxTempK",
    "volcanic_only_atmospheres",
    "minPressure",
}


def matches(rules, body, scan):
    # Unsupported stellar, regional or other gates are never affirmative evidence.
    if not body.subtype or rules.keys() - SUPPORTED or rules.get("atmospherePressureCategory") != "thin":
        return False
    planet = body.subtype.casefold().removesuffix(" body").removesuffix(" world")
    if rules.get("planet_types") and planet not in [v.lower() for v in rules["planet_types"]]:
        return False
    if "max_gravity" in rules and (body.gravity_g is None or body.gravity_g > rules["max_gravity"]):
        return False
    temp = body.temperature_k
    if "temperature_K" in rules and not within(temp, rules["temperature_K"]):
        return False
    atmosphere = scan.get("AtmosphereType")
    if (
        not isinstance(atmosphere, str)
        or not atmosphere
        or not (body.atmosphere or "").lower().startswith("thin ")
    ):
        return False
    gas = normalized(atmosphere)
    allowed = rules.get("atmosphere", [])
    if isinstance(allowed, str):
        allowed = [allowed]
    if gas not in map(normalized, allowed) and "Any thin atmosphere" not in allowed:
        return False
    if "required_atmosphere_type" in rules and normalized(rules["required_atmosphere_type"]) != gas:
        return False
    for name, bounds in rules.get("atmosphere_gas_share_pct", {}).items():
        if not within(body.composition_pct.get(name), bounds):
            return False
    if "minPressure" in rules:
        pa = scan.get("SurfacePressure")
        if type(pa) not in (int, float) or pa < rules["minPressure"] * 101325:
            return False
    volcanic = scan.get("Volcanism")
    if "volcanism" in rules and normalized(str(volcanic or "")) not in map(normalized, rules["volcanism"]):
        return False
    active = isinstance(volcanic, str) and volcanic.lower() not in ("", "none", "no volcanism")
    if gas in map(normalized, rules.get("volcanic_only_atmospheres", [])) and not active:
        return False
    if "presence_any_of" in rules and not any(
        (part.get("volcanismActiveRequired") and active)
        or ("temperature_K" in part and within(temp, part["temperature_K"]))
        for part in rules["presence_any_of"]
    ):
        return False
    linked = rules.get("whenAtmosphereLinkedAtmosphereAnyOf", [])
    if not linked or gas in map(normalized, linked):
        bounds = rules.get("whenAtmosphereLinkedMinTempK"), rules.get("whenAtmosphereLinkedMaxTempK")
        if bounds != (None, None):
            return within(temp, bounds)
    return True


def estimate(body, scan, count, genera, observations):
    """Bound the base price by genus, never multiply by discovery or count variants."""
    slots = count if count is not None else len(genera)
    if not body or body.landable is not True or not slots or len(genera) > slots:
        return None
    prices = defaultdict(list)
    candidates = []
    for token, genus in catalogue()["genera"].items():
        if genera and token not in genera:
            continue
        identified = [o for o in observations if o["genus"] == token and o["species"]]
        for species in genus["species"]:
            if identified:
                if not any(
                    (o["species_name"] or "").casefold() == species["name"].casefold() for o in identified
                ):
                    continue
            elif not matches(species["conditions"], body, scan):
                continue
            prices[token].append(species["base_cr"])
            candidates.append(
                dict(
                    genus=token,
                    observed=bool(identified),
                    **{k: species[k] for k in ("id", "name", "base_cr", "distance_m")},
                )
            )
    if not prices:
        return None
    candidates.sort(key=lambda s: -s["base_cr"])
    return dict(
        candidates=candidates,
        candidate_count=len(candidates),
        slots=slots,
        covered=min(slots, len(prices)),
        min_cr=sum(sorted(min(v) for v in prices.values())[:slots]),
        max_cr=sum(sorted((max(v) for v in prices.values()), reverse=True)[:slots]),
    )
