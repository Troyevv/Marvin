"""One serialized connection per store. Online backups include committed WAL pages."""

import hashlib
import os
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from marvin.edgpt.schema import MIGRATION as EDGPT_MIGRATION

from .models import Receipt, now

from marvin.dot.schema import SCHEMA as DOT_SCHEMA

SCHEMAS = {
    "dot": DOT_SCHEMA,
    "core": (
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
        ),
    ),
    "codex": (
        0x4D5604,
        ((
            "CREATE TABLE turns (task TEXT PRIMARY KEY, session TEXT NOT NULL, thread TEXT, account TEXT NOT NULL, model TEXT NOT NULL, image INTEGER NOT NULL, created TEXT NOT NULL, result TEXT)",
            "CREATE INDEX turns_session ON turns(session)",
            "CREATE TABLE preferences (name TEXT PRIMARY KEY, value TEXT)",
        ),),
    ),
    "edgpt": (
        0x4D5602,
        (
            (
                "CREATE TABLE source_health (source TEXT PRIMARY KEY, available INTEGER NOT NULL, modified_ns INTEGER, size INTEGER, observed TEXT NOT NULL, revision INTEGER NOT NULL)",
            ),
            EDGPT_MIGRATION,
        ),
    ),
    "system": (
        0x4D5603,
        (
            (
                "CREATE TABLE module_health (module TEXT PRIMARY KEY, started TEXT NOT NULL)",
            ),
            (
                "CREATE TABLE marker_recovery (operation_id TEXT NOT NULL, digest TEXT NOT NULL, slot TEXT NOT NULL, before_value INTEGER, PRIMARY KEY(operation_id,slot))",
            ),
        ),
    ),
}


def verified(db):
    if db.execute("pragma quick_check").fetchall()[0][0] != "ok":
        raise ValueError("Ошибка целостности SQLite")


def snapshot(db, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(fd)
    try:
        with closing(sql.connect(name)) as dst:
            db.backup(dst, pages=256)
            verified(dst)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class Store:
    def __init__(self, profile: Path, name: str):
        if sql.sqlite_version_info < (3, 51, 3):
            raise RuntimeError(
                f"Требуется SQLite 3.51.3+; обнаружена {sql.sqlite_version}"
            )
        self.name = name
        self.path = profile / (name + ".sqlite")
        self.lock = threading.RLock()
        self.db = sql.connect(str(self.path), check_same_thread=False, timeout=3)
        self.db.row_factory = sql.Row
        ident, migrations = SCHEMAS[name]
        try:
            version = self.db.execute("pragma user_version").fetchone()[0]
            actual = self.db.execute("pragma application_id").fetchone()[0]
            populated = self.db.execute(
                "SELECT 1 FROM sqlite_master LIMIT 1"
            ).fetchone()
            foreign = actual != ident and (actual or version or populated)
            if foreign or version > len(migrations):
                raise ValueError(f"Несовместимая схема {name}; исходная БД сохранена")
            if self.db.execute("pragma journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Для профиля требуется поддержка SQLite WAL")
            self.db.execute("pragma synchronous=FULL")
            if name == "edgpt":
                self.db.execute("pragma foreign_keys=ON")
            if version and version < len(migrations):
                snapshot(
                    self.db,
                    profile
                    / "backups"
                    / ("before-v" + str(version))
                    / (name + ".sqlite"),
                )
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for idx, statements in enumerate(migrations[version:], version + 1):
                    for statement in statements:
                        self.db.execute(statement)
                    self.db.execute(f"pragma user_version={idx}")
                self.db.execute(f"pragma application_id={ident}")
        except BaseException:
            self.db.close()
            raise

    def run(self, fn, *args):
        with self.lock, self.db:
            return fn(self.db, *args)

    def reader(self):
        return closing(
            sql.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
        )

    def verify(self):
        # A slow integrity scan must not hold the single writer or block cancellation.
        with self.reader() as db:
            verified(db)

    def backup(self, dest):
        with self.reader() as db:
            snapshot(db, dest)

    def restore(self, source):
        # Work on a private staged copy before touching the live database.
        if not source.is_file():
            raise ValueError("Копия не найдена")
        with self.lock, tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            with closing(
                sql.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
            ) as src:
                ident, migrations = SCHEMAS[self.name]
                version = src.execute("pragma user_version").fetchone()[0]
                if src.execute("pragma application_id").fetchone()[
                    0
                ] != ident or not 1 <= version <= len(migrations):
                    raise ValueError("Копия другой БД или неизвестной версии схемы")
                snapshot(src, Path(tmp) / self.path.name)
            # Reuse the normal migration path on the staged copy.
            with closing(Store(Path(tmp), self.name)) as staged:
                stage = staged.db
                if self.name == "core":
                    with stage:
                        stage.execute(
                            "UPDATE operations SET state='needs_review', decision_hash=NULL,error='restored_needs_review' WHERE state IN ('awaiting_approval','approved','running')"
                        )
                        stage.execute(
                            "UPDATE jobs SET state='interrupted',error='restored_needs_review' WHERE state IN ('queued','running')"
                        )
                if self.name == "dot":
                    from marvin.dot.service import prefs, put

                    with stage:
                        settings = prefs(stage).model_dump()
                        settings["allowed"] = []
                        put(stage, "preferences", settings)
                        stage.execute("DELETE FROM alerts")
                        stage.execute("UPDATE requests SET state='interrupted' WHERE state IN ('pending','sent')")
                snapshot(
                    self.db,
                    self.path.parent / "backups" / "before-restore" / self.path.name,
                )
                stage.backup(self.db)

    def close(self):
        with self.lock:
            self.db.close()


def audit(db, event, object_id):
    db.execute(
        "INSERT INTO audit(at,event,object_id) VALUES (?,?,?)",
        (now(), event, object_id),
    )


class PermissionJournal:
    """Record effective session grants. Persisted observations never grant access."""

    def __init__(self, core, access):
        self.core, self.access = core, access
        self.lock = threading.Lock()
        self.epoch = None

    def record(self):
        with self.lock:
            with self.access.lock:
                epoch = self.access.epoch.value
                if epoch == self.epoch:
                    return
                flags = {g: flag.value for g, flag in self.access.live.items()}

            def write(db):
                old = dict(db.execute("SELECT grant_name,enabled FROM observed_grants"))
                for grant, enabled in flags.items():
                    if old.get(grant) != enabled:
                        db.execute(
                            "INSERT OR REPLACE INTO observed_grants VALUES (?,?)",
                            (grant, enabled),
                        )
                        audit(
                            db, "grant.enabled" if enabled else "grant.disabled", grant
                        )

            self.core.run(write)
            self.epoch = epoch


class Outbox:
    def __init__(self, core):
        self.core = core

    def accept(self, message_id, payload, authorize, before_insert=None):
        def apply(db):
            authorize()
            old = db.execute(
                "SELECT digest, delivery FROM expired_messages WHERE id=?",
                (message_id,),
            ).fetchone()
            if old:
                if old["digest"] != hashlib.sha256(payload.encode()).hexdigest():
                    raise ValueError("conflict")
                return Receipt(
                    message_id=message_id, status="accepted", delivery=old["delivery"]
                )
            if (
                before_insert
                and not db.execute(
                    "SELECT 1 FROM messages WHERE id=?", (message_id,)
                ).fetchone()
            ):
                before_insert(db)
            added = db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?,?,'queued')",
                (message_id, payload),
            ).rowcount
            stored, delivery = db.execute(
                "SELECT payload,delivery FROM messages WHERE id=?", (message_id,)
            ).fetchone()
            if stored != payload:
                raise ValueError("conflict")
            if added:
                audit(db, "message.accept", message_id)
            return Receipt(message_id=message_id, status="accepted", delivery=delivery)

        return self.core.run(apply)

    def acknowledge(self, message_id):
        self.core.run(
            lambda db: db.execute(
                "UPDATE messages SET delivery='displayed' WHERE id=?", (message_id,)
            )
        )

    def status(self, message_id):
        def read(db):
            row = db.execute(
                "SELECT delivery FROM messages WHERE id=? UNION ALL SELECT delivery FROM expired_messages WHERE id=?",
                (message_id, message_id),
            ).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            return Receipt(message_id=message_id, status="accepted", delivery=row[0])

        return self.core.run(read)
