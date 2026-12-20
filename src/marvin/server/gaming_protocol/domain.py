"""Trusted wire types. Unknown schema IDs never fall back to raw JSON."""

from typing import Annotated, Literal, Union

from pydantic import Field, TypeAdapter

from marvin.core.config import Model
from .models import Key, Number, Timestamp

Position = Annotated[int, Field(ge=0, le=2**53-1)]
Team = Literal["Red", "Green", "Blue", "Neutral"]


class Entry(Model, frozen=True):
    version: Literal[1]
    position: Position
    subject: Key
    occurred_ms: Annotated[int, Field(ge=0, le=253402300799999)] | None


class Fact(Entry):
    kind: Literal["measurement", "transition"]
    value: Number
    unit: Key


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


class Entity(Entry):
    kind: Literal["entity"]
    data: Annotated[Quote | Score | Objective | Stock, Field(discriminator="schema_id")]


class Event(Entry):
    kind: Literal["event"]
    data: Annotated[Capture | Transfer, Field(discriminator="schema_id")]


Record = Annotated[Fact | Entity | Event, Field(discriminator="kind")]
RECORD = TypeAdapter(Record)
SCHEMAS = tuple(model.model_fields["schema_id"].annotation.__args__[0]
                for model in (Quote, Score, Objective, Stock, Transfer, Capture))


def summary(record):
    if isinstance(record, Fact):
        return dict(subject=record.subject, value=record.value, unit=record.unit)
    data = record.data
    if isinstance(data, Quote):
        value = f"{data.buys.unit_price} / {data.sells.unit_price} мед."
    elif isinstance(data, Score):
        value = f"{data.score} очков · {data.kills} / {data.deaths}"
    elif isinstance(data, Objective):
        value = f"{data.category} · {data.owner}"
    else:
        value = f"{data.item} × {data.count} · {data.location}"
    return dict(subject=record.subject, value=value, unit="")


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


# Only adapters compiled into the product can extend this list.
EFFECTS = {
    "priority": (Priority, "Установить приоритет", lambda step: str(step.value)),
    "pause": (Pause, "Изменить паузу", lambda step: "приостановить" if step.value else "продолжить"),
    "dispatch": (Dispatch, "Отправить груз", lambda step: f"{step.arguments.quantity} → {step.arguments.destination}"),
}
# Discovery, typed input and validation derive from the same trusted declarations.
Effect = Annotated[Union[tuple(model for model, _, _ in EFFECTS.values())], Field(discriminator="effect")]
Arguments = Union[tuple(model.model_fields["arguments"].annotation for model, _, _ in EFFECTS.values()
                        if "arguments" in model.model_fields)]
EFFECT = TypeAdapter(Effect)


def describe(step):
    _, title, details = EFFECTS[step.effect]
    return f"{title} · {step.subject} · {details(step)}"
