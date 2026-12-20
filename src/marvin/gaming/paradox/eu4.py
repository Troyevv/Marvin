from ..projection import field, table
from .common import Campaign, fingerprint, identifier, number, tag
from .text import require


class EuropaIV(Campaign):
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
    )

    def selections(self, meta):
        self.player = tag(meta.need("player"))
        return "", {
            "active_war": ("name original_attacker original_defender history/*/add_attacker", self.war),
            f"countries/{self.player}": (
                "treasury manpower army/id/id army/id/type army/name army/location army/regiment "
                "navy/id/id navy/id/type navy/name navy/location navy/ship",
                self.country,
            ),
        }

    def country(self, key, data):
        require(not self.rows["country"])
        self.add("country", key, number(data.need("treasury")), number(data.need("manpower")))
        for kind, view, unit in (("army", "armies", "regiment"), ("navy", "fleets", "ship")):
            for force in data.many(kind):
                uid = identifier(force.at("id/type")) + ":" + identifier(force.at("id/id"))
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
