"""Ship-scoped equipment and observed commodity, material and Odyssey quantities."""

from collections import Counter

from .shipyard import ship_text
from .tracking import invalidate_route
from .values import identifier, records, select

MODULE_FIELDS = "Slot Item Item_Localised On Priority Health Value AmmoInClip AmmoInHopper Engineering"
MICRO = ("Items", "Components", "Consumables", "Data")
MATERIALS = ("Raw", "Manufactured", "Encoded")


def omit_blank_fields(data, *fields):
    for field in fields:
        if field in data and not ship_text(data[field]):
            del data[field]
    return data


def ships(e, d):
    a = e.action
    if a in {"LoadGame", "Loadout", "ShipyardSwap", "ShipyardNew", "ShipyardBuy"}:
        previous = e.ship
        e.ship = identifier(d.get("ShipID"))
        model = str(d.get("Ship", "")).casefold()
        if model.startswith(
            (
                "lander",
                "testbuggy",
                "combat_multicrew_srv",
                "empire_fighter",
                "federation_fighter",
                "independent_fighter",
                "suit",
            )
        ):
            e.vehicle = (
                "Foot"
                if model.startswith("suit")
                else "Fighter"
                if "fighter" in model
                else "SRV"
            )
            e.ship = previous
            e.save_pilot()
            return
        e.vehicle = "Ship" if e.ship else None
        e.save_pilot()
        if a.startswith("Shipyard"):
            for field in ("SellShipID", "ShipID"):
                if key := identifier(d.get(field)):
                    e.remove("fleet", key=key)
            if key := identifier(d.get("StoreShipID")):
                e.put(
                    "fleet",
                    omit_blank_fields(dict(ShipType=d.get("StoreOldShip"), MarketID=d.get("MarketID"),
                                       SystemAddress=e.system), "ShipType"),
                    key=key, retain=("ShipType", "Name"),
                )
        if e.ship:
            info = select(
                d,
                "Ship ShipType ShipName ShipIdent HullValue ModulesValue HullHealth UnladenMass "
                "FuelCapacity MaxJumpRange Rebuy CargoCapacity",
            )
            omit_blank_fields(info, "Ship", "ShipType", "ShipName")
            retain = ("Ship", "ShipType", "ShipName", "ShipIdent")
            if a == "Loadout":
                # LoadGame reports the main tank even when Loadout omits its capacity.
                # Discard that reading when the fitted main tank changes.
                previous_tank = e.get("modules", e.ship, "FuelTank").get("Item")
                current_tank = next((m.get("Item") for m in records(d, "Modules") if m.get("Slot") == "FuelTank"), None)
                if "FuelCapacity" not in info and (not previous_tank or previous_tank == current_tank):
                    retain += ("FuelCapacity",)
            e.put("ships", info, key=e.ship, merge=a != "Loadout", retain=retain)
            if a == "LoadGame" and isinstance(d.get("FuelLevel"), (int, float)):
                e.put("instruments", {"FuelLevel": d["FuelLevel"]}, key=e.ship, merge=True)
        if previous != e.ship:
            if previous is not None:
                invalidate_route(e, "ship_changed")
            e.record("ships", {"previous_ship_id": previous, "ship_id": e.ship}, e.ship)
    if a in {
        "LaunchSRV",
        "DockSRV",
        "LaunchFighter",
        "DockFighter",
        "LaunchVessel",
        "DockVessel",
        "Disembark",
        "Embark",
    }:
        if (
            a in {"LaunchFighter", "DockFighter", "LaunchVessel", "DockVessel"}
            and d.get("PlayerControlled") is False
        ):
            return
        e.vehicle = {
            "LaunchSRV": "SRV",
            "DockSRV": "Ship",
            "LaunchFighter": "Fighter",
            "DockFighter": "Ship",
            "LaunchVessel": "SRV"
            if str(d.get("VesselType", ""))
            .lower()
            .startswith(("lander", "testbuggy", "combat_multicrew_srv"))
            else "Vessel",
            "DockVessel": "Ship",
            "Disembark": "Foot",
            "Embark": "SRV" if d.get("SRV") else "Ship",
        }[a]
        if a == "Embark" and (d.get("Taxi") or d.get("Multicrew")):
            e.vehicle = "Taxi" if d.get("Taxi") else "Multicrew"
        if a == "Embark" and not (d.get("SRV") or d.get("Taxi") or d.get("Multicrew")):
            e.ship = identifier(d.get("ID", e.ship))
        if e.ship and e.vehicle == "SRV" and a.startswith("Launch"):
            container = "cargo/" + e.ship + "/SRV"
            e.db.execute(
                "DELETE FROM stock WHERE edition=? AND scope=? AND container=?",
                (*e.base, container),
            )
            e.remove("stock_snapshot", key=container)
        e.save_pilot()
    if a in {"ShipyardSell", "SellShipOnRebuy"} and (sold := identifier(d.get("SellShipID", d.get("ShipID")))):
        e.remove("fleet", key=sold)
    if a == "StoredShips":
        groups = ("ShipsHere", "ShipsRemote")
        observed = [ship for group in groups for ship in records(d, group)]
        keys = {identifier(ship.get("ShipID")) for ship in observed}
        complete = (all(isinstance(d.get(k), list) for k in groups)
                    and None not in keys and "" not in keys
                    and len(keys) == len(d["ShipsHere"]) + len(d["ShipsRemote"]))
        # An incomplete list is positive evidence only, never evidence of sale.
        e.put("fleet_snapshot", {"count": len(keys - {None, ""})},
              quality="known" if complete else "partial")
        for group in ("ShipsHere", "ShipsRemote"):
            for ship in records(d, group):
                info = select(
                    ship,
                    "ShipType Name Value Hot InTransit StarSystem ShipMarketID TransferPrice TransferTime",
                )
                if group == "ShipsHere":
                    info.update(select(d, "StarSystem MarketID StationName"))
                if key := identifier(ship.get("ShipID")):
                    omit_blank_fields(info, "ShipType", "Name")
                    e.put("fleet", info, key=key, retain=("ShipType", "Name"))
                    # Retain identity after boarding removes the storage row.
                    identity = select(info, "ShipType")
                    if "Name" in info:
                        identity["ShipName"] = info["Name"]
                    if identity:
                        e.put("ships", identity, key=key, merge=True)
        if complete:
            e.db.execute("DELETE FROM entities WHERE edition=? AND scope=? AND section='fleet' AND seq<>?",
                         (*e.base, e.seq))
    elif a == "StoredModules" and isinstance(d.get("Items"), list):
        e.remove("stored_modules")
        e.put("storage_snapshot", {"count": len(d["Items"])})
        for m in records(d, "Items"):
            e.put(
                "stored_modules",
                select(
                    m,
                    "Name Name_Localised StarSystem MarketID TransferCost TransferTime "
                    "InTransit Hot EngineerModifications Level Quality BuyPrice",
                ),
                key=identifier(m.get("StorageSlot")),
            )
    elif a == "SetUserShipName":
        ship = identifier(d.get("ShipID"))
        if ship:
            names = {key: d[src] for src, key in (("UserShipName", "ShipName"), ("UserShipId", "ShipIdent"))
                     if src in d}
            e.put("ships", names, key=ship, merge=True)
    target = identifier(d.get("ShipID", e.ship))
    if target is None:
        return
    if a == "Loadout" and isinstance(d.get("Modules"), list):
        modules = [select(m, MODULE_FIELDS) for m in records(d, "Modules")]
        for m in modules:
            if m.get("Engineering") and m.get("Slot"):
                old = e.get("modules", target, identifier(m["Slot"]))
                if old.get("Item") == m.get("Item"):
                    retain_effect(m["Engineering"], old)
        e.remove("modules", target)
        for m in modules:
            e.put("modules", m, target, identifier(m.get("Slot")))
        e.record(
            "configuration",
            {"modules": modules, **select(d, "Ship Mass UnladenMass MaxJumpRange")},
            target,
        )
    elif a in {
        "ModuleBuy",
        "ModuleSell",
        "ModuleStore",
        "ModuleRetrieve",
        "ModuleSwap",
        "MassModuleStore",
    }:
        slot = identifier(d.get("Slot"))
        if "FuelTank" in (slot, d.get("FromSlot"), d.get("ToSlot")) or any(
            m.get("Slot") == "FuelTank" for m in records(d, "Items")
        ):
            e.put("ships", {"FuelCapacity": None}, key=target, merge=True)
        if a == "ModuleSwap":
            first, second = identifier(d.get("FromSlot")), identifier(d.get("ToSlot"))
            if first and second:
                left, right = (
                    e.get("modules", target, first),
                    e.get("modules", target, second),
                )
                for dest, item, info in (
                    (second, d.get("FromItem"), left),
                    (first, d.get("ToItem"), right),
                ):
                    e.remove("modules", target, dest)
                    if item and item != "Null":
                        prior = info if info.get("Item") == item else {}
                        e.put(
                            "modules",
                            prior | {"Slot": dest, "Item": item},
                            target,
                            dest,
                            "partial",
                        )
        elif a == "MassModuleStore":
            for m in records(d, "Items"):
                if key := identifier(m.get("Slot")):
                    e.remove("modules", target, key)
        elif slot:
            e.remove("modules", target, slot)
            item = (
                d.get("BuyItem") or d.get("RetrievedItem") or d.get("ReplacementItem")
            )
            if item:
                e.put("modules", {"Slot": slot, "Item": item}, target, slot, "partial")
        e.record(
            "configuration",
            select(
                d,
                "Slot SellItem BuyItem StoredItem RetrievedItem FromSlot ToSlot "
                "FromItem ToItem ReplacementItem Items",
            ),
            target,
        )
    elif a == "ModuleInfo" and isinstance(d.get("Modules"), list):
        e.put(
            "power_panel",
            {
                "modules": [
                    select(m, "Slot Item Power Priority") for m in records(d, "Modules")
                ]
            },
            target,
        )


def retain_effect(info, old):
    previous = old.get("Engineering") or {}
    blueprint = info.get("BlueprintName")
    if (blueprint and blueprint == previous.get("BlueprintName")
            and "ExperimentalEffect" not in info and previous.get("ExperimentalEffect")):
        info.update(select(previous, "ExperimentalEffect ExperimentalEffect_Localised"))


def engineering(e, d):
    if e.action == "EngineerProgress":
        engineers = records(d, "Engineers") if "Engineers" in d else [d]
        snapshot = isinstance(d.get("Engineers"), list)
        if snapshot:
            e.remove("engineers")
        for person in engineers:
            e.put(
                "engineers",
                select(person, "Engineer EngineerID Progress Rank RankProgress"),
                key=identifier(person.get("EngineerID", person.get("Engineer"))),
                merge=not snapshot,
            )
    elif e.action in {"EngineerCraft", "EngineerLegacyConvert"}:
        if d.get("IsPreview", False) is not False:
            return
        info = select(
            d,
            "Engineer EngineerID Slot Module BlueprintID BlueprintName Level Quality Modifiers "
            "ApplyExperimentalEffect ExperimentalEffect Ingredients",
        )
        e.record("engineering", info, e.ship)
        slot = identifier(d.get("Slot"))
        if e.ship and slot:
            old = e.get("modules", e.ship, slot)
            module = d.get("Module")
            if module and old.get("Item") != module:
                e.put(
                    "modules",
                    {"Slot": slot, "Item": module, "Engineering": info},
                    e.ship,
                    slot,
                    "partial",
                )
            else:
                applied = info.get("ApplyExperimentalEffect")
                if isinstance(applied, str) and applied:
                    info.setdefault("ExperimentalEffect", applied)
                retain_effect(info, old)
                e.put("modules", {"Engineering": info}, e.ship, slot, merge=True)
            e.record("configuration", info, e.ship)


def snapshot(e, container, items):
    counts = Counter()
    for item in items:
        name, count = identifier(item.get("Name")), item.get("Count")
        if not name or type(count) is not int or not 0 <= count <= 2**63 - 1:
            return
        counts[name.casefold()] += count
    if any(q > 2**63 - 1 for q in counts.values()):
        return
    e.db.execute(
        "DELETE FROM stock WHERE edition=? AND scope=? AND container=?",
        (*e.base, container),
    )
    for name, count in counts.items():
        e.db.execute(
            "INSERT INTO stock VALUES(?,?,?,?,?,0,?)",
            (*e.base, container, name, count, e.seq),
        )
    labels = {i["Name"].casefold(): i["Name_Localised"] for i in items
              if isinstance(i.get("Name"), str) and isinstance(i.get("Name_Localised"), str)}
    e.put("stock_snapshot", {"items": len(counts), "localised": labels}, key=container)
    e.record("inventory", {"counts": dict(counts), "snapshot_seq": e.seq}, container)


def delta(e, container, name, quantity, sign=1):
    name = identifier(name)
    if not name or type(quantity) is not int or not 0 <= quantity < 2**62:
        return
    name = name.casefold()
    row = e.db.execute(
        "SELECT count,delta FROM stock WHERE edition=? AND scope=? AND container=? AND item=?",
        (*e.base, container, name),
    ).fetchone()
    base = row[0] if row else (0 if e.get("stock_snapshot", key=container) else None)
    change = sign * quantity
    count = base + change if base is not None else None
    if count is not None and not 0 <= count <= 2**63 - 1:
        count = None
    net = (row[1] if row else 0) + change
    if abs(net) > 2**63 - 1:
        return
    e.db.execute(
        "INSERT OR REPLACE INTO stock VALUES(?,?,?,?,?,?,?)",
        (*e.base, container, name, count, net, e.seq),
    )
    e.record(
        "inventory",
        {"container": container, "item": name, "delta": change, "count": count},
        container + "/" + name,
    )


def material_delta(e, item, sign):
    delta(
        e,
        "materials",
        item.get("Name", item.get("Material")),
        item.get("Count", item.get("Quantity")),
        sign,
    )


def inventory(e, d):
    a = e.action
    if a == "EngineerCraft" and d.get("IsPreview", False) is not False:
        return
    if a == "Materials" and all(isinstance(d.get(k), list) for k in MATERIALS):
        snapshot(
            e, "materials", [item for group in MATERIALS for item in records(d, group)]
        )
        for group in MATERIALS:
            e.put(
                "material_categories",
                {"names": [i.get("Name") for i in records(d, group)]},
                key=group,
            )
    elif a in {"MaterialCollected", "MaterialDiscarded"}:
        material_delta(e, d, 1 if a == "MaterialCollected" else -1)
    elif a == "MaterialTrade":
        for key, sign in (("Paid", -1), ("Received", 1)):
            if isinstance(d.get(key), dict):
                material_delta(e, d[key], sign)
    elif a in {
        "EngineerCraft",
        "Synthesis",
        "TechnologyBroker",
        "EngineerContribution",
        "MissionCompleted",
    }:
        group = {
            "EngineerCraft": "Ingredients",
            "Synthesis": "Materials",
            "TechnologyBroker": "Materials",
            "MissionCompleted": "MaterialsReward",
        }.get(a)
        if group:
            for item in records(d, group):
                material_delta(e, item, 1 if a == "MissionCompleted" else -1)
        elif str(d.get("Type", "")).casefold() == "materials":
            material_delta(e, d, -1)
    elif a in {"Backpack", "BackpackMaterials", "ShipLocker", "ShipLockerMaterials"}:
        if all(isinstance(d.get(k), list) for k in MICRO):
            container = "backpack" if a.startswith("Backpack") else "locker"
            snapshot(e, container, [i for group in MICRO for i in records(d, group)])
    elif a == "BackpackChange":
        for key, sign in (("Added", 1), ("Removed", -1)):
            for item in records(d, key):
                delta(e, "backpack", item.get("Name"), item.get("Count"), sign)
    elif a == "TransferMicroResources":
        for item in records(d, "Transfers"):
            direction = item.get("Direction")
            if direction in ("ToBackpack", "ToShipLocker"):
                # BackpackChange independently accounts for backpack movements.
                delta(
                    e,
                    "locker",
                    item.get("Name"),
                    item.get("Count"),
                    1 if direction == "ToShipLocker" else -1,
                )
    elif a in {"BuyMicroResources", "SellMicroResources", "TradeMicroResources"}:
        if a == "BuyMicroResources":
            delta(e, "locker", d.get("Name"), d.get("Count"))
        else:
            for item in records(
                d, "MicroResources" if a == "SellMicroResources" else "Offered"
            ):
                delta(e, "locker", item.get("Name"), item.get("Count"), -1)
            if a == "TradeMicroResources":
                delta(e, "locker", d.get("Received"), d.get("Count"))
    elif a in {
        "SuitLoadout",
        "SwitchSuitLoadout",
        "CreateSuitLoadout",
        "DeleteSuitLoadout",
        "RenameSuitLoadout",
        "BuySuit",
        "SellSuit",
        "UpgradeSuit",
        "BuyWeapon",
        "SellWeapon",
        "UpgradeWeapon",
        "LoadoutEquipModule",
        "LoadoutRemoveModule",
    }:
        kind = (
            "suit_loadouts"
            if "Loadout" in a
            else "weapons"
            if "Weapon" in a
            else "suits"
        )
        key = identifier(
            d.get(
                {
                    "suit_loadouts": "LoadoutID",
                    "weapons": "SuitModuleID",
                    "suits": "SuitID",
                }[kind]
            )
        )
        if key:
            if a.startswith(("Sell", "Delete")):
                e.remove(kind, key=key)
            else:
                info = select(
                    d,
                    "SuitID Name SuitName SuitMods SuitModuleID Class WeaponMods LoadoutName Modules "
                    "SlotName ModuleName",
                )
                if a in {"LoadoutEquipModule", "LoadoutRemoveModule"}:
                    prior = e.get(kind, key=key)
                    slot = d.get("SlotName")
                    modules = [
                        i
                        for i in records(prior, "Modules")
                        if i.get("SlotName") != slot
                    ]
                    if a == "LoadoutEquipModule":
                        modules.append(
                            select(
                                d, "SlotName ModuleName SuitModuleID Class WeaponMods"
                            )
                        )
                    e.put(
                        kind,
                        {"Modules": modules},
                        key=key,
                        merge=True,
                        quality="known" if "Modules" in prior else "partial",
                    )
                else:
                    e.put(kind, info, key=key, merge="Modules" not in info)
            e.record(
                kind,
                select(d, "Name SuitName Class LoadoutName SlotName ModuleName"),
                key,
            )
    if not e.ship:
        return
    vessel = d.get("Vessel", e.vehicle)
    if vessel not in ("Ship", "SRV"):
        return
    container = "cargo/" + e.ship + "/" + vessel
    if a == "Cargo" and vessel == "Ship" and type(d.get("Count")) is int:
        e.put("instruments", {"Cargo": d["Count"]}, key=e.ship, merge=True)
    if a == "Cargo" and isinstance(d.get("Inventory"), list):
        snapshot(e, container, records(d, "Inventory"))
    elif a in {
        "MarketBuy",
        "MarketSell",
        "CollectCargo",
        "EjectCargo",
        "MiningRefined",
    }:
        q = 1 if a in {"CollectCargo", "MiningRefined"} else d.get("Count")
        delta(
            e,
            container,
            d.get("Type"),
            q,
            -1 if a in {"MarketSell", "EjectCargo"} else 1,
        )
    elif a == "CargoTransfer":
        for item in records(d, "Transfers"):
            direction = str(item.get("Direction", "")).casefold()
            if direction in {"toship", "tocarrier", "tosrv"}:
                delta(
                    e,
                    "cargo/" + e.ship + "/Ship",
                    item.get("Type"),
                    item.get("Count"),
                    1 if direction == "toship" else -1,
                )
                if direction == "tosrv" or (
                    direction == "toship" and e.vehicle == "SRV"
                ):
                    delta(
                        e,
                        "cargo/" + e.ship + "/SRV",
                        item.get("Type"),
                        item.get("Count"),
                        1 if direction == "tosrv" else -1,
                    )
