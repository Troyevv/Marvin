"""Built-in typed inventory, market and match schemas and named controls."""

from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from .models import Key, Position, Timestamp

Team = Literal["Red", "Green", "Blue", "Neutral"]


class Order(Model, frozen=True):
    quantity: Position
    unit_price: Position = Field(description="Copper per item")


class Quote(Model, frozen=True):
    schema_id: Literal["market.quote.v1"]
    item_id: Position
    tradable: bool
    buys: Order
    sells: Order


class Score(Model, frozen=True):
    schema_id: Literal["match.score.v1"]
    team: Team
    world_id: Position
    score: Position
    kills: Position
    deaths: Position
    victory_points: Position
    start: Timestamp
    end: Timestamp


class Objective(Model, frozen=True):
    schema_id: Literal["match.objective.v1"]
    map_id: Position
    category: Key
    owner: Team
    last_flipped: Timestamp | None
    capture_points: Position | None


class Stock(Model, frozen=True):
    schema_id: Literal["inventory.stock.v1"]
    location: Key
    item: Key
    count: Position
    reserved: bool


class Transfer(Model, frozen=True):
    schema_id: Literal["inventory.transfer.v1"]
    item: Key
    origin: Key
    destination: Key
    quantity: Annotated[int, Field(gt=0, le=2**53-1)]


class Capture(Model, frozen=True):
    schema_id: Literal["match.capture.v1"]
    previous: Team
    owner: Team
    map_id: Position


class Priority(Model, frozen=True):
    effect: Literal["priority"]
    subject: Key
    value: int = Field(ge=0, le=9)


class Pause(Model, frozen=True):
    effect: Literal["pause"]
    subject: Key
    value: int = Field(ge=0, le=1)


class Shipment(Model, frozen=True):
    destination: Key
    quantity: int = Field(ge=1, le=10000)


class Dispatch(Model, frozen=True):
    effect: Literal["dispatch"]
    subject: Key
    arguments: Shipment


ENTITIES = {
    Quote: lambda d: f"{d.buys.unit_price} / {d.sells.unit_price} мед.",
    Score: lambda d: f"{d.score} очков · {d.kills} / {d.deaths}",
    Objective: lambda d: f"{d.category} · {d.owner}",
    Stock: lambda d: f"{d.item} × {d.count} · {d.location}",
}
EVENTS = (Capture, Transfer)
EFFECTS = {
    "priority": (Priority, "Установить приоритет", lambda step: str(step.value)),
    "pause": (Pause, "Изменить паузу", lambda step: "приостановить" if step.value else "продолжить"),
    "dispatch": (Dispatch, "Отправить груз", lambda step: f"{step.arguments.quantity} → {step.arguments.destination}"),
}
