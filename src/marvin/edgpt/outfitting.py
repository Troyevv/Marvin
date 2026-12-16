"""Localised cockpit equipment from Journal fields and the offline EDDI catalogue."""
import json
from functools import cache
from importlib.resources import files

from .player_labels import name


@cache
def catalogue(section):
    return json.loads(files("marvin.edgpt").joinpath("locales", section + ".ru.json").read_text("utf-8"))


GROUPS = {
    "core": ("Основные модули", "circuitry"),
    "internal": ("Дополнительные внутренние модули", "stack"),
    "weapon": ("Вооружение", "crosshair"),
    "utility": ("Вспомогательные крепления", "gear-six"),
    "finish": ("Косметические элементы", "eye"),
}
COSMETIC = {
    "paintjob": "Окраска", "decal": "Декаль", "shipkit": "Обвес", "bobble": "Украшение кабины",
    "enginecolour": "Цвет двигателей", "weaponcolour": "Цвет вооружения",
    "nameplate": "Именная табличка", "stringlights": "Подсветка кабины",
    "shipid": "Бортовая маркировка", "vesselvoice": "Голос бортового компьютера",
}
CORE = {"armour", "powerplant", "mainengines", "frameshiftdrive", "lifesupport", "powerdistributor",
        "radar", "fueltank", "cargohatch", "shipcockpit"}
MOUNT = {"Gimballed": "Карданный подвес", "Fixed": "Фиксированное", "Turreted": "Турель"}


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
        "group": group, "title": name(row.get("Item_Localised")) or (known[0] if known else cosmetic or ("Фонарь кабины" if slot == "shipcockpit" else "Неизвестный модуль")),
        "rating": str(known[1]) + known[2] if known else None, "mount": MOUNT.get(known[3]) if known else None,
        "blueprint": names.get(blueprint.replace("_", "").lower(), "Модификация без перевода") if blueprint else None,
        "level": engineering.get("Level"), "effect": name(engineering.get("ExperimentalEffect_Localised"))
        or (names.get(effect.replace("_", "").lower(), "Эффект без перевода") if effect else None),
        "health": 100 * health if type(health) in (float, int) and 0 <= health <= 1 else None,
        "slot": row.get("Slot"), "symbol": row.get("Item"), "blueprint_id": blueprint, "effect_id": effect,
    }


def engineering_slot_label(slot):
    """Distinguish repeated hardpoints and optional slots in the plan editor."""
    key = slot.casefold()
    names = {"mainengines":"Двигательная установка", "frameshiftdrive":"Рамочно-сместительный двигатель",
             "powerplant":"Силовая установка", "powerdistributor":"Распределитель питания",
             "armour":"Обшивка", "lifesupport":"Система жизнеобеспечения", "radar":"Сенсоры",
             "fueltank":"Топливный бак", "cargohatch":"Грузовой люк", "shipcockpit":"Кабина"}
    if key in names:
        return names[key]
    if "hardpoint" in key:
        size, suffix = key.split("hardpoint", 1)
        title = {"tiny":"Вспомогательное крепление", "small":"Малая точка подвески",
                 "medium":"Средняя точка подвески", "large":"Большая точка подвески",
                 "huge":"Огромная точка подвески"}.get(size,"Точка подвески")
        return f"{title} {suffix}"
    if key.startswith("slot"):
        return "Отсек " + slot[4:].split("_")[0]
    return slot
