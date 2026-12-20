from ..projection import field, table
from .common import Campaign, database, difference, identifier, number
from .text import Group, require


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
        table(
            "treasury",
            "Средства правителя",
            field("gold", "Золото", "decimal", "золото"),
            field("income", "Доход", "decimal", "золото/мес."),
            field("expenses", "Расходы", "decimal", "золото/мес."),
            field("balance", "Доход минус расходы", "decimal", "золото/мес."),
            field("prestige", "Престиж", "decimal"),
            field("piety", "Благочестие", "decimal"),
        ),
        table(
            "realm",
            "Военная сила и управление",
            field("strength", "Текущая сила", "decimal"),
            field("total_strength", "Сила", "decimal"),
            field("without_hires", "Сила без наёмников", "decimal"),
            field("levy", "Ополчение", "decimal"),
            field("domain_limit", "Лимит домена", "decimal"),
            field("vassals", "Вассалы в лимите", "decimal"),
            field("vassal_limit", "Лимит вассалов", "decimal"),
            field("legitimacy", "Легитимность", "decimal"),
        ),
        table("laws", "Действующие законы", field("law", "Закон")),
        table(
            "succession",
            "Очередь наследования правителя",
            field("position", "Позиция", "integer"),
            field("id", "Персонаж"),
            field("name", "Имя"),
            field("house", "Дом"),
            field("birth", "Рождение"),
            field("result", "Тип наследования правителя"),
        ),
    )

    def selections(self, meta):
        self.people, add = database()
        self.main = set()
        return "played_character/character currently_played_characters/* date", {
            "living/*": (
                "first_name birth dynasty_house faith alive_data/gold/value alive_data/income "
                "alive_data/prestige/currency alive_data/piety/currency landed_data/gold_expenses "
                "landed_data/laws/* landed_data/current_strength landed_data/strength landed_data/strength_without_hires "
                "landed_data/levy landed_data/domain_limit landed_data/vassals_towards_limit "
                "landed_data/vassal_limit landed_data/succession/* landed_data/succession_result_type "
                "playable_data/legitimacy",
                add,
            ),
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
        ruler = self.people[player]
        gold = ruler.at("alive_data/gold")
        income = number(ruler.at("alive_data/income"))
        expenses = number(ruler.at("landed_data/gold_expenses"))
        self.add(
            "treasury",
            number(gold.get("value") if isinstance(gold, Group) else gold),
            income,
            expenses,
            difference(income, expenses),
            number(ruler.at("alive_data/prestige/currency")),
            number(ruler.at("alive_data/piety/currency")),
        )
        self.add(
            "realm",
            *(
                number(ruler.at("landed_data/" + key))
                for key in (
                    "current_strength",
                    "strength",
                    "strength_without_hires",
                    "levy",
                    "domain_limit",
                    "vassals_towards_limit",
                    "vassal_limit",
                )
            ),
            number(ruler.at("playable_data/legitimacy")),
        )
        for _, law in ruler.at("landed_data/laws") or []:
            self.add("laws", law)
        for pos, (_, person) in enumerate(ruler.at("landed_data/succession") or [], 1):
            heir = self.people.get(identifier(person), {})
            self.add(
                "succession",
                pos,
                person,
                heir.get("first_name"),
                heir.get("dynasty_house"),
                heir.get("birth"),
                ruler.at("landed_data/succession_result_type"),
            )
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
