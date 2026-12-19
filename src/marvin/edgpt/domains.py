"""Journal observations of travel, economy, combat, exploration and political activity."""

from .tracking import candidate_missions, plot, route_signal, travel
from .values import identifier, records, select

INCOME = {
    "MarketSell": "TotalSale",
    "MissionCompleted": "Reward",
    "RedeemVoucher": "Amount",
    "SellExplorationData": "TotalEarnings",
    "MultiSellExplorationData": "TotalEarnings",
    "SellShipOnRebuy": "ShipPrice",
    "ModuleSell": "SellPrice",
    "ModuleSellRemote": "SellPrice",
    "ShipyardSell": "ShipPrice",
    "SellDrones": "TotalSale",
    "PowerplaySalary": "Amount",
    "CommunityGoalReward": "Reward",
    "SellMicroResources": "Price",
    "SellSuit": "Price",
    "SellWeapon": "Price",
}
COST = {
    "Repair": "Cost",
    "RepairAll": "Cost",
    "RefuelAll": "Cost",
    "RefuelPartial": "Cost",
    "RestockVehicle": "Cost",
    "PowerplayFastTrack": "Cost",
    "BuyAmmo": "Cost",
    "BuyDrones": "TotalCost",
    "MarketBuy": "TotalCost",
    "ModuleBuy": "BuyPrice",
    "ShipyardBuy": "ShipPrice",
    "ShipyardTransfer": "TransferPrice",
    "FetchRemoteModule": "TransferCost",
    "PayFines": "Amount",
    "PayBounties": "Amount",
    "PayLegacyFines": "Amount",
    "Resurrect": "Cost",
    "BuyExplorationData": "Cost",
    "BuyMicroResources": "Price",
    "BuySuit": "Price",
    "BuyWeapon": "Price",
    "CarrierBuy": "Price",
    "BookTaxi": "Cost",
    "BookDropship": "Cost",
    "UpgradeSuit": "Cost",
    "UpgradeWeapon": "Cost",
}


def credits(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def organic_receipt(data):
    """Journal §12.24. Keep every line, including identical sales of separate sets."""
    lines = data.get("BioData")
    if not isinstance(lines, list) or not lines:
        return None
    base = bonus = 0
    for line in lines:
        if not isinstance(line, dict) or any(credits(line.get(k)) is None for k in ("Value", "Bonus")):
            return None
        base += line["Value"]
        bonus += line["Bonus"]
    if credits(base + bonus) is not None:
        return base, bonus


def finances(e, d):
    a = e.action
    balance = amount = None
    if a == "LoadGame":
        balance = credits(d.get("Credits"))
    elif a == "CarrierBankTransfer":
        balance = credits(d.get("PlayerBalance"))
        if credits(d.get("Deposit")) is not None:
            amount = -d["Deposit"]
        elif credits(d.get("Withdraw")) is not None:
            amount = d["Withdraw"]
    elif a == "SellOrganicData":
        receipt = organic_receipt(d)
        if receipt is not None:
            amount = sum(receipt)
    elif a in INCOME or a in COST:
        field = INCOME.get(a) or COST[a]
        value = credits(d.get(field))
        if value is not None:
            amount = value if a in INCOME else -value
            if a in {"ModuleBuy", "ShipyardBuy"}:
                sale = credits(d.get("SellPrice"))
                if sale is not None:
                    amount += sale
    else:
        return
    if amount is not None and abs(amount) >= 2**63:
        amount = None
    if a not in {"LoadGame", "CarrierBankTransfer"} or balance is None:
        row = e.db.execute(
            "SELECT credits FROM balances WHERE edition=? AND scope=?", e.base
        ).fetchone()
        if row and row[0] is not None and amount is not None:
            balance = credits(row[0] + amount)
    e.db.execute(
        "INSERT OR REPLACE INTO balances VALUES(?,?,?,?)", (*e.base, balance, e.seq)
    )
    e.db.execute(
        "INSERT INTO ledger VALUES(?,?,?,?,?,?,?)",
        (*e.base, e.session, e.marker, a, amount, balance),
    )
    e.record(
        "finance",
        {"credits_delta": amount, "balance_credits": balance},
        identifier(d.get("MissionID")),
    )


LOCATION = "StarSystem SystemAddress StarPos Body BodyID BodyType StationName StationType MarketID Docked Latitude Longitude"
STATION = "MarketID StationName StationType StarSystem SystemAddress StationServices StationEconomy StationFaction"
SERVICES = {
    "Market": (
        "Items",
        "id Name Name_Localised BuyPrice SellPrice Stock Demand StockBracket DemandBracket",
    ),
    "Outfitting": ("Items", "id Name BuyPrice"),
    "Shipyard": ("PriceList", "id ShipType ShipType_Localised ShipPrice"),
    "FCMaterials": ("Items", "id Name Name_Localised Stock Demand Price"),
}


def economy_navigation(e, d):
    if e.action in {"FSDTarget", "StartJump", "Docked", "SupercruiseEntry", "SupercruiseExit", "Shutdown"}:
        route_signal(e, d)
    finances(e, d)
    a = e.action
    if a in {
        "Location",
        "Docked",
        "FSDJump",
        "CarrierJump",
        "Undocked",
        "SupercruiseEntry",
    }:
        if a == "CarrierJump" and not d.get("Docked") and not d.get("OnFoot"):
            return
        previous_system = e.system
        old = e.get("navigation", e.session, "location")
        if a in {"Location", "FSDJump", "CarrierJump", "Docked"}:
            loc = select(d, LOCATION)
            e.system = identifier(d.get("SystemAddress", d.get("StarSystem")))
            e.market = (
                identifier(d.get("MarketID"))
                if a == "Docked" or d.get("Docked")
                else None
            )
            if e.market:
                e.put("stations", select(d, STATION), key=e.market)
            if a == "Docked":
                loc["Docked"] = True
        else:
            loc = select(old, "StarSystem SystemAddress StarPos") | {"Docked": False}
            e.market = None
        e.save_pilot()
        e.remove("open_service", e.session)
        e.put("navigation", loc, e.session, "location")
        e.record("visits", loc, e.system)
        if a in {"FSDJump", "CarrierJump", "Location"}:
            travel(e, d, previous_system)
    elif a in {"NavRoute", "NavRouteClear"}:
        plot(e, d)
    elif a in {
        "FSDTarget",
        "StartJump",
        "ApproachBody",
        "LeaveBody",
        "Touchdown",
        "Liftoff",
        "Disembark",
    }:
        detail = select(
            d,
            "Name Body BodyID SystemAddress StarSystem JumpType StarClass RemainingJumpsInRoute "
            "Latitude Longitude PlayerControlled OnPlanet OnStation SRV Taxi Multicrew",
        )
        e.record("visits", detail, e.system)
        if a == "FSDTarget":
            e.put("navigation", detail, e.session, "target")
    elif a in SERVICES:
        array, fields = SERVICES[a]
        market = identifier(d.get("MarketID"))
        if a == "FCMaterials":
            market = identifier(d.get("MarketID", d.get("CarrierID")))
        if market and isinstance(d.get(array), list):
            info = select(d, STATION) | {
                "items": [select(i, fields) for i in records(d, array)]
            }
            e.put("services", info, market, a)
            if market == e.market:
                e.put("open_service", {"market_id": market}, e.session, a)
    elif a in {
        "MarketBuy",
        "MarketSell",
        "Repair",
        "RepairAll",
        "RefuelAll",
        "RefuelPartial",
        "BuyAmmo",
    }:
        e.record(
            "station_activity",
            select(
                d,
                "MarketID Type Count BuyPrice SellPrice TotalCost TotalSale "
                "Cost Amount Item Items",
            ),
            identifier(d.get("MarketID")) or e.market,
        )


COMBAT = {
    "Bounty": "Target VictimFaction TotalReward Rewards Faction Reward SharedWithOthers",
    "FactionKillBond": "Reward AwardingFaction VictimFaction",
    "PVPKill": "Victim CombatRank",
    "Died": "KillerName KillerShip KillerRank Killers",
    "Resurrect": "Option Cost Bankrupt",
    "ShieldState": "ShieldsUp",
    "HullDamage": "Health PlayerPilot Fighter",
    "UnderAttack": "Target",
    "Interdicted": "Submitted Interdictor IsPlayer CombatRank Faction",
    "Interdiction": "Success Interdicted IsPlayer CombatRank Faction",
    "EscapeInterdiction": "Interdictor IsPlayer",
    "ShipTargeted": "TargetLocked Ship ScanStage PilotName PilotRank ShieldHealth HullHealth",
    "Repair": "Item Items Cost",
    "RepairAll": "Cost",
    "HeatDamage": "ID",
    "HeatWarning": "ID",
    "CapShipBond": "Reward AwardingFaction VictimFaction",
}
EXPLORATION = {
    "ScientificResearch": "Category Name Count MarketID",
    "Scan": "ScanType BodyName BodyID StarSystem SystemAddress PlanetClass StarType TerraformState "
    "Landable DistanceFromArrivalLS WasDiscovered WasMapped WasFootfalled SurfaceGravity",
    "FSSDiscoveryScan": "Progress BodyCount NonBodyCount SystemAddress SystemName",
    "FSSAllBodiesFound": "SystemName SystemAddress Count",
    "FSSBodySignals": "BodyName BodyID SystemAddress Signals",
    "SAAScanComplete": "BodyName BodyID SystemAddress ProbesUsed EfficiencyTarget",
    "SAASignalsFound": "BodyName BodyID SystemAddress Signals Genuses",
    "CodexEntry": "EntryID Name Category SubCategory Region System SystemAddress BodyID IsNewEntry",
    "ScanOrganic": "ScanType Genus Species Variant Genus_Localised Species_Localised Variant_Localised SystemAddress Body",
    "SellOrganicData": "MarketID BioData",
    "SellExplorationData": "Systems Discovered BaseValue Bonus TotalEarnings",
    "MultiSellExplorationData": "Discovered BaseValue Bonus TotalEarnings",
}


def combat_exploration(e, d):
    a = e.action
    if a in COMBAT:
        detail = select(d, COMBAT[a])
        if a in {"Bounty", "FactionKillBond"}:
            detail.update(
                candidate_missions=candidate_missions(e, d),
                confirmed_mission_id=None,
                reason="no_mission_credit_in_combat_record",
                system_address=e.system,
            )
        e.record("combat", detail, e.ship, a == "Died")
        if e.ship and a in {"ShieldState", "HullDamage"}:
            if a == "ShieldState" and e.vehicle == "Ship" and type(d.get("ShieldsUp")) is bool:
                e.put("instruments", {"ShieldsUp": d["ShieldsUp"]}, key=e.ship, merge=True)
            e.put("damage_observations", detail, e.ship, a, "last_known")
    if a in EXPLORATION:
        detail = select(d, EXPLORATION[a])
        system = identifier(d.get("SystemAddress")) or e.system or ""
        body = identifier(d.get("BodyID", d.get("Body", d.get("BodyName")))) or ""
        if a == "CodexEntry":
            e.put("codex", detail, system, identifier(d.get("EntryID")))
        elif a == "ScanOrganic":
            species = identifier(d.get("Variant") or d.get("Species"))
            if system and body and species:
                e.put("biology", detail, system + "/" + body, species)
        elif system and a not in {
            "SellOrganicData",
            "MultiSellExplorationData",
            "SellExplorationData",
        }:
            e.put("surveys", detail, system, body + "/" + a)
        e.record(
            "exploration",
            detail,
            system + "/" + body,
            a == "ScanOrganic" and d.get("ScanType") == "Analyse",
        )


CARRIER = {
    "CarrierStats": "Callsign CarrierType Name DockingAccess AllowNotorious FuelLevel JumpRangeCurr JumpRangeMax "
    "PendingDecommission SpaceUsage Finance Crew ShipPacks ModulePacks",
    "CarrierBuy": "Callsign Location Price SystemAddress",
    "CarrierLocation": "StarSystem SystemAddress BodyID",
    "CarrierJump": "StarSystem SystemAddress BodyID StationName",
    "CarrierJumpRequest": "SystemName SystemAddress Body BodyID DepartureTime",
    "CarrierJumpCancelled": "CarrierType",
    "CarrierDepositFuel": "Amount Total",
    "CarrierBankTransfer": "Withdraw Deposit CarrierBalance PlayerBalance",
    "CarrierFinance": "TaxRate CarrierBalance ReserveBalance AvailableBalance ReservePercent",
    "CarrierDockingPermission": "DockingAccess AllowNotorious",
    "CarrierNameChange": "Name Callsign",
    "CarrierNameChanged": "Name Callsign",
    "CarrierDecommission": "ScrapRefund ScrapTime",
    "CarrierCancelDecommission": "CarrierType",
    "CarrierTradeOrder": "Commodity PurchaseOrder SaleOrder CancelTrade Price BlackMarket",
    "CarrierCrewServices": "CrewRole Operation CrewName",
    "CarrierShipPack": "Operation PackTheme PackTier Cost Refund",
    "CarrierModulePack": "Operation PackTheme PackTier Cost Refund",
}
POWER = {
    "Powerplay": "Power Rank Merits Votes TimePledged",
    "PowerplayMerits": "Power MeritsGained TotalMerits",
    "PowerplayRank": "Power Rank",
    "PowerplayJoin": "Power",
    "PowerplayLeave": "Power",
    "PowerplayDefect": "FromPower ToPower",
    "PowerplayCollect": "Power Type Count",
    "PowerplayDeliver": "Power Type Count",
    "PowerplaySalary": "Power Amount",
    "PowerplayFastTrack": "Power Cost",
    "PowerplayVote": "Power Votes System",
    "PowerplayVoucher": "Power Systems",
    "DeliverPowerMicroResources": "TotalCount MicroResources MarketID",
    "RequestPowerMicroResources": "TotalCount MicroResources MarketID",
}


def special_mechanics(e, d):
    a = e.action
    if a in CARRIER:
        carrier = identifier(
            d.get("CarrierID", d.get("MarketID") if a == "CarrierJump" else None)
        )
        if carrier:
            detail = select(d, CARRIER[a])
            e.record("carrier", detail, carrier)
            if a == "CarrierStats":
                e.put(
                    "carrier",
                    select(
                        d,
                        "Name Callsign CarrierType DockingAccess AllowNotorious "
                        "PendingDecommission SpaceUsage JumpRangeCurr JumpRangeMax Crew ShipPacks ModulePacks",
                    ),
                    carrier,
                    "ship",
                )
                if "FuelLevel" in d:
                    e.put("carrier", {"Total": d["FuelLevel"]}, carrier, "fuel")
                if isinstance(d.get("Finance"), dict):
                    e.put("carrier", d["Finance"], carrier, "finance")
            elif a in {"CarrierJump", "CarrierLocation"}:
                e.put("carrier", detail, carrier, "location")
                if a == "CarrierJump":
                    e.remove("carrier", carrier, "pending_jump")
            elif a == "CarrierJumpRequest":
                e.put("carrier", detail, carrier, "pending_jump")
            elif a == "CarrierJumpCancelled":
                e.remove("carrier", carrier, "pending_jump")
            elif a == "CarrierDepositFuel":
                e.put("carrier", select(d, "Total"), carrier, "fuel")
            elif a in {"CarrierFinance", "CarrierBankTransfer"}:
                e.put(
                    "carrier",
                    select(
                        d,
                        "CarrierBalance ReserveBalance AvailableBalance TaxRate ReservePercent",
                    ),
                    carrier,
                    "finance",
                    merge=True,
                )
            elif a in {"CarrierDecommission", "CarrierCancelDecommission"}:
                e.put(
                    "carrier",
                    {"PendingDecommission": a == "CarrierDecommission"},
                    carrier,
                    "ship",
                    merge=True,
                )
            elif a in {
                "CarrierNameChange",
                "CarrierNameChanged",
                "CarrierDockingPermission",
                "CarrierBuy",
            }:
                e.put("carrier", detail, carrier, "ship", merge=True)
            else:
                discriminator = (
                    d.get("Commodity") or d.get("CrewRole") or d.get("PackTheme")
                )
                if discriminator:
                    e.put("carrier", detail, carrier, a + "/" + str(discriminator))
    if a in POWER:
        detail = select(d, POWER[a])
        e.record("powerplay", detail)
        if a == "PowerplayLeave":
            e.put("powerplay", {"pledged": False})
        elif a == "PowerplayDefect":
            e.put("powerplay", {"pledged": True, "Power": d.get("ToPower")})
        elif a in {"Powerplay", "PowerplayJoin", "PowerplayRank", "PowerplayMerits"}:
            power = select(d, "Power Rank Merits TimePledged Votes") | {"pledged": True}
            if "TotalMerits" in d:
                power["Merits"] = d["TotalMerits"]
            same_power = d.get("Power") == e.get("powerplay").get("Power")
            e.put(
                "powerplay",
                power,
                merge=same_power and a in {"PowerplayRank", "PowerplayMerits"},
            )
    if a in {
        "ColonisationSystemClaim",
        "ColonisationSystemClaimRelease",
        "ColonisationBeaconDeployed",
    }:
        system = identifier(d.get("SystemAddress")) or e.system
        detail = select(d, "StarSystem SystemAddress") | {"stage": a}
        e.put("colony_claims", detail, key=system)
        e.record("colonisation", detail, system)
    elif a in {"ColonisationConstructionDepot", "ColonisationContribution"}:
        market = identifier(d.get("MarketID"))
        detail = select(
            d, "MarketID ConstructionProgress ConstructionComplete ConstructionFailed"
        )
        if a == "ColonisationConstructionDepot":
            detail["resources"] = [
                select(r, "Name RequiredAmount ProvidedAmount Payment")
                for r in records(d, "ResourcesRequired")
            ]
            e.put("construction", detail, key=market)
        else:
            detail["contributions"] = [
                select(r, "Name Amount") for r in records(d, "Contributions")
            ]
        e.record("colonisation", detail, market)
