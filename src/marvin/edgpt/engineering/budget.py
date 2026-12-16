"""Quantities in units, using the observed slot and unlocked engineer rank."""

import hashlib
import json
from collections import Counter
from functools import cache
from importlib.resources import files

from math import gcd

from ..outfitting import display_module


@cache
def catalog():
    root = files(__package__)
    package = root.joinpath("catalog.json").read_bytes()
    manifest = json.loads(root.joinpath("provenance.json").read_text("utf-8"))
    if hashlib.sha256(package).hexdigest() != manifest["sha256"]:
        raise ValueError("Invalid engineering catalogue checksum")
    data = json.loads(package)
    if data["schema_version"] != 2 or data["version"] != manifest["data_version"]:
        raise ValueError("Invalid engineering catalogue version")
    for family in data["families"].values():
        recipes = [effect["ingredients"] for effect in family["effects"].values()]
        for bp in family["blueprints"].values():
            if len(bp["grades"]) != 5:
                raise ValueError("Invalid engineering grades")
            recipes.extend(r for r in bp["grades"] if r is not None)
        if any(not recipe or any(mat not in data["materials"] or type(n) is not int or n < 1
                                 for mat, n in recipe.items()) for recipe in recipes):
            raise ValueError("Invalid engineering recipe")
    return data


def localized_module(slot):
    module = display_module(slot)
    alternative = catalog()["modules"].get((module["symbol"] or "").lower(), {}).get("display")
    if alternative and not slot.get("Item_Localised"):
        title, size, rating = alternative
        module.update(title=title, rating=size + rating)
    return module


def family_for(slot):
    module = catalog()["modules"].get((slot.get("Item") or "").lower(), {})
    if module.get("status") == "built_in":
        return {}, "Сопротивление зоне подавления уже встроено"
    current = slot.get("Engineering") or {}
    if current.get("Legacy"):
        return {}, "Требуется сверка конфигурации модуля"
    if module.get("status") == "special" or str(current.get("BlueprintName") or "").lower().startswith("preengineered"):
        return {}, "Особый преднастроенный модуль"
    family = catalog()["families"].get(module.get("family"))
    observed = str(current.get("BlueprintName") or "").casefold()
    if family and observed and all(observed != key.casefold() for key in family["blueprints"]):
        return {}, "Установленная модификация не входит в обычные чертежи этого модуля"
    return (family, None) if family else ({}, "Нет проверенных вариантов для этого модуля")


def exchange_rate(offered, received):
    """Minimum integral batch at one material trader, in the requested direction."""
    materials = catalog()["materials"]
    a, b = materials[offered], materials[received]
    if offered == received or a["category"] != b["category"] or not (a["group"] and b["group"]):
        return None
    diff = a["grade"] - b["grade"]
    rules = catalog()["rules"]["trader"]
    give = rules["same_group_up"][0] ** max(-diff, 0)
    take = rules["same_group_down"][1] ** max(diff, 0)
    if a["group"] != b["group"]:
        give *= rules["same_grade_other_group"][0]
    divisor = gcd(give, take)
    return give // divisor, take // divisor


@cache
def trader_reference(material_id):
    data = catalog()
    mat = data["materials"][material_id]
    if not mat["group"]:
        return "Торговцы материалами не принимают этот компонент."
    # A static exchange reference. Stock, affordability and route planning do not enter the rate.
    groups = {}
    for symbol, source in data["materials"].items():
        if source["category"] == mat["category"] and source["group"]:
            rate = exchange_rate(symbol, material_id)
            if rate:
                groups[source["group"] == mat["group"], source["grade"]] = f"{rate[0]}:{rate[1]}"
    rows = []
    for same, label in ((True, "Своя группа"), (False, "Другая группа")):
        rates = [f"G{g} {rate}" for (own, g), rate in sorted(groups.items()) if own == same]
        rows.append(label + " · " + ", ".join(rates))
    return data["trader_groups"][mat["group"]] + ". Отдаёте : получаете. " + ". ".join(rows)


def comparison(target, slot):
    """Model complete grades using the installed module's base and simple multiplicative attributes."""
    data = catalog()
    item = slot["Item"].lower()
    current = slot.get("Engineering") or {}
    model = data["comparisons"].get(item)
    effect = current.get("ExperimentalEffect")
    wanted = target.get("experimental_effect_id", effect)
    if current and current.get("Quality") != 1:
        return []
    if (model and current.get("BlueprintName") == model["blueprint"] == target["blueprint_id"]
            and current.get("Level") == model["from_grade"] and effect == model["from_effect"]
            and target["grade"] == model["to_grade"] and wanted == model["to_effect"]):
        return model["rows"]
    family, _ = family_for(slot)
    bp = family["blueprints"][target["blueprint_id"]]
    old = bp["modifiers"][current["Level"] - 1] if current else {}
    new = bp["modifiers"][target["grade"] - 1]
    effects = family["effects"]
    rows = []
    for key, base in data["modules"][item].get("base", {}).items():
        factors = [old.get(key, 0), effects.get(effect, {}).get("modifiers", {}).get(key, 0),
                   new.get(key, 0), effects.get(wanted, {}).get("modifiers", {}).get(key, 0)]
        if None in factors:
            continue
        before = round(base * (1 + factors[0]) * (1 + factors[1]), 6)
        after = round(base * (1 + factors[2]) * (1 + factors[3]), 6)
        if before != after:
            label, unit = data["stats"][key]
            rows.append(dict(label=label, unit=unit, before=before, after=after))
    return rows


def candidates(blueprint, engineers):
    return [
        {"name": name, **catalog()["engineers"][name], "max_grade": grade, "access": engineers.get(name, {}).get("Progress"),
         "rank": engineers.get(name, {}).get("Rank")}
        for name, grade in blueprint["engineers"].items()
    ]


def evaluate(target, slot, engineers):
    data = catalog()
    blocked = []
    cost = Counter()
    family, reason = family_for(slot)
    blueprint = family.get("blueprints", {}).get(target["blueprint_id"])
    item = slot.get("Item", "").lower()
    if not slot or item != target["expected_module_symbol"].lower():
        blocked.append("Оснащение слота изменилось или ещё не наблюдалось")
    if not blueprint:
        blocked.append(reason or "Совместимость этого модуля и чертежа не подтверждена")
    if blocked:
        return cost, blocked, None
    current = slot.get("Engineering") or {}
    effect = current.get("ExperimentalEffect")
    wanted = target.get("experimental_effect_id", effect)
    if wanted and wanted not in family["effects"]:
        blocked.append("Совместимость экспериментального эффекта не подтверждена")
    if effect and not wanted:
        blocked.append("Для снятия эффекта требуется проверка в игре")
    same = current.get("BlueprintName", "").lower() == target["blueprint_id"].lower()
    if current and not same:
        blocked.append("Замена текущего чертежа требует сверки затрат")
    level = current.get("Level") if same else 0
    quality = current.get("Quality") if same else None
    grade = target["grade"]
    if not blueprint["grades"][grade - 1]:
        blocked.append(f"Чертёж недоступен на уровне G{grade}")
    if same and (type(level) is not int or not 1 <= level <= 5):
        blocked.append("Неизвестен текущий уровень")
    if effect and effect not in family["effects"]:
        blocked.append("Установлен нестандартный экспериментальный эффект")
    options = candidates(blueprint, engineers)
    if wanted != effect and wanted in family["effects"]:
        options = [e for e in options if e["name"] in family["effects"][wanted]["engineers"]]
    if target.get("engineer"):
        options = [e for e in options if e["name"] == target["engineer"]]
    eligible = [e for e in options if e["max_grade"] >= grade and e["access"] == "Unlocked"]
    engineer = max(eligible, key=lambda e: e["rank"] or 0, default=None)
    if not engineer:
        blocked.append("Доступ к подходящему инженеру не подтверждён")
    if blocked:
        return cost, blocked, engineer
    if same and level > grade:
        return cost, ["Целевой уровень ниже текущего"], engineer
    if wanted and wanted != effect:
        cost.update(family["effects"][wanted]["ingredients"])
    if same and (type(quality) not in (int, float) or quality != 1):
        blocked.append("Степень улучшения текущего уровня неполная или неизвестна. Точный остаток материалов требует сверки.")
    if grade > level:
        rank = engineer["rank"]
        if type(rank) is not int or not 1 <= rank <= 5:
            blocked.append("Норма попыток для текущего ранга не подтверждена")
        elif grade > rank:
            blocked.append("Для целевого уровня потребуется повышение ранга инженера")
        elif rank < 5 and grade - level > 1:
            blocked.append("Расход следующих уровней зависит от повышения репутации в процессе")
        else:
            for g in range(level + 1, grade + 1):
                if blueprint["grades"][g - 1] is None:
                    blocked.append(f"Нет проверенного рецепта G{g}")
                    continue
                count = (1 if target["blueprint_id"] == "GuardianModule_Sturdy" else
                         data["rules"]["full_grade_attempts_by_rank"][str(rank)][g - 1])
                cost.update({k: v * count for k, v in blueprint["grades"][g - 1].items()})
    return cost, blocked, engineer
