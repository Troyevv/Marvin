"""X4 names and units. Game object and order IDs are decimal strings, never floats."""
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from .models import Key, Number, Position

STREAMS = ("fleet", "stations", "economy", "control")
Name = Annotated[str, Field(max_length=128)]
ObjectID = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$")]


class Hold(Model, frozen=True):
    transport: Name
    capacity_m3: Position
    free_m3: Position


RuleID = Annotated[int, Field(ge=-1, le=2147483647, description="Raw X4 TradeRuleID, -1 or 0 is not a named rule")]


class Stock(Model, frozen=True):
    schema_id: Literal["x4.station_stock.v1", "x4.cargo.v1"]
    container_id: ObjectID
    ware_name: Name | None = None
    ware_id: Key
    quantity: Position
    reserved: Position | None
    volume_m3: Position
    transport: Key
    buy_rule: RuleID | None = None
    sell_rule: RuleID | None = None


class Cargo(Stock):
    schema_id: Literal["x4.cargo.v1"]


class Stockpile(Stock):
    schema_id: Literal["x4.station_stock.v1"]


class Ingredient(Model, frozen=True):
    shortfall: Position | None = Field(None, description="Input units missing for the reported batch, null if unknown")
    available: Position | None = None
    ware_name: Name | None = None
    ware_id: Key
    quantity: Position


class Production(Model, frozen=True):
    ordinal: Position | None = None
    truncated: bool = False
    schema_id: Literal["x4.production_module.v1"]
    station_id: ObjectID
    module_id: ObjectID
    name: Name
    paused: bool
    state: Key
    cause: Key
    products: list[Ingredient] = Field(max_length=8)
    inputs: list[Ingredient] = Field(max_length=12)
    cycle_s: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    remaining_s: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class TradeRule(Model, frozen=True):
    schema_id: Literal["x4.rule.v1"]
    rule_id: Position
    name: Name


class Ambient(Model, frozen=True):
    balance_text: Name | None = None
    schema_id: Literal["x4.ambient.v1"]
    game_seconds: float = Field(ge=0, allow_inf_nan=False)
    paused: bool
    frame_ms: Position
    balance: Position | None = Field(description="GetPlayerMoney raw units, not converted credits")
    ships: Position
    stations: Position
    incomplete: bool


class Quote(Model, frozen=True):
    schema_id: Literal["x4.trade_offer.v1"]
    offer_id: ObjectID
    station_id: ObjectID
    ship_id: ObjectID
    name: Name
    side: Literal["buy", "sell"] = Field(description="Ship perspective")
    exchange: bool
    ware_name: Name | None = None
    ware_id: Key
    quantity: Position
    transport: Key
    volume_m3: Position
    unit_price: Position | None = Field(description="Raw integral X4 offer.price per unit, null if unconfirmed")
    available: bool


class TradeEvent(Model, frozen=True):
    schema_id: Literal["x4.trade_event.v1"]
    ship_id: ObjectID
    station_id: ObjectID
    ware_id: Key
    quantity: Position
    order_id: ObjectID
    stage: Literal["reserved", "loaded", "delivered", "unconfirmed"]
    source: Literal["reservation", "cargo_delta"]
    side: Literal["buy", "sell"]


class TransferEvent(TradeEvent):
    schema_id: Literal["x4.transfer_event.v1"]


class Property(Model, frozen=True):
    name: Name
    sector_id: ObjectID | None = None
    sector: Name | None = None
    code: Name | None = None
    owned: bool
    storage: list[Hold] = Field(default_factory=list, max_length=8)


class DockCheck(Model, frozen=True):
    station_id: ObjectID
    possible: bool | None = Field(default=None, description="X4 IsDockingPossible for this pair. No berth reservation or cause.")


class Ship(Property):
    docking: list[DockCheck] = Field(default_factory=list, max_length=4)
    dock_selectable: bool | None = None
    occupied: bool | None = None
    schema_id: Literal["x4.ship.v1"]
    ship_id: ObjectID
    pilot: bool
    commander_id: ObjectID | None = None
    assignment: Name | None = None
    subordinate_group: Position | None = None
    docked: bool | None = None
    ship_class: Name | None = None
    purpose: Name | None = None
    fleet_name: Name | None = None


class Station(Property):
    schema_id: Literal["x4.station.v1"]
    station_id: ObjectID


Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class BuildMaterial(Model, frozen=True):
    ware_id: Key
    ware_name: Name | None = None
    required: Position | None = Field(None, description="Units for the planned sequence, null if unavailable")
    stored: Position | None = None
    incoming: Position | None = Field(None, description="Inbound reservations, not stock")
    outgoing: Position | None = None
    shortfall: Position | None = Field(None, description="Required minus stored, floored at zero, before reservations")


class Construction(Model, frozen=True):
    hull_percent: Percent | None = None
    has_manager: bool | None = None
    current_progress_percent: Percent | None = Field(None, description="Current build task only, not whole station")
    built_modules: Position | None = None
    planned_modules: Position | None = None
    builder_required: bool | None = None
    assigned_builders: Position | None = None
    missing_resources: bool | None = None
    waiting_for_secondary_resources: bool | None = None
    blockers: list[Literal["resources", "secondary_resources", "no_builder"]] = Field(
        max_length=3, description="Only evidenced blockers. Empty does not establish that work is running.")
    storage_id: ObjectID | None = Field(None, description="Build storage only. Never use as a delivery station_id.")
    budget_credits: Number | None = None
    estimated_credits: Position | None = None
    materials: list[BuildMaterial] = Field(max_length=32)


class StationDetail(Station):
    construction: Construction | None = Field(None, exclude_if=lambda value: value is None,
                                               description="Addressed stations read only. Null fields mean unknown.")


class Order(Model, frozen=True):
    schema_id: Literal["x4.ship_order.v1"]
    ship_id: ObjectID
    order_id: ObjectID
    order: Key
    state: Key
    index: Position
    target: ObjectID | None = None
    failure: Name | None = None
    marvin: bool = False
    cancelable: bool | None = Field(None, description="Verified pending Marvin order and X4 removal check passed")


DetailRow = Annotated[Ship | StationDetail | Order | Cargo | Stockpile | Production | TradeRule | Quote,
                      Field(discriminator="schema_id")]


class OwnershipQuery(Model):
    kind: Literal["ships", "stations", "fleets"]
    search: Name | None = None
    sector: Name | None = None
    ship_class: Name | None = None
    purpose: Name | None = None
    fleet_id: ObjectID | None = None


DetailIssue = Literal["inventory", "production", "research", "recipe", "availability", "orders", "offers",
                      "more_stock", "more_modules", "recipe_limit", "research_limit", "read_only",
                      "construction", "build_storage", "build_plan", "build_cargo", "build_reservations",
                      "build_material_limit"]


class DetailQuery(Model):
    kind: Literal["detail"]
    ship_id: ObjectID | None = None
    station_id: ObjectID | None = None
    destination_station_id: ObjectID | None = Field(None, description="Second owned station for supply checks with ship_id, station_id and ware_id")
    commander_ship_id: ObjectID | None = None
    ware_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")] | None = None
    module_id: ObjectID | None = None
    module_offset: int = Field(0, ge=0, le=508, description="stations only. Skip this many production modules, four per page.")

    def selection(self, stream):
        ids = [v for v in (self.ship_id, self.commander_ship_id, self.station_id, self.destination_station_id, self.module_id) if v]
        if (not ids or len(ids) != len(set(ids)) or any(int(v) >= 2**64 for v in ids)
                or self.module_id and not self.station_id
                or self.module_offset and (stream != "stations" or self.module_id or not self.station_id)
                or self.destination_station_id and not (self.ship_id and self.station_id and self.ware_id)
                or self.commander_ship_id and (not self.ship_id or self.station_id)
                or stream == "fleet" and (self.station_id or self.commander_ship_id)
                or stream == "stations" and self.ship_id
                or stream == "economy" and (self.module_id or not (self.ship_id and self.station_id and self.ware_id))):
            raise ValueError("invalid_argument")
        return {k:v for k,v in dict(addressed=True, ships=[i for i in (self.ship_id, self.commander_ship_id) if i],
                stations=[i for i in (self.station_id, self.destination_station_id) if i],
                ware=self.ware_id, module=self.module_id, module_offset=self.module_offset).items() if v}


class PropertyEntry(Model):
    name: Name
    code: Name | None = None
    sector: Name | None = None
    ship_id: ObjectID | None = None
    station_id: ObjectID | None = None
    ship_class: Name | None = None
    purpose: Name | None = None
    commander_id: ObjectID | None = None
    fleet_id: ObjectID | None = Field(None, description="Owned fleet leader ship ID")
    fleet_name: Name | None = None
    members: Position | None = Field(None, description="Known ships including leader")


class OwnershipPage(Model):
    kind: Literal["ships", "stations", "fleets"]
    expected: Position = Field(description="X4 owned ships (also for fleets) or stations before filters")
    loaded: Position
    complete: bool
    matched: Position
    entries: list[PropertyEntry] = Field(max_length=40)


class DockArgs(Model, frozen=True):
    station_id: ObjectID


class Dock(Model, frozen=True):
    effect: Literal["x4_queue_dock"]
    subject: ObjectID = Field(description="Owned ship_id from control")
    arguments: DockArgs


class MoveArgs(Model, frozen=True):
    sector_id: ObjectID


class Move(Model, frozen=True):
    effect: Literal["x4_queue_move"]
    subject: ObjectID
    arguments: MoveArgs


class AssignArgs(Model, frozen=True):
    commander_id: ObjectID
    assignment: Literal["defence", "trade"]
    group: int = Field(default=1, ge=1, le=10)


class Assign(Model, frozen=True):
    effect: Literal["x4_assign_commander"]
    subject: ObjectID
    arguments: AssignArgs


class RuleArgs(Model, frozen=True):
    ware_id: Key
    side: Literal["buy", "sell"] = Field(description="Station perspective")
    rule_id: int = Field(gt=0, le=2147483647)


class SetRule(Model, frozen=True):
    effect: Literal["x4_set_trade_rule"]
    subject: ObjectID = Field(description="Owned station ID")
    arguments: RuleArgs


class PauseArgs(Model, frozen=True):
    paused: bool


class SetPause(Model, frozen=True):
    effect: Literal["x4_set_production_paused"]
    subject: ObjectID = Field(description="Production module ID, not station")
    arguments: PauseArgs


Quantity = Annotated[int, Field(gt=0, le=2147483647)]


class TradeArgs(Model, frozen=True):
    offer_id: ObjectID
    side: Literal["buy", "sell"] = Field(description="Ship perspective")
    ware_id: Key
    quantity: Quantity
    unit_price_limit: Position = Field(description="Maximum buy / minimum sell, raw X4 price units per item")


class Trade(Model, frozen=True):
    effect: Literal["x4_queue_trade"]
    subject: ObjectID
    arguments: TradeArgs


class TransferArgs(Model, frozen=True):
    from_id: ObjectID
    to_id: ObjectID
    ware_id: Key
    quantity: Quantity


class Transfer(Model, frozen=True):
    effect: Literal["x4_queue_transfer"]
    subject: ObjectID = Field(description="Owned ship, exactly one endpoint")
    arguments: TransferArgs


class SupplyGoal(Model):
    station_id: ObjectID = Field(description="Owned donor")
    destination_station_id: ObjectID
    ship_ids: list[ObjectID] = Field(min_length=1, max_length=4)
    ware_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    target_stock: Quantity = Field(description="Desired total units at destination, including existing stock")
    keep: Position = Field(0, description="Additional unreserved units to leave at donor in this estimate")


class SupplyQuery(Model):
    kind: Literal["supply"]
    goals: list[SupplyGoal] = Field(min_length=1, max_length=4, description=(
        "Priority order, one goal per destination/ware. At most four ship/goal pairs total."))


class SupplyCandidate(Model):
    ship_id: ObjectID
    reason: Literal["unavailable", "assigned", "busy", "dock", "stock", "capacity",
                    "exchange", "allocated", "covered"] | None = None
    next_leg: Transfer | None = Field(None, description=(
        "Estimate only. Refresh control detail for this ship and both stations before prepare_action. "
        "Loading does not imply delivery. Replan after each confirmed change."))


class SupplyResult(Model):
    goal: SupplyGoal
    current_stock: Position | None
    unallocated: Position | None
    candidates: list[SupplyCandidate] = Field(max_length=4)


class CancelArgs(Model, frozen=True):
    order_id: ObjectID


class Cancel(Model, frozen=True):
    effect: Literal["x4_cancel_pending_order"]
    subject: ObjectID
    arguments: CancelArgs


def trade_detail(e):
    a = e.arguments
    side = "покупка ≤" if a.side == "buy" else "продажа ≥"
    return f"{a.ware_id} × {a.quantity} · {side} {a.unit_price_limit} за ед. · заявка {a.offer_id}"


ENTITIES = {
    Stockpile: lambda d: f"{d.ware_id} · {d.quantity} ед.",
    Cargo: lambda d: f"{d.ware_id} · {d.quantity} ед.",
    Ambient: lambda d: f"{d.ships} кораблей · {d.stations} станций",
    TradeRule: lambda d: d.name,
    Quote: lambda d: f"{d.name} · {d.ware_id} × {d.quantity}",
    Production: lambda d: f"{d.name} · " + {"manual":"пауза", "resources":"нет сырья",
        "storage":"нет места", "damaged":"повреждение", "hacked":"взлом"}.get(d.cause, d.state),
    Ship: lambda d: f"{d.name} · {d.sector or 'сектор неизвестен'}",
    Station: lambda d: f"{d.name} · {d.sector or 'сектор неизвестен'}",
    Order: lambda d: f"№ {d.index} · {d.order} · {d.state}",
}
EVENTS = (TradeEvent, TransferEvent)
EFFECTS = {
    "x4_queue_move": (Move, "Полёт в сектор в конце очереди", lambda e: f"сектор {e.arguments.sector_id}"),
    "x4_assign_commander": (Assign, "Назначить командира", lambda e:
        f"{e.arguments.commander_id} · {e.arguments.assignment} · группа {e.arguments.group}"),
    "x4_set_trade_rule": (SetRule, "Правило станции", lambda e:
        f"{e.arguments.ware_id} · {'покупка' if e.arguments.side == 'buy' else 'продажа'} → {e.arguments.rule_id}"),
    "x4_set_production_paused": (SetPause, "Производство", lambda e:
        "ручная пауза" if e.arguments.paused else "снять ручную паузу"),
    "x4_queue_trade": (Trade, "Торговый приказ", trade_detail),
    "x4_queue_transfer": (Transfer, "Поставить перевозку в очередь", lambda e:
        f"{e.arguments.from_id} → {e.arguments.to_id} · {e.arguments.ware_id} × {e.arguments.quantity}"),
    "x4_cancel_pending_order": (Cancel, "Отменить ожидающий приказ Marvin", lambda e: e.arguments.order_id),
    "x4_queue_dock": (Dock, "Стыковка в конце очереди", lambda e: f"станция {e.arguments.station_id}"),
}


def validate_effect(step, rows):
    """Validate the immutable preview against exactly the control slice used by the game."""
    index = {row.subject: row.data for row in rows}
    entity = index.get(step.subject)
    a = step.arguments

    def require(ok, code="stale_target"):
        if not ok:
            raise ValueError(code)

    def docking(target):
        checks = [v.possible for v in entity.docking if v.station_id == target]
        require(len(checks) == 1 and checks[0] is not None, "x4_dock_unknown")
        require(checks[0], "x4_dock_blocked")

    def label(data):
        return " ".join(data.name.split())[:48]

    if isinstance(step, SetPause):
        require(isinstance(entity, Production) and entity.paused != a.paused)
        parent = index.get(entity.station_id)
        require(isinstance(parent, Station) and parent.owned)
        return f"{label(parent)} · {label(entity)}"
    if isinstance(step, SetRule):
        rule = index.get(f"r_{a.rule_id}")
        require(isinstance(entity, Station) and entity.owned and isinstance(rule, TradeRule))
        stock = next((v for v in index.values() if isinstance(v, Stockpile)
                      and v.container_id == step.subject and v.ware_id == a.ware_id), None)
        require(stock is not None)
        prior = stock.buy_rule if a.side == "buy" else stock.sell_rule
        require(prior is not None and prior != a.rule_id, "x4_rule")
        return f"{label(entity)} · {prior or 'наследуется'} → {label(rule)}"
    require(isinstance(entity, Ship) and entity.owned)
    require(entity.pilot, "x4_no_pilot")
    require(not entity.occupied, "x4_occupied")
    if isinstance(step, (Dock, Move, Assign, Transfer)):
        require(sum(isinstance(v, Order) and v.ship_id == step.subject for v in index.values()) < 24,
                "x4_order_locked")
    if isinstance(step, Dock):
        station = index.get(a.station_id)
        require(isinstance(station, Station) and station.owned)
        docking(a.station_id)
        require(entity.dock_selectable is not None, "x4_dock_unknown")
        require(entity.dock_selectable, "x4_order_locked")
        return f"{label(entity)} → {label(station)}"
    if isinstance(step, Move):
        require(any(isinstance(v, Property) and v.sector_id == a.sector_id for v in index.values()))
    if isinstance(step, Assign):
        commander = index.get(a.commander_id)
        require(isinstance(commander, Station if a.assignment == "trade" else Ship) and commander.owned)
        require(a.commander_id != step.subject and entity.commander_id != a.commander_id)
        require(getattr(commander, "commander_id", None) != step.subject, "x4_chain")
        return f"{label(entity)} → {label(commander)}"
    if isinstance(step, Cancel):
        order = index.get("o_" + a.order_id)
        require(isinstance(order, Order) and order.ship_id == step.subject and order.marvin
                and order.index > 1 and order.state == "setup" and order.cancelable is True, "x4_cancel_locked")
    if isinstance(step, (Trade, Transfer)):
        if isinstance(step, Transfer):
            require((step.subject == a.from_id) != (step.subject == a.to_id))
            side = "buy" if step.subject == a.to_id else "sell"
            target = a.from_id if side == "buy" else a.to_id
            require(isinstance(index.get(target), Station) and index[target].owned)
            offers = [v for v in index.values() if isinstance(v, Quote) and v.exchange
                      and v.ship_id == step.subject and v.station_id == target
                      and v.ware_id == a.ware_id and v.side == side]
            docking(target)
            require(len(offers) == 1, "x4_exchange")
            quote = offers[0]
            stocks = [v for v in index.values() if isinstance(v, Stock)
                      and v.container_id == a.from_id and v.ware_id == a.ware_id]
            require(len(stocks) == 1 and stocks[0].reserved is not None and
                    stocks[0].quantity - stocks[0].reserved >= a.quantity, "x4_stock")
            require(quote.volume_m3 > 0 and any(h.transport == quote.transport and
                    h.free_m3 >= quote.volume_m3 * a.quantity for h in index[a.to_id].storage), "x4_capacity")
        else:
            quote = index.get("q_" + a.offer_id)
            require(isinstance(quote, Quote) and not quote.exchange and quote.ship_id == step.subject
                    and quote.side == a.side and quote.ware_id == a.ware_id and quote.unit_price is not None)
            require(quote.unit_price <= a.unit_price_limit if a.side == "buy" else quote.unit_price >= a.unit_price_limit)
        require(quote.available and quote.quantity >= a.quantity, "x4_exchange")
        detail = f"{label(entity)} · {label(quote)}"
        if isinstance(step, Trade):
            detail += f" · итого {quote.unit_price * a.quantity} ед. X4"
        return detail
    return label(entity)
