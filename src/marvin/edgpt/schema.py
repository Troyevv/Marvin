"""EDGPT v2. seq is the local, committed observation order, across both inputs."""

MIGRATION = (
    """CREATE TABLE journal_sources (
        id INTEGER PRIMARY KEY, directory TEXT NOT NULL UNIQUE, import_id TEXT NOT NULL,
        last_poll TEXT)""",
    """CREATE TABLE generations (
        id INTEGER PRIMARY KEY, header_hash BLOB NOT NULL, origin INTEGER NOT NULL REFERENCES journal_sources(id),
        filename TEXT NOT NULL, offset INTEGER NOT NULL DEFAULT 0,
        context TEXT NOT NULL DEFAULT '{}', events INTEGER NOT NULL DEFAULT 0,
        damaged INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX generation_header ON generations(header_hash,offset DESC)",
    """CREATE TABLE journal_files (
        source INTEGER NOT NULL REFERENCES journal_sources(id), name TEXT NOT NULL, generation INTEGER REFERENCES generations(id),
        signature TEXT, scan_id TEXT, pending INTEGER NOT NULL DEFAULT 0, error TEXT,
        PRIMARY KEY(source,name))""",
    "CREATE INDEX journal_scan ON journal_files(scan_id,name) WHERE scan_id IS NOT NULL",
    """CREATE TABLE observations (
        seq INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('event','snapshot','damaged')), source INTEGER NOT NULL REFERENCES journal_sources(id),
        filename TEXT NOT NULL, generation INTEGER REFERENCES generations(id), position INTEGER, end_offset INTEGER,
        prefix_hash BLOB, event TEXT, source_time TEXT, observed_at TEXT NOT NULL,
        environment TEXT, commander TEXT, epoch TEXT, session TEXT, raw BLOB NOT NULL,
        error TEXT, UNIQUE(generation,end_offset))""",
    "CREATE INDEX observation_event ON observations(event,source_time)",
    "CREATE INDEX observation_scope ON observations(environment,commander,epoch,session,seq)",
    "CREATE INDEX observation_kind ON observations(kind,seq)",
    "CREATE VIEW raw_events AS SELECT * FROM observations WHERE kind='event'",
    "CREATE VIEW raw_snapshots AS SELECT * FROM observations WHERE kind='snapshot'",
    "CREATE VIEW read_errors AS SELECT * FROM observations WHERE kind='damaged'",
    """CREATE TABLE sidecars (
        source INTEGER NOT NULL REFERENCES journal_sources(id), name TEXT NOT NULL, signature TEXT, digest BLOB,
        latest INTEGER REFERENCES observations(seq), observed_at TEXT NOT NULL, status TEXT NOT NULL,
        PRIMARY KEY(source,name))""",
    """CREATE TABLE source_diagnostics (
        id INTEGER PRIMARY KEY, source INTEGER NOT NULL REFERENCES journal_sources(id), name TEXT NOT NULL,
        message TEXT NOT NULL, opened_at TEXT NOT NULL, resolved_at TEXT)""",
    "CREATE UNIQUE INDEX open_diagnostic ON source_diagnostics(source,name) WHERE resolved_at IS NULL",
    """CREATE TABLE snapshot_heartbeats (
        source INTEGER NOT NULL REFERENCES journal_sources(id), name TEXT NOT NULL, snapshot INTEGER NOT NULL REFERENCES observations(seq), observed_at TEXT NOT NULL)""",
    """CREATE TABLE replay_cursors (
        consumer TEXT NOT NULL, version INTEGER NOT NULL, seq INTEGER NOT NULL,
        PRIMARY KEY(consumer,version))""",
    """CREATE TABLE observation_gaps (
        source INTEGER NOT NULL REFERENCES journal_sources(id), last_poll TEXT NOT NULL, resumed TEXT NOT NULL)""",
)
