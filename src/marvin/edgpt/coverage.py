"""Versioned coverage registry for application readers and the acceptance report."""

from .domains import CARRIER, COMBAT, COST, EXPLORATION, INCOME, POWER, SERVICES

MANUAL = "https://hosting.zaonce.net/community/journal/v38/Journal_Manual_v38.pdf"
EDDI = (
    "https://github.com/EDCD/EDDI/tree/6e73a37d5308cf8e65bd715f4b2edb5e5c0d34ea/Events"
)
GAME = "Live Odyssey 4.4.0.3, r330683/r0 (синтетический Fileheader)"
# Domain, events, reducer, fixture method, limits of the source.
MATRIX = {
    "commander": (
        "Commander LoadGame NewCommander Rank Progress Promotion Reputation Statistics",
        "reduce_event",
        "mission_battle_redemption_repair_exit",
        "Баланс между снимками выводится из наблюдаемых проводок.",
    ),
    "economy": (
        set(INCOME)
        | set(COST)
        | set(SERVICES)
        | {"LoadGame", "CarrierBankTransfer", "SellOrganicData"},
        "economy_navigation",
        "stations_route_sidecar_and_stale_scopes",
        "Цены относятся к последнему открытию сервиса.",
    ),
    "ships": (
        (
            "LoadGame Loadout ShipyardBuy ShipyardNew ShipyardSwap SetUserShipName ModuleInfo ModuleBuy "
            "ModuleSell ModuleStore ModuleRetrieve ModuleSwap MassModuleStore LaunchSRV DockSRV LaunchFighter DockFighter "
            "Disembark Embark LaunchVessel DockVessel"
        ),
        "ships",
        "materials_loadouts_odyssey_and_snapshots",
        "Боезапас и здоровье модулей относятся ко времени снимка.",
    ),
    "fleet": (
        "StoredShips StoredModules",
        "ships",
        "materials_loadouts_odyssey_and_snapshots",
        "Расположение и состав хранилища наблюдаются при обращении к сервису.",
    ),
    "inventory": (
        (
            "Materials MaterialCollected MaterialDiscarded MaterialTrade Synthesis TechnologyBroker "
            "EngineerCraft EngineerContribution MissionCompleted Cargo MarketBuy MarketSell CollectCargo EjectCargo MiningRefined "
            "CargoTransfer ShipLocker ShipLockerMaterials Backpack BackpackMaterials BackpackChange TransferMicroResources "
            "BuyMicroResources SellMicroResources TradeMicroResources SuitLoadout SwitchSuitLoadout CreateSuitLoadout "
            "DeleteSuitLoadout RenameSuitLoadout BuySuit SellSuit UpgradeSuit BuyWeapon SellWeapon UpgradeWeapon "
            "LoadoutEquipModule LoadoutRemoveModule"
        ),
        "inventory",
        "materials_loadouts_odyssey_and_snapshots",
        "Количество без исходного снимка неизвестно. Odyssey суммируется по внутреннему имени предмета.",
    ),
    "engineers": (
        "EngineerProgress EngineerCraft EngineerLegacyConvert",
        "engineering",
        "materials_loadouts_odyssey_and_snapshots",
        "Улучшения подтверждаются наблюдаемым слотом и рецептом.",
    ),
    "missions": (
        (
            "Missions MissionAccepted MissionCompleted MissionFailed MissionAbandoned MissionRedirected "
            "CargoDepot Passengers"
        ),
        "missions",
        "mission_battle_redemption_repair_exit",
        "Отсутствие в новом списке активных заданий не сообщает исход миссии.",
    ),
    "navigation": (
        (
            "Location Docked Undocked FSDJump CarrierJump SupercruiseEntry FSDTarget StartJump "
            "ApproachBody LeaveBody Touchdown Liftoff NavRoute NavRouteClear Status"
        ),
        "economy_navigation",
        "stations_route_sidecar_and_stale_scopes",
        "Маршрут ограничен сессией. Статус требует корреляции с журналом.",
    ),
    "combat": (
        COMBAT,
        "combat_exploration",
        "mission_battle_redemption_repair_exit",
        "Щит наблюдается дискретно. Полный урон, DPS и текущий боезапас недоступны.",
    ),
    "exploration": (
        EXPLORATION,
        "combat_exploration",
        "exploration_carrier_power_colonisation",
        "Прогресс и продажи по локальным наблюдениям.",
    ),
    "carrier": (
        CARRIER,
        "special_mechanics",
        "extended_event_registry_and_current_state",
        "План прыжка и его исполнение учитываются отдельно.",
    ),
    "powerplay": (
        POWER,
        "special_mechanics",
        "extended_event_registry_and_current_state",
        "TotalMerits задаёт снимок. MeritsGained уже входит в итог.",
    ),
    "colonisation": (
        (
            "ColonisationSystemClaim ColonisationSystemClaimRelease ColonisationBeaconDeployed "
            "ColonisationConstructionDepot ColonisationContribution"
        ),
        "special_mechanics",
        "extended_event_registry_and_current_state",
        "Вклад сохраняется отдельно от подтверждённого количества на складе.",
    ),
    "sessions": (
        "LoadGame NewCommander Shutdown ClearSavedGame",
        "GameEvent.open_session",
        "mission_battle_redemption_repair_exit",
        "Конец и длительность неизвестны при отсутствии Shutdown.",
    ),
}


def registry():
    return [
        {
            "section": section,
            "mcp_tool": "edgpt_get_" + {"commander":"state","ships":"ship","sessions":"session_summary"}.get(section,section),
            "events": sorted(names.split() if isinstance(names, str) else names),
            "handler": handler,
            "fixture": "tests/test_game_projections.py::test_" + fixture,
            "game_version": GAME,
            "query": "session_summary"
            if section == "sessions"
            else "state(" + section + ")",
            "status": "implemented",
            "source": [MANUAL, EDDI]
            if section in {"colonisation", "powerplay", "carrier", "ships"}
            else [MANUAL],
            "limitation": limit,
        }
        for section, (names, handler, fixture, limit) in MATRIX.items()
    ]
