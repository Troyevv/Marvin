# EDGPT · Каталог телеметрии Elite Dangerous

Первая исследовательская итерация [#90](https://github.com/Troyevv/Marvin/issues/90), 5 декабря 2026 г. Связанный документ — [каталог сценариев](SCENARIO_CATALOG.md). Инвентаризация описывает входные данные и пригодность для сценариев. Сведения о текущей реализации взяты из проектных документов и наблюдений, опубликованных в задачах.

## Источники и степень подтверждения

- **F** — официальный контракт Frontier. База из [Manual v32](https://hosting.zaonce.net/community/journal/v32/Journal_Manual-v32.pdf) сверена с [Manual v38](https://hosting.zaonce.net/community/journal/v38/Journal_Manual_v38.pdf). Номера § в таблицах относятся к v38. [Архив v33–v37](https://github.com/kayahr/ed-journal/tree/d16336a0f97e75362c8e54581ed8f5d9cda28a0f/doc/journal) и [Read the Docs](https://elite-journal.readthedocs.io/en/latest/) помогают прослеживать версии. Сверены заголовки всех разделов по [исходникам Read the Docs, 78280df](https://github.com/Lombra/elite-api-docs/tree/78280df15fe281684ee869ecb3e9cf8223d242b3/docs). v38 датирует изменение пассажирской статистики маем 2026 г. Даже в этой редакции отсутствует часть ранее опубликованных дополнений.
- **K** — типы и преобразования [kayahr/ed-journal, d16336a](https://github.com/kayahr/ed-journal/tree/d16336a0f97e75362c8e54581ed8f5d9cda28a0f/src/main/events). Поля типов отражают также исторические варианты и нормализацию библиотеки. Они полезны для обнаружения расхождений и могут отличаться от ключей в сыром JSON.
- **E** — пример потребления в [EDMarketConnector, 056cab9](https://github.com/EDCD/EDMarketConnector/tree/056cab9b3bfcbb3e02e89b8e232b3df7dd17f8d2). `monitor.py` показывает выбор снимков и дельт, повтор чтения FCMaterials; `dashboard.py` читает Status; `plugins/eddn.py` применяет сетевую фильтрацию. CAPI в `companion.py` — отдельный источник.
- **M** — договорённость или опубликованное наблюдение Marvin. [R2.1](docs/integration/R2.1.md), [R2.2](docs/integration/R2.2.md), [R2.4](docs/integration/R2.4.md), [#89](https://github.com/Troyevv/Marvin/issues/89), [#90](https://github.com/Troyevv/Marvin/issues/90). Это уровень подтверждения конкретного поля или перехода, когда он указан. Фактические сбор, raw, проекция и тест конкретного поля требуют самостоятельной отметки в будущей сверке.

У каждой строки ниже статус документации и перечень полей. Пути с точкой группируют вложенные объекты или элементы массивов. Суффикс `_Localised` используется для показа. Ключи журнала, типы и enum следует читать в привязанном источнике перед использованием. Индекс включает все 252 различных заголовка событий §§3–13 v38, в том числе варианты написания и отдельный тип для фактического написания ShipTargeted. Сводка категории и ссылки на сценарии показывают назначение; поля без отмеченного потребителя остаются сырьём для истории/диагностики либо дублируют представление. Детальная сверка причин и текущего покрытия каждого такого поля остаётся открытой.

## 01. Формат и жизненный цикл источника (§2)

`Journal.*.log` в Saved Games — UTF‑8 JSON Lines, одна запись на завершённую строку; `timestamp` UTC, `event`, поля события. `Fileheader` / варианты регистра заголовка: `part, odyssey, horizons` (по версии), `language, gameversion, build`. `Continued.Part` и новый заголовок обозначают продолжение. Журналы одной игровой сессии могут иметь несколько частей; имя файла менялось. Включать новую запись после завершения строки, переживать ротацию, сохранять неизвестные события и сырые поля. Стабильный ключ записи строится из источника/поколения и позиции, время само по себе не идентификатор.

Границы состояния — FID, мир Live/Legacy, поколение сохранения, сессия, корабль/транспорт и предметный идентификатор. `SystemAddress`, `MarketID`, `MissionID` и прочие игровые ID хранить без округления (в т. ч. 64‑битные беззнаковые); `BodyID` локален системе. Для отображения предпочитать локализованное имя, для соединений — ID или исходный токен. Необязательное поле, отсутствие снимка и подтверждённый ноль различаются. Исторический импорт восстанавливает состояние без уведомлений о прошлом. Время чтения отдельно от игрового UTC.

**Связь с Marvin.** R2.1 описывает raw, курсоры, снимки и диагностику. R2.2 описывает привязку sidecar по маркеру и области, проекцию и разделение live/archive. Сценарии S01–S02. Будущая сверка должна строить цепочку «источник → поле → сбор → raw → проекция → правило/сценарий → фикстура → живая приёмка» с версией сборки.

## 02. Стартовые снимки и командир (§3)

Снимки задают исходную точку. Для `Missions` читать массивы Active/Complete/Failed как лёгкий список с `MissionID/Name/PassengerMission/Expires` в элементах. Complete в снимке может указывать готовность к сдаче. Отдельный `MissionCompleted` подтверждает расчёт. `Expires` и `MissionAccepted.Expiry` — разные поля. Для `Materials` элементы Raw/Manufactured/Encoded имеют `Name/Count`. Cargo разделять по `Vessel` и `MissionID`, учитывая краденое количество; отсутствие контейнера или свойства оставлять неизвестным. Корректные снимки заменяют свою область. `Statistics` — накопительные значения, а разница двух снимков принадлежит интервалу, если сопоставимы мир, эпоха и версия. Часть статистики пассажиров разложена по типам в v38.

**Семантика и покрытие.** Ранги — enum, Progress — процент до повышения, деньги — CR, массы и ёмкости корабля — т, JumpRange — св. г., `HullHealth` и `Modules.Health` — доли. R2.2 документирует баланс, корабль, материалы, миссии и scope; наличие каждого поля в проекции не проверялось. Сценарии S03–S08.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `Cargo` | F §3.1 · K | Vessel, Count, Inventory, Inventory.Name, Inventory.Count, Inventory.Stolen, Inventory.MissionID |
| `ClearSavedGame` | F §3.2 · K | Name, FID |
| `Commander` | F §3.3 · K | Name, FID |
| `Loadout` | F §3.4 · K | Ship, ShipID, ShipName, ShipIdent, HullValue, ModulesValue, HullHealth, UnladenMass, FuelCapacity, FuelCapacity.Main, FuelCapacity.Reserve, CargoCapacity, MaxJumpRange, Rebuy, Hot, Modules, Modules.Slot, Modules.Item, Modules.On, Modules.Priority, Modules.Health, Modules.Value, Modules.AmmoInClip, Modules.AmmoInHopper, Modules.Engineering, Modules.Engineering.BlueprintID, Modules.Engineering.BlueprintName, Modules.Engineering.Engineer, Modules.Engineering.EngineerID, Modules.Engineering.ExperimentalEffect, Modules.Engineering.Level, Modules.Engineering.Modifiers, Modules.Engineering.Modifiers.Label, Modules.Engineering.Modifiers.LessIsGood, Modules.Engineering.Modifiers.OriginalValue, Modules.Engineering.Modifiers.Value, Modules.Engineering.Modifiers.ValueStr, Modules.Engineering.Quality, Modules.EngineerBlueprint, Modules.EngineerLevel |
| `Materials` | F §3.5 · K | Count, Name, Raw, Encoded, Manufactured |
| `Missions` | F §3.6 · K | MissionID, Name, PassengerMission, Expires, Active, Complete, Failed |
| `NewCommander` | F §3.7 · K | Name, FID, Package |
| `LoadGame` | F §3.8 · K | Commander, FID, Horizons, Odyssey, Ship, ShipID, StartLanded, StartDead, GameMode, Group, Credits, Loan, ShipName, ShipIdent, FuelLevel, FuelCapacity, language, gameversion, build |
| `Passengers` | F §3.9 · K | Manifest, Manifest.MissionID, Manifest.Type, Manifest.VIP, Manifest.Wanted, Manifest.Count |
| `Powerplay` | F §3.10 · K | Power, Rank, Merits, Votes, TimePledged |
| `Progress` | F §3.11 · K | Combat, Trade, Explore, Empire, Federation, CQC, Soldier, Exobiologist |
| `Rank` | F §3.12 · K | Combat, Trade, Explore, Empire, Federation, CQC, Soldier, Exobiologist |
| `Reputation` | F §3.13 · K | Empire, Federation, Independent, Alliance |
| `Statistics` | F §3.14 · K | Bank_Account, Bank_Account.Current_Wealth, Bank_Account.Spent_On_Ships, Bank_Account.Spent_On_Outfitting, Bank_Account.Spent_On_Repairs, Bank_Account.Spent_On_Fuel, Bank_Account.Spent_On_Ammo_Consumables, Bank_Account.Insurance_Claims, Bank_Account.Spent_On_Insurance, Bank_Account.Owned_Ship_Count, Bank_Account.Spent_On_Suits, Bank_Account.Spent_On_Weapons, Bank_Account.Spent_On_Suit_Consumables, Bank_Account.Suits_Owned, Bank_Account.Weapons_Owned, Bank_Account.Spent_On_Premium_Stock, Bank_Account.Premium_Stock_Bought, Combat, Combat.Bounties_Claimed, Combat.Bounty_Hunting_Profit, Combat.Combat_Bonds, Combat.Combat_Bond_Profits, Combat.Assassinations, Combat.Assassination_Profits, Combat.Highest_Single_Reward, Combat.Skimmers_Killed, Combat.OnFoot_Combat_Bonds, Combat.OnFoot_Combat_Bonds_Profits, Combat.OnFoot_Vehicles_Destroyed, Combat.OnFoot_Ships_Destroyed, Combat.Dropships_Taken, Combat.Dropships_Booked, Combat.Dropships_Cancelled, Combat.ConflictZone_High, Combat.ConflictZone_Medium, Combat.ConflictZone_Low, Combat.ConflictZone_Total, Combat.ConflictZone_High_Wins, Combat.ConflictZone_Medium_Wins, Combat.ConflictZone_Low_Wins, Combat.ConflictZone_Total_Wins, Combat.Settlement_Defended, Combat.Settlement_Conquered, Combat.OnFoot_Skimmers_Killed, Combat.OnFoot_Scavs_Killed, Crime, Crime.Fines, Crime.Total_Fines, Crime.Bounties_Received, Crime.Total_Bounties, Crime.Highest_Bounty, Crime.Notoriety, Crime.Malware_Uploaded, Crime.Settlements_State_Shutdown, Crime.Production_Sabotage, Crime.Production_Theft, Crime.Total_Murders, Crime.Citizens_Murdered, Crime.Omnipol_Murdered, Crime.Guards_Murdered, Crime.Data_Stolen, Crime.Goods_Stolen, Crime.Sample_Stolen, Crime.Total_Stolen, Crime.Turrets_Destroyed, Crime.Turrets_Overloaded, Crime.Turrets_Total, Crime.Value_Stolen_StateChange, Crime.Profiles_Cloned, Smuggling, Smuggling.Black_Markets_Traded_With, Smuggling.Black_Markets_Profits, Smuggling.Resources_Smuggled, Smuggling.Average_Profit, Smuggling.Highest_Single_Transaction, Trading, Trading.Markets_Traded_With, Trading.Market_Profits, Trading.Resources_Traded, Trading.Average_Profit, Trading.Highest_Single_Transaction, Trading.Data_Sold, Trading.Goods_Sold, Trading.Assets_Sold, Mining, Mining.Mining_Profits, Mining.Quantity_Mined, Mining.Materials_Collected, Exploration, Exploration.Systems_Visited, Exploration.Exploration_Profits, Exploration.Planets_Scanned_To_Level_2, Exploration.Planets_Scanned_To_Level_3, Exploration.Highest_Payout, Exploration.Total_Hyperspace_Distance, Exploration.Total_Hyperspace_Jumps, Exploration.Greatest_Distance_From_Start, Exploration.Time_Played, Exploration.Efficient_Scans, Exploration.OnFoot_Distance_Travelled, Exploration.Shuttle_Journeys, Exploration.Shuttle_Distance_Travelled, Exploration.Spent_On_Shuttles, Exploration.First_Footfalls, Exploration.Planet_Footfalls, Exploration.Settlements_Visited, Passengers, Passengers.Passengers_Missions_Bulk, Passengers.Passengers_Missions_VIP, Passengers.Passengers_Missions_Delivered, Passengers.Passengers_Missions_Ejected, Passengers.Passengers_Missions_Accepted, Passengers.Passengers_Missions_Disgruntled, Search_And_Rescue, Search_And_Rescue.SearchRescue_Traded, Search_And_Rescue.SearchRescue_Profit, Search_And_Rescue.SearchRescue_Count, Search_And_Rescue.Salvage_Legal_POI, Search_And_Rescue.Salvage_Legal_Settlements, Search_And_Rescue.Salvage_Illegal_POI, Search_And_Rescue.Salvage_Illegal_Settlements, Search_And_Rescue.Maglocks_Opened, Search_And_Rescue.Panels_Opened, Search_And_Rescue.Settlements_State_FireOut, Search_And_Rescue.Settlements_State_Reboot, Squadron, Squadron.Squadron_Bank_Credits_Deposited, Squadron.Squadron_Bank_Credits_Withdrawn, Squadron.Squadron_Bank_Commodities_Deposited_Num, Squadron.Squadron_Bank_Commodities_Deposited_Value, Squadron.Squadron_Bank_Commodities_Withdrawn_Num, Squadron.Squadron_Bank_Commodities_Withdrawn_Value, Squadron.Squadron_Bank_PersonalAssets_Deposited_Num, Squadron.Squadron_Bank_PersonalAssets_Deposited_Value, Squadron.Squadron_Bank_PersonalAssets_Withdrawn_Num, Squadron.Squadron_Bank_PersonalAssets_Withdrawn_Value, Squadron.Squadron_Bank_Ships_Deposited_Num, Squadron.Squadron_Bank_Ships_Deposited_Value, Squadron.Squadron_Leaderboard_aegis_highestcontribution, Squadron.Squadron_Leaderboard_bgs_highestcontribution, Squadron.Squadron_Leaderboard_bounty_highestcontribution, Squadron.Squadron_Leaderboard_colonisation_contribution_highestcontribution, Squadron.Squadron_Leaderboard_combat_highestcontribution, Squadron.Squadron_Leaderboard_cqc_highestcontribution, Squadron.Squadron_Leaderboard_exploration_highestcontribution, Squadron.Squadron_Leaderboard_mining_highestcontribution, Squadron.Squadron_Leaderboard_powerplay_highestcontribution, Squadron.Squadron_Leaderboard_trade_highestcontribution, Squadron.Squadron_Leaderboard_trade_illicit_highestcontribution, Squadron.Squadron_Leaderboard_podiums, Crafting, Crafting.Count_Of_Used_Engineers, Crafting.Recipes_Generated, Crafting.Recipes_Generated_Rank_1, Crafting.Recipes_Generated_Rank_2, Crafting.Recipes_Generated_Rank_3, Crafting.Recipes_Generated_Rank_4, Crafting.Recipes_Generated_Rank_5, Crafting.Suit_Mods_Applied, Crafting.Weapon_Mods_Applied, Crafting.Suits_Upgraded, Crafting.Weapons_Upgraded, Crafting.Suits_Upgraded_Full, Crafting.Weapons_Upgraded_Full, Crafting.Suit_Mods_Applied_Full, Crafting.Weapon_Mods_Applied_Full, Crew, Crew.NpcCrew_TotalWages, Crew.NpcCrew_Hired, Crew.NpcCrew_Fired, Crew.NpcCrew_Died, Multicrew, Multicrew.Multicrew_Time_Total, Multicrew.Multicrew_Credits_Total, Multicrew.Multicrew_Gunner_Time_Total, Multicrew.Multicrew_Fighter_Time_Total, Multicrew.Multicrew_Fines_Total, CQC, CQC.CQC_Credits_Earned, CQC.CQC_KD, CQC.CQC_Kills, CQC.CQC_Time_Played, CQC.CQC_WL, Material_Trader_Stats, Material_Trader_Stats.Encoded_Materials_Traded, Material_Trader_Stats.Grade_1_Materials_Traded, Material_Trader_Stats.Grade_2_Materials_Traded, Material_Trader_Stats.Grade_3_Materials_Traded, Material_Trader_Stats.Grade_4_Materials_Traded, Material_Trader_Stats.Grade_5_Materials_Traded, Material_Trader_Stats.Materials_Traded, Material_Trader_Stats.Trades_Completed, Material_Trader_Stats.Raw_Materials_Traded, Material_Trader_Stats.Assets_Traded_In, Material_Trader_Stats.Assets_Traded_Out, TG_ENCOUNTERS, TG_ENCOUNTERS.TG_ENCOUNTER_KILLED, TG_ENCOUNTERS.TG_ENCOUNTER_IMPRINT, TG_ENCOUNTERS.TG_ENCOUNTER_TOTAL, TG_ENCOUNTERS.TG_ENCOUNTER_TOTAL_LAST_SYSTEM, TG_ENCOUNTERS.TG_ENCOUNTER_TOTAL_LAST_TIMESTAMP, TG_ENCOUNTERS.TG_ENCOUNTER_TOTAL_LAST_SHIP, TG_ENCOUNTERS.TG_SCOUT_COUNT, FLEETCARRIER, FLEETCARRIER.FLEETCARRIER_EXPORT_TOTAL, FLEETCARRIER.FLEETCARRIER_IMPORT_TOTAL, FLEETCARRIER.FLEETCARRIER_TRADEPROFIT_TOTAL, FLEETCARRIER.FLEETCARRIER_TRADESPEND_TOTAL, FLEETCARRIER.FLEETCARRIER_STOLENPROFIT_TOTAL, FLEETCARRIER.FLEETCARRIER_STOLENSPEND_TOTAL, FLEETCARRIER.FLEETCARRIER_DISTANCE_TRAVELLED, FLEETCARRIER.FLEETCARRIER_TOTAL_JUMPS, FLEETCARRIER.FLEETCARRIER_SHIPYARD_SOLD, FLEETCARRIER.FLEETCARRIER_SHIPYARD_PROFIT, FLEETCARRIER.FLEETCARRIER_OUTFITTING_SOLD, FLEETCARRIER.FLEETCARRIER_OUTFITTING_PROFIT, FLEETCARRIER.FLEETCARRIER_REARM_TOTAL, FLEETCARRIER.FLEETCARRIER_REFUEL_TOTAL, FLEETCARRIER.FLEETCARRIER_REFUEL_PROFIT, FLEETCARRIER.FLEETCARRIER_REPAIRS_TOTAL, FLEETCARRIER.FLEETCARRIER_VOUCHERS_REDEEMED, FLEETCARRIER.FLEETCARRIER_VOUCHERS_PROFIT, Exobiology, Exobiology.Organic_Genus_Encountered, Exobiology.Organic_Species_Encountered, Exobiology.Organic_Variant_Encountered, Exobiology.Organic_Data_Profits, Exobiology.Organic_Data, Exobiology.First_Logged_Profits, Exobiology.First_Logged, Exobiology.Organic_Systems, Exobiology.Organic_Planets, Exobiology.Organic_Genus, Exobiology.Organic_Species · варианты/поля из руководства: Fuel_Scooped, Fuel_Purchased, Spent_On_Crafting, Recipes_Applied, Recipes_Applied_Rank_1, Recipes_Applied_Rank_2, Recipes_Applied_Rank_3, Recipes_Applied_Rank_4, Recipes_Applied_Rank_5, Recipes_Applied_On_Previously_Modified_Modules |

## 03. Полёт, прибытие и стыковка (§4)

`Location` — снимок при загрузке/изменении контекста, `StartJump` — начало, `FSDJump` — завершённый межзвёздный прыжок. `FSDTarget` и `Status.Destination` — выбранная цель, а `NavRoute` + файл — построенный маршрут. `NavRouteClear` снимает маршрут. Станция идентифицируется по MarketID, система по SystemAddress, орбитальный объект по SystemAddress+BodyID. Имя допустимо для осторожной привязки с контекстом. `DockingRequested/Granted/Denied/Timeout/Cancelled` ограничить актуальной заявкой. `Docked/Undocked` меняют состояние; LandingPad — назначенный номер, LandingPads — распределение S/M/L. `StationServices` и экономика относятся к наблюдённой станции. У геоданных различать координаты места посадки и положение корабля в Status; `Touchdown.PlayerControlled` помогает отсечь посадку пустого корабля. Различать свой прыжок, такси и перенос авианосцем в зависимости от доступного контекста.

**Семантика и покрытие.** StarPos/JumpDist — св. г., FuelUsed/FuelLevel — т, наземные координаты — градусы. Живые #89/#90 подтверждают маршрут, выбранную цель, площадки/назначение, прибытие, маяк, класс звезды и расход. R2.2 документирует применённые маршрутные и топливные наблюдения. Сигналы музыки/чата зависимы от контекста, наблюдавшийся токен запрета огня не доказывает непрерывный статус. Сценарии S09–S17 и S100.

### Проверка владельца: станция от выбора до стыковки

| Стадия | Подтверждённое наблюдение | Как использовать |
|---|---|---|
| Выбор Carrier City в Scylla | `Status.Destination` содержит `System=2008064955082`, `Body=56`, `Name=Carrier City` в двух снимках 04.12.2026 в 21:45:26Z и 21:46:44Z (00:45:26 и 00:46:44 05.12 по Москве). В 15 просмотренных записях Journal отдельного события выбора не найдено. | Свежий снимок определяет выбранную цель. Равный снимок не создаёт повторную карточку. Живая смена и снятие цели ещё не подтверждены. |
| Запрос стыковки | `DockingRequested` сообщает тип станции и количество площадок по S/M/L. | Уточнить сведения о той же станции. Количество площадок не удостоверяет возможность посадки в этот момент. |
| Разрешение | `DockingGranted.LandingPad` сообщает номер назначенной площадки. | Назначение относится к конкретной заявке. Не переносить его на другую цель или старый заход. |
| Прибытие | `Docked` сообщает характеристики станции, расстояние от звезды, фракцию, экономику и услуги. | Сохранить подтверждённый профиль посещения по `MarketID` и системе. `DistFromStarLS` — расстояние от звезды в св. секундах. Сопоставление `Destination.Body` с `MarketID` должно быть доказано через известный объект, равенство чисел не служит ключом. |

Перед прибытием для S100 известны только текущая цель и сведения совпавшей записи профиля. Услуги, торговцы материалами, брокеры, Interstellar Factors, площадки и ассортимент имеют отдельное происхождение и давность. Отсутствие свежего сведения сохраняется как неизвестность. Выбор станции не подтверждает построение маршрута или прибытие. [Задача #89](https://github.com/Troyevv/Marvin/issues/89), [задача #92](https://github.com/Troyevv/Marvin/issues/92), [комментарий владельца к PR #106](https://github.com/Troyevv/Marvin/pull/106#issuecomment-7425177997).

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `ApproachBody` | F §4.1 · K | StarSystem, SystemAddress, Body, BodyID |
| `Docked` | F §4.2 · K | StationName, MarketID, SystemAddress, StationType, StarSystem, CockpitBreach, StationFaction, StationFaction.Name, StationFaction.FactionState, StationAllegiance, StationEconomy, StationEconomies, StationEconomies.Name, StationEconomies.Proportion, StationGovernment, DistFromStarLS, StationServices, Wanted, ActiveFine, LandingPads, LandingPads.Small, LandingPads.Medium, LandingPads.Large, Taxi, Multicrew, StationState, Security, Faction, FactionState, Government, Economy, Allegiance, Name |
| `DockingCancelled` | F §4.3 · K | StationName, MarketID, StationType |
| `DockingDenied` | F §4.4 · K | StationName, StationType, MarketID, Reason |
| `DockingGranted` | F §4.5 · K | StationName, StationType, MarketID, LandingPad |
| `DockingRequested` | F §4.6 · K | StationName, StationType, MarketID, LandingPads, LandingPads.Small, LandingPads.Medium, LandingPads.Large |
| `DockingTimeout` | F §4.7 · K | StationName, StationType, MarketID |
| `FSDJump` | F §4.8 · K | StarSystem, SystemAddress, StarPos, Body, BodyID, BodyType, ControllingPower, JumpDist, FuelUsed, FuelLevel, BoostUsed, SystemFaction, SystemFaction.Name, SystemFaction.FactionState, SystemAllegiance, SystemEconomy, SystemSecondEconomy, SystemGovernment, SystemSecurity, Population, Wanted, Factions, Factions.Name, Factions.FactionState, Factions.Government, Factions.Influence, Factions.Allegiance, Factions.Happiness, Factions.MyReputation, Factions.PendingStates, Factions.PendingStates.State, Factions.PendingStates.Trend, Factions.RecoveringStates, Factions.RecoveringStates.State, Factions.RecoveringStates.Trend, Factions.ActiveStates, Factions.ActiveStates.State, Factions.SquadronFaction, Conflicts, Conflicts.WarType, Conflicts.Status, Conflicts.Faction1, Conflicts.Faction2, ThargoidWar, ThargoidWar.CurrentState, ThargoidWar.NextStateSuccess, ThargoidWar.NextStateFailure, ThargoidWar.SuccessStateReached, ThargoidWar.WarProgress, ThargoidWar.RemainingPorts, Powers, PowerplayState, PowerplayStateControlProgress, PowerplayStateReinforcement, PowerplayStateUndermining, PowerplayConflictProgress, Taxi, Multicrew, Faction, FactionState, Government, Economy, Security, Allegiance, Name · варианты/поля из руководства: Stake, WonDays, RecovingStates, HappiestSystem, HomeSystem |
| `FSDTarget` | F §4.9 · K | Name, RemainingJumpsInRoute, StarClass, SystemAddress |
| `LeaveBody` | F §4.10 · K | StarSystem, SystemAddress, Body, BodyID |
| `Liftoff` | F §4.11 · K | Latitude, Longitude, StarSystem, SystemAddress, Body, BodyID, OnStation, OnPlanet, NearestDestination, PlayerControlled, Taxi, Multicrew |
| `Location` | F §4.12 · K | StarSystem, SystemAddress, StarPos, Body, BodyID, BodyType, ControllingPower, DistFromStarLS, Docked, Latitude, Longitude, StationName, StationType, MarketID, SystemFaction, SystemFaction.Name, SystemFaction.FactionState, SystemAllegiance, SystemEconomy, SystemSecondEconomy, SystemGovernment, SystemSecurity, Population, Wanted, Factions, Factions.Allegiance, Factions.FactionState, Factions.Government, Factions.Influence, Factions.Name, Factions.PendingStates, Factions.PendingStates.State, Factions.PendingStates.Trend, Factions.RecoveringStates, Factions.RecoveringStates.State, Factions.RecoveringStates.Trend, Factions.ActiveStates, Factions.ActiveStates.State, Factions.Happiness, Factions.MyReputation, Factions.SquadronFaction, Conflicts, Conflicts.WarType, Conflicts.Status, Conflicts.Faction1, Conflicts.Faction2, Powers, PowerplayState, PowerplayStateControlProgress, PowerplayStateReinforcement, PowerplayStateUndermining, PowerplayConflictProgress, ThargoidWar, ThargoidWar.CurrentState, ThargoidWar.NextStateSuccess, ThargoidWar.NextStateFailure, ThargoidWar.SuccessStateReached, ThargoidWar.WarProgress, ThargoidWar.RemainingPorts, StationFaction, StationFaction.Name, StationFaction.FactionState, StationGovernment, StationAllegiance, StationServices, StationEconomies, StationEconomies.Name, StationEconomies.Proportion, Taxi, Multicrew, InSRV, OnFoot, StationEconomy, Faction, FactionState, Government, Economy, Security, Allegiance, Name |
| `StartJump` | F §4.13 · K | JumpType, StarSystem, SystemAddress, StarClass, Taxi |
| `SupercruiseEntry` | F §4.14 · K | StarSystem, SystemAddress, Taxi, Multicrew |
| `SupercruiseExit` | F §4.15 · K | StarSystem, SystemAddress, Body, BodyID, BodyType, Taxi, Multicrew |
| `Touchdown` | F §4.16 · K | Latitude, Longitude, StarSystem, SystemAddress, Body, BodyID, OnStation, OnPlanet, NearestDestination, PlayerControlled, Taxi, Multicrew |
| `Undocked` | F §4.17 · K | StationName, MarketID, StationType, Taxi, Multicrew |
| `NavRoute` | F §4.18 · K | Route, Route.StarSystem, Route.SystemAddress, Route.StarPos, Route.StarClass · варианты/поля из руководства: Starpos |
| `NavRouteClear` | F §4.19 · K | Без выделенных полей |

## 04. Бой, повреждения и перехват (§5)

`ShipTargeted` — реально наблюдаемое написание, v38 §5.15 озаглавлен `ShipTargetted`. Стадии наблюдались в #90: 0 модель, 1 пилот/ранг, 2 щит/корпус, 3 фракция/статус. Сохранять ступенчатый снимок цели, очищать при снятии или смене; модель корабля сама по себе не ID. HP противника может остаться старым. `HullDamage.Health` — доля; учитывать PlayerPilot и Fighter. `HeatWarning/HeatDamage` — без численного нагрева. ID встречается в документации HeatDamage для повреждённого истребителя. `UnderAttack.Target` указывает затронутый объект, а не полную картину боя. Interdiction инициатора и Interdicted жертвы различны.

**Награды и покрытие.** Bounty и bonds фиксируют начисление ваучера, `RedeemVoucher` фиксирует получение денег. Kill mission не получает MissionID из Bounty; каскадная регистрация одного события во все задания была бы ошибкой. Публикация #90 подтверждает стадии скана, живое начисление Bounty и непрерывные обновления здоровья в ней не подтверждены. R2.2 документирует боевую историю и связи-кандидаты. Сценарии S18–S24.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `Bounty` | F §5.1 · K | Rewards, Rewards.Faction, Rewards.Reward, Target, VictimFaction, TotalReward, SharedWithOthers, Faction, Reward, PilotName |
| `CapShipBond` | F §5.2 · K | Reward, AwardingFaction, VictimFaction |
| `Died` | F §5.3 · K | KillerName, KillerShip, KillerRank |
| `Died` | F §5.4 · K | KillerName, KillerShip, KillerRank · варианты/поля из руководства: Killers, Name, Ship, Rank |
| `EscapeInterdiction` | F §5.5 · K | Interdictor, IsPlayer · варианты/поля из руководства: IsThargoid |
| `FactionKillBond` | F §5.6 · K | Reward, AwardingFaction, VictimFaction |
| `FighterDestroyed` | F §5.7 · K | ID |
| `HeatDamage` | F §5.8 · K | ID (F, истребитель), без числа нагрева |
| `HeatWarning` | F §5.9 · K | Без выделенных полей |
| `HullDamage` | F §5.10 · K | Health, PlayerPilot, Fighter |
| `Interdicted` | F §5.11 · K | Submitted, Interdictor, IsPlayer, CombatRank, Faction, Power · варианты/поля из руководства: IsThargoid |
| `Interdiction` | F §5.12 · K | Success, Interdicted, IsPlayer, CombatRank, Faction, Power |
| `PVPKill` | F §5.13 · K | Victim, CombatRank |
| `ShieldState` | F §5.14 · K | ShieldsUp |
| `ShipTargetted` | F §5.15 | TargetLocked, Ship, ScanStage, PilotName, PilotRank, ShieldHealth, HullHealth, Faction, LegalStatus, Bounty, SubSystem, SubSystemHealth |
| `SRVDestroyed` | F §5.16 · K | ID, SRVType |
| `UnderAttack` | F §5.17 · K | Target |
| `ShipTargeted` | K | TargetLocked, Ship, ScanStage, PilotName, PilotRank, ShieldHealth, HullHealth, Faction, LegalStatus, Bounty, Subsystem, SubsystemHealth, Power, SquadronID |

## 05. Исследование, сигналы и картографирование (§6)

Цепочка `FSSDiscoveryScan → Scan/FSSBodySignals → SAAScanComplete/SAASignalsFound` описывает разные наблюдения. FSSAllBodiesFound завершает заявленный набор обнаружения, а не DSS. NavBeaconScan.NumBodies — применимый контекст для пакетных Scan; `NavBeaconDetail` не доказывает личное открытие. Умеренный объём карты строится из локально известных орбитальных данных `Scan/ScanBaryCentre`; неполные орбиты/родительские связи маркировать. В данных `Scan` различать орбитальные и физические параметры, `Parents` содержит пары типа и ID, `Rings` — имя, класс, массу/радиусы; материалы не сообщают запасы на точке посадки. `FSSSignalDiscovered.TimeRemaining` — оставшиеся секунды в момент регистрации; временные сигналы теряют актуальность.

**Единицы и ограничения.** `DistanceFromArrivalLS` — св. секунды от точки прибытия; `SurfaceGravity` в Scan — м/с² (для g делить примерно на 9,81), `SurfaceTemperature` — K, `SurfacePressure` — Па по преобразованию EDDI (комментарий K указывает кПа, сверить по живому образцу перед выводом), расстояния орбит/радиусы — м, периоды — секунды, массы звёзд и планет — относительно Солнца и Земли, состав/материалы — %. `WasDiscovered/WasMapped/WasFootfalled` сообщают наблюдавшиеся состояния, а не подтверждение присвоения отметки игроку. Сдача данных подтверждается продажей; пакетные суммы не раскладывать на тела без основания. Живые #90 подтверждают планетарный Scan, NavBeaconDetail, сигналы и стыковку ID с целью. Сценарии S25–S32; S54–S56 используют биосигналы.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `CodexEntry` | F §6.1 · K | EntryID, Name, SubCategory, Category, Region, System, SystemAddress, BodyID, NearestDestination, Latitude, Longitude, IsNewEntry, VoucherAmount, Traits, NewTraitsDiscovered |
| `DiscoveryScan` | F §6.2 · K | SystemAddress, Bodies |
| `Scan` | F §6.3 · K | Name, RingClass, MassMT, InnerRad, OuterRad, ScanType, StarSystem, SystemAddress, BodyName, BodyID, DistanceFromArrivalLS, WasDiscovered, WasMapped, WasFootfalled, Parents, SemiMajorAxis, Eccentricity, OrbitalInclination, Periapsis, OrbitalPeriod, AscendingNode, MeanAnomaly, AxialTilt, Rings, PlanetClass, StarType, Subclass, StellarMass, Radius, AbsoluteMagnitude, RotationPeriod, SurfaceTemperature, Luminosity, Age_MY, TidalLock, TerraformState, Atmosphere, AtmosphereType, AtmosphereComposition, AtmosphereComposition.Name, AtmosphereComposition.Percent, Volcanism, SurfaceGravity, SurfacePressure, Landable, Materials, Materials.Name, Materials.Percent, Composition, Composition.Ice, Composition.Metal, Composition.Rock, ReserveLevel, MassEM · варианты/поля из руководства: Planet, Star, Null, Bodyname |
| `FSSAllBodiesFound` | F §6.4 · K | SystemName, SystemAddress, Count |
| `FSSBodySignals` | F §6.5 · K | BodyName, BodyID, SystemAddress, Signals, Signals.Type, Signals.Count |
| `FSSDiscoveryScan` | F §6.6 · K | Progress, BodyCount, NonBodyCount, SystemName, SystemAddress |
| `FSSSignalDiscovered` | F §6.7 · K | SignalName, SignalType, SpawningState, SpawningFaction, TimeRemaining, SystemAddress, ThreatLevel, USSType, SpawningPower, OpposingPower, IsStation |
| `MaterialCollected` | F §6.8 · K | Category, Name, Count |
| `MaterialDiscarded` | F §6.9 · K | Category, Name, Count |
| `MaterialDiscovered` | F §6.10 · K | Category, Name, DiscoveryNumber |
| `MultiSellExplorationData` | F §6.11 · K | Discovered, Discovered.SystemName, Discovered.NumBodies, BaseValue, Bonus, TotalEarnings |
| `NavBeaconScan` | F §6.12 · K | NumBodies, SystemAddress |
| `BuyExplorationData` | F §6.13 · K | System, Cost |
| `SAAScanComplete` | F §6.14 · K | SystemAddress, BodyName, BodyID, ProbesUsed, EfficiencyTarget · варианты/поля из руководства: Discoverers, Mappers |
| `SAASignalsFound` | F §6.15 · K | SystemAddress, BodyName, BodyID, Signals, Signals.Type, Signals.Count, Genuses, Genuses.Genus |
| `ScanBaryCentre` | F §6.16 · K | StarSystem, SystemAddress, BodyID, SemiMajorAxis, Eccentricity, OrbitalInclination, Periapsis, OrbitalPeriod, AscendingNode, MeanAnomaly |
| `SellExplorationData` | F §6.17 · K | Systems, Discovered, BaseValue, Bonus, TotalEarnings |
| `Screenshot` | F §6.18 · K | Filename, Width, Height, System, Body, Latitude, Longitude, Altitude, Heading |

## 06. Торговля, груз и добыча (§7)

`MarketBuy/MarketSell` — совершённые операции с количеством, единичной и полной ценой в CR. `AvgPricePaid` позволяет оценить разницу с затратами для соответствующей продажи; бесплатный/краденый/смешанный груз выделять. `CollectCargo/EjectCargo/MiningRefined` описывают действия, `Cargo` — состояние; полный снимок не добавлять к дельтам. `AsteroidCracked` фиксирует раскол, содержание руды — `ProspectedAsteroid` (§13), готовый товар — MiningRefined. Рыночный `Market.json` привязывать к MarketID и моменту открытия рынка. История цен — локальные снимки, разрыв наблюдений не означает стабильность.

**Покрытие.** R2.2 описывает груз/экономику, включая сопоставление рынка; #90 отмечает, что живой рынок владельцем ещё не сверён. Сценарии S33–S39.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `AsteroidCracked` | F §7.1 · K | Body |
| `BuyTradeData` | F §7.2 · K | Cost, System |
| `CollectCargo` | F §7.3 · K | Stolen, Type, MissionID |
| `EjectCargo` | F §7.4 · K | Abandoned, Count, Type, PowerplayOrigin · варианты/поля из руководства: MissionID |
| `MarketBuy` | F §7.5 · K | BuyPrice, Count, MarketID, TotalCost, Type |
| `MarketSell` | F §7.6 · K | AvgPricePaid, BlackMarket, Count, IllegalGoods, MarketID, SellPrice, StolenGoods, TotalSale, Type |
| `MiningRefined` | F §7.7 · K | Type |

## 07. Услуги, миссии, оснащение и общественные цели (§8)

Миссии связывать по `MissionID`, `MissionRedirected` меняет рабочую цель. `MissionAccepted` содержит разные поля по типу: заказчик, назначение, товар/пассажиры, срок, награда, цель/счётчик убийств и др. `CargoDepot` — накопительный подтверждённый прогресс по доступным полям и статусу, не суммировать повторы. `MissionCompleted` — подтверждённая сдача/награда; `MissionFailed` и `MissionAbandoned` — самостоятельные события. Пожертвования, wing и сдачу пассажиров/миссий Odyssey проверять по типу. `MissionCompleted.MaterialsReward` и материальные дельты требуют нормализации для исключения двойного учёта.

`StoredModules/StoredShips` описывают известное хранилище, `FetchRemoteModule/ShipyardTransfer` — заказ, а прибытие определяется последующим снимком. Покупки/продажи/перемещения модулей привязывать к кораблю и слоту. `EngineerProgress` задаёт стадии доступа; `EngineerCraft` описывает применённый чертёж и эффекты, `EngineerContribution` — реальный взнос, а `TechnologyBroker` — наблюдаемую сделку с ресурсами. `EngineerApply` и `EngineerLegacyConvert` учитывать отдельно и перепроверять по Loadout. Услуги `Repair/Refuel/Restock`, штрафы и ваучеры — проводки в CR. `CommunityGoal.CurrentGoals` — снимок целей/личного вклада; join, discard и reward имеют свои последствия.

**Покрытие.** R2.2 документирует CargoDepot, сроки и завершения, сопоставление кандидатов боя, корабли/инвентарь; #91 подтверждает пять курьерских доставок с назначениями, #89/#90 содержат локальные наблюдения обслуживания. Рынки, виды миссий и инженерные варианты требуют выборочной проверки по версии. Сценарии S40–S53 и S90–S92. S100 использует эти сведения после доказательной привязки выбранной цели.

**Контрольные живые случаи владельца.** Через MCP для Carrier City получены 355 товарных позиций и 289 модулей оснащения. Для оснащения понадобилось 14 страниц, запрос по верфи остался незавершённым. Это подтверждает доступ к двум локальным снимкам, доступность списка кораблей в этом сеансе остаётся неизвестной. Локальные `Market`, `Outfitting` и `Shipyard` имеют раздельные момент наблюдения и происхождение. В отдельной живой проверке после сдачи миссии приглашения Liz Ryder перешла из `Known` в `Invited`. `MissionCompleted` подтверждает сдачу, стадию инженера подтверждает `EngineerProgress.Progress`. Последовательность одного эпизода не даёт правила приглашения для всех инженеров. Подробности потребления и открытых проверок — в [матрице](TELEMETRY_COVERAGE.md).

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `BuyAmmo` | F §8.1 · K | Cost |
| `BuyDrones` | F §8.2 · K | BuyPrice, Count, TotalCost, Type · варианты/поля из руководства: SellPrice |
| `CargoDepot` | F §8.3 · K | MissionID, UpdateType, CargoType, Count, StartMarketID, EndMarketID, ItemsCollected, ItemsDelivered, TotalItemsToDeliver, Progress |
| `CommunityGoal` | F §8.4 · K | CurrentGoals, CurrentGoals.Bonus, CurrentGoals.CGID, CurrentGoals.CurrentTotal, CurrentGoals.Expiry, CurrentGoals.IsComplete, CurrentGoals.MarketName, CurrentGoals.NumContributors, CurrentGoals.PlayerContribution, CurrentGoals.PlayerInTopRank, CurrentGoals.PlayerPercentileBand, CurrentGoals.SystemName, CurrentGoals.TierReached, CurrentGoals.Title, CurrentGoals.TopRankSize, CurrentGoals.TopTier, CurrentGoals.TopTier.Name, CurrentGoals.TopTier.Bonus |
| `CommunityGoalDiscard` | F §8.5 · K | Name, System, CGID |
| `CommunityGoalJoin` | F §8.6 · K | Name, System, CGID |
| `CommunityGoalReward` | F §8.7 · K | Name, Reward, System, CGID |
| `CrewAssign` | F §8.8 · K | CrewID, Name, Role |
| `CrewFire` | F §8.9 · K | CrewID, Name |
| `CrewHire` | F §8.10 · K | CrewID, CombatRank, Cost, Faction, Name |
| `EngineerApply` | F §8.11 · K | Blueprint, Engineer, Level, Override |
| `EngineerContribution` | F §8.12 · K | Commodity, Engineer, EngineerID, Faction, Material, Quantity, TotalQuantity, Type |
| `EngineerCraft` | F §8.13 · K | ApplyExperimentalEffect, Blueprint, BlueprintID, BlueprintName, Engineer, EngineerID, ExperimentalEffect, Ingredients, Ingredients.Count, Ingredients.Name, Level, Modifiers, Modifiers.Label, Modifiers.LessIsGood, Modifiers.OriginalValue, Modifiers.Value, Modifiers.ValueStr, Module, Quality, Slot |
| `EngineerLegacyConvert` | F §8.14 · K | ApplyExperimentalEffect, Blueprint, BlueprintID, BlueprintName, Engineer, EngineerID, ExperimentalEffect, IsPreview, Level, Modifiers, Modifiers.Label, Modifiers.LessIsGood, Modifiers.OriginalValue, Modifiers.Value, Modifiers.ValueStr, Module, Quality, Slot |
| `EngineerProgress` | F §8.15 · K | Engineer, EngineerID, Progress, Rank, RankProgress, Engineers, Engineers.Engineer, Engineers.EngineerID, Engineers.Progress, Engineers.Rank, Engineers.RankProgress |
| `FetchRemoteModule` | F §8.16 · K | ServerId, Ship, ShipID, StorageSlot, StoredItem, TransferCost, TransferTime |
| `Market` | F §8.17 · K | MarketID, StarSystem, StationName, StationType, CarrierDockingAccess, Items, Items.id, Items.Name, Items.Category, Items.BuyPrice, Items.SellPrice, Items.MeanPrice, Items.StockBracket, Items.DemandBracket, Items.Stock, Items.Demand, Items.Consumer, Items.Producer, Items.Rare |
| `MassModuleStore` | F §8.18 · K | Items, Items.EngineerModifications, Items.Hot, Items.Level, Items.Name, Items.Quality, Items.Slot, MarketID, Ship, ShipID |
| `MaterialTrade` | F §8.19 · K | MarketID, Paid, Paid.Category, Paid.Material, Paid.Quantity, Received, Received.Category, Received.Material, Received.Quantity, TraderType |
| `MissionAbandoned` | F §8.20 · K | MissionID, Name, LocalisedName, Fine |
| `MissionAccepted` | F §8.21 · K | Commodity, Count, DestinationStation, DestinationSystem, DestinationSettlement, Expiry, Faction, Influence, KillCount, LocalisedName, MissionID, Name, PassengerCount, PassengerType, PassengerVIPs, PassengerWanted, Reputation, Reward, Target, TargetType, TargetFaction, Wing, Donation · варианты/поля из руководства: Donated, NewDestinationSystem, NewDestinationStation |
| `MissionCompleted` | F §8.22 · K | Commodity, CommodityReward, CommodityReward.Count, CommodityReward.Name, Count, NewDestinationStation, DestinationStation, DestinationSettlement, NewDestinationSystem, DestinationSystem, Donation, Donated, Faction, KillCount, FactionEffects, FactionEffects.Faction, FactionEffects.Effects, FactionEffects.Effects.Effect, FactionEffects.Effects.Trend, FactionEffects.Influence, FactionEffects.Influence.System, FactionEffects.Influence.SystemAddress, FactionEffects.Influence.Trend, FactionEffects.Influence.Influence, FactionEffects.ReputationTrend, FactionEffects.Reputation, MissionID, Name, LocalisedName, PermitsAwarded, Reward, MaterialsReward, MaterialsReward.Name, MaterialsReward.Category, MaterialsReward.Count, Target, TargetType, TargetFaction |
| `MissionFailed` | F §8.23 · K | MissionID, Name, LocalisedName, Fine |
| `MissionRedirected` | F §8.24 · K | MissionID, Name, LocalisedName, NewDestinationStation, NewDestinationSystem, OldDestinationStation, OldDestinationSystem |
| `ModuleBuy` | F §8.25 · K | BuyItem, BuyPrice, MarketID, SellItem, SellPrice, Ship, ShipID, Slot, StoredItem |
| `ModuleRetrieve` | F §8.26 · K | Cost, EngineerModifications, Hot, Level, MarketID, Quality, RetrievedItem, Ship, ShipID, Slot, SwapOutItem |
| `ModuleSell` | F §8.27 · K | MarketID, SellItem, SellPrice, Ship, ShipID, Slot |
| `ModuleSellRemote` | F §8.28 · K | SellItem, SellPrice, ServerId, Ship, ShipID, StorageSlot |
| `ModuleStore` | F §8.29 · K | Cost, EngineerModifications, Hot, Level, MarketID, Quality, ReplacementItem, Ship, ShipID, Slot, StoredItem |
| `ModuleSwap` | F §8.30 · K | FromItem, FromSlot, MarketID, Ship, ShipID, ToItem, ToSlot |
| `Outfitting` | F §8.31 · K | MarketID, StarSystem, StationName, Horizons, Items, Items.id, Items.Name, Items.BuyPrice |
| `PayBounties` | F §8.32 · K | AllFines, Amount, BrokerPercentage, Faction, ShipID |
| `PayFines` | F §8.33 · K | Amount, AllFines, Faction, BrokerPercentage, ShipID |
| `PayLegacyFines` | F §8.34 · K | Amount, BrokerPercentage |
| `RedeemVoucher` | F §8.35 · K | Amount, BrokerPercentage, Faction, Factions, Factions.Amount, Factions.Faction, Type |
| `RefuelAll` | F §8.36 · K | Amount, Cost |
| `RefuelPartial` | F §8.37 · K | Amount, Cost |
| `Repair` | F §8.38 · K | Cost, Item, Items |
| `RepairAll` | F §8.39 · K | Cost |
| `RestockVehicle` | F §8.40 · K | Cost, Count, Loadout, Type, ID |
| `ScientificResearch` | F §8.41 · K | Category, Count, MarketID, Name |
| `SearchAndRescue` | F §8.42 · K | Count, MarketID, Name, Reward |
| `SellDrones` | F §8.43 · K | Count, SellPrice, TotalSale, Type |
| `SellShipOnRebuy` | F §8.44 · K | ShipType, System, SellShipId, ShipPrice |
| `SetUserShipName` | F §8.45 · K | Ship, ShipID, UserShipId, UserShipName |
| `Shipyard` | F §8.46 · K | MarketID, StarSystem, StationName, Horizons, AllowCobraMkIV, PriceList, PriceList.id, PriceList.ShipType, PriceList.ShipPrice · варианты/поля из руководства: Pricelist |
| `ShipyardBuy` | F §8.47 · K | MarketID, ShipPrice, ShipType, StoreOldShip, StoreShipID, SellOldShip, SellShipID, SellPrice |
| `ShipyardNew` | F §8.48 · K | NewShipID, ShipType |
| `ShipyardSell` | F §8.49 · K | MarketID, SellShipID, ShipPrice, ShipType, System, ShipMarketID |
| `ShipyardTransfer` | F §8.50 · K | Distance, MarketID, ShipID, ShipMarketID, ShipType, System, TransferPrice, TransferTime |
| `ShipyardSwap` | F §8.51 · K | MarketID, ShipID, ShipType, StoreOldShip, StoreShipID, SellOldShip, SellShipID |
| `StoredModules` | F §8.52 · K | Items, Items.BuyPrice, Items.EngineerModifications, Items.Hot, Items.InTransit, Items.Level, Items.MarketID, Items.Name, Items.Quality, Items.StarSystem, Items.StorageSlot, Items.TransferCost, Items.TransferTime, MarketID, StarSystem, StationName |
| `StoredShips` | F §8.53 · K | MarketID, ShipsHere, ShipsHere.Hot, ShipsHere.Name, ShipsHere.ShipID, ShipsHere.ShipType, ShipsHere.Value, ShipsRemote, ShipsRemote.Hot, ShipsRemote.InTransit, ShipsRemote.Name, ShipsRemote.ShipID, ShipsRemote.ShipMarketID, ShipsRemote.ShipType, ShipsRemote.StarSystem, ShipsRemote.TransferPrice, ShipsRemote.TransferTime, ShipsRemote.TransferType (F), ShipsRemote.Value, StarSystem, StationName |
| `TechnologyBroker` | F §8.54 · K | BrokerType, Commodities, Commodities.Count, Commodities.Name, ItemsUnlocked, ItemsUnlocked.Name, MarketID, Materials, Materials.Category, Materials.Count, Materials.Name |
| `ClearImpound` | F §8.55 | ShipType, ShipID, ShipMarketID, MarketID |
| `ModuleBuyAndStore` | K | BuyItem, BuyPrice, MarketID, Ship, ShipID |
| `ShipRedeemed` | K | ShipType, NewShipID |
| `ShipyardBankDeposit` | K | ShipType, MarketID |
| `ShipyardRedeem` | K | ShipType, BundleID, MarketID |

## 08. Powerplay и политика системы (§9)

Развести старые legacy-механики (`PowerplaySalary/Vote/FastTrack/Voucher`) и Live Powerplay 2.0. `Powerplay` при входе — состояние игрока; `Join/Leave/Defect` меняют принадлежность, `PowerplayMerits(TotalMerits,MeritsGained)` и Rank дают точки обновления. Начисление merits и сдача груза/данных — отдельные сигналы. Сопоставление по силе, времени, станции и товару допустимо как контекст, а не как доказательство индивидуального основания начисления.

Снимок региона в `Location/FSDJump/CarrierJump` относится к конкретной системе и времени. Современные поля `ControllingPower, Powers, PowerplayState, PowerplayStateControlProgress, PowerplayStateReinforcement, PowerplayStateUndermining, PowerplayConflictProgress` различаются по событиям/версиям. Фракционный `Conflicts` и Powerplay — разные механики. Значения показателей сохранять отдельно и проверять шкалу каждого поля на примерах вместо назначения единой шкалы. Frontier подтвердил системные сведения независимо от присяги в Trailblazers Update 2. [Патчноут Frontier](https://store.steampowered.com/news/posts/?appids=359320&enddate=1746612179)

**Покрытие.** #90 наблюдал Stronghold, контроль/усиление/подрыв и BGS-поля. EDMC читает `TotalMerits` и Rank; проверка собственных наблюдений merits и всех новых полей остаётся открытой. Сценарии S63–S67.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `PowerplayCollect` | F §9.1 · K | Count, Power, Type |
| `PowerplayDefect` | F §9.2 · K | FromPower, ToPower |
| `PowerplayDeliver` | F §9.3 · K | Count, Power, Type |
| `PowerplayFastTrack` | F §9.4 · K | Cost, Power |
| `PowerplayJoin` | F §9.5 · K | Power |
| `PowerplayLeave` | F §9.6 · K | Power |
| `PowerplaySalary` | F §9.7 · K | Amount, Power |
| `PowerplayVote` | F §9.8 · K | Power, System, Votes |
| `PowerplayVoucher` | F §9.9 · K | Power, Systems |
| `DeliverPowerMicroResources` | K | TotalCount, MicroResources, MarketID |
| `PowerplayMerits` | K | Power, MeritsGained, TotalMerits |
| `PowerplayRank` | K | Power, Rank |

## 09. Эскадрильи (§10)

События фиксируют собственное членство, приглашение/заявку, ранг, факт общего bookmark и трофей. `SquadronStartup` задаёт снимок своего членства, при возможности использовать `SquadronID`. `SharedBookmarkToSquadron` в v38 не даёт координаты bookmark; связывать с ручной заметкой только по подтверждённому вводу. `SquadronID` в ShipTargeted, когда присутствует, относится к цели. Vanguards расширил игровые эскадрильи, роли, банк и корабли эскадрильи. Игровой анонс сам по себе не задаёт сериализацию roster, прав и банка.

**Покрытие.** Публичные проектные документы не подтверждают текущую проекцию всего направления. Локальная история игрока пригодна для S68–S70. Для вариантов после Vanguards см. раздел 14. [Vanguards · Frontier](https://store.steampowered.com/news/posts/?appids=359320&enddate=1756743562&feed=steam_community_announcements)

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `AppliedToSquadron` | F §10.1 · K | SquadronName |
| `DisbandedSquadron` | F §10.2 | SquadronName |
| `InvitedToSquadron` | F §10.3 · K | SquadronName |
| `JoinedSquadron` | F §10.4 · K | SquadronID, SquadronName |
| `KickedFromSquadron` | F §10.5 | SquadronName |
| `LeftSquadron` | F §10.6 · K | SquadronID, SquadronName |
| `SharedBookmarkToSquadron` | F §10.7 · K | SquadronID, SquadronName |
| `SquadronCreated` | F §10.8 · K | SquadronID, SquadronName |
| `SquadronDemotion` | F §10.9 · K | SquadronID, SquadronName, OldRank, OldRankName, NewRank, NewRankName |
| `SquadronPromotion` | F §10.10 · K | SquadronID, SquadronName, OldRank, OldRankName, NewRank, NewRankName |
| `SquadronStartup` | F §10.11 · K | SquadronName, SquadronID, CurrentRank, CurrentRankName |
| `WonATrophyForSquadron` | F §10.12 | SquadronName |

## 10. Авианосцы (§11)

`CarrierStats` — снимок управляемого носителя (ёмкость/резерв, топливо, диапазон, экипаж/услуги, финансы). Ключ `CarrierID`; тип `CarrierType` по современным вариантам, позывной/имя могут изменяться. `CarrierLocation` — наблюдение места носителя, `CarrierJumpRequest` — запланированный прыжок (DepartureTime UTC), `CarrierJumpCancelled` — отмена, `CarrierJump` — смена местоположения игрока вместе с носителем; привязка к носителю надёжна при наличии MarketID/контекста. Позднее подтверждённое CarrierLocation может обновить место, не доказывая поездку игрока.

`CarrierDepositFuel.Total` даёт состояние бака по событию; `Amount` — внесённое количество. Не складывать показание Total и дельту. Финансы CarrierFinance/BankTransfer разделять с личным балансом. `ReservePercent` может отсутствовать, деактивированная услуга и недоступный прайс — разные статусы. Торговые ордера CarrierTradeOrder и состояние рынка Market/FCMaterials не являются взаимозаменяемыми. У v38 `CarrierNameChanged` в заголовке, в типе K `CarrierNameChange`; хранить сырой дискриминатор, следовать живому примеру по версии.

**Покрытие.** R2.2 содержит описания механик и синтетическую проверку некоторых расширений; полный живой цикл персонального и эскадрильного носителя не сверялся. Сценарии S71–S76.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `CarrierJump` | F §11.1 · K | Docked, OnFoot, StationName, StationType, MarketID, StationFaction, StationFaction.Name, StationGovernment, StationServices, StationEconomy, StationEconomies, StationEconomies.Name, StationEconomies.Proportion, Conflicts, Conflicts.WarType, Conflicts.Status, Conflicts.Faction1, Conflicts.Faction2, Powers, PowerplayState, PowerplayStateControlProgress, PowerplayStateReinforcement, PowerplayStateUndermining, PowerplayConflictProgress, Taxi, Multicrew, StarSystem, SystemAddress, StarPos, SystemAllegiance, SystemEconomy, SystemSecondEconomy, SystemGovernment, SystemSecurity, Population, Body, BodyID, BodyType, ControllingPower, Factions, Factions.Name, Factions.FactionState, Factions.Government, Factions.Influence, Factions.Allegiance, Factions.Happiness, Factions.MyReputation, Factions.PendingStates, Factions.PendingStates.State, Factions.PendingStates.Trend, Factions.RecoveringStates, Factions.RecoveringStates.State, Factions.RecoveringStates.Trend, Factions.ActiveStates, Factions.ActiveStates.State, SystemFaction, SystemFaction.Name, SystemFaction.FactionState |
| `CarrierBuy` | F §11.2 · K | CarrierID, CarrierType, BoughtAtMarket, Location, SystemAddress, Price, Variant, Callsign · варианты/поля из руководства: BoughtAtmarket |
| `CarrierStats` | F §11.3 · K | PackTheme, PackTier, CarrierID, CarrierType, Callsign, Name, DockingAccess, AllowNotorious, FuelLevel, JumpRangeCurr, JumpRangeMax, PendingDecommission, SpaceUsage, SpaceUsage.TotalCapacity, SpaceUsage.Crew, SpaceUsage.Cargo, SpaceUsage.CargoSpaceReserved, SpaceUsage.ShipPacks, SpaceUsage.ModulePacks, SpaceUsage.FreeSpace, Finance, Finance.CarrierBalance, Finance.ReserveBalance, Finance.AvailableBalance, Finance.ReservePercent, Finance.TaxRate_rearm, Finance.TaxRate_refuel, Finance.TaxRate_repair, Finance.TaxRate_pioneersupplies, Finance.TaxRate_shipyard, Finance.TaxRate_outfitting, Crew, Crew.CrewRole, Crew.Activated, Crew.Enabled, Crew.CrewName, ShipPacks, ModulePacks, Finance.TaxRate |
| `CarrierJumpRequest` | F §11.4 · K | CarrierID, CarrierType, SystemName, Body, SystemAddress, BodyID, DepartureTime · варианты/поля из руководства: SystemID |
| `CarrierDecommission` | F §11.5 | CarrierID, ScrapRefund, ScrapTime, Scraptime |
| `CarrierCancelDecommission` | F §11.6 | CarrierID |
| `CarrierBankTransfer` | F §11.7 · K | CarrierID, CarrierType, Deposit, Withdraw, PlayerBalance, CarrierBalance |
| `CarrierDepositFuel` | F §11.8 · K | CarrierID, Amount, Total |
| `CarrierCrewServices` | F §11.9 · K | CarrierID, CarrierType, CrewRole, Operation, CrewName |
| `CarrierFinance` | F §11.10 · K | CarrierID, CarrierType, TaxRate, CarrierBalance, ReserveBalance, AvailableBalance, ReservePercent, TaxRate_rearm, TaxRate_refuel, TaxRate_repair, TaxRate_pioneersupplies, TaxRate_shipyard, TaxRate_outfitting |
| `CarrierShipPack` | F §11.11 · K | CarrierID, CarrierType, PackTheme, PackTier, Operation, Cost, Refund |
| `CarrierModulePack` | F §11.12 · K | CarrierID, CarrierType, PackTheme, PackTier, Operation, Cost, Refund |
| `CarrierTradeOrder` | F §11.13 · K | CarrierID, CarrierType, BlackMarket, Commodity, CancelTrade, PurchaseOrder, SaleOrder, Price |
| `CarrierDockingPermission` | F §11.14 · K | CarrierID, CarrierType, DockingAccess, AllowNotorious |
| `CarrierNameChanged` | F §11.15 | CarrierID, Callsign, Name |
| `CarrierJumpCancelled` | F §11.16 · K | CarrierID, CarrierType |
| `CarrierLocation` | K | CarrierID, CarrierType, StarSystem, SystemAddress, BodyID |
| `CarrierNameChange` | K | CarrierID, CarrierType, Name, Callsign |

## 11. Odyssey и экзобиология (§12)

`Embark/Disembark/DropShipDeploy` и Status определяют роль и область (свой корабль/SRV/такси/мультиэкипаж, на поверхности/станции). `ShipLocker/Backpack` — раздельные снимки наборов Items, Components, Consumables, Data, элемент `Name,OwnerID,Count,MissionID` по версии. `BackpackChange.Added/Removed` — изменения; `CollectItems/DropItems` могут описывать те же действия. `TransferMicroResources.Transfers(LockerOldCount,LockerNewCount,Count,Direction)` — перенос, не добыча. У старых данных учесть `BackpackMaterials` и sentinel MissionID. В модулях костюма различать SuitID, SuitModuleID, LoadoutID и слот. `UpgradeSuit/UpgradeWeapon.Resources` — фактические затраты.

`ScanOrganic.ScanType` — Log, Sample, Analyse по Frontier. Группировать по SystemAddress, Body (ID), Genus/Species/Variant; подтверждать завершённый набор по Analyse. `WasLogged` не считать положительным начислением или доказательством первой высадки. `SellOrganicData.BioData(Value,Bonus,Genus,Species,Variant)` — подтверждённая выплата, может не иметь тела и системы. `SellOrganicData`/анализ — разные этапы. Координаты ближайшего свежего Status при ScanOrganic — приблизительная привязка к точке игрока, отсутствуют в самом ScanOrganic. Геометрия доступна только на одном теле с радиусом; минимальная дистанция для вида и номинальная цена требуют справочника. Биосигналы FSS/DSS могут сообщать число/род, а не точный вид или положение колонии.

**Покрытие.** R2.2 описывает значимое событие завершения анализа; #90 отмечает, что полный живой цикл экзобиологии не проверен. EDMC раздельно читает ground containers и отмечает Analyse. Сценарии S54–S62.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `Backpack` | F §12.1 · K | Name, OwnerID, Count, MissionID, Items, Components, Consumables, Data |
| `BackpackChange` | F §12.2 · K | Name, OwnerID, Count, Type, MissionID, Added, Removed |
| `BackpackMaterials` | F §12.3 | Items, Components, Consumables, Data; в массивах Name, OwnerID, Count, MissionID |
| `BookDropship` | F §12.4 · K | Retreat, Cost, DestinationSystem, DestinationLocation |
| `BookTaxi` | F §12.5 · K | Cost, DestinationSystem, DestinationLocation, Retreat |
| `BuyMicroResources` | F §12.6 · K | Name, Category, Count, Price, MarketID, TotalCount, MicroResources |
| `BuySuit` | F §12.7 · K | Name, Price, SuitID, SuitMods |
| `BuyWeapon` | F §12.8 · K | Name, Class, WeaponMods, Price, SuitModuleID |
| `CancelDropship` | F §12.9 · K | Refund |
| `CancelTaxi` | F §12.10 · K | Refund |
| `CollectItems` | F §12.11 · K | Name, Type, OwnerID, Count, Stolen |
| `CreateSuitLoadout` | F §12.12 · K | SuitID, SuitName, SuitMods, LoadoutID, LoadoutName, Modules, Modules.SlotName, Modules.SuitModuleID, Modules.ModuleName, Modules.Class, Modules.WeaponMods |
| `DeleteSuitLoadout` | F §12.13 · K | SuitID, SuitName, LoadoutID, LoadoutName |
| `Disembark` | F §12.14 · K | SRV, Taxi, Multicrew, ID, StarSystem, SystemAddress, Body, BodyID, OnStation, OnPlanet, StationName, StationType, MarketID |
| `DropItems` | F §12.15 · K | Name, Type, OwnerID, Count · варианты/поля из руководства: MissionID |
| `DropShipDeploy` | F §12.16 · K | StarSystem, SystemAddress, Body, BodyID, OnStation, OnPlanet |
| `Embark` | F §12.17 · K | SRV, Taxi, Multicrew, ID, Crew, Crew.Name, Crew.Role, StarSystem, SystemAddress, Body, BodyID, OnStation, OnPlanet, StationName, StationType, MarketID |
| `FCMaterials` | F §12.18 · K | MarketID, CarrierName, CarrierID, Items, Items.id, Items.Name, Items.Price, Items.Stock, Items.Demand |
| `LoadoutEquipModule` | F §12.19 · K | LoadoutName, SuitID, SuitName, LoadoutID, SlotName, ModuleName, Class, WeaponMods, SuitModuleID |
| `LoadoutRemoveModule` | F §12.20 | SuitID, SuitName, SlotName, LoadoutID, LoadoutName, ModuleName, SuitModuleID, Class, WeaponMods |
| `RenameSuitLoadout` | F §12.21 · K | SuitID, SuitName, LoadoutID, LoadoutName |
| `ScanOrganic` | F §12.22 · K | ScanType, Genus, Species, Variant, WasLogged, SystemAddress, Body |
| `SellMicroResources` | F §12.23 · K | TotalCount, MicroResources, Price, MarketID · варианты/поля из руководства: Name, Count |
| `SellOrganicData` | F §12.24 · K | MarketID, BioData, BioData.Genus, BioData.Species, BioData.Variant, BioData.Value, BioData.Bonus |
| `SellSuit` | F §12.25 · K | Name, Price, SuitID, SuitMods |
| `SellWeapon` | F §12.26 · K | Name, Class, WeaponMods, Price, SuitModuleID |
| `ShipLocker` | F §12.27 · K | Name, OwnerID, Count, MissionID, Items, Components, Consumables, Data |
| `SwitchSuitLoadout` | F §12.28 · K | SuitID, SuitName, SuitMods, LoadoutID, LoadoutName, Modules, Modules.SlotName, Modules.SuitModuleID, Modules.ModuleName, Modules.Class, Modules.WeaponMods |
| `TransferMicroResources` | F §12.29 · K | Transfers, Transfers.Name, Transfers.Category, Transfers.LockerOldCount, Transfers.LockerNewCount, Transfers.Count, Transfers.Direction |
| `TradeMicroResources` | F §12.30 · K | Offered, TotalCount, Received, Count, Category, MarketID · варианты/поля из руководства: Name |
| `UpgradeSuit` | F §12.31 · K | Name, SuitID, Class, Cost, Resources, Resources.Name, Resources.Count |
| `UpgradeWeapon` | F §12.32 · K | Name, Class, SuitModuleID, Cost, Resources, Resources.Name, Resources.Count |
| `UseConsumable` | F §12.33 · K | Name, Type |
| `SuitLoadout` | K | SuitID, SuitName, SuitMods, LoadoutID, LoadoutName, Modules, Modules.SlotName, Modules.SuitModuleID, Modules.ModuleName, Modules.Class, Modules.WeaponMods |

## 12. Прочие события, синтез, экипаж и транспорт (§13)

`Synthesis(Name,Materials)` фиксирует выполненный синтез, `JetConeBoost.BoostValue` — фактически полученный boost. Сопоставлять расход и дельты материала, исключая дубли по снимку; не изобретать рецепты. `ModuleInfo` и `AfmuRepairs/RebootRepair/RepairDrone` дают фрагменты состояния, не полный непрерывный health. `LaunchSRV/DockSRV`, `LaunchFighter/DockFighter`, `VehicleSwitch`, Status выделяют активный транспорт; `ApproachSettlement` даёт точку известного поселения.

`CommitCrime/CrimeVictim`, `ReceiveText/SendText` и `Music` содержат ситуативные сигналы. Чат и имена друзей, членов экипажа, пилотов и жертв могут быть чувствительными: сырые строки остаются локальными, в проекции и экспорте использовать только нужные поля. Машинный токен объявления и музыка не удостоверяют длительность режима. `DatalinkScan/DatalinkVoucher/DataScanned/Scanned` имеют разные стороны и результат; `Scanned.By` — кто сканирует игрока. Дружба, Wing и Crew — отдельные модели; `Telepresence` помогает различить физический экипаж и удалённый. `CrewAssign/Hire/Fire` находятся в §8, `NpcCrewPaidWage/NpcCrewRank` — здесь.

**Покрытие.** В #89/#90 опубликованы наблюдения Music и токена ReceiveText, исходные семантики FSD/fuel/геоконтекста; прочие события требуют точечной сверки. Сценарии S77–S85.

| Событие | Источник | Поля и вложенные пути |
|---|---|---|
| `AfmuRepairs` | F §13.1 · K | Module, Health, FullyRepaired |
| `ApproachSettlement` | F §13.2 · K | MarketID, Name, Latitude, Longitude, SystemAddress, BodyID, BodyName, StationFaction, StationFaction.Name, StationFaction.FactionState, StationGovernment, StationAllegiance, StationServices, StationEconomy, StationEconomies, StationEconomies.Name, StationEconomies.Proportion |
| `ChangeCrewRole` | F §13.3 · K | Role · варианты/поля из руководства: Telepresence |
| `CockpitBreached` | F §13.4 · K | Без выделенных полей |
| `CommitCrime` | F §13.5 · K | Bounty, CrimeType, Faction, Fine, Victim |
| `Continued` | F §13.6 · K | Part |
| `CrewLaunchFighter` | F §13.7 · K | Crew · варианты/поля из руководства: Telepresence |
| `CrewMemberJoins` | F §13.8 · K | Crew, Telepresence |
| `CrewMemberQuits` | F §13.9 · K | Crew, Telepresence |
| `CrewMemberRoleChange` | F §13.10 · K | Crew, Role, Telepresence |
| `CrimeVictim` | F §13.11 · K | Offender, CrimeType, Bounty, Fine |
| `DatalinkScan` | F §13.12 · K | Message |
| `DatalinkVoucher` | F §13.13 · K | PayeeFaction, Reward, VictimFaction |
| `DataScanned` | F §13.14 · K | Type |
| `DockFighter` | F §13.15 · K | ID |
| `DockSRV` | F §13.16 · K | ID, SRVType |
| `EndCrewSession` | F §13.17 · K | OnCrime, Telepresence |
| `FighterRebuilt` | F §13.18 · K | Loadout, ID |
| `FuelScoop` | F §13.19 · K | Scooped, Total |
| `Friends` | F §13.20 · K | Name, Status |
| `JetConeBoost` | F §13.21 · K | BoostValue |
| `JetConeDamage` | F §13.22 · K | Module |
| `JoinACrew` | F §13.23 · K | Captain · варианты/поля из руководства: Telepresence |
| `KickCrewMember` | F §13.24 · K | Crew, OnCrime · варианты/поля из руководства: Telepresence |
| `LaunchDrone` | F §13.25 · K | Type |
| `LaunchFighter` | F §13.26 · K | Loadout, PlayerControlled, ID |
| `LaunchSRV` | F §13.27 · K | Loadout, PlayerControlled, ID, SRVType |
| `ModuleInfo` | F §13.28 · K | Modules, Modules.Slot, Modules.Item, Modules.Power, Modules.Priority |
| `Music` | F §13.29 · K | MusicTrack |
| `NpcCrewPaidWage` | F §13.30 · K | Amount, NpcCrewId, NpcCrewName |
| `NpcCrewRank` | F §13.31 · K | NpcCrewId, NpcCrewName, RankCombat |
| `Promotion` | F §13.32 · K | Combat, CQC, Empire, Explore, Federation, Trade, Soldier, Exobiologist |
| `ProspectedAsteroid` | F §13.33 · K | Materials, Materials.Name, Materials.Proportion, MotherlodeMaterial, Content, Remaining |
| `QuitACrew` | F §13.34 · K | Captain · варианты/поля из руководства: Telepresence |
| `RebootRepair` | F §13.35 · K | Modules |
| `ReceiveText` | F §13.36 · K | Channel, From, Message |
| `RepairDrone` | F §13.37 · K | HullRepaired, CockpitRepaired, CorrosionRepaired |
| `ReservoirReplenished` | F §13.38 · K | FuelMain, FuelReservoir |
| `Resurrect` | F §13.39 · K | Bankrupt, Cost, Option |
| `Scanned` | F §13.40 · K | ScanType |
| `SelfDestruct` | F §13.41 · K | Без выделенных полей |
| `SendText` | F §13.42 · K | Message, To, Sent |
| `Shutdown` | F §13.43 · K | Без выделенных полей |
| `Synthesis` | F §13.44 · K | Materials, Materials.Count, Materials.Name, Materials.Percent, Name |
| `SystemsShutdown` | F §13.45 · K | Без выделенных полей |
| `USSDrop` | F §13.46 · K | USSThreat, USSType |
| `VehicleSwitch` | F §13.47 · K | To |
| `WingAdd` | F §13.48 · K | Name |
| `WingInvite` | F §13.49 · K | Name |
| `WingJoin` | F §13.50 · K | Others |
| `WingLeave` | F §13.51 · K | Без выделенных полей |
| `CargoTransfer` | F §13.52 · K | Transfers, Transfers.Type, Transfers.Count, Transfers.Direction |
| `SupercruiseDestinationDrop` | F §13.53 · K | Type, Threat, MarketID |
| `Resupply` | K | Без выделенных полей |

## 13. Дополнительные JSON-файлы и статус кабины

R2.1 перечисляет десять файлов в опросе и сохраняет их сырьё, если они доступны. R2.2 описывает корреляцию по маркеру, времени и идентичности с осторожной обработкой Status. В таблице ниже наличие в документации сборщика не удостоверяет фактическое получение файла от каждой версии игры или полноту конкретной проекции. `Status` и рыночные файлы заменяются на месте; поздний импорт журнала не восстанавливает пропущенные версии файлов. В EDMC есть ограниченный повтор чтения FCMaterials при рассогласовании времени.

| Файл | Повод и поля | Корреляция, единицы и польза |
|---|---|---|
| `Status.json` | F §14, живой снимок `timestamp, event=Status, Flags, Flags2, Pips[SYS,ENG,WEP], FireGroup, GuiFocus, Fuel.FuelMain/FuelReservoir, Cargo, LegalState, BodyName, Latitude, Longitude, Altitude, Heading, PlanetRadius, Balance, Destination.System/Body/Name, Oxygen, Health, Temperature, SelectedWeapon, Gravity`; K также даёт `SelectedWeapon_Localised`. | Свежесть плюс текущие сессия/область; местоположение по доступным ID. Топливо и груз т, Pips в половинах, координаты/азимут в градусах, высота/радиус м, Balance CR, здоровье/кислород доля, Temperature K и Gravity g на ногах. Название поля в тексте v38 бывает `Firegroup`, в примере и K `FireGroup`. S09–S20, S57, S86, S100. |
| `NavRoute.json` | F §4.18–19/K. `event=NavRoute` и `Route[].StarSystem/StarClass/SystemAddress/StarPos`; очистка сопровождается `NavRouteClear` и пустым маршрутом по версии. | Связывать с маркером, версией и текущей системой; прежний файл после сброса не активен. XYZ в св. г., S09/S14/S40. |
| `Cargo.json` | F §3.1/K. `event=Cargo, Vessel, Count, Inventory[].Name/Count/Stolen/MissionID`. Журнал может содержать только маркер. | Снимок транспорта, тонны; отсутствие Inventory в маркере не равно пустому трюму. S07/S35/S41. |
| `Market.json` | F §8.17/K. `MarketID, StarSystem, StationName, StationType, CarrierDockingAccess` по версии. `Items[].id/Name/Category/BuyPrice/SellPrice/MeanPrice/StockBracket/DemandBracket/Stock/Demand/Consumer/Producer/Rare`; локализованные поля при наличии. `statusFlags` в EDMC встречается у записей CAPI/EDDN, его наличие в локальном Market.json отдельно не подтверждено. | Открытие товарного рынка; совпадение маркера, времени, MarketID; CR за тонну, Stock/Demand в игровых единицах. Пустой/отсутствующий файл и реальный нулевой остаток различны. S33/S36. |
| `Outfitting.json` | F §8.31/K. `MarketID, StarSystem, StationName, Horizons, Items[].id/Name/BuyPrice`. | Открытие оснащения, позиции на эту дату, цены CR. S87. |
| `Shipyard.json` | F §8.46/K. `MarketID, StarSystem, StationName, Horizons, AllowCobraMkIV, PriceList[].id/ShipType/ShipPrice`. | Открытие верфи, привязка к MarketID, цены CR; наличие позиции не снимает требования доступности. S87. |
| `ModulesInfo.json` | F §13.28/K. Маркер `ModuleInfo`; `Modules[].Slot/Item/Power/Priority`. | Открытие списка модулей, Power в MW, Priority числовой приоритет; контекст корабля обязателен. S49/S86. |
| `ShipLocker.json` | F §12.27/K. `Items/Components/Consumables/Data`; элементы `Name,OwnerID,Count,MissionID` по типу/версии. Маркер `ShipLocker`. | Шкафчик и рюкзак — две области, физический источник и профиль важны; не выводить «0» при неполном снимке. S58. |
| `Backpack.json` | F §12.1–3/K. `Items/Components/Consumables/Data`; `Name,OwnerID,Count,MissionID` по типу/версии; `Backpack` и дельты `BackpackChange`, исторический `BackpackMaterials`. | Свежий рюкзак своего контекста; при неверном порядке дельт ждать снимка. S58. |
| `FCMaterials.json` | F §12.18/K/E. `MarketID,CarrierName,CarrierID,Items[].id/Name/Price/Stock/Demand`, локализация имени при наличии. Маркер `FCMaterials`. | Список цен Odyssey-ресурсов носителя; проверить задержку перезаписи, время и идентичность. S62/S76. |

### Маски Status

- `Flags` (F §14), по порядку битов 0–31: Docked, Landed, LandingGearDown, ShieldsUp, Supercruise, FlightAssistOff, HardpointsDeployed, InWing, LightsOn, CargoScoopDeployed, SilentRunning, ScoopingFuel, SRVHandbrake, SRVTurretView, SRVTurretRetracted, SRVDriveAssist, FSDMassLocked, FSDCharging, FSDCooldown, LowFuel, OverHeating, HasLatLong, IsInDanger, BeingInterdicted, InMainShip, InFighter, InSRV, AnalysisMode, NightVision, AltitudeFromAverageRadius, FSDJump, SRVHighBeam. Маску читать без потери старшего бита; LowFuel <25%, OverHeating >100% в документации. Маска не даёт численной температуры.
- `Flags2` (F §14), по порядку 0–19: OnFoot, InTaxi, InMulticrew, OnFootInStation, OnFootOnPlanet, AimDownSight, LowOxygen, LowHealth, Cold, Hot, VeryCold, VeryHot, GlideMode, OnFootInHangar, OnFootSocialSpace, OnFootExterior, BreathableAtmosphere, TelepresenceMulticrew, PhysicalMulticrew, FSDHyperdriveCharging. Биты 20 SCO, 21 SupercruiseAssist, 22 NPCCrewActive подтверждены по назначению патчноутом Trailblazers 2, нумерация 20–21 приведена в Read the Docs, все три маски сверены по EDDI. Переходы в текущей сборке владельца остаются открыты. В старом файле отсутствующий Flags2 означает неизвестность. [Frontier · Trailblazers 2](https://store.steampowered.com/news/posts/?appids=359320&enddate=1746612179), [Read the Docs · Status](https://elite-journal.readthedocs.io/en/latest/Status%20File.html)
- `GuiFocus` (F §14) 0–11: NoFocus, InternalPanel, ExternalPanel, CommsPanel, RolePanel, StationServices, GalaxyMap, SystemMap, Orrery, FSS, SAA, Codex. `LegalState`: Clean, IllegalCargo, Speeding, Wanted, Hostile, PassengerWanted, Warrant. `AltitudeFromAverageRadius` меняет смысл высоты (средний радиус / до поверхности); наземные данные обновляются дискретно.
- Справочные enum и единицы из F §15: звания, классы/обозначения звёзд, светимости, классы планет/атмосфер и вулканизма, газы, типы преступлений/тел, ID инженеров, атрибуты модулей. Неизвестное значение хранить и маркировать. CSV библиотек с кораблями/модулями/товарами — справочники, отдельно от игровых JSON. Network log, CAPI, binds, скриншоты и изображения карты не являются контрактом этих десяти файлов.

## 14. Дополнения Frontier после v32 и современные направления

| Редакция или выпуск | Подтверждённое изменение | Последствие для EDGPT |
|---|---|---|
| v33 · Odyssey 11 | Физический и удалённый экипаж в Status/событиях; SRVType; орбитальный центр масс. | Привязывать транспорт к сеансу и поддерживать частичные орбиты. |
| v34 · Odyssey 12 | BookTaxi.Retreat, CodexEntry.BodyID, BuyMicroResources в форме пакетной покупки, FCMaterials, FSSBodySignals. | Нормализовать старые и новые формы без двойного счёта; раньше отдельный сигнал мог быть неизвестен. |
| v35 · Odyssey 13 | NavRouteClear, Genuses в SAASignalsFound, запись принятых/сданных пеших миссий, DestinationSettlement, исправление PayBounties. | Различать переговоры и принятие; снять устаревший маршрут и сохранять данные ранних версий. |
| v36 · Odyssey 14 | Документированы поля назначения в MissionCompleted, флаг гиперпрыжка в Status, ресурсы UpgradeSuit/Weapon, CarrierJumpRequest.DepartureTime. | Брать подтверждённый переход, проверять наличие полей по снимку. |
| v37 · май 2023 | Восстановлен CarrierJump, изменён момент MissionFailed, StartJump.Taxi, IsThargoid, SupercruiseDestinationDrop, ThargoidWar, Organic Variant, описан ClearImpound, исправлен FactionKillBond. | Не переносить выводы о полноте и моменте записи на старые журналы. |
| Trailblazers 1/2 · март 2025 | Журналирование PowerplayCollect/Deliver/Merits/Rank и CarrierLocation; системный Powerplay вне зависимости от присяги; флаги SCO/SCA/NPC crew, LightsOn при фонаре. | Эти дополнения имеют силу независимо от их пропуска в PDF v38. Расклад Flags2 сверена с EDDI, переходы на сборке владельца открыты. [Frontier](https://store.steampowered.com/news/posts/?appids=359320&enddate=1746612179) |
| 4.1.0.3 · апрель 2025 | Снимок площадки и вклад в строительство. HTML-архив маркирует этот changelog как v38, официальный PDF с тем же номером описывает пассажиров. | Хранить обе ссылки и даты, не отождествлять редакции. [HTML changelog](https://doc.elitedangereuse.fr/), [определения полей](https://doc.elitedangereuse.fr/Colonisation/) |
| Vanguards · август 2025 | Переработка эскадрильи, эскадрильные носители и новые игровые функции. | `CarrierType` и профиль собственного FC полезны уже сейчас; полный контракт эскадрильного банка/ролей отдельно проверяется. [Frontier](https://store.steampowered.com/news/posts/?appids=359320&enddate=1756743562&feed=steam_community_announcements) |
| v38 PDF · Odyssey 26, май 2026 | `Statistics.Passengers`: счётчики по типу пассажира, VIP/bulk и delivered/ejected. | Отдельный отчёт по поездкам с учётом версии. Поля см. в примечании ниже. [Frontier PDF](https://hosting.zaonce.net/community/journal/v38/Journal_Manual_v38.pdf), [Lynx Highliner](https://store.steampowered.com/oldnews/?appgroupname=Elite%3A+Dangerous&appids=359320&enddate=1793516400&feed=steam_community_announcements) |
| Operations · июль 2026, Rhino · сентябрь 2026 | Frontier описывает сценарные операции, Operation Runner и добычу на поверхности, SRV Rhino и горные установки. В просмотренных анонсах не найден полный контракт локальных событий шагов операции, Merc Coins и установки/добычи. | Поддерживать только наблюдаемые транспорт/локацию/переработку с неопределённой связью. Нужны короткие записи текущего Live; кандидаты S98 и S99. [Публикации Frontier в Steam](https://steamcommunity.com/app/359320/announcements/) |
| November Dev Log · 26 ноября 2026 | Law & Disorder анонсирован на 9 декабря. На дату исследования это будущий выпуск. | После публикации сверить доп. поля преступности/новые события; не считать анонс договором формата. [Frontier](https://store.steampowered.com/news/app/359320/view/676264505051710421?l=english) |

`Statistics.Passengers` (§3.14) содержит прежние `Passengers_Missions_Bulk/VIP/Delivered/Ejected` и 76 комбинаций `Passengers_Missions_<тип>_<vip|bulk>_<delivered|ejected>` для Tourist, Refugee, AidWorker, POW, Soldiers, Protestors, Prisoners, FreedomFighters, Politicians, PoliticalPrisoner, SecurityForces, Businessmen, ScienceTeams, Explorers, Celebrities, HeadOfState, Criminal, Medical, Disgruntled. В PDF есть пробелы внутри ряда имён; итоговые JSON-ключи сверить на живом `Statistics`. Тип статистики и имя пассажирской миссии не обязаны быть взаимозаменяемыми.

### Колонизация и поля, подтверждённые открытыми примерами

| Событие или вариант | Поля | Контекст и ограничения |
|---|---|---|
| `ColonisationConstructionDepot` | `MarketID, ConstructionProgress, ConstructionComplete, ConstructionFailed, ResourcesRequired[].Name/Name_Localised/RequiredAmount/ProvidedAmount/Payment` | Снимок депо, HTML-документация описывает обновление раз в 15 с при стыковке. Progress — доля, Payment — предлагаемая оплата за единицу, предметное состояние по MarketID. Внешний вклад уже может быть включён в ProvidedAmount. S88. |
| `ColonisationContribution` | `MarketID, Contributions[].Name/Name_Localised/Amount` | Личный вклад по записи, расход и прогресс сверять отдельно по Cargo/Depot; S88. |
| `ColonisationSystemClaim`, `ColonisationSystemClaimRelease` | `StarSystem, SystemAddress` | Подтверждены открытыми примерами EDDI. Нет поля дедлайна в этих примерах. S89. |
| `ColonisationBeaconDeployed` | В примере EDDI только `timestamp,event` | Контекст системы берётся из актуального наблюдения с явной отметкой основания. S89. |
| `SquadronApplicationApproved`, `SquadronApplicationRejected` | Дискриминаторы обнаружены в парсере EDDI, поля не сверены | Сигналы хранить как известные названия, решения о членстве брать из подтверждённых переходов §10. |
| `CarrierType` в событиях авианосцев | K описывает `FleetCarrier` и `SquadronCarrier`; ID и тип необязательно присутствуют в каждом варианте | Не определять тип из имени или факта нахождения игрока на носителе, S70–S76. |
| `DeliverPowerMicroResources` | `MarketID, TotalCount, MicroResources[].Name/Name_Localised/Category/Count` | K/EDDI. Сдача ресурсов не удостоверяет merits и тип Powerplay задачи, S65. |
| Вложенные современные поля системы и PVE | K: `PowerplayConflictProgress[].Power/ConflictProgress`, `Conflicts[].Faction1/Faction2.Name/Stake/WonDays`, `ThargoidWar.CurrentState/NextStateSuccess/NextStateFailure/SuccessStateReached/WarProgress/RemainingPorts` в применимых событиях; `EstimatedRemainingTime` описано в F для FSDJump и Location | Группировать по системе и времени; отсутствие одного блока не обнуляет предыдущие значения. Фракционные эффекты отдельны от Powerplay. |

Открытые примеры и дополнительные флаги проверены по [EDDI, 6e73a37 — события](https://github.com/EDCD/EDDI/tree/6e73a37d5308cf8e65bd715f4b2edb5e5c0d34ea/Events) и [Status.cs](https://github.com/EDCD/EDDI/blob/6e73a37d5308cf8e65bd715f4b2edb5e5c0d34ea/DataDefinitions/Status.cs). [EDDN schemas](https://github.com/EDCD/EDDN/tree/master/schemas) полезны для совместимости открытых полей, но сетевой контракт специально фильтрует локальные свойства.

## Состояние покрытия Marvin и точка продолжения

| Область | Сбор и raw по текущим документам | Проекция / степень сверки | Следующая проверка данных |
|---|---|---|---|
| Journal, заголовки и неизвестные записи | R2.1 фиксирует строки, позиции, повторы и частичные записи. | R2.2 документирует идентичность, обработку live/archive и воспроизведение. | Выборочно проверить необработанные события новых версий по типам и вложенным ключам. |
| 10 JSON | По R2.1 входят в опрос, прочитанные байты сохраняются. | R2.2 требует доказательной корреляции; наличие схемы не гарантирует проекцию всех полей. | Короткие эпизоды перезаписи/пропажи, смены корабля, станции и профиля; отдельно FCMaterials и Status при активном SCO. |
| Навигация, бой, миссии, ресурсы | Источники описаны в §3–8, живые наблюдения в #89–#91. | R2.2/R2.4 документируют проекции и частичные проверки; текущая сквозная полнота каждого поля неизвестна. | Сверить по нужным полям и версиям, особенно сроки Odyssey, дедупликацию наград и новые стадии. |
| Экзобиология, Powerplay, FC, колонизация | События и открытые примеры доступны; наличие каждого у владельца не сверялось. | По R2.2 задокументированы отдельные расширенные механики и синтетические случаи. | Короткие обезличенные срезы на прилавке Vista, Power Contact, FC, депо и в живом полёте. |
| Squadron/Vanguards, Operations, Rhino | Дополнения по документам и сигналам парсеров. | Нет подтверждённой границы поля → raw → проекция для новых механик. | Сравнить заголовок и набор фактически наблюдаемых типов и контекста в коротком эпизоде по каждой механике. |

Продолжать с проверки реестра покрытий, описанного в R2.2, и небольших целевых примеров, указанных выше. Сохранить для каждого случая версию игры, исходное событие/поле, единицу, состояние raw/проекции, сценарий и критерий приёмки. Затем проставить причины для полей без потребителя. До появления таких доказательств достоверность определяется уровнями F/K/E/M и отдельными открытыми примерами. Сплошной аудит кода, полный архив и живая Windows-проверка в эту итерацию не входили.
