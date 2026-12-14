"""Player-facing vocabulary for normalized EDGPT facts."""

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
            return dt.astimezone(UTC).strftime("%d.%m.%Y · %H:%M UTC")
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


MISSION_KINDS = {
    "massacre": "Боевое задание",
    "assassinate": "Устранение цели",
    "delivery": "Доставка груза",
    "courier": "Доставка данных",
    "collect": "Поиск товаров",
    "mining": "Добыча ресурсов",
    "sightseeing": "Туристический рейс",
    "passenger": "Перевозка пассажиров",
    "salvage": "Поиск груза",
    "smuggle": "Доставка контрабанды",
    "scan": "Сканирование",
    "hack": "Взлом терминала",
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
        return "Боевое задание крыла"
    if "conflict" in tokens and "war" in tokens:
        return "Бой в зоне конфликта"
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
        goal = "Уничтожить пиратов" if pirates else "Уничтожить цели"
        goal += f" · {count}"
    else:
        goal = ""
    if target_type and not pirates:
        goal = " · ".join(filter(None, (goal, target_type)))
    for field in ("Target", "TargetFaction"):
        goal = " · ".join(filter(None, (goal, name(d.get(field)))))
    if not goal and type(d.get("TotalItemsToDeliver", d.get("Count"))) is int:
        goal = (
            ("Доставить груз · " if "TotalItemsToDeliver" in d else "Требуется · ")
            + str(d.get("TotalItemsToDeliver", d.get("Count")))
            + " ед."
        )
    if not goal and type(d.get("PassengerCount")) is int:
        goal = "Перевезти пассажиров · " + str(d["PassengerCount"])
    return goal
