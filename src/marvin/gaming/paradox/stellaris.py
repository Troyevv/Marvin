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
        for _, planet in state.need("owned_planets"):
            self.add("holdings", identifier(planet), *self.systems.get(planet, (None, None)))
        for _, entry in state.at("fleets_manager/owned_fleets") or []:
            key = identifier(entry.need("fleet"))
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
        require(resources, "missing_fields")
        for key, amount in resources:
            self.add("resources", key, number(amount))
        return self.finish(
            root.at("galaxy/name"),
            "empire",
            (field("energy", "Энергия", "decimal"), number(resources.get("energy"))),
            (field("minerals", "Минералы", "decimal"), number(resources.get("minerals"))),
            (field("holdings", "Владения", "integer"), len(self.rows["holdings"])),
            (field("fleets", "Флоты и базы", "integer"), len(self.rows["fleets"])),
        )
