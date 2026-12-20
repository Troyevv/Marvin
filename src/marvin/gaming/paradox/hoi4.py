from ..projection import field, table
from .common import Campaign, fingerprint, identifier, number, tag, unit_id
from .text import require


class HeartsOfIron(Campaign):
    modes = ("text",)
    encoding = "cp1252"
    metadata = "player game_unique_id"
    views = (
        table(
            "country",
            "Страна",
            field("tag", "Страна"),
            field("capital", "Столица"),
            field("stability", "Стабильность", "decimal", "доля"),
            field("war_support", "Поддержка войны", "decimal", "доля"),
            field("ships", "Корабли", "integer"),
        ),
        table(
            "divisions",
            "Дивизии",
            field("id", "Дивизия"),
            field("location", "Провинция"),
            field("template", "Шаблон"),
            field("organisation", "Организация", "decimal"),
            field("strength", "Сила", "decimal"),
        ),
        table(
            "wars",
            "Военные отношения",
            field("id", "Ключ пары"),
            field("first", "Первая сторона"),
            field("second", "Вторая сторона"),
            field("start", "Начало"),
            field("first_losses", "Потери первой стороны", "integer", "чел."),
            field("second_losses", "Потери второй стороны", "integer", "чел."),
        ),
    )

    def selections(self, meta):
        self.player = tag(meta.need("player"))
        fields = ["capital", "stability", "war_support", "num_ships"]
        fields.extend(
            "units/division/" + key
            for key in ("id/id", "id/type", "location", "division_template_id/id", "organisation", "strength")
        )
        fields.extend(
            "diplomacy/active_relations/*/war_relation/" + key
            for key in ("first", "second", "start_date", "first_casualties", "second_casualties")
        )
        return "", {"countries/*": (" ".join(fields), self.country)}

    def country(self, key, row):
        for _, relation in row.at("diplomacy/active_relations") or []:
            for war in relation.many("war_relation"):
                a, b, date = war.get("first"), war.get("second"), war.get("start_date")
                if a is not None:
                    tag(a)
                if b is not None:
                    tag(b)
                self.add(
                    "wars",
                    fingerprint(a, b, date) if a and b and date else None,
                    a,
                    b,
                    date,
                    count(war.get("first_casualties")),
                    count(war.get("second_casualties")),
                )
        if key != self.player:
            return
        require(not self.rows["country"])
        require(row, "missing_fields")
        self.add(
            "country",
            key,
            row.get("capital"),
            number(row.get("stability")),
            number(row.get("war_support")),
            count(row.get("num_ships")),
        )
        self.units = row.get("units")
        if self.units is None:
            self.partial("divisions", "units_missing")
            return
        for unit in self.units.many("division"):
            ids = unit.many("id")
            require(all(item == ids[0] for item in ids), "missing_fields")
            uid = unit_id(ids[0]) if ids else None
            self.add(
                "divisions",
                uid,
                unit.get("location"),
                unit.at("division_template_id/id"),
                number(unit.get("organisation")),
                number(unit.get("strength")),
            )

    def project(self, meta, root):
        require(self.rows["country"], "missing_fields")
        return self.finish(
            meta.get("game_unique_id"),
            "country",
            (
                field("divisions", "Дивизии", "integer"),
                len(self.rows["divisions"]) if self.units is not None else None,
            ),
            *zip(self.views["country"].fields[2:], self.rows["country"][0][2:]),
        )


def count(value):
    return int(identifier(value)) if value is not None else None
