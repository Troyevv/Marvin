from ..projection import field, table
from .common import Campaign, database, difference, identifier, number, tag
from .text import Group, require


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
        table(
            "states",
            "Инфраструктура штатов",
            field("id", "Штат"),
            field("market", "Рынок"),
            field("capacity", "Инфраструктура", "decimal"),
            field("usage", "Загрузка", "decimal"),
            field("spare", "Свободно", "decimal"),
            field("arable_land", "Пахотные земли", "decimal"),
        ),
        table(
            "industry",
            "Предприятия штатов игрока",
            field("id", "Предприятие"),
            field("state", "Штат"),
            field("type", "Отрасль"),
            field("level", "Уровень", "decimal"),
            field("staffing", "Занятость", "decimal", "ед. сейва"),
            field("sales", "Продажи", "decimal", "£"),
            field("inputs", "Сырьё", "decimal", "£"),
            field("wages", "Зарплаты", "decimal", "£"),
            field("profit", "Прибыль после резервов", "decimal", "£"),
            field("reserves", "Резервы", "decimal", "£"),
            field("wage_subsidies", "Субсидии зарплат", "decimal", "£"),
            field("balance_subsidies", "Субсидии баланса", "decimal", "£"),
        ),
        table(
            "goods_flows",
            "Производство и потребление предприятий",
            field("building", "Предприятие"),
            field("state", "Штат"),
            field("flow", "Поток"),
            field("goods", "Код товара"),
            field("amount", "Количество", "decimal", "ед."),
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
        self.states, state = database()
        handlers["states/database/*"] = (
            "country market infrastructure infrastructure_usage arable_land",
            state,
        )
        self.buildings, building = database()
        handlers["building_manager/database/*"] = (
            "building state level levels staffing active dead goods_sales goods_cost "
            "salaries profit_after_reserves cash_reserves wage_subsidies balance_subsidies "
            "input_goods/goods/* output_goods/goods/*",
            building,
        )
        return "player_manager/database/*/country previous_played/*/idtype playthrough_id date", handlers

    def project(self, meta, root):
        require(root.need("date") == self.date)
        players = root.at("player_manager/database")
        if players is None:
            player = identifier(root.at("previous_played//idtype"))
            country = self.countries[player]
            state = self.states[country.need("capital")]
            require(state.need("country") == player)
            market = state.get("market")
        else:
            require(players and len(players) == 1, "missing_fields")
            player = identifier(players[0][1].need("country"))
            country = self.countries[player]
            market = country.get("market")
        code = tag(country.need("definition"))
        self.add("country", code, meta.at("meta_data/name"), player, market)
        if market is not None:
            market = identifier(market)
            owner = self.markets[market].get("owner") if market in self.markets else None
            self.add("market", market, identifier(owner) if owner is not None else None)
        owned = set()
        for key, row in self.states.items():
            if row.get("country") != player:
                continue
            owned.add(key)
            capacity = number(row.get("infrastructure"))
            usage = number(row.get("infrastructure_usage"))
            self.add(
                "states",
                key,
                row.get("market"),
                capacity,
                usage,
                difference(capacity, usage),
                number(row.get("arable_land")),
            )
        for key, row in self.buildings.items():
            state = row.get("state")
            if state not in owned or row.get("dead") == "yes" or row.get("active") == "no":
                continue
            self.add(
                "industry",
                key,
                state,
                row.get("building"),
                number(row.get("levels", row.get("level"))),
                *(
                    number(row.get(k))
                    for k in (
                        "staffing",
                        "goods_sales",
                        "goods_cost",
                        "salaries",
                        "profit_after_reserves",
                        "cash_reserves",
                        "wage_subsidies",
                        "balance_subsidies",
                    )
                ),
            )
            for flow in ("input", "output"):
                for good, amount in row.at(flow + "_goods/goods") or []:
                    self.add("goods_flows", key, state, flow, identifier(good), number(amount))
        budget = country.get("budget") or Group()
        self.add(
            "budget",
            number(budget.get("money")),
            number(budget.get("credit")),
            number(budget.at("balance_trend/current")),
        )
        goods = budget.at("current_price_report/goods")
        for key, price in goods or []:
            self.add("prices", identifier(key), number(price), market, code)
        return self.finish(
            root.get("playthrough_id"),
            "country",
            *zip(self.views["budget"].fields, self.rows["budget"][0]),
            (field("goods", "Товары", "integer"), len(goods) if goods is not None else None),
        )
