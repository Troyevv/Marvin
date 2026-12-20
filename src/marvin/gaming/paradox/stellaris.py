from ..projection import field, table
from .common import Campaign, database, identifier, number
from .text import require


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
    )

    def selections(self, meta):
        self.countries, country = database()
        self.fleets, fleet = database()
        self.systems = {}
        return "galaxy/name player/*/country", {
            "country/*": (
                "name/key owned_planets/* fleets_manager/owned_fleets/*/fleet "
                "modules/standard_economy_module/resources/*",
                country,
            ),
            "galactic_object/*": ("planet name/key", self.system),
            "fleet/*": ("name/key ships/* military_power ship_class", fleet),
        }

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
        for _, planet in planets or []:
            self.add("holdings", identifier(planet), *self.systems.get(planet, (None, None)))
        for _, entry in fleets or []:
            key = identifier(entry.get("fleet")) if entry.get("fleet") is not None else None
            fleet = self.fleets.get(key)
            if fleet is None:
                self.add("fleets", key, None, None, None, None)
                continue
            ships = fleet.get("ships")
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
