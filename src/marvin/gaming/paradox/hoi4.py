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
        table(
            "reinforcements",
            "Запросы на пополнение",
            field("division", "Дивизия"),
            field("equipment", "Снаряжение"),
            field("need", "Заявлено", "decimal", "ед."),
            field("date", "Дата заявки"),
        ),
        table(
            "equipment",
            "Оснащение дивизий",
            field("division", "Дивизия"),
            field("variant", "Вариант"),
            field("amount", "Количество", "decimal", "ед."),
        ),
        table(
            "production",
            "Военное производство",
            field("line", "Линия"),
            field("variant", "Вариант"),
            field("active", "Заводы в работе", "decimal"),
            field("requested", "Запрошено заводов", "decimal"),
            field("priority", "Приоритет", "decimal"),
            field("speed", "Темп", "decimal"),
            field("cost", "Стоимость", "decimal"),
        ),
        table(
            "construction",
            "Строительство",
            field("type", "Объект"),
            field("location", "Регион"),
            field("active", "Занято фабрик", "decimal"),
            field("produced", "Выполнено", "decimal"),
            field("cost", "Стоимость", "decimal"),
        ),
        table(
            "reserves",
            "Топливо и управление",
            field("fuel", "Топливо", "decimal"),
            field("capacity", "Ёмкость", "decimal"),
            field("gain", "Приход", "decimal"),
            field("cost", "Расход", "decimal"),
            field("command_power", "Командный ресурс", "decimal"),
            field("research_slots", "Ячейки исследований", "integer"),
        ),
        table("focuses", "Завершённые фокусы", field("focus", "Фокус")),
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
        # Select expensive details only for the player, while still reading
        # bilateral war records that may be stored on either side.
        details = (
            "fuel_status/fuel fuel_status/max_fuel fuel_status/fuel_gain fuel_status/fuel_cost "
            "command_power research_slot focus/completed units/division/requests/reinforcement/request/need/* "
            "units/division/requests/reinforcement/request/date units/division/equipment/equipment/id/id "
            "units/division/equipment/equipment/id/type units/division/equipment/equipment/amount"
        )
        lines = " ".join(
            "production/military_lines/" + k
            for k in (
                "id/id",
                "id/type",
                "equipment_variant_index/id",
                "equipment_variant_index/type",
                "active_factories",
                "requested_factories",
                "priority",
                "speed",
                "cost",
            )
        )
        buildings = " ".join(
            "production/general_lines/building/" + k
            for k in ("building/template", "building/location", "active_factories", "produced", "cost")
        )
        return "", {
            "countries/*": (" ".join(fields), self.country),
            "countries/" + self.player: (" ".join([*fields, details, lines, buildings]), self.country),
        }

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
        self.add(
            "reserves",
            *(number(row.at("fuel_status/" + k)) for k in ("fuel", "max_fuel", "fuel_gain", "fuel_cost")),
            number(row.get("command_power")),
            count(row.get("research_slot")),
        )
        for k, focus in row.get("focus") or []:
            self.add("focuses", focus)
        for k, line in row.get("production") or []:
            if k == "military_lines":
                self.add(
                    "production",
                    unit_id(line.get("id")),
                    unit_id(line.get("equipment_variant_index")),
                    *(
                        number(line.get(name))
                        for name in ("active_factories", "requested_factories", "priority", "speed", "cost")
                    ),
                )
            elif k == "general_lines":
                for building in line.many("building"):
                    self.add(
                        "construction",
                        building.at("building/template"),
                        building.at("building/location"),
                        *(number(building.get(name)) for name in ("active_factories", "produced", "cost")),
                    )
        self.units = row.get("units")
        if self.units is None:
            self.partial("divisions", "units_missing")
            return
        for unit in self.units.many("division"):
            ids = unit.many("id")
            require(all(item == ids[0] for item in ids), "missing_fields")
            uid = unit_id(ids[0]) if ids else None
            for _, request in unit.at("requests/reinforcement") or []:
                for kind, need in request.get("need") or []:
                    self.add("reinforcements", uid, kind, number(need), request.get("date"))
            for _, item in unit.get("equipment") or []:
                self.add("equipment", uid, unit_id(item.get("id")), number(item.get("amount")))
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
