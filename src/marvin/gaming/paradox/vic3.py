from ..projection import field, table
from .common import Campaign, database, identifier, number, tag
from .text import require


class Victoria(Campaign):
    modes = ("sav-text",)
    metadata = "meta_data/name"
    views = (
        table(
            "country",
            "Страна",
            field("tag", "Страна"),
            field("name", "Название"),
            field("id", "Идентификатор"),
            field("market", "Рынок"),
        ),
        table("market", "Выбранный рынок", field("id", "Рынок"), field("owner", "Владелец")),
        table(
            "prices",
            "Цены из отчёта страны",
            field("goods", "Код товара"),
            field("price", "Цена", "decimal", "£/ед."),
            field("market", "Рынок"),
            field("country", "Страна"),
        ),
        table(
            "budget",
            "Бюджет",
            field("money", "Казна", "decimal", "£"),
            field("credit", "Кредитный лимит", "decimal", "£"),
            field("balance", "Баланс", "decimal", "£/нед."),
        ),
    )

    def selections(self, meta):
        self.countries, country = database()
        self.markets, market = database()
        handlers = {
            "country_manager/database/*": (
                "definition capital market budget/money budget/credit "
                "budget/balance_trend/current budget/current_price_report/goods/*",
                country,
            ),
            "market_manager/database/*": ("owner", market),
        }
        if self.version == "1.1.2":
            self.states, state = database()
            handlers["states/database/*"] = ("country market", state)
        return "player_manager/database/*/country previous_played/*/idtype playthrough_id date", handlers

    def project(self, meta, root):
        require(root.need("date") == self.date)
        if self.version == "1.1.2":
            player = identifier(root.at("previous_played//idtype"))
            country = self.countries[player]
            state = self.states[country.need("capital")]
            require(state.need("country") == player)
            market = identifier(state.need("market"))
        else:
            players = root.at("player_manager/database")
            require(players and len(players) == 1, "missing_fields")
            player = identifier(players[0][1].need("country"))
            country = self.countries[player]
            market = identifier(country.need("market"))
        code = tag(country.need("definition"))
        self.add("country", code, meta.at("meta_data/name"), player, market)
        self.add("market", market, identifier(self.markets[market].need("owner")))
        budget = country.need("budget")
        self.add(
            "budget",
            number(budget.need("money")),
            number(budget.get("credit")),
            number(budget.at("balance_trend/current")),
        )
        goods = budget.at("current_price_report/goods")
        require(goods, "missing_fields")
        for key, price in goods:
            self.add("prices", identifier(key), number(price), market, code)
        return self.finish(
            root.get("playthrough_id"),
            "country",
            *zip(self.views["budget"].fields, self.rows["budget"][0]),
            (field("goods", "Товары", "integer"), len(goods)),
        )
