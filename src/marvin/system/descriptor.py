from marvin.core.contract import Manifest, Permission

from . import observation_api

SYSTEM_SCHEMA = (
    0x4D5603,
    (
        (
            "CREATE TABLE module_health (module TEXT PRIMARY KEY, started TEXT NOT NULL)",
        ),
        (
            "CREATE TABLE marker_recovery (operation_id TEXT NOT NULL, digest TEXT NOT NULL, slot TEXT NOT NULL, before_value INTEGER, PRIMARY KEY(operation_id,slot))",
        ),
        (
            "CREATE TABLE diagnostic_snapshots (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, category TEXT NOT NULL, info TEXT NOT NULL)",
            "CREATE INDEX diagnostic_history ON diagnostic_snapshots(category,seq)",
            "CREATE TABLE diagnostic_rows (snapshot TEXT NOT NULL, ordinal INTEGER NOT NULL, label TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(snapshot,ordinal)) WITHOUT ROWID",
            "CREATE TABLE diagnostic_evidence (snapshot TEXT NOT NULL, ordinal INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(snapshot,ordinal)) WITHOUT ROWID",
        ),
        (
            observation_api.OUTBOX_SCHEMA,
            # Evidence retained from an earlier R3.1 preview is historical.
            """UPDATE diagnostic_evidence SET payload=json_set(payload,
                '$.position', (SELECT seq FROM diagnostic_snapshots WHERE id=snapshot),
                '$.historical', json('true'), '$.transition',
                CASE json_extract(payload,'$.kind') WHEN 'system.log_error' THEN 'point' ELSE 'measurement' END)
                WHERE json_type(payload,'$.position') IS NULL""",
        ),
    ),
)

DESCRIPTOR = Manifest(
    "system",
    1,
    ("module_health", "system_diagnostics"),
    builtin=True,
    schema=SYSTEM_SCHEMA,
    provider="marvin.system.module",
    **observation_api.manifest_fields(),
    permissions=(
        Permission("operations", "Планы системных операций", "control"),
        Permission(
            "system_inventory",
            "Диагностика оборудования, программ и состояния Windows",
            "read",
        ),
        Permission(
            "system_network",
            "Сетевые адреса, соединения и локальная проверка доступности",
            "read",
        ),
        Permission(
            "system_event_metadata",
            "Метаданные событий системного журнала Windows",
            "read",
        ),
    ),
    ui=(
        "Система",
        "Диагностика Windows",
        "Оборудование, ресурсы и состояние Windows",
        "WINDOWS",
        "cpu",
    ),
)
