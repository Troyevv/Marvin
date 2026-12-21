"""Profile-owned records. Projection replay never drops these tables."""

# Keep the two legacy index dimensions alongside the event so get_elite_state
# can read counts without decoding every historical Journal payload.
MIGRATION = (
    "CREATE TABLE legacy_dimensions (seq INTEGER PRIMARY KEY REFERENCES observations(seq), system TEXT, ship TEXT)",
    """INSERT INTO legacy_dimensions SELECT seq,json_extract(CAST(raw AS TEXT),'$.StarSystem'),
       json_extract(CAST(raw AS TEXT),'$.Ship') FROM observations WHERE kind='event' AND json_valid(CAST(raw AS TEXT))""",
    """CREATE TRIGGER index_legacy_dimensions AFTER INSERT ON observations
       WHEN NEW.kind='event' AND json_valid(CAST(NEW.raw AS TEXT)) BEGIN
       INSERT INTO legacy_dimensions VALUES(NEW.seq,json_extract(CAST(NEW.raw AS TEXT),'$.StarSystem'),
       json_extract(CAST(NEW.raw AS TEXT),'$.Ship')); END""",
    "CREATE TABLE knowledge_categories (id TEXT PRIMARY KEY)",
    """INSERT INTO knowledge_categories VALUES ('raw_trader'),('manufactured_trader'),('encoded_trader'),
       ('farming_site'),('combat_zone'),('engineer'),('ship_shop'),('module_shop'),('exobiology'),('favorite_place'),('note')""",
    """CREATE TABLE knowledge_entries (
       id TEXT PRIMARY KEY, revision INTEGER NOT NULL, category TEXT NOT NULL REFERENCES knowledge_categories(id), place TEXT NOT NULL, title_key TEXT NOT NULL,
       content TEXT NOT NULL, archived INTEGER NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)""",
    "CREATE INDEX knowledge_place ON knowledge_entries(category,place,archived)",
    """CREATE TABLE knowledge_terms (id TEXT REFERENCES knowledge_entries(id), kind TEXT, term TEXT,
       PRIMARY KEY(id,kind,term))""",
    "CREATE INDEX knowledge_search ON knowledge_terms(kind,term,id)",
    """CREATE TABLE knowledge_history (id TEXT REFERENCES knowledge_entries(id), revision INTEGER,
       content TEXT NOT NULL, archived INTEGER NOT NULL, changed TEXT NOT NULL, PRIMARY KEY(id,revision))""",
    """CREATE TABLE knowledge_sources (id TEXT,revision INTEGER,kind TEXT NOT NULL,url TEXT,description TEXT,
       verification TEXT NOT NULL,observed_at TEXT,verified_at TEXT,PRIMARY KEY(id,revision),
       FOREIGN KEY(id,revision) REFERENCES knowledge_history(id,revision))""",
    "CREATE TABLE knowledge_requests (key TEXT PRIMARY KEY, digest TEXT NOT NULL, response TEXT NOT NULL)",
    """CREATE TABLE game_reports (id TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL,
       revision INTEGER NOT NULL, metadata TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE game_report_items (report TEXT REFERENCES game_reports(id) ON DELETE CASCADE, section TEXT, kind TEXT,
       owner TEXT, object TEXT, value TEXT NOT NULL, evidence TEXT NOT NULL,
       PRIMARY KEY(report,section,kind,owner,object))""",
    "CREATE INDEX query_history_action ON game_history(edition,scope,action,ordering)",
)

# Private links are not knowledge_entries: the public notebook has no game scope.
GALAXY_NOTES = (
    """CREATE TABLE knowledge_galaxy (
       seq INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL,
       kind TEXT NOT NULL CHECK(kind IN ('history','favorite','last')),
       identity TEXT NOT NULL, content TEXT NOT NULL, updated TEXT NOT NULL,
       UNIQUE(scope,kind,identity))""",
    "CREATE INDEX knowledge_recent ON knowledge_galaxy(scope,kind,seq DESC)",
)

SURFACE_NOTES = (
    """CREATE TABLE knowledge_surface (
        scope TEXT NOT NULL, address TEXT NOT NULL, body TEXT NOT NULL, genus TEXT NOT NULL,
        PRIMARY KEY(scope,address,body,genus)) WITHOUT ROWID""",
)

EXPEDITION_NOTES = (
    """CREATE TABLE knowledge_expeditions (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, name TEXT NOT NULL,
        started TEXT NOT NULL, ended TEXT, goal INTEGER CHECK(goal>0),
        CHECK(ended IS NULL OR ended>=started))""",
    "CREATE UNIQUE INDEX expedition_active ON knowledge_expeditions(scope) WHERE ended IS NULL",
    "CREATE INDEX expedition_history ON knowledge_expeditions(scope,started)",
)


ENGINEERING_PLANS = (
    """CREATE TABLE engineering_plans (
       scope TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
       content TEXT NOT NULL, PRIMARY KEY(scope,id))""",
    """CREATE TABLE engineering_focus (
       scope TEXT PRIMARY KEY, plan TEXT, revision INTEGER NOT NULL)""",
    """CREATE TABLE engineering_history (
       scope TEXT NOT NULL, plan TEXT NOT NULL, revision INTEGER NOT NULL, content TEXT NOT NULL,
       PRIMARY KEY(scope,plan,revision))""",
    """CREATE TABLE engineering_receipts (
       scope TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL, response TEXT NOT NULL,
       PRIMARY KEY(scope,key))""",
)

ACTIVITY_PLANS = (
    """CREATE TABLE activity_plans(
       scope TEXT NOT NULL, revision INTEGER NOT NULL, request TEXT NOT NULL,
       digest TEXT NOT NULL, content TEXT NOT NULL,
       PRIMARY KEY(scope,revision), UNIQUE(scope,request)) WITHOUT ROWID""",
    """CREATE INDEX plan_port ON entities(edition,scope,lower(json_extract(data,'$.StarSystem')),
       lower(json_extract(data,'$.StationName'))) WHERE section='stations'""",
    """CREATE INDEX plan_changes ON game_history(edition,scope,seq)
       WHERE section IN ('missions','visits','stations')""",
    """CREATE INDEX plan_candidates ON entities(edition,scope,object) WHERE section='missions'
       AND owner='' AND json_extract(data,'$.status') IN ('active','complete')""",
)

# v10 allowed only the last edition in each scope to be live. Older "active"
# entries are historical (completion is derived), never resurrect them.
ACTIVITY_HEADS = (
    "ALTER TABLE activity_plans ADD COLUMN head INTEGER NOT NULL DEFAULT 0",
    """UPDATE activity_plans SET head=1 WHERE (scope,revision) IN
       (SELECT scope,max(revision) FROM activity_plans GROUP BY scope)""",
    """CREATE UNIQUE INDEX plan_head ON activity_plans(scope,json_extract(content,'$.plan_id'))
       WHERE head=1""",
    """CREATE UNIQUE INDEX plan_active ON activity_plans(scope)
       WHERE head=1 AND json_extract(content,'$.status')='active'""",
)
