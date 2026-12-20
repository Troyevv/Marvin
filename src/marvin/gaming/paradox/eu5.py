from ..projection import field, table
from .common import Campaign, identifier, number
from .text import Group, require


def database_record(consume):
    # A vacated database slot is written as id=none. Keep references to
    # unavailable rows distinguishable from entities with missing fields.
    def read(self, key, row):
        identifier(key)
        if row != "none":
            require(isinstance(row, Group), "missing_fields")
            consume(self, key, row)

    return read


class EuropaV(Campaign):
    modes = ("sav-text",)
    metadata = "metadata/playthrough_id"
    views = (
        table(
            "country",
            "Страна игрока",
            field("tag", "Страна"),
            field("id", "Идентификатор"),
            field("gold", "Казна", "decimal", "дукаты"),
            field("stability", "Стабильность", "decimal"),
        ),
        table(
            "countries",
            "Страны",
            field("id", "Страна"),
            field("tag", "Тег"),
            field("definition", "Определение"),
        ),
        table(
            "locations",
            "Локации игрока",
            field("id", "Локация"),
            field("owner", "Владелец"),
            field("market", "Рынок"),
            field("rank", "Ранг"),
            field("goods", "Сырьё"),
            field("development", "Развитие", "decimal"),
        ),
        table(
            "population",
            "Население локаций игрока",
            field("id", "Группа"),
            field("location", "Локация"),
            field("type", "Сословие"),
            field("size", "Население", "decimal", "тыс. чел."),
        ),
        table(
            "markets",
            "Рынки",
            field("id", "Рынок"),
            field("center", "Центр"),
            field("food", "Продовольствие", "decimal"),
            field("capacity", "Ёмкость", "decimal"),
            field("population", "Население", "decimal", "тыс. чел."),
        ),
        table(
            "wars",
            "Войны",
            field("id", "Война"),
            field("name", "Ключ названия"),
            field("attacker", "Нападающий"),
            field("defender", "Защитник"),
            field("start", "Начало"),
        ),
        table(
            "world",
            "Охват мира",
            field("countries", "Страны", "integer"),
            field("locations", "Локации", "integer"),
            field("groups", "Группы населения", "integer"),
        ),
    )

    def selections(self, meta):
        # The player record follows the databases. Retain compact tuples
        # only, not the full population graph or a JSON representation.
        self.countries = {}
        self.groups = {}
        self.locations = {}
        return "played_country/country countries/tags/*", {
            "countries/database/*": ("definition currency_data/gold currency_data/stability", self.country),
            "population/database/*": ("type size", self.population),
            "locations/locations/*": (
                "owner market rank raw_material development population/pops/*",
                self.location,
            ),
            "market_manager/database/*": ("center food capacity population", self.market),
            "war_manager/database/*": (
                "original_attacker original_defenders/* war_name/name start_date",
                self.war,
            ),
        }

    @database_record
    def country(self, key, row):
        require(key not in self.countries and len(self.countries) < 30000)
        self.countries[key] = (
            row.get("definition"),
            row.at("currency_data/gold"),
            row.at("currency_data/stability"),
        )

    @database_record
    def population(self, key, row):
        require(key not in self.groups and len(self.groups) < 250000, "resource_limit")
        self.groups[key] = row.get("type"), row.get("size")

    @database_record
    def location(self, key, row):
        require(key not in self.locations and len(self.locations) < 60000, "resource_limit")
        self.locations[key] = (
            row.get("owner"),
            row.get("market"),
            row.get("rank"),
            row.get("raw_material"),
            row.get("development"),
            tuple(p for _, p in row.at("population/pops") or []),
        )

    @database_record
    def market(self, key, row):
        self.add(
            "markets",
            key,
            row.get("center"),
            number(row.get("food")),
            number(row.get("capacity")),
            number(row.get("population")),
        )

    @database_record
    def war(self, key, row):
        for _, defender in row.get("original_defenders") or [(None, None)]:
            self.add(
                "wars",
                key,
                row.at("war_name/name"),
                row.get("original_attacker"),
                defender,
                row.get("start_date"),
            )

    def project(self, meta, root):
        player = identifier(root.at("played_country/country"))
        names = root.at("countries/tags") or Group()
        tags = dict(names)
        require(len(tags) == len(names))
        for key, (definition, gold, stability) in self.countries.items():
            self.add("countries", key, tags.get(key), definition)
            if key == player:
                require(tags.get(key), "missing_fields")
                self.add("country", tags[key], key, number(gold), number(stability))
        require(self.rows["country"], "missing_fields")
        for key, (owner, market, rank, goods, dev, groups) in self.locations.items():
            if owner == player:
                self.add("locations", key, owner, market, rank, goods, number(dev))
                for group in groups:
                    kind, size = self.groups.get(group, (None, None))
                    self.add("population", identifier(group), key, kind, number(size))
        self.add("world", len(self.countries), len(self.locations) or None, len(self.groups) or None)
        return self.finish(
            meta.at(self.metadata),
            "country",
            (self.views["country"].fields[2], self.rows["country"][0][2]),
            *(
                (field(k, label, "integer"), len(self.rows[k]) if self.rows[k] else None)
                for k, label in (("locations", "Локации"), ("population", "Группы"), ("markets", "Рынки"))
            ),
        )
