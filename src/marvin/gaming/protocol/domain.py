"""Trusted wire types. Unknown schema IDs never fall back to raw JSON."""

from typing import Annotated, Literal, Union

from pydantic import Field, TypeAdapter

from marvin.core.config import Model
from .models import Key, Number, Position
from .adapters import ADAPTERS, ENTITIES, EVENTS, EFFECTS


class Entry(Model, frozen=True):
    version: Literal[1]
    position: Position
    subject: Key
    occurred_ms: Annotated[int, Field(ge=0, le=253402300799999)] | None


class Fact(Entry):
    kind: Literal["measurement", "transition"]
    value: Number
    unit: Key


class Entity(Entry):
    kind: Literal["entity"]
    data: Annotated[Union[tuple(ENTITIES)], Field(discriminator="schema_id")]


class Event(Entry):
    kind: Literal["event"]
    data: Annotated[Union[EVENTS], Field(discriminator="schema_id")]


Record = Annotated[Fact | Entity | Event, Field(discriminator="kind")]
RECORD = TypeAdapter(Record)


def summary(record):
    if isinstance(record, Fact):
        return dict(subject=record.subject, value=record.value, unit=record.unit)
    return dict(subject=record.subject, value=ENTITIES[type(record.data)](record.data), unit="")


# Discovery, typed input and validation derive from the same trusted declarations.
def command_types(effects):
    models = tuple(model for model, _, _ in effects.values())
    arguments = tuple(m.model_fields["arguments"].annotation for m in models if "arguments" in m.model_fields)
    return Annotated[Union[models], Field(discriminator="effect")], Union[arguments]


Effect, Arguments = command_types(EFFECTS)
RemoteEffect, RemoteArguments = command_types({name: spec for adapter in ADAPTERS.values()
                                               if adapter.transport == "private"
                                               for name, spec in adapter.commands.items()})
EFFECT = TypeAdapter(Effect)


def describe(step):
    _, title, details = EFFECTS[step.effect]
    return f"{title} · {step.subject} · {details(step)}"
