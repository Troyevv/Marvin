"""Player-facing vocabulary for normalized EDGPT facts."""

from marvin.core.language import messages, tr

import json
from marvin.core.language import current
from datetime import UTC, datetime
from functools import cache
from pathlib import Path


SHIPS = json.loads((Path(__file__).parent / "locales" / "ships.json").read_text(encoding="utf-8"))


def name(value):
    """Accept an explicit display name, never a localization token, enum or opaque ID."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if (
        not text
        or not any(c.isalpha() for c in text)
        or any(c in text for c in "$_;{}")
    ):
        return ""
    return text[:96]


def utc_time(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo:
            return dt.astimezone(UTC).strftime("%d.%m.%Y · %H:%M UTC" if current() == "ru" else "%Y-%m-%d · %H:%M UTC")
    except (TypeError, ValueError, OverflowError):
        pass
    return ""


@cache
def material_names(code):
    return json.loads(
        (Path(__file__).with_name("locales") / f"materials.{code}.json").read_text(
            encoding="utf-8"
        )
    )


def material(value):
    if not isinstance(value, str):
        return ""
    return material_names(current()).get(value.casefold(), "") or (
        name(value) if current() == "ru" and any("А" <= c <= "я" for c in value) else ""
    )


@messages
def MISSION_KINDS():
    return {
        "massacre": tr("edgpt.player_labels", "Combat mission"),
        "assassinate": tr("edgpt.player_labels", "Assassination"),
        "delivery": tr("edgpt.player_labels", "Cargo delivery"),
        "courier": tr("edgpt.player_labels", "Data delivery"),
        "collect": tr("edgpt.player_labels", "Source commodities"),
        "mining": tr("edgpt.player_labels", "Mining"),
        "sightseeing": tr("edgpt.player_labels", "Sightseeing"),
        "passenger": tr("edgpt.player_labels", "Passenger transport"),
        "salvage": tr("edgpt.player_labels", "Salvage"),
        "smuggle": tr("edgpt.player_labels", "Smuggling"),
        "scan": tr("edgpt.player_labels", "Scanning"),
        "hack": tr("edgpt.player_labels", "Hack terminal"),
    }


def localised(value):
    text = name(value)
    if current() == "en" and any("А" <= c <= "я" or c in "ёЁ" for c in text):
        return ""
    return text


def mission_name(d):
    local = localised(d.get("LocalisedName"))
    if local:
        return local
    tokens = str(d.get("Name") or "").strip("$;").casefold().split("_")
    if "massacrewing" in tokens:
        return tr("edgpt.player_labels", "Wing massacre mission")
    if "conflict" in tokens and "war" in tokens:
        return tr("edgpt.player_labels", "Conflict Zone combat")
    return next((MISSION_KINDS[t] for t in tokens if t in MISSION_KINDS), "")


def mission_goal(d):
    target_type = localised(d.get("TargetType_Localised"))
    raw_type = str(d.get("TargetType") or "").strip("$;").casefold()
    pirates = raw_type in {
        "pirate",
        "pirates",
        "пират",
        "пираты",
        "missionutil_factiontag_pirate",
    }
    count = d.get("KillCount")
    if type(count) is int and count >= 0:
        goal = tr("edgpt.player_labels", "Destroy pirates") if pirates else tr("edgpt.player_labels", "Destroy targets")
        goal += f" · {count}"
    else:
        goal = ""
    if target_type and not pirates:
        goal = " · ".join(filter(None, (goal, target_type)))
    for field in ("Target", "TargetFaction"):
        goal = " · ".join(filter(None, (goal, name(d.get(field)))))
    if not goal and type(d.get("TotalItemsToDeliver", d.get("Count"))) is int:
        goal = (
            (tr("edgpt.player_labels", "Deliver cargo · ") if "TotalItemsToDeliver" in d else tr("edgpt.player_labels", "Required · "))
            + str(d.get("TotalItemsToDeliver", d.get("Count")))
            + tr("edgpt.player_labels", " units")
        )
    if not goal and type(d.get("PassengerCount")) is int:
        goal = tr("edgpt.player_labels", "Transport passengers · ") + str(d["PassengerCount"])
    return goal
