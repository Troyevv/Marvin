from .observations import OUTBOX_SCHEMA

CORE_SCHEMA = (
        0x4D5601,
        (
            (
                "CREATE TABLE jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, params TEXT NOT NULL, state TEXT NOT NULL, checkpoint INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL)",
                "CREATE TABLE audit (id INTEGER PRIMARY KEY, at TEXT NOT NULL, event TEXT NOT NULL, object_id TEXT NOT NULL)",
                "CREATE TABLE messages (id TEXT PRIMARY KEY, payload TEXT NOT NULL, delivery TEXT NOT NULL)",
            ),
            (
                "ALTER TABLE jobs ADD COLUMN request_key TEXT",
                "CREATE UNIQUE INDEX job_retry ON jobs(owner,request_key)",
            ),
            (
                "CREATE TABLE observed_grants (grant_name TEXT PRIMARY KEY, enabled INTEGER NOT NULL)",
                "CREATE TABLE module_policy (name TEXT PRIMARY KEY, enabled INTEGER NOT NULL)",
                "CREATE TABLE operations (id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, request_key TEXT NOT NULL, payload TEXT NOT NULL, manifest TEXT NOT NULL, digest TEXT NOT NULL, epoch INTEGER NOT NULL, state TEXT NOT NULL, error TEXT, task_id TEXT UNIQUE REFERENCES jobs(id), decision_hash TEXT, decision_at TEXT, UNIQUE(owner,kind,request_key))",
                "CREATE TABLE operation_steps (operation_id TEXT NOT NULL, ordinal INTEGER NOT NULL, state TEXT NOT NULL, PRIMARY KEY(operation_id,ordinal))",
            ),
            (
                "CREATE TABLE local_preferences (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
                "CREATE TABLE expired_messages (id TEXT PRIMARY KEY, digest TEXT NOT NULL, delivery TEXT NOT NULL)",
                "CREATE INDEX audit_event_object ON audit(event,object_id)",
                "CREATE INDEX messages_delivery ON messages(delivery)",
            ),
            ("CREATE TABLE message_revisions (id TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(id, revision))",),
            (OUTBOX_SCHEMA,
             """CREATE TABLE operation_proposals (operation_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
                event_id TEXT UNIQUE NOT NULL, source TEXT NOT NULL, observed REAL NOT NULL, reason TEXT NOT NULL)"""),
        ),
    )

SYSTEM_SCHEMA = (
        0x4D5603,
        (
            (
                "CREATE TABLE module_health (module TEXT PRIMARY KEY, started TEXT NOT NULL)",
            ),
            (
                "CREATE TABLE marker_recovery (operation_id TEXT NOT NULL, digest TEXT NOT NULL, slot TEXT NOT NULL, before_value INTEGER, PRIMARY KEY(operation_id,slot))",
            ),
        ),
    )
