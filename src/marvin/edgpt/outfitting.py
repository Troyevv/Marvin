"""Localised cockpit equipment from Journal fields and the offline EDDI catalogue."""

from marvin.core.language import messages, tr
import json
from functools import cache
from importlib.resources import files

from .player_labels import localised
from marvin.core.language import current


def catalogue(section):
    return _catalogue(section, current())


@cache
def _catalogue(section, code):
    return json.loads(files("marvin.edgpt").joinpath("locales", f"{section}.{code}.json").read_text("utf-8"))


@messages
def GROUPS():
    return {
        "core": (tr("edgpt.outfitting", "Core Internal"), "circuitry"),
        "internal": (tr("edgpt.outfitting", "Optional Internal"), "stack"),
        "weapon": (tr("edgpt.outfitting", "Hardpoints"), "crosshair"),
        "utility": (tr("edgpt.outfitting", "Utility Mounts"), "gear-six"),
        "finish": (tr("edgpt.outfitting", "Livery"), "eye"),
    }


@messages
def COSMETIC():
    return {
        "paintjob": tr("edgpt.outfitting", "Paint Job"), "decal": tr("edgpt.outfitting", "Decal"), "shipkit": tr("edgpt.outfitting", "Ship Kit"), "bobble": tr("edgpt.outfitting", "Cockpit decoration"),
        "enginecolour": tr("edgpt.outfitting", "Engine Colour"), "weaponcolour": tr("edgpt.outfitting", "Weapon Colour"),
        "nameplate": tr("edgpt.outfitting", "Name Plate"), "stringlights": tr("edgpt.outfitting", "Cockpit lights"),
        "shipid": tr("edgpt.outfitting", "Ship ID"), "vesselvoice": tr("edgpt.outfitting", "COVAS"),
    }


CORE = {"armour", "powerplant", "mainengines", "frameshiftdrive", "lifesupport", "powerdistributor",
        "radar", "fueltank", "cargohatch", "shipcockpit"}


@messages
def MOUNT():
    return {"Gimballed": tr("edgpt.outfitting", "Gimballed"), "Fixed": tr("edgpt.outfitting", "Fixed"), "Turreted": tr("edgpt.outfitting", "Turreted")}


def display_module(row):
    slot = str(row.get("Slot") or "").casefold()
    symbol = str(row.get("Item") or "").casefold()
    known = catalogue("outfitting").get(symbol)
    cosmetic = next((label for prefix, label in COSMETIC.items() if slot.startswith(prefix)), None)
    if cosmetic:
        group = "finish"
    elif slot.startswith("tinyhardpoint"):
        group = "utility"
    elif "hardpoint" in slot:
        group = "weapon"
    elif slot in CORE:
        group = "core"
    else:
        group = "internal"
    engineering = row.get("Engineering") or {}
    blueprint = str(engineering.get("BlueprintName") or engineering.get("Blueprint") or "")
    effect = str(engineering.get("ExperimentalEffect") or "")
    names = catalogue("engineering")
    health = row.get("Health")
    return {
        "group": group, "title": localised(row.get("Item_Localised")) or (known[0] if known else cosmetic or (tr("edgpt.outfitting", "Canopy") if slot == "shipcockpit" else tr("edgpt.outfitting", "Unknown module"))),
        "rating": str(known[1]) + known[2] if known else None, "mount": MOUNT.get(known[3]) if known else None,
        "blueprint": names.get(blueprint.replace("_", "").lower(), tr("edgpt.outfitting", "Unknown modification")) if blueprint else None,
        "level": engineering.get("Level"), "effect": localised(engineering.get("ExperimentalEffect_Localised"))
        or (names.get(effect.replace("_", "").lower(), tr("edgpt.outfitting", "Unknown effect")) if effect else None),
        "health": 100 * health if type(health) in (float, int) and 0 <= health <= 1 else None,
        "slot": row.get("Slot"), "symbol": row.get("Item"), "blueprint_id": blueprint, "effect_id": effect,
    }
