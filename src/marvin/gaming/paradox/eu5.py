from ..projection import field, table
from .common import Campaign, difference, identifier, number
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
        table(
            "economy",
            "Финансы и развитие страны",
            field("income", "Доход", "decimal", "дукаты"),
            field("expense", "Расход", "decimal", "дукаты"),
            field("balance", "Доход минус расход", "decimal", "дукаты"),
            field("creditworthiness", "Кредитоспособность", "decimal"),
            field("loan_capacity", "Лимит займов", "decimal", "дукаты"),
            field("prestige", "Престиж", "decimal"),
            field("war_exhaustion", "Усталость от войны", "decimal"),
            field("army_tradition", "Военные традиции", "decimal"),
            field("research_progress", "Прогресс исследования", "decimal"),
        ),
        table(
            "maintenance",
            "Содержание за прошлый месяц",
            field("category", "Статья"),
            field("amount", "Расход", "decimal", "дукаты"),
        ),
        table(
            "taxes",
            "Контроль и налоговая база",
            field("location", "Локация"),
            field("control", "Контроль", "decimal", "доля"),
            field("access", "Доступ к рынку", "decimal", "доля"),
            field("tax", "Налог", "decimal", "дукаты"),
            field("potential", "Возможный налог", "decimal", "дукаты"),
            field("gap", "Разница", "decimal", "дукаты"),
        ),
        table(
            "supplies",
            "Снабжение войск",
            field("unit", "Соединение"),
            field("location", "Локация"),
            field("supply", "Поступление продовольствия", "decimal"),
            field("consumption", "Потребление", "decimal"),
            field("storage", "Хранилище", "decimal"),
            field("attrition", "Истощение", "decimal"),
        ),
    )

    def selections(self, meta):
        # The player record follows the databases. Retain compact tuples
        # only, not the full population graph or a JSON representation.
        self.countries = {}
        self.groups = {}
        self.locations = {}
        self.units = {}
        return "played_country/country countries/tags/*", {
            "countries/database/*": (
                "definition currency_data/gold currency_data/stability currency_data/prestige "
                "currency_data/war_exhaustion currency_data/army_tradition economy/income economy/expense "
                "economy/creditworthiness economy/loan_capacity current_research/progress last_month_maintenance/*",
                self.country,
            ),
            "unit_manager/database/*": (
                "country location food_supply food_consumption food_storage attrition",
                self.unit,
            ),
            "population/database/*": ("type size", self.population),
            "locations/locations/*": (
                "owner market rank raw_material development population/pops/* control market_access tax possible_tax",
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
            row,
        )

    @database_record
    def unit(self, key, row):
        require(key not in self.units and len(self.units) < 30000, "resource_limit")
        self.units[key] = row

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
            row.get("control"),
            row.get("market_access"),
            row.get("tax"),
            row.get("possible_tax"),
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
        for key, (definition, gold, stability, row) in self.countries.items():
            self.add("countries", key, tags.get(key), definition)
            if key == player:
                require(tags.get(key), "missing_fields")
                self.add("country", tags[key], key, number(gold), number(stability))
                income = number(row.at("economy/income"))
                expense = number(row.at("economy/expense"))
                self.add(
                    "economy",
                    income,
                    expense,
                    difference(income, expense),
                    *(
                        number(row.at(k))
                        for k in (
                            "economy/creditworthiness",
                            "economy/loan_capacity",
                            "currency_data/prestige",
                            "currency_data/war_exhaustion",
                            "currency_data/army_tradition",
                            "current_research/progress",
                        )
                    ),
                )
                for category, cost in row.get("last_month_maintenance") or []:
                    self.add("maintenance", category, number(cost))
        require(self.rows["country"], "missing_fields")
        for key, row in self.units.items():
            if row.get("country") == player:
                self.add(
                    "supplies",
                    key,
                    row.get("location"),
                    *(
                        number(row.get(k))
                        for k in ("food_supply", "food_consumption", "food_storage", "attrition")
                    ),
                )
        for key, (
            owner,
            market,
            rank,
            goods,
            dev,
            groups,
            control,
            access,
            tax,
            potential,
        ) in self.locations.items():
            if owner == player:
                self.add("locations", key, owner, market, rank, goods, number(dev))
                self.add(
                    "taxes",
                    key,
                    number(control),
                    number(access),
                    number(tax),
                    number(potential),
                    difference(potential, tax),
                )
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
