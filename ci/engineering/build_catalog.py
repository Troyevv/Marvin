"""Rebuild the offline Live catalogue from pinned source checkouts (no network at runtime)."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/marvin/edgpt/engineering"
LOCALES = PACKAGE.parent / "locales"
REPORT = ROOT / "docs/design/edgpt-flight/implementation/engineering-assistant/testing"
OMH = "ccad49c4d9e365131ddb2ff023c40ac47f742879"
EDDI = "b0781bc9c6d1a17afade68185851dcda357f645e"
EDSY = "9b93daf98cd4aadd5b595ecf55e283e7d9fdbf4b"
# Independent, directly multiplicative module attributes. Ship-level performance,
# conversions, resistances and experimental behaviours use different rules.
STATS = {
    "MASS": ("Масса модуля", "т"), "INTEGRITY": ("Прочность модуля", "ед."),
    "POWER_DRAW": ("Энергопотребление", "МВт"), "FSD_OPTIMISED_MASS": ("Оптимальная масса", "т"),
    "ENGINE_OPTIMAL_MASS": ("Оптимальная масса двигателей", "т"),
}
CORIOLIS = "0db9234b5b9ce8c939ea84133d7ce336eea88e27"


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def java(path):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="utf-8-sig"), flags=re.S)


def words(s):
    return re.sub(r"[^a-z0-9]", "", s.casefold())


def dictionary(file):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        return {r["messageKey"].split(".")[-1]: r for r in csv.DictReader(stream)}


def checked(path, expected):
    sha = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    if sha != expected or subprocess.check_output(["git", "-C", str(path), "status", "--porcelain"]):
        raise ValueError(f"Expected clean {path} at {expected}")


def equipment(java_root):
    enum = java(java_root / "enums/HorizonsBlueprintName.java")
    primary = {}
    groups = {}
    for family, group, extra in re.findall(r"^\s*(\w+)\(BlueprintGroup\.(\w+),\s*BlueprintCategory\.\w+([^)]*)\)", enum, re.M):
        primary.setdefault(group, family)
        groups[family] = primary[group] if "false" in extra else family
    symbols = defaultdict(set)
    classes = defaultdict(Counter)
    variants = defaultdict(set)
    attributes = defaultdict(dict)
    module_labels = {}
    modules_locale = dictionary(java_root.parents[3] / "resources/locale/blueprint/horizons/names.csv")
    for file in sorted((java_root / "domain/ships").rglob("*.java")):
        content = java(file)
        for match in re.finditer(r'\bnew\s+(\w+)\(\s*"(\w+)"\s*,[^;{}]*?HorizonsBlueprintName\.(\w+)\s*,[^;{}]*?,\s*"([\w]+)"\s*,', content):
            cls, sku, name, symbol = match.groups()
            symbol = symbol.lower()
            declaration = content[match.end():content.index(";", match.end())]
            normal = "_MERC" not in sku and not re.search(r"_PRE(?:_|$)", sku)
            if normal:
                for key, number in re.findall(r"Map.entry\(HorizonsModifier\.(\w+),\s*(\d+(?:\.\d+)?)\)", declaration):
                    if key in STATS:
                        attributes[symbol][key] = float(number)
                size = re.search(r"ModuleSize.SIZE_(\d+),\s*ModuleClass\.(\w+)", match[0])
                if name.lower() in modules_locale and size:
                    module_labels[symbol] = [modules_locale[name.lower()]["ru"], *size.groups()]
            family = groups.get(name, name)
            symbols[family].add(symbol.lower())
            variants[symbol.lower()].add(sku)
            classes[family][cls] += 1
    return symbols, classes, variants, attributes, module_labels


def journal_ids(root, classes, canonical):
    source = java(root / "enums/HorizonsBlueprintType.java")
    methods = re.split(r"(?:public|private) String (\w+)\(ShipModule module\)\s*\{", source)
    methods = dict(zip(methods[1::2], methods[2::2]))
    names = {}
    for options, value in re.findall(r'case\s+([A-Z_\d,\s]+?)\s*->\s*("[\w]+"|resolve\w+\(module\))\s*;', methods["getJournalName"]):
        for option in options.split(","):
            names[option.strip()] = value

    def lookup(family, key):
        expr = names[key]
        if expr.startswith("resolve"):
            body = methods[expr.split("(")[0]].split("};")[0]
            cls = classes[family].most_common(1)[0][0]
            for cases, value in re.findall(r'case\s+([\w,\s]+?)\s*->\s*(.*?);', body, re.S):
                if cls in re.findall(r"(\w+)\s+_", cases):
                    expr = re.findall(r'"([^"]+)"', value)[-1]
                    break
            else:
                expr = re.search(r'default\s*->\s*"([^"]*)"', body)[1]
        key = expr.strip('"').lower()
        if not key:
            raise ValueError((family, cls, expr))
        return canonical.get(key, key)
    return lookup


def definitions(path, experimental):
    code = java(path)
    name = "HorizonsExperimentalEffectBlueprint" if experimental else "HorizonsModuleBlueprint"
    for entry in re.split(r"new\s+" + name + r"\(\s*", code)[1:]:
        head = re.match(r"HorizonsBlueprintName\.(\w+),\s*HorizonsBlueprintType\.(\w+),\s*(?:HorizonsBlueprintGrade\.GRADE_(\d),\s*)?Map\.of\((.*?)\)", entry, re.S)
        if not head:
            raise ValueError((path, entry[:180]))
        family, typ, grade, ingredients = head.groups()
        cost = {k.lower(): int(v) for k,v in re.findall(r"(?:Raw|Manufactured|Encoded)\.(\w+),\s*(\d+)", ingredients)}
        if not cost or len(cost) * 2 != len(ingredients.split(",")):
            raise ValueError((path, ingredients))
        engineer_list = re.search(r"List\.of\(\s*(Engineer\.\w+(?:,\s*Engineer\.\w+)*)\s*\)", entry)
        if not engineer_list:
            raise ValueError((path, entry[:160]))
        modifiers = {}
        for key, expr in re.findall(r'HorizonsModifier\.(\w+),\s*(new Horizons\w+ModifierValue[^\n]*)', entry[:engineer_list.start()]):
            if key not in STATS:
                continue
            percent = re.search(r'percentage(Positive|Negative)\(\s*[\d.]+,\s*([\d.]+)\)', expr)
            modifiers[key] = (float(percent[2]) * (-1 if percent[1] == "Negative" else 1)) if percent else None
        yield family, typ, int(grade or 0), cost, re.findall(r"Engineer\.(\w+)", engineer_list[1]), modifiers


def material_data(j, loc, used):
    rarities = {key: (int(grade), int(limit)) for key, limit, grade in re.findall(
        r"(\w+)\((\d+), (\d+), EdAwesomeIcon", java(j / "enums/Rarity.java"))}
    trading = set(re.findall(r"(\w+)\(true\)", java(j / "enums/HorizonsMaterialType.java")))
    spawn = dict(re.findall(r"HORIZONSMATERIAL_LOCATION.put\(\w+\.(\w+), List.of\(([^)]*)\)\)", java(j / "constants/SpawnConstants.java")))
    locations = dictionary(loc / "material/horizons/spawn.csv")
    materials = {}
    local_names = load(LOCALES / "materials.ru.json")
    for category in ("Raw", "Manufactured", "Encoded"):
        translations = dictionary(loc / f"material/horizons/{category.lower()}.csv")
        for code, rarity, group in re.findall(r"^\s*(\w+)\(Rarity\.(\w+),\s*HorizonsMaterialType\.(\w+)", java(j / f"enums/{category}.java"), re.M):
            symbol = code.lower()
            if group not in trading and symbol not in used:
                continue
            grade, limit = rarities[rarity]
            labels = []
            for place in spawn.get(code, "").split(","):
                entry = locations.get(place.strip().lower())
                if entry and entry["ru"]:
                    label = re.sub(r"\s*\[[^]]*\]|\s*\([^()]*\{\d+\}[^()]*\)", "", entry["ru"]).strip()
                    if label and label not in labels:
                        labels.append(label.replace("FSD", "РСД").replace("РСД(", "РСД ("))
            if symbol == "tg_causticcrystal":
                labels = ["Облако таргоидов или поле обломков Титана"]
            elif symbol == "tg_abrasion03":
                labels = ["Поверхность таргоидского Титана"]
            if not labels:
                raise ValueError(("gathering", category, code, spawn.get(code)))
            materials[symbol] = dict(name=local_names.get(symbol) or translations[symbol]["ru"],
                                     category=category, grade=grade, limit=limit,
                                     group=group if group in trading else None, gathering=" · ".join(labels))
    if used - materials.keys():
        raise ValueError(("missing materials", used - materials.keys()))
    return materials


def engineer_data(j, loc):
    offices = dict(re.findall(r'^\s*(\w+)\("([^"]+)"\)', java(j / "enums/Settlement.java"), re.M))
    steps = dict(re.findall(r'(HORIZONS_\w+)\(HorizonsBlueprintName\.\w+,\s*"([^"]+)"', java(j / "enums/EngineerPrerequisite.java")))
    names = dictionary(loc / "engineer/names.csv")
    descriptions = dictionary(loc / "blueprint/horizons/description.csv")
    engineers = {}
    aliases = {}
    for key, base, system, conditions in re.findall(r'(\w+)\(Expansion.HORIZONS, Region.\w+, Settlement\.(\w+), Specialisation.\w+, new StarSystem\("([^"]+)"[^)]*\), List.of\(([^)]*)\)', java(j / "enums/Engineer.java")):
        if key == "REMOTE_WORKSHOP":
            continue
        name = names[key.lower()]
        official = name[""]  # displayed English name, including callsigns
        steps_ru = [descriptions[steps[k].split(".")[-1]]["ru"] for k in re.findall(r"EngineerPrerequisite\.(\w+)", conditions)]
        if len(steps_ru) != 3 or not all(steps_ru):
            raise ValueError(("engineer", key, steps_ru))
        engineers[official] = dict(display_name=name["ru"], system=system, base=offices[base],
                                   unlock=" ".join(steps_ru), source="ED Odyssey Materials Helper · Horizons")
        aliases[key] = official
    return engineers, aliases


def inventory(families, symbols, variants, attributes, labels):
    registry = load(LOCALES / "outfitting.ru.json")
    result = {}
    for family, ids in symbols.items():
        for symbol in ids:
            variants_for_symbol = variants[symbol]
            restricted = (re.search(r"_fighter(?:_|$)", symbol) or all("_MERC" in v or re.search(r"_PRE(?:_|$)", v) for v in variants_for_symbol)
                          or "PLASMA_ACCELERATOR_3_B_F_MK_II" in variants_for_symbol)
            if restricted:
                result[symbol] = {"status":"special"}
            elif family in ("POWER_DISTRIBUTOR", "POWER_PLANT") and "guardian" in symbol:
                result[symbol] = {"family":"GUARDIAN_" + family}
            elif family in families:
                result[symbol] = {"family":family}
            else:
                result[symbol] = {"status":"no_blueprints"}
    implicit_ship_equipment = {"cockpit", "int_codexscanner", "hpt_shipdatalinkscanner", "int_planetapproachsuite",
                               "int_planetapproachsuite_advanced", "int_largecargorack_size6_class1",
                               "int_lifesupport_size0_class1", "int_shieldgenerator_size0_class3"}
    for symbol in registry.keys() - result.keys():
        # EDDI identifies these as standard, non-SCO FSDs in ModuleDefinitions.cs.
        if re.fullmatch(r"int_hyperdrive_size8_class[1-5]", symbol):
            result[symbol] = {"family":"FRAME_SHIFT_DRIVE"}
        elif symbol == "anacondamkii_armour_grade1_default":
            result[symbol] = {"family":"ARMOUR"}
        elif "fighter" in symbol or symbol.startswith(("vehicle_", "lander")):
            result[symbol] = {"status":"special"}
        elif symbol in implicit_ship_equipment or symbol.startswith(("string_lights_", "ext_emitter_", "int_largebuggybay_")):
            result[symbol] = {"status":"no_blueprints"}
        else:
            raise ValueError(("unclassified equipment", symbol))
    for symbol, row in result.items():
        if row.get("family") and attributes.get(symbol):
            row["base"] = attributes[symbol]
        if symbol not in registry and labels.get(symbol) and labels[symbol][0]:
            row["display"] = labels[symbol]
    return dict(sorted(result.items()))


def verify_and_publish(data, args):
    families, modules = data["families"], data["modules"]
    edsy_reader = """const fs=require('node:fs'),vm=require('node:vm');
    const context=vm.createContext(Object.create(null),{codeGeneration:{strings:false,wasm:false}});
    vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),context,{timeout:3000});
    process.stdout.write(JSON.stringify(context.eddb));"""
    reference = json.loads(subprocess.check_output(["node","-e",edsy_reader,str(args.edsy / "eddb.js")]))
    names = {code:(mat.get("fdname") or "").lower() for code,mat in reference["material"].items()}
    material_rows = {names[k]:v for k,v in reference["material"].items()}
    reference_groups = defaultdict(set)
    for symbol, mat in data["materials"].items():
        other = material_rows[symbol]
        category = reference["mattype"][other["mattype"]]["name"]
        if (category, other["rarity"]) != (mat["category"], mat["grade"]):
            raise ValueError(("independent material classification", symbol))
        group = other["matgrp"]
        if bool(group) != bool(mat["group"]):
            raise ValueError(("independent trader availability", symbol))
        if group:
            reference_groups[mat["group"]].add((category, group))
    if (any(len(ids) != 1 for ids in reference_groups.values())
            or len(set.union(*reference_groups.values())) != len(reference_groups)):
        raise ValueError("Material trader groups disagree")
    reference_recipes = defaultdict(list)
    for section in ("blueprint", "expeffect"):
        for record in reference[section].values():
            key, mats = record.get("fdname"), record.get("mats")
            if not key or not mats:
                continue
            if key.lower() == "guardianmodule_sturdy":
                # EDSY lists all three ingredients in separate grade entries.
                # Live's Ram Tah card and the primary source now require two.
                continue
            for index, recipe in enumerate(mats if isinstance(mats,list) else [mats], 1):
                reference_recipes[key.lower(),index].append({names[k]:v for k,v in recipe.items()})
    expected = load(Path(__file__).with_name("ordinary-families.json"))
    effect_counts = load(Path(__file__).with_name("ordinary-effects.json"))
    mtypes = defaultdict(set)
    for record in reference["module"].values():
        module = modules.get((record.get("fdname") or "").lower(), {})
        if module.get("family"):
            mtypes[module["family"]].add(record["mtype"])
    mtypes["ARMOUR"] = {"cbh"}  # EDSY stores hull-specific armour under each ship.
    matrix = {}
    counts = Counter()
    for family, spec in sorted(families.items()):
        types = [reference["mtype"][t] for t in mtypes[family]]
        caps = {(row.get("fdname") or "").lower():row.get("maxgrade") for t in types
                for i in t.get("blueprints", []) if (row := reference["blueprint"].get(i))}
        effect_ids = {(row.get("fdname") or "").lower() for t in types
                      for i in t.get("expeffects", []) if (row := reference["expeffect"].get(i))}
        if len(spec["effects"]) != effect_counts.get(family, 0) or not spec["effects"].keys() <= effect_ids:
            raise ValueError(("independent effect coverage", family))
        blueprint_ids = sorted(spec["blueprints"])
        if len(blueprint_ids) != expected[family]:
            raise ValueError(("independent family coverage", family, blueprint_ids))
        matrix[family] = {}
        for key,row in sorted(spec["blueprints"].items()):
            grades = [i for i, recipe in enumerate(row["grades"],1) if recipe]
            cap = 1 if family == "GUARDIAN_NANITE_TORPEDO_PYLON" else caps[key.lower()]
            if grades != list(range(1, cap + 1)) or max(row["engineers"].values()) != cap:
                raise ValueError(("independent grade coverage", family, key, grades, cap))
            matrix[family][key] = grades
            counts["grade_recipes"] += len(grades)
            for grade in grades:
                if key != "GuardianModule_Sturdy" and row["grades"][grade-1] not in reference_recipes[key.lower(),grade]:
                    raise ValueError(("EDSY recipe mismatch", family, key, grade))
        for key,effect in spec["effects"].items():
            if key not in ("special_blinding_shell",) and effect["ingredients"] not in reference_recipes[key.lower(),1]:
                raise ValueError(("EDSY effect mismatch",family,key))
        counts["family_effects"] += len(spec["effects"])
    if set(expected) != set(matrix):
        raise ValueError(("missing families", set(expected) ^ set(matrix)))
    observations = load(Path(__file__).with_name("journal.json"))
    for event in observations:
        family = families[modules[event["symbol"]]["family"]]
        key = event["effect"]
        recipe = (family["effects"][key]["ingredients"] if key else
                  family["blueprints"][event["blueprint"]]["grades"][event["grade"]-1])
        if recipe != event["ingredients"]:
            raise ValueError(("Journal disagreement", event["symbol"], event["blueprint"], key))
    counts.update(families=len(matrix), family_blueprints=sum(expected.values()), blueprint_ids=len(data["blueprints"]),
                  effect_ids=len(data["effects"]), engineers=len(data["engineers"]), materials=len(data["materials"]),
                  equipment=len(modules), journal_observations=len(observations))
    manifest = dict(schema_version=2, data_version=data["version"], rules_version="Frontier Live 18.08",
                    sources=data["sources"], coverage=dict(counts), source_revisions=dict(omh=OMH,coriolis=CORIOLIS,edsy=EDSY,eddi=EDDI))
    write(PACKAGE / "catalog.json", data)
    manifest["sha256"] = hashlib.sha256((PACKAGE / "catalog.json").read_bytes()).hexdigest()
    write(PACKAGE / "provenance.json", manifest)
    write(REPORT / "catalog-grades.json", matrix)
    lines = ["# Матрица корабельной инженерии Live", "",
             "Единица покрытия — семейство оборудования, чертёж и доступный уровень. "
             "Числа вариантов сверяются по обычным чертежам Inara, пределы уровней и принадлежность семейству — по EDSY. "
             "Для встроенной защиты нанитовой установки используется карточка Ram Tah. "
             "Все количества ингредиентов проверяются отдельно от количества попыток.", "",
             "| Семейство | Модули | Чертежи | Рецепты уровней | Эффекты |",
             "|---|---:|---:|---:|---:|"]
    for family, spec in sorted(families.items(), key=lambda item:item[1]["name"]):
        lines.append(f"| {spec['name']} | {sum(r.get('family') == family for r in modules.values())} | "
                     f"{len(matrix[family])} | {sum(map(len, matrix[family].values()))} | {len(spec['effects'])} |")
    lines.extend(["", f"Итого {len(families)} семейств, {counts['family_blueprints']} сочетаний семейства и чертежа, "
                  f"{counts['grade_recipes']} рецептов уровней, {counts['family_effects']} применений эффектов. "
                  f"В пакете {counts['engineers']} инженеров и {counts['materials']} материалов.", "",
                  "[Уровни по чертежам](catalog-grades.json) · [Совместимость по символам Journal](catalog-equipment.tsv) "
                  "· [Источники и воспроизведение](../../../../../../src/marvin/edgpt/engineering/NOTICE.md)"])
    (REPORT / "catalog-coverage.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    with (REPORT / "catalog-equipment.tsv").open("w", encoding="utf-8", newline="") as out:
        table = csv.writer(out, delimiter="\t", lineterminator="\n")
        table.writerow(["journal_symbol", "family", "eligibility"])
        table.writerows((s, row.get("family", ""), row.get("status", "ordinary")) for s, row in modules.items())
    print(dict(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("omh", type=Path)
    parser.add_argument("coriolis", type=Path)
    parser.add_argument("edsy", type=Path)
    parser.add_argument("eddi", type=Path)
    args = parser.parse_args()
    checked(args.omh, OMH)
    checked(args.coriolis, CORIOLIS)
    checked(args.edsy, EDSY)
    checked(args.eddi, EDDI)
    src = args.omh / "application/src/main"
    j = src / "java/nl/jixxed/eliteodysseymaterials"
    loc = src / "resources/locale"
    c = args.coriolis / "modifications"
    cb, ce = (load(c / f"{n}.json") for n in ("blueprints", "specials"))
    symbols, classes, variants, attributes, labels = equipment(j)
    ids = journal_ids(j, classes, {k.lower():k for k in (*cb,*ce)})
    folders = j / "constants/horizons"
    families = {}
    names = dictionary(loc / "blueprint/horizons/type.names.csv")
    blueprints, effects = {}, {}
    engineers, official = engineer_data(j, loc)
    npc_names = {words(name):name for name in engineers}
    id_rows = re.findall(r'new\((\d+), "([^"]+)",', (args.eddi / "DataDefinitions/Engineer.cs").read_text(encoding="utf-8-sig"))
    npc_ids = {i:npc_names[words(n)] for i,n in id_rows if words(n) in npc_names}
    if set(npc_ids.values()) != engineers.keys():
        raise ValueError(("missing engineer IDs", engineers.keys() - set(npc_ids.values())))
    bp_labels = load(LOCALES / "engineering.ru.json")
    for file in [*sorted(folders.glob("*/*Blueprints.java")), folders / "ExperimentalEffectBlueprints.java"]:
        experimental = file.name == "ExperimentalEffectBlueprints.java"
        if "PreEngineered" in file.name:
            continue
        for family, typ, grade, cost, people, modifiers in definitions(file, experimental):
            fam = families.setdefault(family, {"blueprints":{}, "effects":{}})
            key = ids(family, typ)
            if family == "SHIELD_BOOSTER" and typ == "FLOW_CONTROL":
                key = "special_shieldbooster_efficient"
            people = [official[p] for p in people]
            if key.lower() == "guardianmodule_sturdy":
                key = "GuardianModule_Sturdy"
            label = names[typ.lower()]["ru"].replace("FSD", "РСД")
            if not label:
                raise ValueError(("translation",typ))
            if experimental:
                fam["effects"][key] = dict(ingredients=cost, engineers=people, modifiers=modifiers)
                effects[key] = {"display_name": label}
            else:
                bp = fam["blueprints"].setdefault(key, {"grades":[None]*5, "engineers":{}, "modifiers":[{} for _ in range(5)]})
                if bp["grades"][grade-1] is not None:
                    raise ValueError(("duplicate grade", family, typ, grade))
                bp["modifiers"][grade-1] = modifiers
                bp["grades"][grade-1] = cost
                for person in people:
                    bp["engineers"][person] = max(grade, bp["engineers"].get(person, 0))
                label = bp_labels.get(words(key), label).strip().replace("FSD", "РСД")
                blueprints[key] = {"name":label}
    # The source keeps Guardian plants and distributors in their human class but
    # returns a different recipe map for Guardian hardware.
    for family in ("POWER_DISTRIBUTOR", "POWER_PLANT"):
        guardian = families[family]["blueprints"].pop("GuardianModule_Sturdy")
        families["GUARDIAN_" + family] = {"blueprints":{"GuardianModule_Sturdy":guardian}, "effects":{}}
    # The nanite pylon has innate resistance; the separate engineer entry is
    # documented by Ram Tah. Buying another upgrade for innate resistance is unnecessary.
    nanite = "GUARDIAN_NANITE_TORPEDO_PYLON"
    families[nanite] = {"blueprints":families["GUARDIAN_GAUSS_CANNON"]["blueprints"], "effects":{}}
    # Both gun families share Dazzle Shell. The fragment-cannon declaration and
    # the current Inara card both include the five mechanical components.
    families["PLASMA_ACCELERATOR"]["effects"]["special_blinding_shell"]["ingredients"] = dict(
        families["FRAGMENT_CANNON"]["effects"]["special_blinding_shell"]["ingredients"])
    # Both the live grade card and the engineer's own specialization list show
    # Short Range G4, corroborated by the independent Coriolis module record.
    families["PULSE_LASER"]["blueprints"]["Weapon_ShortRange"]["engineers"]["The Dweller"] = 4
    used = {mat for family in families.values() for bp in family["blueprints"].values()
            for recipe in bp["grades"] if recipe for mat in recipe}
    used.update(mat for family in families.values() for effect in family["effects"].values()
                for mat in effect["ingredients"])
    materials = material_data(j, loc, used)
    modules = inventory(families, symbols, variants, attributes, labels)
    family_names = dictionary(loc / "blueprint/horizons/names.csv")
    for family, spec in families.items():
        spec["name"] = family_names[family.lower()]["ru"]
    category_names = dictionary(loc / "material/horizons/category.csv")
    trader_groups = {m["group"]:category_names[m["group"].lower()]["ru"]
                     for m in materials.values() if m["group"]}
    for symbol in symbols[nanite]:
        modules[symbol]["status"] = "built_in"
    seed = load(Path(__file__).with_name("scenario.json"))
    seed["rules"]["full_grade_attempts_by_rank"] = {
        str(rank): [min(5, 5 - rank + grade) for grade in range(1, 6)] for rank in range(1, 6)}
    seed["sources"].update({
        "recipes":f"https://github.com/jixxed/ed-odyssey-materials-helper/tree/{OMH}/application/src/main/java/nl/jixxed/eliteodysseymaterials/constants/horizons",
        "rank_cost":f"https://github.com/jixxed/ed-odyssey-materials-helper/blob/{OMH}/application/src/main/java/nl/jixxed/eliteodysseymaterials/enums/HorizonsBlueprintGrade.java",
        "modules":f"https://github.com/EDCD/EDDI/blob/{EDDI}/DataDefinitions/ModuleDefinitions.cs",
        "effects_crosscheck":"https://inara.cz/elite/experimentaleffects/",
        "guardian_recipe":"https://inara.cz/elite/blueprint/182/",
        "dweller_pulse":"https://inara.cz/elite/blueprint/172/",
        "engineer_index":"https://inara.cz/elite/engineers/",
        "family_index":"https://inara.cz/elite/blueprints/",
        "recipe_crosscheck_edsy":f"https://github.com/taleden/EDSY/blob/{EDSY}/eddb.js",
        "trade":f"https://github.com/jixxed/ed-odyssey-materials-helper/blob/{OMH}/application/src/main/java/nl/jixxed/eliteodysseymaterials/domain/HorizonsTradeSuggestion.java",
        "ru_effects":f"https://github.com/jixxed/ed-odyssey-materials-helper/tree/{OMH}/application/src/main/resources/locale",
        "nanite_pylon":"https://inara.cz/elite/blueprint/191/",
        "caustic_crystal":"https://inara.cz/elite/component/216/",
        "hardened_fragments":"https://inara.cz/elite/component/219/",
    })
    data = dict(schema_version=2, version="live-18.08-r3", **seed, blueprints=blueprints, effects=effects,
                engineers=engineers, materials=materials, families=families, modules=modules,
                stats=STATS, trader_groups=trader_groups, engineer_ids=npc_ids)
    verify_and_publish(data, args)
if __name__ == "__main__":
    main()
