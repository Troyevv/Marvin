"""Local cockpit presentation contract. Inputs are committed R2.2 projection facts."""

import hashlib
import json
from math import ceil
from dataclasses import asdict, dataclass, field
from typing import Literal

from .domains import organic_receipt
from .player_labels import SHIPS, material, mission_goal, mission_name, utc_time
from .player_labels import name as display_name

Category = Literal[
    "missions",
    "navigation",
    "warnings",
    "combat",
    "inventory",
    "exploration",
    "station",
    "commander",
]
CATEGORIES = (
    "missions",
    "navigation",
    "warnings",
    "combat",
    "inventory",
    "exploration",
    "station",
    "commander",
)
LABELS = dict(
    zip(
        CATEGORIES,
        (
            "Миссии",
            "Навигация",
            "Предупреждения",
            "Бой",
            "Материалы",
            "Исследования",
            "Станции",
            "Командир",
        ),
        strict=True,
    )
)


def label(value, limit=96):
    return " ".join(str(value).split())[:limit] if value is not None else ""


def number(value, suffix=""):
    if type(value) not in (int, float):
        return "—"
    return f"{value:,.2f}".rstrip("0").rstrip(".").replace(",", " ") + suffix


def remaining(end, now):
    minutes, seconds = divmod(max(0, ceil(end - now)), 60)
    return f"{minutes:02d}:{seconds:02d}"


def fact(name, value):
    return {"label": name, "value": label(value)}


@dataclass
class Instrument:
    kind: str
    glyph: str
    caption: str = ""
    value: str = ""
    unit: str = ""
    state: str = ""
    tone: str = "normal"
    readings: list = field(default_factory=list)
    nodes: list = field(default_factory=list)
    ratio: float | None = None
    threshold: float | None = None
    destination: str = ""
    quantity: int | float | None = None


@dataclass
class Card:
    category: Category
    title: str
    detail: str = ""
    facts: list = field(default_factory=list)
    current: int | None = None
    total: int | None = None
    priority: int = 1

    instrument: Instrument | None = None

    def view(self):
        return {**asdict(self), "category_name": LABELS[self.category]}

    def wire(self, change):
        semantic_key = change["id"] + "/" + self.category
        # An observation ID deduplicates transport. A subject distinguishes
        # different materials / missions even when both lack a display name.
        subject = [self.category, change.get("object")]
        if self.category == "combat":
            d = change["details"]
            subject.extend((change["action"], d.get("VictimFaction"), d.get("Target"),
                            d.get("AwardingFaction"), d.get("candidate_missions")))
        return {
            **self.view(),
            "subject": hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()[:24],
            "version": 1,
            "id": semantic_key,
            "semantic_key": semantic_key,
            # Keep the legacy priority contract. P0 is reserved for a proven
            # immediate risk; the existing configurable fuel/hull threshold is P1.
            "level": 1 if self.priority >= 3 else 2 if self.priority == 2 else 3,
            "scope": change["scope"],
            "session": change["session"],
            "revision": change["revision"],
            "source": change["provenance"],
            "journal": change["journal"],
            "observed_at": change["provenance"]["observed_at"],
            "category_name": LABELS[self.category],
            "live": change["live_eligible"],
        }


STATUS = {
    "active": "В работе",
    "complete": "Готова к сдаче",
    "completed": "Миссия сдана",
    "failed": "Миссия провалена",
    "abandoned": "Отказ от миссии",
    "no_longer_active": "Вне списка активных",
}
ROUTE = {
    "plotted": "Маршрут проложен",
    "unverified_origin": "Начало маршрута не подтверждено",
    "cleared": "Маршрут отменён",
    "arrived": "Конечная точка достигнута",
    "clear_pending": "Маршрут очищен · ожидается исход полёта",
    "jump_interrupted": "Прыжок прерван",
    "en_route": "На маршруте",
    "off_route": "Отклонение от маршрута",
    "relocated": "Маршрут прерван перемещением",
    "stale_plan": "План маршрута устарел",
    "ship_changed": "Маршрут прерван сменой корабля",
}


def mission_card(data, action="", previous=None):
    progress = data.get("objective_progress") or {}
    title = mission_name(data) or (
        "Боевое задание" if data.get("KillCount") is not None else "Задание командира"
    )
    current, total = progress.get("confirmed"), progress.get("required")
    status = STATUS.get(data.get("status"), "Обновление миссии")
    if action == "MissionAccepted":
        status = "Миссия принята"
    elif action == "MissionRedirected":
        status = "Новое назначение"
    elif action == "CargoDepot" and current is not None:
        status = "Цель поставки выполнена" if current == total else "Поставка"
    goal = mission_goal(data)
    facts = [fact("Цель", goal)] if goal else []
    if total is not None:
        confirmed = number(current)
        if previous is not None and previous.get("confirmed") is not None:
            confirmed = number(previous["confirmed"]) + " → " + confirmed
        facts += [
            fact("Зачтено / цель", confirmed + " / " + number(total)),
            fact("Осталось", number(progress.get("remaining"))),
        ]
    if progress.get("reason") == "journal_has_no_per_kill_mission_credit" and data.get("status") == "active":
        status += " · Journal не сообщает зачёт убийств"
    for name, value in (
        (
            "Назначение",
            data.get("NewDestinationSystem") or data.get("DestinationSystem"),
        ),
        (
            "Станция назначения",
            data.get("NewDestinationStation")
            or data.get("DestinationStation")
            or data.get("DestinationSettlement"),
        ),
        (
            "Награда",
            number(data["Reward"], " CR") if type(data.get("Reward")) is int and data["Reward"] >= 0 else None,
        ),
        ("Сдача", data.get("observed_handover")),
        ("Срок", utc_time(data.get("Expiry")) or None),
    ):
        if name in {"Назначение", "Станция назначения", "Сдача"}:
            value = display_name(value)
        if value:
            facts.append(fact(name, value))
    mode = data.get("status")
    finished = mode in {"completed", "failed", "abandoned", "no_longer_active"}
    unknown = not finished and total is not None and current is None
    tone = ("danger" if mode in {"failed", "abandoned"} else
            "success" if mode in {"complete", "completed"} or (current is not None and current == total)
            else "caution" if unknown else "normal")
    fields = {f["label"]: f for f in facts}
    order = ("Сдача", "Награда") if finished else ("Цель", "Станция назначения", "Назначение", "Награда")
    caption, value, unit = "МИССИЯ", "", ""
    state = status.split(" · ")[0]
    if finished:
        value = {"completed": "Сдана", "failed": "Провал", "abandoned": "Отказ"}.get(mode, "")
        if mode != "completed":
            order = ("Цель",)
    elif total is not None:
        caption, value, unit = "ЗАЧТЕНО", "?" if unknown else number(current), "/ " + number(total)
        if unknown:
            state += " · зачёт неизвестен"
        elif progress.get("unit") == "items":
            caption, value, unit = "ПОСТАВКА", number(current) + " / " + number(total), "ед."
            order = ("Изменение", "Станция назначения", "Награда", "Назначение")
            if action == "CargoDepot":
                prior = (previous or {}).get("confirmed")
                if current > 0 and (prior is None or current > prior):
                    fields["Изменение"] = fact("Изменение", "Груз зачтён")
                if progress.get("remaining"):
                    state = "Осталось доставить " + number(progress["remaining"], " ед.")
    elif action in {"MissionAccepted", "MissionRedirected"}:
        value = "Принята" if action == "MissionAccepted" else "Новая цель"
    readings = [fields[k] for k in order if k in fields][:2]
    hud = Instrument("objective", "crosshair" if progress.get("unit") == "kills" else "flag",
                     caption, value, unit, state, tone, readings)
    return Card("missions", title, status, facts, current, total, 2, hud)


def route_nodes(stops, current):
    # Project actual nearby stops onto the two axes with the largest coordinate span.
    if not isinstance(stops, list) or not stops:
        return []
    start = max(0, min((current or 0) - 1, len(stops) - 5))
    sample = stops[start : start + 5]
    from .tracking import coordinate

    points = [coordinate(stop) for stop in sample]
    axes = []
    if all(p is not None for p in points):
        spans = [
            max(p[i] for p in points) - min(p[i] for p in points) for i in range(3)
        ]
        axes = sorted(range(3), key=lambda i: -spans[i])[:2]
    nodes = []
    for i, stop in enumerate(sample):
        x, y = (i / max(1, len(sample) - 1), 0.5)
        if axes:
            a, b = axes
            x = (
                (points[i][a] - min(p[a] for p in points)) / spans[a]
                if spans[a]
                else 0.5
            )
            y = (
                (points[i][b] - min(p[b] for p in points)) / spans[b]
                if spans[b]
                else 0.5
            )
        nodes.append(
            {
                "x": x,
                "y": y,
                "index": start + i,
                "final": start + i == len(stops) - 1,
                "name": label(stop.get("StarSystem"), 40),
            }
        )
    return nodes


def route_card(data, jump=False):
    status = data.get("status")
    system = display_name(data.get("StarSystem"))
    dest = display_name((data.get("destination") or {}).get("StarSystem"))
    title = (
        system
        if jump and system
        else ROUTE.get(status, "Гиперпрыжок" if jump else "Маршрут")
    )
    detail = ROUTE.get(status, "Гиперпрыжок") if jump else dest
    facts = []
    if jump:
        facts.append(fact("Прыжок", number(data.get("JumpDist"), " св. л.")))
    current, total = data.get("jump_index"), data.get("total_jumps")
    if jump or total is not None:
        facts.extend(
            [
                fact("Прыжок / всего", number(current) + " / " + number(total)),
                fact("Осталось прыжков", number(data.get("remaining_jumps"))),
            ]
        )
    if jump or data.get("destination"):
        facts.extend(
            [
                fact("Пройдено", number(data.get("flown_ly"), " св. л.")),
                fact(
                    "По маршруту осталось",
                    number(data.get("remaining_route_ly"), " св. л."),
                ),
                fact(
                    "Напрямую до цели",
                    number(data.get("direct_to_destination_ly"), " св. л."),
                ),
            ]
        )
    if status == "arrived":
        title = ROUTE[status]
        detail = system or dest
    elif dest and jump:
        detail += " · " + dest
    if data.get("route_length_ly") is not None:
        facts.append(fact("Длина плана", number(data["route_length_ly"], " св. л.")))
    if data.get("FuelLevel") is not None:
        facts.append(fact("Топливо", number(data["FuelLevel"], " т")))
    metric = (
        number(current)
        if total is not None
        else number(data.get("JumpDist"))
        if jump
        else ""
    )
    unit = "/ " + number(total) if total is not None else "св. л." if jump else ""
    tone = (
        "success"
        if status == "arrived"
        else "caution"
        if status
        in {
            "off_route",
            "unverified_origin",
            "stale_plan",
            "cleared",
            "relocated",
            "ship_changed",
        }
        else "normal"
    )
    telemetry = []
    for key, name, suffix in (
        ("remaining_route_ly", "Осталось", " св. л."),
        ("flown_ly", "Пройдено", " св. л."),
        ("FuelLevel", "Топливо", " т"),
        ("direct_to_destination_ly", "Напрямую", " св. л."),
        ("route_length_ly", "Длина плана", " св. л."),
        ("JumpDist", "Прыжок", " св. л."),
    ):
        if data.get(key) is not None:
            telemetry.append(fact(name, number(data[key], suffix)))
    hud = Instrument(
        "route",
        "flag" if status == "arrived" else "rocket-launch",
        "ПРЫЖОК" if total is not None else "ДАЛЬНОСТЬ" if jump else "",
        metric,
        unit,
        ROUTE.get(status, "Гиперпрыжок"),
        tone,
        telemetry,
        route_nodes(data.get("stops"), current),
    )
    if data.get("remaining_jumps") is not None and status != "arrived":
        hud.state += " · осталось " + number(data["remaining_jumps"])
    hud.destination = dest
    return Card("navigation", title, detail, facts, current, total, 2, hud)


def activity_card(change):
    d, a, section = change["details"], change["action"], change["section"]
    if section == "combat" and a in {"Bounty", "FactionKillBond", "CapShipBond"}:
        amount = d.get("TotalReward", d.get("Reward"))
        if type(amount) is not int or not 0 <= amount <= 2**53 - 1:
            amount = None
        candidates = d.get("candidate_missions", [])
        facts = [fact("Награда", number(amount, " CR"))]
        target = str(d.get("Target") or "").casefold()
        model = SHIPS.get(target, (None,))[0] or {"cobra": "Cobra"}.get(target)
        if model:
            facts.append(fact("Тип цели", model))
        if display_name(d.get("VictimFaction")):
            facts.append(fact("Фракция цели", display_name(d["VictimFaction"])))
        readings = facts[1:3]
        links = [fact(title, goal) for title, goal in d.get("named_candidates", ())]
        facts.extend(links)
        status = (
            "Зачёт в миссию не подтверждён"
            if candidates
            else "Награда зарегистрирована"
        )
        hud = Instrument(
            "bounty",
            "crosshair",
            "НАЧИСЛЕНО" if amount is not None else "НАГРАДА",
            number(amount) if amount is not None else "Учтена",
            "CR · ваучер" if amount is not None else "Сумма неизвестна",
            status,
            "caution" if candidates else "normal",
            readings,
        )
        if len(links) > 2:
            hud.state += f" · ещё в хронологии: {len(links) - 2}"
        hud.quantity = amount if type(amount) in (float, int) else None
        return Card("combat", "Боевая награда", status, facts, instrument=hud)
    if (
        section == "inventory"
        and d.get("container", "").startswith("materials")
        and "delta" in d
    ):
        delta = d["delta"]
        if type(delta) is not int or not delta:
            return None
        count = d.get("count")
        stock = fact("В запасе", number(count, " ед.") if type(count) is int and count >= 0 else "Неизвестно")
        hud = Instrument(
            "stock",
            "cube",
            "ПОЛУЧЕНО" if delta > 0 else "ИЗРАСХОДОВАНО",
            ("+" if delta > 0 else "") + number(delta),
            "ед.",
            "Материалы пополнены" if delta > 0 else "Материалы израсходованы",
            "success" if delta > 0 else "normal",
            [stock],
        )
        hud.quantity = delta
        return Card(
            "inventory",
            material(d.get("item")) or "Материал",
            "Материалы",
            [fact("Изменение", number(delta)), stock],
            instrument=hud,
        )
    if section == "exploration" and a in {
        "ScanOrganic",
        "SellOrganicData",
        "CodexEntry",
    }:
        if a == "ScanOrganic":
            state = {
                "Log": "Первый образец",
                "Sample": "Образец взят",
                "Analyse": "Анализ завершён",
            }.get(d.get("ScanType"), "Органическое сканирование")
            hud = Instrument(
                "scan",
                "pulse",
                state=state,
                tone="success" if d.get("ScanType") == "Analyse" else "normal",
            )
            return Card(
                "exploration",
                display_name(d.get("Species_Localised")) or "Органический образец",
                state,
                instrument=hud,
            )
        if a == "SellOrganicData":
            receipt = organic_receipt(d)
            if receipt is None:
                hud = Instrument("discovery", "planet", "ПРОДАЖА", "Учтена",
                                 state="Сумма неизвестна · неполные данные", tone="caution")
            else:
                base, bonus = receipt
                hud = Instrument(
                    "discovery", "planet", "ПОЛУЧЕНО", number(base + bonus), "CR",
                    "Продажа подтверждена · наборов " + str(len(d["BioData"])), "success",
                    [fact("Базовая выплата", number(base, " CR")), fact("Фактический бонус", number(bonus, " CR"))],
                )
            return Card("exploration", "Проданы биоданные", hud.state, hud.readings, priority=2, instrument=hud)
        return Card(
            "exploration",
            "Запись Кодекса",
            display_name(d.get("Name_Localised")),
            instrument=Instrument(
                "discovery",
                "planet",
                state=display_name(d.get("Name_Localised")) or "Наблюдение записано",
                tone="success",
            ),
        )
    if section == "visits" and a in {"Docked", "Undocked", "CarrierJump"}:
        state = {
            "Docked": "Стыковка завершена",
            "Undocked": "Выход со станции",
            "CarrierJump": "Перемещение авианосцем",
        }[a]
        title = (
            display_name(d.get("StationName"))
            or display_name(d.get("StarSystem"))
            or state
        )
        return Card(
            "station" if a != "CarrierJump" else "navigation",
            title,
            state,
            instrument=Instrument(
                "dock",
                "rocket" if a == "CarrierJump" else "crosshair",
                state=state,
                tone="success" if a == "Docked" else "normal",
                destination=label(d.get("StarSystem")) if d.get("StationName") else "",
            ),
        )
    if a == "Promotion" and section == "state":
        return Card(
            "commander",
            "Повышение ранга",
            instrument=Instrument("rank", "flag", state="Новый ранг", tone="success"),
        )
    return None
