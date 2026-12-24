from marvin.core.observations import WATERMARK_SCHEMA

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
        (
            """CREATE TABLE briefing_requests (
               id TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL,
               day TEXT NOT NULL, trigger TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
               max_attempts INTEGER NOT NULL, retry_at REAL NOT NULL, receiver TEXT, token_hash TEXT,
               published_id TEXT, notify INTEGER NOT NULL DEFAULT 0)""",
            """CREATE UNIQUE INDEX one_briefing_request ON briefing_requests ((1))
               WHERE state IN ('waiting','sending','retry','delivered','running')""",
        ),
        (
            WATERMARK_SCHEMA,
            """CREATE TABLE significant_events (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, source_id TEXT NOT NULL, digest TEXT NOT NULL,
                kind TEXT NOT NULL, category TEXT NOT NULL, subject TEXT NOT NULL, observed REAL NOT NULL,
                expires REAL NOT NULL, body TEXT NOT NULL, created REAL NOT NULL, transition TEXT NOT NULL,
                priority INTEGER NOT NULL, state TEXT NOT NULL, due REAL NOT NULL, deliver_by REAL NOT NULL,
                attempts INTEGER DEFAULT 0, first_sent REAL, reply_by REAL, receiver TEXT, grant_id TEXT,
                source_grant TEXT, message_id TEXT, operation_id TEXT, plan_digest TEXT, UNIQUE(provider,source_id))""",
            "CREATE INDEX significant_due ON significant_events(state,due,priority)",
            "CREATE TABLE episodes (provider TEXT,kind TEXT,subject TEXT,active INTEGER,since REAL,PRIMARY KEY(provider,kind,subject))",
            """CREATE TABLE delegations (id TEXT PRIMARY KEY,event_id TEXT NOT NULL UNIQUE,task_id TEXT,
                reason TEXT NOT NULL, model TEXT,effort TEXT,state TEXT NOT NULL,created REAL NOT NULL,
                deadline REAL NOT NULL,finished REAL,result TEXT,error TEXT)""",
            "ALTER TABLE requests ADD COLUMN parent_event_id TEXT",
        ),
        (
            """CREATE TABLE discovery_research(id TEXT PRIMARY KEY,request_key TEXT UNIQUE,repo TEXT NOT NULL,
                category TEXT NOT NULL,grant_id TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL,
                version INTEGER NOT NULL,state TEXT NOT NULL,digest TEXT,discovery_id TEXT)""",
            """CREATE TABLE discovery_queue(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL UNIQUE,repo TEXT NOT NULL,
                category TEXT NOT NULL,body TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
                notify INTEGER NOT NULL,grant_id TEXT NOT NULL,handoff TEXT,delegation_id TEXT,task_id TEXT,pr_url TEXT)""",
            """CREATE TABLE discovery_decisions(discovery_id TEXT NOT NULL,state TEXT NOT NULL,at REAL NOT NULL)""",
            "CREATE INDEX discovery_states ON discovery_queue(state,created)",
            "CREATE INDEX research_budget ON discovery_research(created)",
        ),
        (
            "ALTER TABLE discovery_queue ADD COLUMN evidence_key TEXT",
            "CREATE INDEX discovery_evidence ON discovery_queue(evidence_key)",
        ),
        (
            "ALTER TABLE significant_events ADD COLUMN briefing_digest TEXT",
            "ALTER TABLE significant_events ADD COLUMN briefing_id TEXT",
            "ALTER TABLE significant_events ADD COLUMN briefing_received TEXT",
        ),
        (
            "ALTER TABLE significant_events ADD COLUMN investigated_at REAL",
        ),
        (
            "ALTER TABLE significant_events ADD COLUMN executor_source TEXT",
            "ALTER TABLE requests ADD COLUMN presentation TEXT",
        ),
        ("ALTER TABLE briefings ADD COLUMN displayed_at REAL",),
        (
            "ALTER TABLE requests ADD COLUMN first_attempt_at REAL",
            "ALTER TABLE briefing_requests ADD COLUMN first_attempt_at REAL",
            "ALTER TABLE briefing_requests ADD COLUMN delivered_at REAL",
            "ALTER TABLE briefing_requests ADD COLUMN started_at REAL",
            "ALTER TABLE significant_events ADD COLUMN first_attempt_at REAL",
            "ALTER TABLE significant_events ADD COLUMN delivered_at REAL",
        ),
        (
            "ALTER TABLE significant_events ADD COLUMN work_request_id TEXT",
            "ALTER TABLE significant_events ADD COLUMN work_digest TEXT",
            "CREATE INDEX significant_work ON significant_events(work_request_id) WHERE state='pending_work'",
        ),
        (
            "ALTER TABLE discovery_queue RENAME TO github_queue",
            """CREATE TABLE discovery_queue(
                id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL UNIQUE,repo TEXT,category TEXT NOT NULL,
                body TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
                notify INTEGER NOT NULL,grant_id TEXT NOT NULL,handoff TEXT,delegation_id TEXT,
                task_id TEXT,pr_url TEXT,evidence_key TEXT,
                source TEXT NOT NULL DEFAULT 'github',kind TEXT NOT NULL DEFAULT 'research',
                subject_ref TEXT,report_message_id TEXT,observed_at REAL,
                CHECK ((source='github' AND repo IS NOT NULL) OR
                       (source='steam' AND repo IS NULL AND notify=0 AND handoff IS NULL AND
                        subject_ref IS NOT NULL AND report_message_id IS NOT NULL)))""",
            """INSERT INTO discovery_queue(rowid,id,fingerprint,repo,category,body,state,created,updated,
                   notify,grant_id,handoff,delegation_id,task_id,pr_url,evidence_key)
               SELECT rowid,* FROM github_queue""",
            "DROP TABLE github_queue",
            "CREATE INDEX discovery_states ON discovery_queue(state,created)",
            "CREATE INDEX discovery_evidence ON discovery_queue(evidence_key)",
            "CREATE INDEX discovery_sources ON discovery_queue(source,created)",
        ),
        (
            "ALTER TABLE discovery_queue RENAME TO previous_findings",
            """CREATE TABLE discovery_queue(
                id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL UNIQUE,repo TEXT,category TEXT NOT NULL,
                body TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
                notify INTEGER NOT NULL,grant_id TEXT NOT NULL,handoff TEXT,delegation_id TEXT,
                task_id TEXT,pr_url TEXT,evidence_key TEXT,
                source TEXT NOT NULL DEFAULT 'github',kind TEXT NOT NULL DEFAULT 'research',
                subject_ref TEXT,report_message_id TEXT,observed_at REAL,
                CHECK ((source='github' AND repo IS NOT NULL) OR
                       (source IN ('steam','server') AND repo IS NULL AND (source='server' OR notify=0)
                        AND handoff IS NULL AND subject_ref IS NOT NULL AND report_message_id IS NOT NULL)))""",
            """INSERT INTO discovery_queue(rowid,id,fingerprint,repo,category,body,state,created,updated,
                   notify,grant_id,handoff,delegation_id,task_id,pr_url,evidence_key,source,kind,subject_ref,
                   report_message_id,observed_at) SELECT rowid,* FROM previous_findings""",
            "DROP TABLE previous_findings",
            "CREATE INDEX discovery_states ON discovery_queue(state,created)",
            "CREATE INDEX discovery_evidence ON discovery_queue(evidence_key)",
            "CREATE INDEX discovery_sources ON discovery_queue(source,created)",
        ),
    ),
)
