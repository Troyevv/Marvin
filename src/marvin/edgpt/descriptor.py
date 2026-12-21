from marvin.core.contract import Manifest, Permission
from marvin.core.observations import EventKind, Facts

from .projection_schema import MIGRATION as GAME_PROJECTIONS
from .query_schema import EXPEDITION_NOTES, GALAXY_NOTES, SURFACE_NOTES
from .query_schema import MIGRATION as GAME_QUERIES
from .schema import MIGRATION
from .query_schema import ACTIVITY_HEADS, ACTIVITY_PLANS, ENGINEERING_PLANS
from .initiative import KINDS
from .session_events import MIGRATION as SESSION_EVENTS

SCHEMA = (
    0x4D5602,
    (
        (
            "CREATE TABLE source_health (source TEXT PRIMARY KEY, available INTEGER NOT NULL, modified_ns INTEGER, size INTEGER, observed TEXT NOT NULL, revision INTEGER NOT NULL)",
        ),
        MIGRATION,
        GAME_PROJECTIONS,
        GAME_QUERIES,
        SESSION_EVENTS,
        GALAXY_NOTES,
        SURFACE_NOTES,
        EXPEDITION_NOTES,
        ENGINEERING_PLANS,
        ACTIVITY_PLANS,
        ACTIVITY_HEADS,
    ),
)

DESCRIPTOR = Manifest(
    "edgpt",
    6,
    (
        "journal_source_health",
        "journal_ingest",
        "game_projections",
        "game_queries",
        "commander_knowledge",
        "session_events",
    ),
    schema=SCHEMA,
    provider="marvin.edgpt.module",
    event_kinds=(*KINDS, EventKind("edgpt.session", "games", "edgpt_game", ("entered", "cleared"), Facts),),
    permissions=(
        Permission("edgpt_engineering_plan_write", "Изменение инженерных планов после однократного согласия", "write"),
        Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
        Permission("edgpt_guidance", "Управление целью EDGPT и замена буфера обмена названием системы", "write"),
        Permission("edgpt_game", "Чтение игровых данных и отчётов EDGPT", "read"),
        Permission(
            "edgpt_knowledge", "Чтение и ведение личного справочника EDGPT", "write"
        ),
    ),
    ui=(
        "EDGPT",
        "Elite Dangerous",
        "Бортовая телеметрия Elite Dangerous",
        "ELITE DANGEROUS",
        "edgpt-emblem",
    ),
)
