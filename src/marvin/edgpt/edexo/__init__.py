"""Local Encyclopedia reference. Adapted from EDEXO 571ee1a, codexGenusNames.ts,
gameLimits.ts, atmosphereGasShare.ts, matchSpeciesGates.ts, matchSpecies.ts and exoPayoutRange.ts. PolyForm Noncommercial 1.0.0, see LICENSE.
Required Notice: Copyright (c) 2026 bahuckel (https://bahuckel.com/projects/edexo-compare)
Data adaptation: CC BY-NC-SA 3.0, see LICENSE-DATA.txt and NOTICE.md.
"""

from marvin.core.language import current, tr

import json
from collections import defaultdict
from functools import cache
from pathlib import Path
from typing import TypedDict


class Photograph(TypedDict):
    genus_token: str
    species_id: str
    title: str
    colour: str | None
    sha256: str
    original: str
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
    "volcanismActiveRequired",
    "geologicalSignalIncludes",
    "off_list_atmosphere_needs_volcanism",
    "distance_from_star",
}


def matches(rules, body, scan):
    # Unsupported stellar, regional or other gates are never affirmative evidence.
    if not body.subtype or rules.keys() - SUPPORTED or rules.get("atmospherePressureCategory") != "thin":
        return False
    planet = body.subtype.casefold().removesuffix(" body").removesuffix(" world")
    if rules.get("planet_types") and planet not in [v.lower() for v in rules["planet_types"]]:
        return False
    if "max_gravity" in rules:
        g = rules["max_gravity"]
        if body.gravity_g is None or body.gravity_g > max(g, round(g * 9.80665, 1) / 9.80665):
            return False
    if "distance_from_star" in rules:
        parents = scan.get("Parents")
        axis = scan.get("SemiMajorAxis")
        if not (
            isinstance(parents, list)
            and parents
            and isinstance(parents[0], dict)
            and "Star" in parents[0]
            and type(axis) in (float, int)
            and axis / 299792458 >= rules["distance_from_star"]["min_ls"]
        ):
            return False
    atmosphere = scan.get("AtmosphereType")
    if not isinstance(atmosphere, str) or not atmosphere:
        return False
    pa = scan.get("SurfacePressure")
    if "SurfacePressure" in scan:
        if type(pa) not in (int, float) or not 0 < pa <= 10132.5:
            return False
    elif not (body.atmosphere or "").lower().startswith("thin "):
        return False
    gas = normalized(atmosphere)
    temp = body.temperature_k

    def temperature(bounds):
        lo, hi = (bounds.get("min"), bounds.get("max")) if isinstance(bounds, dict) else bounds
        if hi == 195:
            hi = (
                200
                if gas == "carbondioxide" and body.gravity_g is not None and body.gravity_g < 0.047
                else 195.5
            )
        return within(temp, (lo, hi))

    if "temperature_K" in rules and not temperature(rules["temperature_K"]):
        return False
    volcanic = normalized(str(scan.get("Volcanism") or ""))
    active = volcanic not in ("", "none", "novolcanism")
    if rules.get("volcanismActiveRequired") and not active:
        return False
    if "volcanism" in rules and not any(normalized(v) in volcanic for v in rules["volcanism"]):
        return False
    if rules.get("geologicalSignalIncludes") and not scan.get("GeologicalSignals"):
        return False
    allowed = rules.get("atmosphere", [])
    if isinstance(allowed, str):
        allowed = [allowed]
    if allowed and gas not in map(normalized, allowed) and "Any thin atmosphere" not in allowed:
        if not active or not (
            rules.get("off_list_atmosphere_needs_volcanism")
            or gas in map(normalized, rules.get("volcanic_only_atmospheres", []))
        ):
            return False
    shares = {normalized(k): v for k, v in body.composition_pct.items()}
    required = normalized(rules.get("required_atmosphere_type", ""))
    if required and required != gas and shares.get(required, 0) < 1:
        return False
    for name, bounds in rules.get("atmosphere_gas_share_pct", {}).items():
        if not within(shares.get(normalized(name)), bounds):
            return False
    if "minPressure" in rules and (pa is None or pa < rules["minPressure"] * 101325):
        return False
    if "presence_any_of" in rules and not any(
        (part.get("volcanismActiveRequired") and active)
        or ("temperature_K" in part and temperature(part["temperature_K"]))
        for part in rules["presence_any_of"]
    ):
        return False
    linked = rules.get("whenAtmosphereLinkedAtmosphereAnyOf", [])
    if not linked or gas in map(normalized, linked):
        bounds = rules.get("whenAtmosphereLinkedMinTempK"), rules.get("whenAtmosphereLinkedMaxTempK")
        if bounds != (None, None):
            return temperature(bounds)
    return True


@cache
def species_index():
    return {
        (token.casefold(), alias.casefold()): s
        for token, g in catalogue()["genera"].items()
        for s in g["species"]
        for alias in [s["name"], *s["tokens"]]
    }


def identify(observation):
    token = (observation.get("genus") or "").casefold()
    symbol = (observation.get("species") or "").casefold()
    result = species_index().get((token, symbol))
    if result or symbol.startswith("$codex_"):
        return result
    return species_index().get((token, (observation.get("species_name") or "").casefold()))


def habitat(c):
    parts = []
    planets = {
        "Rocky": tr("edgpt.edexo.__init__", "rocky"),
        "High Metal Content": tr("edgpt.edexo.__init__", "high metal content"),
        "Icy": tr("edgpt.edexo.__init__", "icy"),
        "Rocky Ice": tr("edgpt.edexo.__init__", "rocky ice"),
        "Metal Rich": tr("edgpt.edexo.__init__", "metal-rich"),
    }
    gases = {
        "Carbon Dioxide": "CO₂",
        "Water": "H₂O",
        "Methane": "CH₄",
        "Ammonia": "NH₃",
        "Nitrogen": "N₂",
        "Sulphur Dioxide": "SO₂",
        "Oxygen": "O₂",
        "Argon": "Ar",
        "Helium": "He",
        "Silicate Vapour": tr("edgpt.edexo.__init__", "silicate vapour"),
        "Argon-rich": tr("edgpt.edexo.__init__", "Ar-rich"),
        "Neon-rich": tr("edgpt.edexo.__init__", "Ne-rich"),
        "Methane-rich": tr("edgpt.edexo.__init__", "CH₄-rich"),
        "Carbon dioxide-rich": tr("edgpt.edexo.__init__", "CO₂-rich"),
        "Water-rich": tr("edgpt.edexo.__init__", "H₂O-rich"),
        "Neon": "Ne",
        "None": tr("edgpt.edexo.__init__", "no atmosphere"),
        "Any thin atmosphere": tr("edgpt.edexo.__init__", "thin atmosphere"),
    }
    if c.get("planet_types"):
        parts.append(", ".join(planets.get(p, p) for p in c["planet_types"]))
    air = c.get("atmosphere", [])
    if air:

        def label(value):
            if value.endswith(" (thin)"):
                gas = value.removesuffix(" (thin)")
                return gases.get(gas, gas) + tr("edgpt.edexo.__init__", " (thin)")
            return gases.get(value, value)

        parts.append(" / ".join(label(a) for a in ([air] if isinstance(air, str) else air)))
    if "required_atmosphere_type" in c:
        a = c["required_atmosphere_type"]
        parts.append(tr("edgpt.edexo.__init__", "required ") + gases.get(a, a))
    if c.get("max_gravity"):
        g = c["max_gravity"]
        parts.append(tr("edgpt.edexo.__init__", "≤ {0} m/s²").format(f'{max(g * 9.80665, round(g * 9.80665, 1)):.2f}'))
    if c.get("temperature_K"):
        t = c["temperature_K"]
        lo, hi = (t.get("min"), t.get("max")) if isinstance(t, dict) else t
        parts.append(f"{lo or '…'}–{hi or '…'} K")
    if c.get("volcanismActiveRequired"):
        parts.append(tr("edgpt.edexo.__init__", "active volcanism"))
    return " · ".join(parts)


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
                if not any(identify(o) is species for o in identified):
                    continue
            elif not matches(species["conditions"], body, scan):
                continue
            prices[token].append(species["base_cr"])
            candidates.append(
                dict(
                    genus=token,
                    observed=bool(identified),
                    has_article=bool(article(token)),
                    appearance=species[f"appearance_{current()}"],
                    habitat=habitat(species["conditions"]),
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


# Only reviewed article paths. Never derive outbound URLs from Journal text.
ARTICLES = {
    "Aleoida": "aleoida-2",
    "Bacterium": "bacteria-2",
    "Amphora": "amphora-plant",
    "Crystalline Shards": "crystalline-shards",
    **{
        name: name.lower()
        for name in "Cactoida Clypeus Concha Electricae Fonticulua Frutexa Fumerola Fungoida Osseus Recepta Stratum Tubus Tussock".split()
    },
}


def article(genus):
    slug = ARTICLES.get(catalogue()["genera"].get(genus, {}).get("name"))
    return f"https://canonn.science/codex/{slug}/" if slug else None


def photographs(genus: str, species_id: str, variant: str):
    """Match only a reviewed species. A colour example isn't a variant identification."""
    if not species_id or not genus:
        return []
    base = Path(__file__).with_name("photos")
    result = []
    for photo in catalogue()["photos"]:
        if photo["genus_token"].casefold() != genus.casefold() or photo["species_id"] != species_id:
            continue
        if not all(photo.get(k) for k in ("author", "source_url", "permission", "title", "sha256", "file")):
            continue
        name = photo["file"]
        if (
            Path(name).name != name
            or ":" in name
            or "\\" in name
            or Path(name).suffix not in (".png", ".jpg", ".webp")
        ):
            continue
        # The filename comes only from the packaged index. Let Qt load the chosen file asynchronously.
        token = photo["variant_token"]
        exact = bool(token and variant and token.casefold() == variant.casefold())
        result.append(
            dict(
                file=(base / name).as_uri(),
                author=photo["author"],
                source=photo["source_url"],
                title=photo["title"],
                permission=photo["permission"],
                colour=photo["colour"],
                exact=exact,
            )
        )
    return sorted(result, key=lambda p: not p["exact"])
