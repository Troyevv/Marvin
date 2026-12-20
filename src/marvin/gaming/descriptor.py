from marvin.core.observations import OUTBOX_SCHEMA, EventKind, Facts
from marvin.core.contract import Manifest, Permission

from .protocol.models import Key, Number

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
        (
            """CREATE TABLE connections(
                id TEXT PRIMARY KEY, game TEXT NOT NULL, adapter TEXT NOT NULL, target TEXT NOT NULL,
                permit TEXT NOT NULL, epoch TEXT NOT NULL, checkpoint TEXT, UNIQUE(game,adapter,target))""",
            """CREATE VIEW gaming_registry AS
                SELECT id,game,'save' AS adapter,profile AS binding FROM sources
                UNION ALL SELECT id,game,adapter,target FROM connections""",
            """CREATE TABLE live_facts(
                source TEXT, stream_epoch TEXT, position INTEGER, branch TEXT, subject TEXT,
                campaign TEXT, session TEXT, segment TEXT,
                kind TEXT, occurred INTEGER, body TEXT NOT NULL,
                PRIMARY KEY(source,stream_epoch,position))""",
            "CREATE INDEX live_source ON live_facts(source)",
            "CREATE INDEX live_history ON live_facts(source,branch,occurred)",
            """CREATE TABLE live_state(
                source TEXT, subject TEXT, body TEXT NOT NULL, PRIMARY KEY(source,subject))""",
            """CREATE TABLE live_anchor(
                source TEXT, subject TEXT, body TEXT NOT NULL, PRIMARY KEY(source,subject))""",
            OUTBOX_SCHEMA,
        ),
    ),
)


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
