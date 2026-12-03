"""Bounded, newest-first local views over the core audit and message outbox."""

import json
import hashlib
import time

from .rich_response import effective_state
from datetime import datetime, UTC, timedelta


class History:
    def __init__(self, store):
        self.store = store

    def page(self, before=0, kind="", module="", query="", limit=20):
        def read(db):
            sql = """
                WITH entries AS (
                    SELECT a.id,a.at,a.event,a.object_id,
                       CASE WHEN a.event='message.accept' THEN 'message'
                            WHEN a.event LIKE 'operation.%' OR a.event LIKE 'job.%' THEN 'action'
                            ELSE 'audit' END AS kind,
                       CASE WHEN a.event LIKE 'operation.%' THEN 'system'
                            WHEN a.event LIKE 'codex.%' OR a.object_id='codex'
                                 OR (a.event LIKE 'job.%' AND EXISTS
                                    (SELECT 1 FROM jobs j WHERE j.id=a.object_id AND j.kind='codex')) THEN 'codex'
                            WHEN a.event LIKE 'module.%' THEN a.object_id
                            WHEN a.object_id='image' THEN 'desktop'
                            WHEN a.object_id='edgpt_read' THEN 'edgpt'
                            WHEN a.object_id='operations' THEN 'system' ELSE 'core' END AS module,
                       json_extract(m.payload,'$.title') AS title,
                       m.delivery AS delivery,
                       json_extract(m.payload,'$.content_markdown') AS body
                    FROM audit a LEFT JOIN messages m ON a.event='message.accept' AND m.id=a.object_id)
                SELECT id,at,event,object_id,kind,module,title,delivery FROM entries
                WHERE (?=0 OR id<?) AND (?='' OR kind=?) AND (?='' OR module=?)
                AND (?='' OR instr(casefold(coalesce(title,'')||' '||coalesce(body,'')||' '||event||' '||object_id),?)>0)
                ORDER BY id DESC LIMIT ?
            """
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            rows = db.execute(
                sql,
                (
                    before,
                    before,
                    kind,
                    kind,
                    module,
                    module,
                    query,
                    query.casefold(),
                    limit + 1,
                ),
            ).fetchall()
            counts = dict(
                db.execute("""SELECT CASE WHEN event='message.accept' THEN 'message'
                         WHEN event LIKE 'operation.%' OR event LIKE 'job.%' THEN 'action'
                         ELSE 'audit' END, COUNT(*) FROM audit GROUP BY 1""")
            )
            return {
                "counts": counts,
                "items": [dict(r) for r in rows[:limit]],
                "next": rows[limit - 1]["id"] if len(rows) > limit else 0,
            }

        return self.store.run(read)

    def message(self, mid=None, revision=None, state=None, resume=False):
        def read(db):
            sql = (
                "SELECT id,payload,delivery FROM messages WHERE id=?"
                if mid
                else "SELECT id,payload,delivery FROM messages WHERE delivery='queued' ORDER BY rowid LIMIT 1"
            )
            if resume and not mid:
                sql = """SELECT id,payload,delivery FROM messages
                         WHERE delivery='queued' OR (delivery='displayed'
                             AND json_extract(payload,'$.stream.state')='open'
                             AND json_extract(payload,'$.stream.deadline')>?)
                         ORDER BY delivery='displayed' DESC,rowid LIMIT 1"""
                row = db.execute(sql, (time.time(),)).fetchone()
            else:
                row = db.execute(sql, (mid,) if mid else ()).fetchone()
            if row is None:
                return {}
            payload = json.loads(row["payload"])
            if "stream" in payload:
                payload["stream"]["state"] = effective_state(payload, time.time())
            if revision is not None:
                stream = payload.get("stream", {})
                if (stream.get("revision", 0), stream.get("state", "")) == (revision, state):
                    return {}
            return dict(payload, id=row["id"], delivery=row["delivery"])

        return self.store.run(read)

    def delivery(self, mid, state):
        previous = "queued" if state == "displayed" else "displayed"
        self.store.run(
            lambda db: db.execute(
                "UPDATE messages SET delivery=? WHERE id=? AND delivery=?",
                (state, mid, previous),
            )
        )

    def settings(self):
        rows = self.store.run(
            lambda db: dict(
                db.execute(
                    "SELECT name,value FROM local_preferences WHERE name IN ('messages','audit')"
                )
            )
        )
        return {
            key: int(rows.get(key, default))
            for key, default in (("messages", 30), ("audit", 180))
        }

    def set_days(self, category, days):
        self.store.run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO local_preferences VALUES (?,?)",
                (category, str(days)),
            )
        )

    def prune(self):
        days = self.settings()
        moment = datetime.now(UTC)
        cutoff = (moment - timedelta(days=days["messages"])).isoformat()
        audit_cutoff = (moment - timedelta(days=days["audit"])).isoformat()

        def trim(db):
            rows = db.execute(
                """SELECT m.id,m.payload,m.delivery FROM messages m JOIN audit a
                ON a.event='message.accept' AND a.object_id=m.id
                WHERE m.delivery!='queued' AND a.at<? LIMIT 100""",
                (cutoff,),
            ).fetchall()
            for mid, payload, delivery in rows:
                db.execute(
                    "INSERT OR IGNORE INTO expired_messages VALUES (?,?,?)",
                    (mid, hashlib.sha256(payload.encode()).hexdigest(), delivery),
                )
                db.execute("DELETE FROM message_revisions WHERE id=?", (mid,))
                db.execute("DELETE FROM messages WHERE id=?", (mid,))
                db.execute(
                    "DELETE FROM audit WHERE event='message.accept' AND object_id=?",
                    (mid,),
                )
            # Keep the entire decision trail for operations, jobs and still queued messages.
            db.execute(
                """DELETE FROM audit WHERE id IN (SELECT id FROM audit WHERE at<?
                       AND (event LIKE 'module.%' OR event LIKE 'grant.%') LIMIT 500)""",
                (audit_cutoff,),
            )

        self.store.run(trim)
