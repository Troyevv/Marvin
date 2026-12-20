from collections import defaultdict
from decimal import Decimal

from ..projection import field, table
from .common import Campaign, database, difference, identifier, number
from .text import Group, require

AREAS = ("physics", "society", "engineering")


DURABILITY = (
    "hitpoints",
    "max_hitpoints",
    "armor_hitpoints",
    "max_armor_hitpoints",
    "shield_hitpoints",
    "max_shield_hitpoints",
)


class Stellaris(Campaign):
    modes = ("zip",)
    views = (
        table("empire", "Империя", field("name", "Ключ названия"), field("id", "Империя")),
        table(
            "holdings",
            "Владения и системы",
            field("planet", "Объект"),
            field("system", "Система"),
            field("name", "Ключ названия системы"),
        ),
        table(
            "fleets",
            "Флоты и базы",
            field("id", "Флот"),
            field("type", "Класс"),
            field("name", "Ключ названия"),
            field("ships", "Корабли", "integer"),
            field("power", "Мощь", "decimal"),
        ),
        table(
            "resources",
            "Запасы",
            field("resource", "Ресурс"),
            field("amount", "Количество", "decimal", "ед."),
        ),
        table(
            "budget",
            "Бюджет по ресурсам",
            field("period", "Период"),
            field("resource", "Ресурс"),
            field("income", "Доход", "decimal", "ед./мес."),
            field("expenses", "Расход", "decimal", "ед./мес."),
            field("balance", "Сальдо", "decimal", "ед./мес."),
        ),
        table(
            "budget_items",
            "Статьи бюджета",
            field("period", "Период"),
            field("resource", "Ресурс"),
            field("flow", "Поток"),
            field("category", "Статья"),
            field("amount", "Сумма", "decimal", "ед./мес."),
        ),
        table(
            "colonies",
            "Колонии",
            field("colony", "Колония"),
            field("planet", "Планета"),
            field("name", "Название"),
            field("class", "Тип планеты"),
            field("designation", "Специализация"),
            field("size", "Размер планеты", "decimal"),
            field("stability", "Стабильность", "decimal"),
            field("crime", "Преступность", "decimal"),
            field("free_housing", "Свободное жильё", "decimal"),
            field("free_amenities", "Свободные блага", "decimal"),
            field("pops", "Население", "decimal", "ед. сейва"),
            field("growth", "Прирост за прошлый месяц", "decimal", "ед. сейва"),
        ),
        table(
            "colony_resources",
            "Экономика колоний",
            field("colony", "Колония"),
            field("resource", "Ресурс"),
            field("produces", "Производство", "decimal", "ед./мес."),
            field("upkeep", "Содержание", "decimal", "ед./мес."),
            field("profits", "Сальдо", "decimal", "ед./мес."),
        ),
        table(
            "ship_condition",
            "Состояние кораблей и баз",
            field("fleet", "Флот"),
            field("ship", "Корабль"),
            field("design", "Проект"),
            field("hull", "Корпус", "decimal"),
            field("max_hull", "Предел корпуса", "decimal"),
            field("armor", "Броня", "decimal"),
            field("max_armor", "Предел брони", "decimal"),
            field("shield", "Щиты", "decimal"),
            field("max_shield", "Предел щитов", "decimal"),
            field("hull_loss", "Повреждение корпуса", "decimal"),
        ),
        table(
            "capacity",
            "Мощь и лимиты империи",
            field("military_power", "Военная мощь", "decimal"),
            field("economy_power", "Экономика", "decimal"),
            field("tech_power", "Технологии", "decimal"),
            field("empire_size", "Размер империи", "decimal"),
            field("used_naval_capacity", "Использование вместимости флота", "decimal"),
            field("starbase_capacity_used", "Базы в лимите", "decimal"),
            field("starbase_capacity", "Лимит баз", "decimal"),
        ),
        table(
            "research",
            "Очереди исследований",
            field("area", "Область"),
            field("order", "Очередь", "integer"),
            field("technology", "Технология"),
            field("progress", "Прогресс", "decimal", "очки"),
            field("date", "Дата записи"),
        ),
        table(
            "technologies",
            "Изученные технологии",
            field("technology", "Технология"),
            field("level", "Уровень", "decimal"),
        ),
    )

    def selections(self, meta):
        self.countries, country = database()
        self.fleets, fleet = database()
        self.ships = {}
        self.systems = {}
        self.views["holdings"].view_schema_version = 2
        self.colonies, colony = database()
        self.planets = {}
        technology = " ".join(
            f"tech_status/{area}_queue/*/{key}"
            for area in AREAS
            for key in ("technology", "progress", "date")
        )
        budget = " ".join(
            f"budget/{period}/{flow}/*/*"
            for period in ("current_month", "last_month")
            for flow in ("income", "expenses", "balance")
        )
        return "galaxy/name player/*/country", {
            "country/*": (
                "name/key owned_planets/* fleets_manager/owned_fleets/*/fleet "
                "modules/standard_economy_module/resources/* tech_status/technology tech_status/level "
                f"{technology} {budget} " + " ".join(f.field_id for f in self.views["capacity"].fields),
                country,
            ),
            "colony/*": (
                "stability crime free_housing free_amenities num_pops final_designation "
                "last_month_growth_data/growth_and_size/growth produces/* upkeep/* profits/*",
                colony,
            ),
            "planets/planet/*": ("colony owner name/key planet_class planet_size", self.planet),
            "galactic_object/*": ("planet name/key", self.system),
            "ships/*": ("fleet ship_design_implementation/design " + " ".join(DURABILITY), self.ship),
            "fleet/*": ("name/key ships/* military_power ship_class", fleet),
        }

    def ship(self, key, row):
        if row == "none":
            return
        require(len(self.ships) < 150000, "resource_limit")
        require(key not in self.ships)
        self.ships[identifier(key)] = (
            row.get("fleet"),
            row.at("ship_design_implementation/design"),
            *(row.get(k) for k in DURABILITY),
        )

    def condition(self, fleet, members):
        for _, ship in members or []:
            item = self.ships.get(ship)
            if not item or item[0] != fleet:
                self.partial("ship_condition", "unresolved_ship")
                continue
            _, design, *points = item
            self.add(
                "ship_condition",
                fleet,
                ship,
                design,
                *(number(x) for x in points),
                difference(points[1], points[0]),
            )

    def planet(self, key, row):
        if row == "none":
            return
        colony = row.get("colony")
        if colony is not None and colony != "4294967295":
            # Never guess between duplicate or stale links.
            self.planets[colony] = (identifier(key), row) if colony not in self.planets else None

    def holding(self, key, player):
        # Older layouts reference the planet directly. New saves have two
        # different ID spaces that may overlap even within one system.
        if not self.colonies and not self.planets:
            self.add("holdings", key, *self.systems.get(key, (None, None)))
            return
        link = self.planets.get(key)
        if not link or link[1].get("owner") not in (None, player):
            self.partial("holdings", "unresolved_colony")
            self.add("holdings", None, None, None)
            self.add("colonies", key, *([None] * (len(self.views["colonies"].fields) - 1)))
            return
        planet, body = link
        self.add("holdings", planet, *self.systems.get(planet, (None, None)))
        row = self.colonies.get(key, Group())
        self.add(
            "colonies",
            key,
            planet,
            body.at("name/key"),
            body.get("planet_class"),
            row.get("final_designation"),
            number(body.get("planet_size")),
            *(
                number(row.get(k))
                for k in ("stability", "crime", "free_housing", "free_amenities", "num_pops")
            ),
            number(row.at("last_month_growth_data/growth_and_size/growth")),
        )
        flows = [row.get(k) or Group() for k in ("produces", "upkeep", "profits")]
        for resource in sorted({r for group in flows for r, _ in group}):
            self.add("colony_resources", key, resource, *(number(group.get(resource)) for group in flows))

    def economy(self, state):
        for period in ("last_month", "current_month"):
            totals = defaultdict(dict)
            for flow in ("income", "expenses", "balance"):
                for category, items in state.at("budget/" + period + "/" + flow) or []:
                    for resource, value in items:
                        value = number(value)
                        self.add("budget_items", period, resource, flow, category, value)
                        amounts = totals[resource]
                        amounts[flow] = amounts.get(flow, Decimal(0)) + Decimal(value)
            for resource, amounts in totals.items():
                self.add(
                    "budget",
                    period,
                    resource,
                    *(
                        number(format(amounts[k], "f")) if k in amounts else None
                        for k in ("income", "expenses", "balance")
                    ),
                )

    def development(self, state):
        self.add("capacity", *(number(state.get(f.field_id)) for f in self.views["capacity"].fields))
        tech = state.get("tech_status") or Group()
        for area in AREAS:
            for index, (_, row) in enumerate(tech.get(area + "_queue") or [], 1):
                self.add(
                    "research",
                    area,
                    index,
                    row.get("technology"),
                    number(row.get("progress")),
                    row.get("date"),
                )
        pending = None
        for key, value in tech:
            if key == "technology":
                if pending is not None:
                    self.add("technologies", pending, None)
                pending = value
            elif key == "level" and pending is not None:
                self.add("technologies", pending, number(value))
                pending = None
        if pending is not None:
            self.add("technologies", pending, None)

    def system(self, key, row):
        for planet in row.many("planet"):
            require(planet not in self.systems)
            self.systems[planet] = (identifier(key), row.at("name/key"))

    def project(self, meta, root):
        player = identifier(root.at("player//country"))
        state = self.countries[player]
        self.add("empire", state.at("name/key"), player)
        planets = state.get("owned_planets")
        fleets = state.at("fleets_manager/owned_fleets")
        self.economy(state)
        self.development(state)
        for _, planet in planets or []:
            self.holding(identifier(planet), player)
        for _, entry in fleets or []:
            key = identifier(entry.get("fleet")) if entry.get("fleet") is not None else None
            fleet = self.fleets.get(key)
            if fleet is None:
                self.add("fleets", key, None, None, None, None)
                continue
            ships = fleet.get("ships")
            self.condition(key, ships)
            self.add(
                "fleets",
                key,
                fleet.get("ship_class"),
                fleet.at("name/key"),
                len(ships) if ships is not None else None,
                number(fleet.get("military_power")),
            )
        resources = state.at("modules/standard_economy_module/resources")
        require(planets is not None or fleets is not None or resources, "missing_fields")
        for key, amount in resources or []:
            self.add("resources", key, number(amount))
        return self.finish(
            root.at("galaxy/name"),
            "empire",
            (field("energy", "Энергия", "decimal"), number(resources.get("energy")) if resources else None),
            (
                field("minerals", "Минералы", "decimal"),
                number(resources.get("minerals")) if resources else None,
            ),
            (
                field("holdings", "Владения", "integer"),
                len(self.rows["holdings"]) if planets is not None else None,
            ),
            (
                field("fleets", "Флоты и базы", "integer"),
                len(self.rows["fleets"]) if fleets is not None else None,
            ),
        )
