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


def assess(target, slot, engineers):
    """Separate evidence of completion, activation safety and cost precision."""
    data = catalog()
    cost, reasons = Counter(), []
    current = slot.get("Engineering") or {}
    effect = current.get("ExperimentalEffect")
    wanted = target.get("experimental_effect_id", effect)
    grade = target["grade"]
    level = current.get("Level")
    quality = current.get("Quality")
    same = str(current.get("BlueprintName")).casefold() == target["blueprint_id"].casefold()
    known_level = type(level) is int and 1 <= level <= 5
    full = type(quality) in (int, float) and quality == 1
    # A missing effect on a finished grade cannot prove absence. A new
    # unmodified module has no effect, and omission in the goal means retain.
    unknown_effect = ("experimental_effect_id" in target and effect is None and current
                      and ("ExperimentalEffect" in current or level == grade))
    evidence = dict(current_grade=level if known_level else None,
                    current_blueprint=current.get("BlueprintName"),
                    current_quality=quality if type(quality) in (int, float) and 0 <= quality <= 1 else None,
                    current_effect=effect, grade_complete=same and level == grade and known_level and full,
                    effect_complete=None if unknown_effect else wanted == effect,
                    complete=False, plannable=False, reasons=reasons, engineer=None)
    family, reason = family_for(slot)
    blueprint = family.get("blueprints", {}).get(target["blueprint_id"])
    if str(slot.get("Item")).casefold() != target["expected_module_symbol"].casefold():
        reasons.append("Оснащение слота изменилось или ещё не наблюдалось")
    elif not blueprint:
        reasons.append(reason or "Совместимость этого модуля и чертежа не подтверждена")
    elif not blueprint["grades"][grade - 1]:
        reasons.append(f"Чертёж недоступен на уровне G{grade}")
    elif wanted and wanted not in family["effects"]:
        reasons.append("Совместимость экспериментального эффекта не подтверждена")
    elif effect and effect not in family["effects"]:
        reasons.append("Установлен нестандартный экспериментальный эффект")
    elif current and not same:
        reasons.append("Замена текущего чертежа требует сверки затрат")
    elif same and not known_level:
        reasons.append("Неизвестен текущий уровень")
    elif same and level > grade:
        reasons.append("Целевой уровень ниже текущего")
    if reasons:
        return cost, evidence
    if evidence["grade_complete"] and evidence["effect_complete"]:
        evidence.update(complete=True, plannable=True)
        return cost, evidence

    level = level if same else 0
    options = candidates(blueprint, engineers)
    if unknown_effect:
        reasons.append("Эффект не подтверждён. Сверьте оснащение в игре")
    elif wanted and wanted != effect:
        recipe = family["effects"][wanted]
        cost.update(recipe["ingredients"])
        options = [e for e in options if e["name"] in recipe["engineers"]]
    elif effect and not wanted:
        reasons.append("Для снятия эффекта требуется проверка в игре")
    if same and not full:
        reasons.append("Качество текущего уровня неполное или неизвестно. Сверьте оснащение в игре")
    if target.get("engineer"):
        options = [e for e in options if e["name"] == target["engineer"]]
    eligible = [e for e in options if e["max_grade"] >= grade and e["access"] == "Unlocked"]
    engineer = max(eligible, key=lambda e: e["rank"] or 0, default=None)
    evidence["engineer"] = engineer
    rank = engineer and engineer["rank"]
    if not engineer:
        reasons.append("Доступ к подходящему инженеру не подтверждён")
    elif type(rank) is not int or not 1 <= rank <= 5:
        reasons.append("Норма попыток для текущего ранга не подтверждена")

    # The catalogue gives full-grade norms. Future ranks may change, so
    # reserve only their guaranteed minimum, never a guessed final cost.
    norms = data["rules"]["full_grade_attempts_by_rank"]
    variable = not engineer or type(rank) is not int or not 1 <= rank <= 5
    for g in range(level + 1, grade + 1):
        recipe = blueprint["grades"][g - 1]
        if not recipe:
            reasons.append(f"Нет проверенного рецепта G{g}")
            continue
        if target["blueprint_id"] == "GuardianModule_Sturdy":
            count = 1
        elif variable or g > rank or (g > level + 1 and rank < 5):
            count = min(row[g - 1] for row in norms.values())
        else:
            count = norms[str(rank)][g - 1]
        cost.update({k: v * count for k, v in recipe.items()})
    evidence["plannable"] = not reasons
    if not variable and grade > rank:
        reasons.append(f"Повысьте ранг инженера до G{grade}. Указана минимальная потребность")
    elif not variable and rank < 5 and grade - level > 1:
        reasons.append("Расход следующих уровней зависит от повышения репутации в процессе")
    return cost, evidence


def evaluate(target, slot, engineers):
    cost, evidence = assess(target, slot, engineers)
    return cost, evidence["reasons"], evidence["engineer"]
