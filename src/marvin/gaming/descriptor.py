from marvin.core.observations import EventKind, Facts
from marvin.core.contract import Manifest, Permission

from marvin.server.gaming_protocol.schema import SCHEMA
from .models import Key, Number

READ = "gaming_read"
JOB = "gaming_import"


class Transition(Facts):
    subject: Key
    value: Number
    unit: Key


DESCRIPTOR = Manifest(
    "gaming",
    1,
    ("snapshots", "streams"),
    event_kinds=(EventKind("gaming.transition", "games", READ, ("point",), Transition, True),),
    schema=SCHEMA,
    default_enabled=False,
    provider="marvin.gaming.module",
    permissions=(Permission(READ, "Gaming · игры, снимки и разрешённые сверки", "read"),),
    ui=("Gaming", "Marvin Gaming", "Игры, источники данных и снимки сохранений", "GAMING", "gaming"),
)
