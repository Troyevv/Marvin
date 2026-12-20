from marvin.core.contract import Manifest, Permission

READ = "gaming_read"
JOB = "gaming_import"

SCHEMA = (
    0x4D5608,
    (
        (
            "CREATE TABLE installations(game TEXT PRIMARY KEY, root TEXT NOT NULL)",
            """CREATE TABLE sources(
        id TEXT PRIMARY KEY, game TEXT NOT NULL, root TEXT NOT NULL, identity TEXT NOT NULL,
        profile TEXT NOT NULL, budget TEXT NOT NULL, backup TEXT NOT NULL,
        automatic INTEGER DEFAULT 1, remote INTEGER DEFAULT 0,
        latest TEXT, stamp TEXT, rejected TEXT, failure TEXT,
        UNIQUE(game,root))""",
            """CREATE TABLE snapshots(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, digest TEXT NOT NULL,
        metadata TEXT NOT NULL, projection BLOB NOT NULL, UNIQUE(source,digest))""",
            """CREATE TABLE decisions(
        grant_id TEXT, key TEXT, source TEXT, decision TEXT, PRIMARY KEY(grant_id,key))""",
        ),
        (
            "ALTER TABLE sources ADD COLUMN limited TEXT",
            "ALTER TABLE sources ADD COLUMN remote_epoch INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "ALTER TABLE sources ADD COLUMN detected TEXT",
            "ALTER TABLE sources ADD COLUMN detail TEXT",
        ),
    ),
)

DESCRIPTOR = Manifest(
    "gaming",
    1,
    ("snapshots",),
    schema=SCHEMA,
    default_enabled=False,
    provider="marvin.gaming.module",
    permissions=(Permission(READ, "Gaming · игры, снимки и разрешённые сверки", "read"),),
    ui=("Gaming", "Marvin Gaming", "Игры, источники данных и снимки сохранений", "GAMING", "gaming"),
)
