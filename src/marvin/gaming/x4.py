"""X4 save projection. References are connection IDs, not names or instance codes."""

from collections import defaultdict
from datetime import UTC, datetime

from .projection import Projection, field, table


def amount(value):
    return int(value) if value is not None else None


def credits(key, label):
    return field(key, label, "integer", "кредиты X4")


def descriptors():
    name = field("name", "Название")
    code = field("station_code", "Станция")
    account = field("account_id", "Счёт")
    return [
        table(
            "fleets",
            "Флоты",
            name,
            field("commander_id", "Командир"),
            field("total", "Подчинённые по всей цепочке", "integer"),
            field("direct", "Прямые подчинённые", "integer"),
            field("fleet_id", "Код флота"),
        ),
        table(
            "ships",
            "Корабли",
            name,
            field("ship_code", "Код"),
            field("class", "Класс"),
            field("model", "Модель"),
            field("commander_id", "Командир"),
            code,
        ),
        table("stations", "Станции", name, code, credits("balance", "Баланс"), field("type", "Тип"), account),
        table("finances", "Финансы", field("owner", "Владелец"), account, credits("balance", "Баланс"), code),
        table(
            "cargo",
            "Ресурсы",
            field("ware", "Товар"),
            field("location", "Хранилище"),
            field("amount", "Количество", "integer", "ед."),
            name,
            code,
            field("ship_code", "Корабль"),
        ),
        table(
            "missions",
            "Задания",
            name,
            field("objective", "Цель"),
            field("tracked", "Отслеживается", "boolean"),
        ),
    ]


class Adapter(Projection):
    def __init__(self, profile):
        super().__init__(descriptors())
        self.components = []
        self.assets = {}
        self.links = {}
        self.wallet = None
        self.has_player = False
        self.has_universe = False
        self.build = None
        self.mission = None
        self.objective = None
        self.codes = set()
        self.missions = set()

    def version_label(self, value):
        return f"{value[:-2]}.{value[-2:]} · {self.build}"

    def start(self, path, tag, a):
        if len(path) == 2 and tag == "universe":
            if self.has_universe:
                raise ValueError("unsupported_format")
            self.has_universe = True
        elif len(path) == 3 and path[1] == "info":
            if tag == "game":
                version, build = a.get("version", ""), a.get("build", "")
                if (
                    a.get("id") != "X4"
                    or not (version.isascii() and version.isdigit() and 3 <= len(version) <= 4)
                    or not (build.isascii() and build.isdigit() and len(build) <= 12)
                ):
                    raise ValueError("unsupported_format")
                self.build = build
                self.elapsed = int(float(a["time"])) if "time" in a else None
            elif tag == "save":
                if self.saved or "date" not in a:
                    raise ValueError("unsupported_format")
                try:
                    self.saved = datetime.fromtimestamp(int(a["date"]), UTC).isoformat()
                except (ValueError, OverflowError, OSError):
                    raise ValueError("unsupported_format") from None
            elif tag == "player":
                if self.has_player:
                    raise ValueError("unsupported_format")
                self.has_player = True
                self.wallet = amount(a.get("money"))
        elif tag == "component":
            asset = None
            kind = a.get("class", "")
            if kind == "station" or kind in ("ship_s", "ship_m", "ship_l", "ship_xl"):
                if a.get("owner") == "player":
                    code = a.get("code")
                    if not code or not a.get("id") or code in self.codes or a["id"] in self.assets:
                        self.partial("stations" if kind == "station" else "ships", "ambiguous_component")
                    else:
                        asset = dict(code=code, kind=kind, model=a.get("macro"), name=a.get("name"))
                        self.assets[a["id"]] = asset
                        self.codes.add(code)
            elif self.components and kind in ("storage", "buildstorage"):
                asset = self.components[-1]
            self.components.append(asset)
        elif self.components and (asset := self.components[-1]):
            if tag == "fleet" and path[-2] == "component" and a.get("name"):
                asset["fleet"] = a["name"]
            elif tag == "account" and path[-2] == "component":
                asset["account"] = a.get("id")
                asset["balance"] = amount(a.get("amount"))
            elif tag == "connection" and a.get("connection") in ("commander", "subordinates"):
                asset["link"] = (a["connection"], a.get("id"), len(path))
            elif tag == "connected" and "link" in asset and asset["link"][2] == len(path) - 1:
                role, link, _ = asset["link"]
                if link and link not in self.links:
                    self.links[link] = (asset, role, a.get("connection"))
                else:
                    self.partial("fleets", "ambiguous_connection")
            elif tag == "ware" and path[-2] == "cargo":
                station = asset["kind"] == "station"
                self.add(
                    "cargo",
                    a.get("ware"),
                    asset["code"],
                    amount(a.get("amount")),
                    a.get("name"),
                    asset["code"] if station else None,
                    None if station else asset["code"],
                )
        elif tag == "mission" and path == ["savegame", "missions", "mission"]:
            if a.get("id") in self.missions:
                self.partial("missions", "duplicate_mission")
            else:
                self.missions.add(a.get("id"))
                self.mission = a
        elif tag == "objective" and self.mission and len(path) == 4:
            self.objective = a.get("text") or a.get("name")

    def end(self, path, tag):
        if tag == "component":
            self.components.pop()
        elif tag == "connection" and self.components and (asset := self.components[-1]):
            if "link" in asset and asset["link"][2] == len(path):
                asset.pop("link")
        elif tag == "mission" and len(path) == 3 and self.mission:
            self.add("missions", self.mission.get("name"), self.objective, self.mission.get("active") == "1")
            self.mission = self.objective = None

    def finish(self):
        if not (self.has_player and self.has_universe and self.version and self.build and self.saved):
            raise ValueError("unsupported_format")
        children = defaultdict(set)
        for link, (asset, role, peer) in self.links.items():
            reverse = self.links.get(peer)
            if not reverse or reverse[2] != link or reverse[1] == role:
                self.partial("fleets", "unresolved_connection")
            elif role == "commander":
                parent = reverse[0]
                if parent["kind"] == "station":
                    asset["station"] = parent["code"]
                else:
                    asset["commander"] = parent["code"]
                    children[parent["code"]].add(asset["code"])
        if self.wallet is None:
            self.partial("finances", "wallet_missing")
        self.add("finances", "Кошелёк", None, self.wallet, None)
        for a in self.assets.values():
            code, name = a["code"], a["name"]
            if a["kind"] == "station":
                self.add("stations", name, code, a.get("balance"), a["model"], a.get("account"))
                if "account" in a:
                    self.add("finances", name or code, a["account"], a["balance"], code)
                    if a["balance"] is None:
                        self.partial("finances", "balance_missing")
                continue
            self.add(
                "ships", name, code, a["kind"][5:].upper(), a["model"], a.get("commander"), a.get("station")
            )
            if "fleet" in a:
                seen = {code}
                todo = list(children[code])
                while todo:
                    child = todo.pop()
                    if child in seen:
                        self.partial("fleets", "command_cycle")
                        continue
                    seen.add(child)
                    todo.extend(children[child])
                self.add("fleets", a["fleet"], code, len(seen) - 1, len(children[code]), "fleet." + code)
        counts = ["ships", "stations", "fleets"]
        self.section(
            table(
                "metrics",
                "Игровое состояние",
                *(field(k, self.views[k].title, "integer") for k in counts),
                credits("wallet", "Кошелёк"),
            ),
            [[*(len(self.rows[k]) for k in counts), self.wallet]],
        )
        self.section(
            table("focus", "Отслеживаемое задание", *self.views["missions"].fields[:2]),
            [r[:2] for r in self.rows["missions"] if r[2]],
        )
        for key in ("stations", "cargo"):
            self.section(
                table(key, self.views[key].title, *self.views[key].fields[:3]),
                [row[:3] for row in self.rows[key]],
            )
        return self.export()
