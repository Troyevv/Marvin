SCHEMA = (
    0x4D5604,
    (
        (
            "CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
            """CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL,
       category TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, severity TEXT NOT NULL,
       observed REAL, received REAL NOT NULL, summary TEXT NOT NULL, value REAL,
       revision INTEGER NOT NULL, completeness TEXT NOT NULL, ttl INTEGER NOT NULL, UNIQUE(event_id,revision))""",
            "CREATE INDEX event_category ON events(category, seq)",
        ),
        (
            "CREATE TABLE briefings (id TEXT PRIMARY KEY, generated REAL NOT NULL, received TEXT NOT NULL, report TEXT NOT NULL)",
            "CREATE TABLE alerts (id TEXT PRIMARY KEY, expires REAL NOT NULL, body TEXT NOT NULL)",
            "CREATE TABLE requests (id TEXT PRIMARY KEY, device TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL, question TEXT NOT NULL, answer TEXT)",
        ),
        ("ALTER TABLE briefings ADD COLUMN observation_limits TEXT",),
        (
            "ALTER TABLE requests ADD COLUMN delivered_at REAL",
            "ALTER TABLE requests ADD COLUMN started_at REAL",
            "ALTER TABLE requests ADD COLUMN answered_at REAL",
            "ALTER TABLE requests ADD COLUMN rich TEXT",
            "ALTER TABLE requests ADD COLUMN notice TEXT",
            "UPDATE requests SET notice='history' WHERE state='answered'",
        ),
    ),
)
