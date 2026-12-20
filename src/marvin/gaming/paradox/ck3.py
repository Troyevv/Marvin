from ..projection import field, table
from .common import Campaign, database, identifier
from .text import require


class CrusaderKings(Campaign):
    modes = ("sav-zip",)
    metadata = "meta_data/meta_player_name meta_data/meta_title_name"
    views = (
        table("ruler", "Правитель", field("name", "Имя"), field("title", "Титул"), field("id", "Персонаж")),
        table(
            "characters",
            "Правители и участники войн",
            field("id", "Персонаж"),
            field("name", "Имя"),
            field("birth", "Рождение"),
            field("house", "Дом"),
            field("faith", "Вера"),
        ),
        table(
            "titles",
            "Титулы с владельцами",
            field("id", "Титул"),
            field("key", "Ключ титула"),
            field("holder", "Владелец"),
        ),
        table(
            "wars",
            "Войны",
            field("id", "Война"),
            field("name", "Название"),
            field("start", "Начало"),
            field("attacker", "Нападающий"),
            field("defender", "Защитник"),
            field("type", "Основание"),
        ),
    )

    def selections(self, meta):
        self.people, add = database()
        self.main = set()
        return "played_character/character currently_played_characters/* date", {
            "living/*": ("first_name birth dynasty_house faith", add),
            "landed_titles/landed_titles/*": ("key holder", self.title),
            "wars/active_wars/*": (
                "name start_date casus_belli/attacker casus_belli/defender casus_belli/type",
                self.war,
            ),
        }

    def title(self, key, row):
        holder = row.get("holder")
        if holder and holder != "4294967295":
            self.add("titles", identifier(key), row.get("key"), identifier(holder))
            self.main.add(holder)

    def war(self, key, row):
        attacker, defender = row.at("casus_belli/attacker"), row.at("casus_belli/defender")
        self.add(
            "wars",
            identifier(key),
            row.get("name"),
            row.get("start_date"),
            attacker,
            defender,
            row.at("casus_belli/type"),
        )
        self.main.update((attacker, defender))

    def project(self, meta, root):
        player = identifier(root.at("played_character/character"))
        require(
            player in self.people
            and root.need("date") == self.date
            and root.need("currently_played_characters") == [("", player)],
            "missing_fields",
        )
        self.add("ruler", meta.at("meta_data/meta_player_name"), meta.at("meta_data/meta_title_name"), player)
        self.main.add(player)
        for key, row in self.people.items():
            if key in self.main:
                self.add(
                    "characters",
                    key,
                    row.get("first_name"),
                    row.get("birth"),
                    row.get("dynasty_house"),
                    row.get("faith"),
                )
        if self.main - self.people.keys():
            self.partial("characters", "unresolved_holder_or_participant")
        return self.finish(
            None,
            "ruler",
            (field("player", "Правитель"), self.people[player].get("first_name")),
            (
                field("titles", "Свои титулы", "integer"),
                sum(holder == player for _, _, holder in self.rows["titles"])
                if self.rows["titles"]
                else None,
            ),
            (field("characters", "Персонажи", "integer"), len(self.rows["characters"])),
            (field("wars", "Войны", "integer"), len(self.rows["wars"])),
        )
