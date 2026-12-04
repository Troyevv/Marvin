"""One serialized connection per store. Online backups include committed WAL pages."""

import hashlib
import os
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from .catalog import CATALOG
from .models import Receipt, now

SCHEMAS = CATALOG.schemas


def legacy_identity(db, name, actual, version):
    # R1.5 and R1.6 published the same application_id. Check the original schema
    # before accepting a file, including read-only backup sources.
    if actual != 0x4D5604:
        return False
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if name == "codex" and version == 1 and tables == {"turns", "preferences"}:
        return True
    if name == "dot" and {"settings", "events"} <= tables and "turns" not in tables:
        return False
    raise ValueError("Несовместимая база Codex/Dot. Выберите копию профиля соответствующего модуля.")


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


def invalidate_restored_jobs(db):
    """Keep the audit trail, but do not resume another session's authority."""
    db.execute("UPDATE operations SET state='needs_review', decision_hash=NULL,error='restored_needs_review' "
               "WHERE state IN ('awaiting_approval','approved','running')")
    db.execute("UPDATE jobs SET state='interrupted',error='restored_needs_review' WHERE state IN ('queued','running')")


class Store:
    def __init__(self, profile: Path, name: str, *, migration_backup=True):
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
            migrate_id = legacy_identity(self.db, name, actual, version)
            if (foreign and not migrate_id) or version > len(migrations):
                raise ValueError(f"Несовместимая схема {name}; исходная БД сохранена")
            if self.db.execute("pragma journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Для профиля требуется поддержка SQLite WAL")
            self.db.execute("pragma synchronous=FULL")
            if name == "edgpt":
                self.db.execute("pragma foreign_keys=ON")
            if migration_backup and (migrate_id or (version and version < len(migrations))):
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
                actual = src.execute("pragma application_id").fetchone()[0]
                migrate_id = legacy_identity(src, self.name, actual, version)
                if (actual != ident and not migrate_id) or not 1 <= version <= len(migrations):
                    raise ValueError("Копия другой БД или неизвестной версии схемы")
                snapshot(src, Path(tmp) / self.path.name)
            # Reuse the normal migration path on the staged copy.
            with closing(Store(Path(tmp), self.name)) as staged:
                stage = staged.db
                if self.name == "core":
                    with stage:
                        invalidate_restored_jobs(stage)
                if self.name == "dot":
                    from marvin.dot.service import prefs, put

                    with stage:
                        settings = prefs(stage).model_dump()
                        settings["allowed"] = []
                        put(stage, "preferences", settings)
                        stage.execute("DELETE FROM alerts")
                        stage.execute("DELETE FROM settings WHERE name='initiative'")
                        stage.execute("UPDATE discovery_research SET grant_id=''")
                        stage.execute("UPDATE discovery_queue SET notify=0,grant_id=''")
                        stage.execute("UPDATE significant_events SET state='revoked',receiver=NULL,grant_id=NULL")
                        stage.execute("UPDATE delegations SET state='interrupted',finished=unixepoch() WHERE finished IS NULL")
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

    def accept(self, message_id, payload, authorize, before_insert=None, *, history_only=False):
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
                "INSERT OR IGNORE INTO messages VALUES (?,?,?)",
                (message_id, payload, "stored" if history_only else "queued"),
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

    def initiative_messages(self):
        """Local panel projection of accepted proactive messages and their receipt times."""
        def read(db):
            query = """FROM audit a JOIN messages m ON m.id=a.object_id
                       WHERE a.event='message.accept' AND json_extract(m.payload,'$.source')='Dot' AND (
                         json_extract(m.payload,'$.category') GLOB 'initiative.*' OR
                         json_extract(m.payload,'$.category') GLOB 'discovery.*')"""
            count = db.execute("SELECT count(*) " + query +
                               " AND julianday(a.at)>=julianday('now','-1 day')").fetchone()[0]
            rows = db.execute("""SELECT m.id, m.delivery, a.at, json_extract(m.payload,'$.title') AS title,
                                json_extract(m.payload,'$.category') AS category """ + query +
                              " ORDER BY a.id DESC LIMIT 100")
            return count, [dict(row) for row in rows]

        return self.core.run(read)

    def dot_reports(self):
        """Actual accepted reports, also covering replies and earlier uncorrelated Dot messages."""
        def read(db):
            rows = db.execute("""SELECT m.id,m.delivery,a.at,
                json_extract(m.payload,'$.title') AS title,
                substr(coalesce(nullif(json_extract(m.payload,'$.content_markdown'),json_extract(m.payload,'$.title')),
                    (SELECT json_extract(value,'$.text') FROM json_each(m.payload,'$.rich_response.blocks')
                      WHERE json_extract(value,'$.type')='markdown' LIMIT 1),''),1,180) AS detail,
                json_extract(m.payload,'$.event_id') AS event_id,
                json_extract(m.payload,'$.discovery_id') AS discovery_id,
                json_extract(m.payload,'$.origin') AS origin
                FROM audit a JOIN messages m ON m.id=a.object_id
                WHERE a.event='message.accept' AND (
                json_extract(m.payload,'$.source')='Dot' COLLATE NOCASE OR json_extract(m.payload,'$.origin')='dot_reply')
                ORDER BY a.id DESC LIMIT 10""")
            return [dict(row) for row in rows]
        return self.core.run(read)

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
