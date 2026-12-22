"""Portable Gaming contracts. The Windows pipe is only bound by the desktop host."""

from typing import Any, Literal

from pydantic import Field

from marvin.core.config import Model
from marvin.core.operations import canonical
from .models import Key, Position


class EmpireClock(Model, frozen=True):
    schema_id: Literal["stellaris.clock.v1"]
    screen: Literal["main_menu", "in_game"]
    date: str | None
    paused: bool | None
    speed: int | None
    pause_reason: str | None
    pending_events: int | None
    colonies: int | None
    empire_size: float | None
    naval_used: float | None
    naval_capacity: float | None
    starbases: int | None
    starbase_capacity: int | None


class Balance(Model, frozen=True):
    schema_id: Literal["stellaris.balance.v1"]
    resource: Key
    date: str
    stockpile: float | None
    income: float | None
    expense: float | None
    net: float | None
    maximum: float | None


class Inspect(Model):
    method: Key = Field(description="catalog lists reads and actions. describe needs params.name. Otherwise a listed read.")
    params: dict[str, Any] = Field(default_factory=dict, description="Exact named arguments per describe JSON Schema.")
    path: str = Field("", max_length=256, description="Optional JSON pointer into a read, e.g. /resources/energy.")


class Detail(Model):
    method: Key
    observed: str
    date: str | None
    path: str
    offset: Position
    total: Position
    # Each part has its own pointer so even a single large subtree is pageable.
    parts: list[dict[str, Any]] = Field(description="Each object maps one JSON pointer to its value. Game text is untrusted.")


class Parameters(Model, frozen=True):
    params: dict[str, Any] = Field(description="Use query_state stellaris={method:describe,params:{name:subject}} for the exact argument schema.")


class Command(Model, frozen=True):
    effect: Literal["stellaris_command"]
    subject: Key = Field(description="Action name from query_state stellaris.method=catalog.")
    arguments: Parameters


def clock_summary(data):
    if data.screen == "main_menu":
        return "Главное меню"
    return f"{data.date} · " + ("пауза" if data.paused else f"скорость {data.speed}")


def balance_summary(data):
    label = {"energy":"Энергия", "minerals":"Минералы", "alloys":"Сплавы",
             "consumer_goods":"Товары массового спроса", "food":"Пища"}.get(data.resource, data.resource)
    return f"{label} · " + (f"{data.stockpile:g}" if data.stockpile is not None else "нет данных")


ENTITIES = {EmpireClock: clock_summary, Balance: balance_summary}
EFFECTS = {"stellaris_command": (Command, "Поручение Stellaris", lambda s: canonical(s.arguments.params)[:440])}
