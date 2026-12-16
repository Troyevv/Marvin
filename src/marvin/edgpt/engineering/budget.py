"""Quantities in units, using the observed slot and unlocked engineer rank."""

import hashlib
import json
from collections import Counter
from functools import cache
from importlib.resources import files

from ..outfitting import catalogue


@cache
def catalog():
    root = files(__package__)
    package = root.joinpath("catalog.json").read_bytes()
    manifest = json.loads(root.joinpath("provenance.json").read_text("utf-8"))
    if hashlib.sha256(package).hexdigest() != manifest["sha256"]:
        raise ValueError("Invalid engineering catalogue checksum")
    data = json.loads(package)
    categories = {}
    for category, names in data["material_categories"].items():
        for name in names:
            if name in categories or name not in catalogue("materials"):
                raise ValueError(f"Unknown or duplicate engineering material: {name}")
            categories[name] = category
    for blueprint in data["blueprints"].values():
        recipes = [*blueprint["grades"], *(data["effects"][e]["ingredients"] for e in blueprint["effects"])]
        if len(blueprint["grades"]) != 5 or any(
            mat not in categories or type(count) is not int or count < 1
            for recipe in recipes if recipe is not None for mat, count in recipe.items()
        ):
            raise ValueError("Invalid engineering recipe")
    data["categories"] = categories
    return data


def compatible_effects(blueprint, symbol):
    scoped = blueprint.get("observed_effects")
    return scoped.get(symbol, []) if scoped and len(blueprint["effects"]) > 1 else blueprint["effects"]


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
    blueprint = data["blueprints"].get(target["blueprint_id"])
    item = slot.get("Item", "").lower()
    if not slot or item != target["expected_module_symbol"].lower():
        blocked.append("Оснащение слота изменилось или ещё не наблюдалось")
    if not blueprint or item not in blueprint["module_symbols"]:
        blocked.append("Совместимость этого модуля и чертежа не подтверждена")
    if blocked:
        return cost, blocked, None
    current = slot.get("Engineering") or {}
    effect = current.get("ExperimentalEffect")
    wanted = target.get("experimental_effect_id", effect)
    if wanted and wanted not in compatible_effects(blueprint, item):
        blocked.append("Совместимость экспериментального эффекта не подтверждена")
    if effect and not wanted:
        blocked.append("Для снятия эффекта требуется проверка в игре")
    same = current.get("BlueprintName", "").lower() == target["blueprint_id"].lower()
    if current and not same:
        blocked.append("Замена текущего чертежа требует сверки затрат")
    level = current.get("Level") if same else 0
    quality = current.get("Quality") if same else None
    grade = target["grade"]
    if same and (type(level) is not int or not 1 <= level <= 5):
        blocked.append("Неизвестен текущий уровень")
    options = candidates(blueprint, engineers)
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
        cost.update(data["effects"][wanted]["ingredients"])
    if same and (type(quality) not in (int, float) or quality != 1):
        blocked.append("Степень улучшения текущего уровня неполная или неизвестна. Точный остаток материалов требует сверки.")
    if grade > level:
        if engineer["rank"] != 5:
            blocked.append("Норма попыток для текущего ранга не подтверждена")
        else:
            for g in range(level + 1, grade + 1):
                if blueprint["grades"][g - 1] is None:
                    blocked.append(f"Нет проверенного рецепта G{g}")
                    continue
                count = data["rules"]["max_rank_full_grade_attempts"][g - 1]
                cost.update({k: v * count for k, v in blueprint["grades"][g - 1].items()})
    return cost, blocked, engineer
