"""Exact ship equipment identity shared by station IPC, MCP and Journal observations."""
from functools import cache

from marvin.core.station_search import ModuleFilter


class ModuleOffer(ModuleFilter):
    ed_symbol: str | None = None


# Translate known Journal families, never infer class or rating from symbol digits.
# Other English names can still be checked against an explicit provider record.
FAMILIES = {
    "hyperdrive": "Frame Shift Drive", "hyperdrive_overcharge": "Frame Shift Drive (SCO)",
    "powerplant": "Power Plant", "engine": "Thrusters", "lifesupport": "Life Support",
    "powerdistributor": "Power Distributor", "sensors": "Sensors", "fueltank": "Fuel Tank",
    "fuelscoop": "Fuel Scoop", "shieldgenerator": "Shield Generator", "shieldcellbank": "Shield Cell Bank",
    "cargorack": "Cargo Rack", "corrosionproofcargorack": "Corrosion Resistant Cargo Rack",
    "repairer": "Auto Field-Maintenance Unit", "refinery": "Refinery", "buggybay": "Planetary Vehicle Hangar",
    "largebuggybay": "Large Planetary Vehicle Hangar", "fighterbay": "Vessel Hangar",
    "detailedsurfacescanner_tiny": "Detailed Surface Scanner", "supercruiseassist": "Supercruise Assist",
    "dockingcomputer_standard": "Standard Docking Computer", "dockingcomputer_advanced": "Advanced Docking Computer",
    "planetapproachsuite": "Planetary Approach Suite", "planetapproachsuite_advanced": "Advanced Planetary Approach Suite",
    "hullreinforcement": "Hull Reinforcement Package", "modulereinforcement": "Module Reinforcement Package",
    "guardianfsdbooster": "Guardian FSD Booster", "guardianpowerplant": "Guardian Hybrid Power Plant",
    "guardianpowerdistributor": "Guardian Hybrid Power Distributor",
    "guardianhullreinforcement": "Guardian Hull Reinforcement Package",
    "guardianmodulereinforcement": "Guardian Module Reinforcement Package",
    "guardianshieldreinforcement": "Guardian Shield Reinforcement Package",
    "fsdinterdictor": "Frame Shift Drive Interdictor",
    "dronecontrol_collection": "Collector Limpet Controller", "dronecontrol_prospector": "Prospector Limpet Controller",
    "dronecontrol_fueltransfer": "Fuel Transfer Limpet Controller", "dronecontrol_repair": "Repair Limpet Controller",
    "dronecontrol_recon": "Recon Limpet Controller", "dronecontrol_decontamination": "Decontamination Limpet Controller",
    "dronecontrol_resourcesiphon": "Hatch Breaker Limpet Controller", "dronecontrol_unkvesselresearch": "Research Limpet Controller",
    "multidronecontrol_mining": "Mining Multi Limpet Controller", "multidronecontrol_rescue": "Rescue Multi Limpet Controller",
    "multidronecontrol_operations": "Operations Multi Limpet Controller",
    "multidronecontrol_universal": "Universal Multi Limpet Controller",
    "multidronecontrol_xeno": "Xeno Multi Limpet Controller",
    "hpt_shieldbooster": "Shield Booster", "hpt_heatsinklauncher_turret_tiny": "Heat Sink Launcher",
    "hpt_chafflauncher_tiny": "Chaff Launcher", "hpt_cargoscanner": "Cargo Scanner",
    "hpt_cloudscanner": "Frame Shift Wake Scanner", "hpt_crimescanner": "Kill Warrant Scanner",
}
SPECIAL = {("shieldgenerator", "fast"): "Bi-Weave Shield Generator",
           ("shieldgenerator", "strong"): "Prismatic Shield Generator",
           ("engine", "fast"): "Enhanced Performance Thrusters"}


@cache
def equipment():
    from .outfitting import catalogue

    offers = {}
    for symbol, (_, size, rating, _) in catalogue("outfitting").items():
        group, _, suffix = symbol.removeprefix("int_").partition("_size")
        modifier = "_".join(suffix.split("_")[2:])
        if group == "passengercabin":
            name = {"E":"Economy Class Passenger Cabin", "D":"Business Class Passenger Cabin",
                    "C":"First Class Passenger Cabin", "B":"Luxury Class Passenger Cabin"}.get(rating)
        elif modifier and modifier != "free":
            name = SPECIAL.get((group, modifier))
        else:
            name = FAMILIES.get(group)
        if name:
            offers[symbol] = ModuleOffer(name=name.removesuffix(" (SCO)"), **{"class":size},
                rating=rating, variant="SCO" if name.endswith(" (SCO)") else None, ed_symbol=symbol)
    return offers


def journal_offer(symbol):
    if isinstance(symbol, str):
        key = symbol.casefold().removeprefix("$").removesuffix(";").removesuffix("_name")
        return equipment().get(key)


@cache
def suggestions():
    from .outfitting import catalogue

    labels = {}
    for symbol, item in equipment().items():
        labels.setdefault(item.full_name, dict(name=item.name, variant=item.variant,
                                               label=catalogue("outfitting")[symbol][0]))
    return sorted(labels.values(), key=lambda entry: (entry["name"] != "Frame Shift Drive", entry["label"]))
