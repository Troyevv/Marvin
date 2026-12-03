from marvin.core.contract import Manifest, Permission
from .projection_schema import MIGRATION as GAME_PROJECTIONS
from .schema import MIGRATION

SCHEMA = (
        0x4D5602,
        (
            (
                "CREATE TABLE source_health (source TEXT PRIMARY KEY, available INTEGER NOT NULL, modified_ns INTEGER, size INTEGER, observed TEXT NOT NULL, revision INTEGER NOT NULL)",
            ),
            MIGRATION,
            GAME_PROJECTIONS,
        ),
    )

DESCRIPTOR = Manifest("edgpt", 3, ("journal_source_health", "journal_ingest", "game_projections"), schema=SCHEMA, provider="marvin.edgpt.module", permissions=(
    Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
), ui=("EDGPT", "Elite Dangerous", "Бортовая телеметрия Elite Dangerous", "ELITE DANGEROUS", "edgpt-emblem"))
