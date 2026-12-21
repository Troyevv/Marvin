"""X4 names and units. Game object and order IDs are decimal strings, never floats."""
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from .models import Key, Position

STREAMS = ("fleet", "stations", "economy", "control")
Name = Annotated[str, Field(max_length=128)]
ObjectID = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$")]


class Hold(Model, frozen=True):
    transport: Name
    capacity_m3: Position
    free_m3: Position


class Stock(Model, frozen=True):
    schema_id: Literal["x4.station_stock.v1", "x4.cargo.v1"]
    container_id: ObjectID
    ware_id: Key
    quantity: Position
    reserved: Position | None
    volume_m3: Position
    transport: Key
    buy_rule: Position | None = None
    sell_rule: Position | None = None


class Cargo(Stock):
    schema_id: Literal["x4.cargo.v1"]


class Stockpile(Stock):
    schema_id: Literal["x4.station_stock.v1"]


class Ingredient(Model, frozen=True):
    ware_id: Key
    quantity: Position


class Production(Model, frozen=True):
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


class Ship(Property):
    schema_id: Literal["x4.ship.v1"]
    ship_id: ObjectID
    pilot: bool
    commander_id: ObjectID | None = None
    assignment: Name | None = None
    docked: bool | None = None
    ship_class: Name | None = None


class Station(Property):
    schema_id: Literal["x4.station.v1"]
    station_id: ObjectID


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


class DockArgs(Model, frozen=True):
    station_id: ObjectID


class Dock(Model, frozen=True):
    effect: Literal["x4_queue_dock"]
    subject: ObjectID = Field(description="Owned ship_id from control")
    arguments: DockArgs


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
    "x4_queue_dock": (Dock, "Стыковка в конце очереди", lambda e: f"станция {e.arguments.station_id}"),
}


def validate_effect(step, rows):
    index = {row.subject: row.data for row in rows}
    ship = index.get(step.subject)
    if not isinstance(ship, Ship) or not ship.owned or not ship.pilot:
        raise ValueError("stale_target")
    station = index.get(step.arguments.station_id)
    if not isinstance(station, Station) or not station.owned:
        raise ValueError("stale_target")
