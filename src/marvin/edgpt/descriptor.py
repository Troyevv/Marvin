from marvin.core.contract import Manifest, Permission
from .schema import MIGRATION

SCHEMA = (
        0x4D5602,
        (
            (
                "CREATE TABLE source_health (source TEXT PRIMARY KEY, available INTEGER NOT NULL, modified_ns INTEGER, size INTEGER, observed TEXT NOT NULL, revision INTEGER NOT NULL)",
            ),
            MIGRATION,
        ),
    )

DESCRIPTOR = Manifest("edgpt", 2, ("journal_source_health", "journal_ingest"), schema=SCHEMA, provider="marvin.edgpt.module", permissions=(
    Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
), ui=("EDGPT", "Elite Dangerous", "Бортовая телеметрия Elite Dangerous", "ELITE DANGEROUS", "edgpt-emblem"))
