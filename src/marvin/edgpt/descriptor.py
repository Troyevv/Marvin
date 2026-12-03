from marvin.core.contract import Manifest, Permission

from .projection_schema import MIGRATION as GAME_PROJECTIONS
from .query_schema import MIGRATION as GAME_QUERIES
from .schema import MIGRATION

SCHEMA = (
    0x4D5602,
    (
        (
            "CREATE TABLE source_health (source TEXT PRIMARY KEY, available INTEGER NOT NULL, modified_ns INTEGER, size INTEGER, observed TEXT NOT NULL, revision INTEGER NOT NULL)",
        ),
        MIGRATION,
        GAME_PROJECTIONS,
        GAME_QUERIES,
    ),
)

DESCRIPTOR = Manifest(
    "edgpt",
    4,
    (
        "journal_source_health",
        "journal_ingest",
        "game_projections",
        "game_queries",
        "commander_knowledge",
    ),
    schema=SCHEMA,
    provider="marvin.edgpt.module",
    permissions=(
        Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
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
