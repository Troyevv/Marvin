from ..projection import field, table
from .common import Campaign, difference, fingerprint, number, tag, unit_id
from .text import require


INDICATORS = {
    "inflation": ("Инфляция", "%"),
    "corruption": ("Коррупция", "очки"),
    "stability": ("Стабильность", "очки"),
    "prestige": ("Престиж", "очки"),
    "war_exhaustion": ("Усталость от войны", "очки"),
    "sailors": ("Моряки", "чел."),
    "army_tradition": ("Военные традиции", "очки"),
    "navy_tradition": ("Морские традиции", "очки"),
    "technology/adm_tech": ("Административная технология", "уровень"),
    "technology/dip_tech": ("Дипломатическая технология", "уровень"),
    "technology/mil_tech": ("Военная технология", "уровень"),
}


class EuropaIV(Campaign):
    empty_allowed = ("loans", "province_risks")
    modes = ("text", "zip")
    encoding = "cp1252"
    metadata = "player campaign_id savegame_version/first savegame_version/second savegame_version/third savegame_version/forth"
    views = (
        table(
            "country",
            "Страна",
            field("tag", "Страна"),
            field("treasury", "Казна", "decimal", "дукаты"),
            field("manpower", "Рекруты", "decimal", "тыс. чел."),
        ),
        *(
            table(
                key,
                title,
                field("id", "Идентификатор"),
                field("name", "Название"),
                field("location", "Провинция"),
                field("count", label, "integer"),
            )
            for key, title, label in (("armies", "Армии", "Полки"), ("fleets", "Флоты", "Корабли"))
        ),
        table(
            "wars",
            "Активные войны",
            field("id", "Ключ войны"),
            field("name", "Название"),
            field("attacker", "Нападающий"),
            field("defender", "Защитник"),
            field("start", "Объявление"),
        ),
        table(
            "budget",
            "Прошлый месяц",
            field("income", "Доход", "decimal", "дукаты"),
            field("expenses", "Расходы", "decimal", "дукаты"),
            field("balance", "Доход минус расходы", "decimal", "дукаты"),
        ),
        table(
            "loans",
            "Займы",
            field("id", "Заём"),
            field("amount", "Сумма", "decimal", "дукаты"),
            field("interest", "Ставка", "decimal", "%"),
            field("expiry", "Срок"),
            field("expiry_order", "Срок в порядке ГГГГММДД", "integer"),
        ),
        table(
            "indicators",
            "Развитие и военный потенциал",
            field("key", "Показатель"),
            field("label", "Название"),
            field("value", "Значение", "decimal"),
            field("unit", "Единица"),
        ),
        table(
            "provinces",
            "Провинции игрока",
            field("id", "Провинция"),
            field("name", "Название"),
            field("tax", "Базовый налог", "decimal"),
            field("production", "Производство", "decimal"),
            field("manpower", "Базовые рекруты", "decimal"),
        ),
        table(
            "province_risks",
            "Положение в провинциях",
            field("id", "Провинция"),
            field("name", "Название"),
            field("indicator", "Показатель"),
            field("value", "Значение", "decimal"),
        ),
    )

    def selections(self, meta):
        self.player = tag(meta.need("player"))
        return "", {
            "provinces/*": (
                "owner name base_tax base_production base_manpower local_autonomy unrest devastation",
                self.province,
            ),
            "active_war": ("name original_attacker original_defender history/*/add_attacker", self.war),
            f"countries/{self.player}": (
                "treasury manpower army/id/id army/id/type army/name army/location army/regiment "
                "navy/id/id navy/id/type navy/name navy/location navy/ship "
                "ledger/lastmonthincome ledger/lastmonthexpense loan/id/id loan/id/type loan/amount loan/interest loan/expiry_date "
                + " ".join(INDICATORS),
                self.country,
            ),
        }

    def province(self, key, row):
        if row.get("owner") != self.player:
            return
        province = key.removeprefix("-")
        name = row.get("name")
        self.add(
            "provinces",
            province,
            name,
            *(number(row.get(k)) for k in ("base_tax", "base_production", "base_manpower")),
        )
        for kind in ("local_autonomy", "unrest", "devastation"):
            if row.get(kind) is not None:
                self.add("province_risks", province, name, kind, number(row.get(kind)))

    def country(self, key, data):
        require(not self.rows["country"])
        require(data, "missing_fields")
        self.add("country", key, number(data.get("treasury")), number(data.get("manpower")))
        income = number(data.at("ledger/lastmonthincome"))
        expenses = number(data.at("ledger/lastmonthexpense"))
        self.add("budget", income, expenses, difference(income, expenses))
        for loan in data.many("loan"):
            expiry = loan.get("expiry_date")
            order = None
            if expiry:
                parts = expiry.split(".")
                if len(parts) == 3 and all(p.isdigit() and len(p) <= 6 for p in parts):
                    year, month, day = map(int, parts)
                    if 1 <= month <= 12 and 1 <= day <= 31:
                        order = year * 10000 + month * 100 + day
            self.add(
                "loans",
                unit_id(loan.get("id")),
                number(loan.get("amount")),
                number(loan.get("interest")),
                expiry,
                order,
            )
        for path, (label, unit) in INDICATORS.items():
            value = number(data.at(path))
            if value is not None:
                self.add("indicators", path.split("/")[-1], label, value, unit)
        for kind, view, unit in (("army", "armies", "regiment"), ("navy", "fleets", "ship")):
            for force in data.many(kind):
                uid = unit_id(force.get("id"))
                self.add(view, uid, force.get("name"), force.get("location"), len(force.many(unit)))

    def war(self, _, war):
        attacker, defender = war.get("original_attacker"), war.get("original_defender")
        start = next(
            (date for date, event in war.get("history", []) if attacker in event.many("add_attacker")), None
        )
        uid = fingerprint(attacker, defender, start) if attacker and defender and start else None
        self.add("wars", uid, war.get("name"), attacker, defender, start)

    def project(self, meta, root):
        require(self.rows["country"], "missing_fields")
        for view in ("armies", "fleets", "wars"):
            ids = [row[0] for row in self.rows[view]]
            if len(set(ids)) != len(ids):
                self.partial(view, "ambiguous_identity")
        _, money, manpower = self.rows["country"][0]
        return self.finish(
            meta.get("campaign_id"),
            "country",
            (self.views["country"].fields[1], money),
            (self.views["country"].fields[2], manpower),
            (field("armies", "Армии", "integer"), len(self.rows["armies"])),
            (field("fleets", "Флоты", "integer"), len(self.rows["fleets"])),
        )
