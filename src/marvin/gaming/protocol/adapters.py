"""Static product catalogue. No discovery, executable imports or URLs from a peer."""

from dataclasses import dataclass, field
from typing import Callable, Literal, get_args
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from . import gw2, standard, stellaris, x4, xcom2
from .models import Id, Key


@dataclass(frozen=True)
class Feed:
    title: str
    url: str
    seconds: int


@dataclass(frozen=True)
class Adapter:
    title: str
    transport: Literal["jobs","lines","private","api","pipe"]
    entities: dict[type, Callable] = field(default_factory=dict)
    events: tuple[type, ...] = ()
    commands: dict[str, tuple[type, str, Callable]] = field(default_factory=dict)
    game: str = ""
    producer: str = ""
    default_stream: str = "main"
    hint: str = ""
    feeds: dict[str, Feed] = field(default_factory=dict)
    update: Callable | None = None

    @property
    def actions(self):
        return tuple(self.commands)

    @property
    def schemas(self):
        return {schema_id(m) for m in (*self.entities, *self.events)}


def schema_id(model):
    name, = get_args(model.model_fields["schema_id"].annotation)
    return name


def compile_catalogue(adapters):
    key, identifier = TypeAdapter(Key), TypeAdapter(Id)
    schemas, entities, events, effects = {}, {}, [], {}
    for name, spec in adapters.items():
        key.validate_python(name)
        if spec.transport == "api":
            identifier.validate_python(spec.game)
            key.validate_python(spec.producer)
            if spec.default_stream not in spec.feeds or not callable(spec.update):
                raise ValueError("invalid_adapter")
            for stream, feed in spec.feeds.items():
                key.validate_python(stream)
                url = urlsplit(feed.url)
                if (url.scheme != "https" or not url.hostname or url.username is not None
                        or url.fragment or feed.seconds < 1):
                    raise ValueError("invalid_adapter")
        elif spec.feeds or spec.update or spec.transport not in ("private","jobs","lines","pipe"):
            raise ValueError("invalid_adapter")
        if spec.commands and spec.transport not in ("private", "pipe"):
            raise ValueError("invalid_adapter")
        for model in (*spec.entities, *spec.events):
            code = identifier.validate_python(schema_id(model))
            if schemas.setdefault(code,model) is not model:
                raise ValueError("schema_conflict")
        for model, fmt in spec.entities.items():
            if model in events or entities.setdefault(model,fmt) is not fmt:
                raise ValueError("schema_conflict")
        for model in spec.events:
            if model in entities:
                raise ValueError("schema_conflict")
            if model not in events:
                events.append(model)
        for action, definition in spec.commands.items():
            key.validate_python(action)
            if (action in {"collect","external","notify","refresh","local","effects"}
                    or get_args(definition[0].model_fields["effect"].annotation) != (action,)
                    or effects.setdefault(action,definition) != definition):
                raise ValueError("action_conflict")
    return entities, tuple(events), effects


ADAPTERS = {
    "save": Adapter("Сохранение","jobs"),
    "journal": Adapter("Журнал","lines",standard.ENTITIES | {xcom2.War: xcom2.summary},standard.EVENTS),
    "telemetry": Adapter("Телеметрия","lines",standard.ENTITIES,standard.EVENTS),
    "producer": Adapter("Внешний источник","private",standard.ENTITIES,standard.EVENTS,standard.EFFECTS),
    "api": gw2.adapter(),
    "stellaris_live": Adapter("Stellaris · Yidhar", "pipe", stellaris.ENTITIES, (), stellaris.EFFECTS,
                               "stellaris", "yidhar", hint="Windows · Stellaris 4.6.2 с плагином Yidhar 0.8.3. Автосохранения подключаются отдельно."),
    "x4_live": Adapter("X4 · Live", "private", x4.ENTITIES, x4.EVENTS, x4.EFFECTS, "x4", "marvin_x4"),
}
ENTITIES, EVENTS, EFFECTS = compile_catalogue(ADAPTERS)


def choices():
    return [dict(id=name, title=spec.title, transport=spec.transport,
                 streams=list(spec.feeds), hint=spec.hint)
            for name, spec in ADAPTERS.items() if spec.transport != "jobs" and name != "x4_live"]
