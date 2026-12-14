from marvin.core.contract import Manifest, Permission

from marvin.core.observations import OUTBOX_SCHEMA, EventKind
from .transitions import Cluster, NetworkLoss
from .contracts import ErrorFacts, FolderGrowthFacts, FreeSpaceDropFacts, HealthFacts, LoadFacts, ResourceFacts, VolumeFacts
from .file_analytics_migration import FILE_ANALYTICS_MIGRATION, INDEX_DATABASE
from .analysis_events import KIND as FILE_ANALYSIS_COMPLETED, FileAnalysisFacts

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
            OUTBOX_SCHEMA,
            # Evidence retained from an earlier R3.1 preview is historical.
            """UPDATE diagnostic_evidence SET payload=json_set(payload,
                '$.position', (SELECT seq FROM diagnostic_snapshots WHERE id=snapshot),
                '$.historical', json('true'), '$.transition',
                CASE json_extract(payload,'$.kind') WHEN 'system.log_error' THEN 'point' ELSE 'measurement' END)
                WHERE json_type(payload,'$.position') IS NULL""",
        ),
        (
            "CREATE TABLE file_scans(id TEXT PRIMARY KEY, selection TEXT NOT NULL, summary TEXT NOT NULL)",
            "CREATE TABLE file_entries(scan TEXT NOT NULL,path TEXT NOT NULL,bytes INTEGER NOT NULL,provider TEXT,identity TEXT NOT NULL,PRIMARY KEY(scan,path)) WITHOUT ROWID",
            "CREATE INDEX file_entries_size ON file_entries(scan,bytes DESC,path)",
            "CREATE TABLE file_scan_progress(id TEXT PRIMARY KEY,selection TEXT NOT NULL,entries INTEGER NOT NULL)",
            "CREATE TABLE file_material(operation_id TEXT NOT NULL,ordinal INTEGER NOT NULL,content BLOB,original BLOB,after_identity TEXT,outcome TEXT,reason TEXT,estimated INTEGER,free_delta INTEGER,PRIMARY KEY(operation_id,ordinal)) WITHOUT ROWID",
        ),
        (
            "CREATE TABLE file_replace_intent(operation_id TEXT NOT NULL,ordinal INTEGER NOT NULL,staged TEXT NOT NULL,original_hash TEXT NOT NULL,stage_name TEXT,PRIMARY KEY(operation_id,ordinal)) WITHOUT ROWID",
            "CREATE TABLE cleanup_targets(operation_id TEXT NOT NULL,ordinal INTEGER NOT NULL,path TEXT NOT NULL,bytes INTEGER NOT NULL,provider TEXT NOT NULL,identity TEXT NOT NULL,parent TEXT NOT NULL,physical TEXT,outcome TEXT,reason TEXT,PRIMARY KEY(operation_id,ordinal)) WITHOUT ROWID",
            "CREATE INDEX cleanup_outcome ON cleanup_targets(operation_id,outcome)",
        ),
        (
            "CREATE TABLE monitor_episodes(kind TEXT,subject TEXT,active INTEGER,PRIMARY KEY(kind,subject)) WITHOUT ROWID",
            "CREATE TABLE monitor_settings(category TEXT PRIMARY KEY,enabled INTEGER NOT NULL)",
            "CREATE TABLE process_minutes(minute INTEGER,pid INTEGER,born REAL,name TEXT,cpu REAL,ram INTEGER,io REAL,PRIMARY KEY(minute,pid,born)) WITHOUT ROWID",
            "CREATE INDEX process_history ON process_minutes(name COLLATE NOCASE,minute)",
            "CREATE TABLE process_events(observed REAL,pid INTEGER,born REAL,name TEXT,kind TEXT)",
        ),
        (
            "CREATE TABLE scan_measurements(job TEXT PRIMARY KEY,scope TEXT NOT NULL,entries INTEGER NOT NULL,elapsed REAL NOT NULL,rate REAL,observed REAL NOT NULL,phases TEXT NOT NULL)",
            "CREATE INDEX scan_measured ON scan_measurements(observed)",
            "CREATE TABLE process_hours(hour INTEGER,pid INTEGER,born REAL,name TEXT,cpu REAL,ram INTEGER,io REAL,observed INTEGER,PRIMARY KEY(hour,pid,born)) WITHOUT ROWID",
        ),
        FILE_ANALYTICS_MIGRATION,
    ),
)

DESCRIPTOR = Manifest(
    "system",
    1,
    ("module_health", "system_diagnostics"),
    builtin=True,
    schema=SYSTEM_SCHEMA,
    auxiliary_databases=(INDEX_DATABASE,),
    provider="marvin.system.module",
    event_kinds=(
        EventKind("system.network_degraded", "system", "system_network", ("entered", "cleared"), NetworkLoss),
        EventKind("system.log_error_cluster", "system", "system_event_metadata", ("point",), Cluster),
        EventKind("system.disk_health_degraded", "system", "system_inventory", ("entered", "cleared"), HealthFacts),
        EventKind(FILE_ANALYSIS_COMPLETED, "system", "system_file_metadata", ("point",), FileAnalysisFacts, scoped=True),
        EventKind("system.folder_growth", "system", "system_file_metadata", ("point",), FolderGrowthFacts, scoped=True),
        EventKind("system.free_space_drop", "system", "system_inventory", ("point",), FreeSpaceDropFacts),
        EventKind("system.resource_alert", "system", "system_inventory", ("entered", "cleared"), ResourceFacts),
        EventKind("system.process_growth", "system", "system_app_inventory", ("entered", "cleared"), ResourceFacts),
        EventKind(
            "system.volume_space",
            "system",
            "system_inventory",
            ("measurement",),
            VolumeFacts,
        ),
        EventKind(
            "system.cpu_load", "system", "system_inventory", ("measurement",), LoadFacts
        ),
        EventKind(
            "system.disk_health",
            "system",
            "system_inventory",
            ("measurement",),
            HealthFacts,
        ),
        EventKind(
            "system.log_error",
            "system",
            "system_event_metadata",
            ("point",),
            ErrorFacts,
        ),
    ),
    permissions=(
        Permission("system_app_inventory", "Процессы и программы, включая пути запуска", "read"),
        Permission("system_command", "CMD и PowerShell с локальным подтверждением команды или сессии", "control"),
        Permission("system_command_admin", "Административные команды с подтверждением и UAC", "control"),
        Permission("system_app_control", "Управление приложениями и процессами по плану", "control"),
        Permission("system_file_metadata", "Метаданные файлов в разрешённых областях", "read"),
        Permission("system_file_analysis", "Немедленный ресурсоёмкий анализ файлов по запросу MCP", "control"),
        Permission("system_file_read", "Содержимое файла по разовому согласию", "read"),
        Permission("system_file_changes", "Файловые операции и очистка по плану", "control"),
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
