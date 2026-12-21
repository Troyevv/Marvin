"""X4 names and units. Game object and order IDs are decimal strings, never floats."""
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from .models import Key, Position

STREAMS = ("fleet", "stations", "economy", "control")
Name = Annotated[str, Field(max_length=128)]
ObjectID = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$")]


class Property(Model, frozen=True):
    name: Name
    sector_id: ObjectID | None = None
    sector: Name | None = None
    code: Name | None = None
    owned: bool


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
    Ship: lambda d: f"{d.name} · {d.sector or 'сектор неизвестен'}",
    Station: lambda d: f"{d.name} · {d.sector or 'сектор неизвестен'}",
    Order: lambda d: f"№ {d.index} · {d.order} · {d.state}",
}
EVENTS = ()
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
