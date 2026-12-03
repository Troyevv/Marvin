"""Derived EDGPT schema. All projection rows belong to a replaceable edition."""

TABLES = {
    "snapshot_links": """snapshot INTEGER, marker INTEGER, scope TEXT, session TEXT, PRIMARY KEY(edition,snapshot)""",
    "pilots": """world TEXT, fid TEXT, epoch TEXT, session TEXT, ship TEXT, vehicle TEXT,
                 market TEXT, system TEXT, closed INTEGER DEFAULT 0, seq INTEGER,
                 PRIMARY KEY(edition,world,fid)""",
    "sessions": """scope TEXT, id TEXT, first_seq INTEGER, last_seq INTEGER, closed INTEGER,
                   ship TEXT, event_count INTEGER, PRIMARY KEY(edition,scope,id)""",
    "entities": """scope TEXT, section TEXT, owner TEXT, object TEXT, data TEXT, seq INTEGER,
                   quality TEXT, field_sources TEXT, PRIMARY KEY(edition,scope,section,owner,object)""",
    "stock": """scope TEXT, container TEXT, item TEXT, count INTEGER, delta INTEGER,
                seq INTEGER, PRIMARY KEY(edition,scope,container,item)""",
    "balances": """scope TEXT, credits INTEGER, seq INTEGER, PRIMARY KEY(edition,scope)""",
    "ledger": """scope TEXT, session TEXT, seq INTEGER, kind TEXT, amount INTEGER, balance INTEGER,
                 PRIMARY KEY(edition,seq)""",
    "game_history": """scope TEXT, session TEXT, seq INTEGER, ordering TEXT, section TEXT, object TEXT,
                       action TEXT, details TEXT, significant INTEGER, data_seq INTEGER,
                       PRIMARY KEY(edition,seq,section,object)""",
}
MIGRATION = (
    """CREATE TABLE projection_control (
        id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER, active INTEGER, revision INTEGER,
        last_key TEXT, target INTEGER, building INTEGER, cursor TEXT, processing_version INTEGER, replay_revision INTEGER)""",
    "INSERT INTO projection_control VALUES(1,0,0,0,'',NULL,NULL,'',0,0)",
    "CREATE TABLE live_observations(seq INTEGER PRIMARY KEY REFERENCES observations(seq), published INTEGER NOT NULL DEFAULT 0)",
    """CREATE TABLE journal_order(seq INTEGER PRIMARY KEY REFERENCES observations(seq),
        generation INTEGER, ordering TEXT NOT NULL UNIQUE)""",
    "CREATE TABLE stream_clocks(generation INTEGER PRIMARY KEY, stamp TEXT NOT NULL)",
    "CREATE INDEX stream_order ON journal_order(generation,seq DESC)",
    "CREATE INDEX correlate_snapshot ON observations(source,event,source_time,kind)",
    *[
        f"CREATE TABLE {name}(edition INTEGER NOT NULL, {columns})"
        for name, columns in TABLES.items()
    ],
    "CREATE INDEX history_period ON game_history(edition,scope,ordering)",
    "CREATE INDEX history_object ON game_history(edition,scope,section,object,ordering)",
    "CREATE INDEX history_session ON game_history(edition,scope,session,ordering)",
    "CREATE INDEX significant_events ON game_history(edition,seq) WHERE significant=1",
    "CREATE INDEX ledger_session ON ledger(edition,scope,session)",
)
