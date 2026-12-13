"""Transactional profile notebook, separate from replaceable game editions."""

import json
import unicodedata
from datetime import UTC, datetime
from uuid import uuid4

from marvin.core.models import now

from .paging import continuation, position, signature


def normal(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def place(record):
    return json.dumps(
        [
            normal(record[key])
            for key in (
                "system",
                "station",
                "body",
                "signal",
                "system_address",
                "market_id",
                "body_id",
            )
        ]
    )


def lookup(db, identifier):
    row = db.execute(
        "SELECT * FROM knowledge_entries WHERE id=?", (identifier,)
    ).fetchone()
    if not row:
        raise ValueError("not_found")
    return row


def as_entry(row):
    record = json.loads(row["content"])
    verified = record["verified_at"]
    age = (
        (datetime.now(UTC) - datetime.fromisoformat(verified)).days
        if verified
        else None
    )
    return {
        "id": row["id"],
        "revision": row["revision"],
        "archived": bool(row["archived"]),
        "created": row["created"],
        "updated": row["updated"],
        "record": record,
        "days_since_verification": age,
    }


class Notebook:
    def __init__(self, store):
        self.store = store

    def change(self, key, operation, record, identifier, expected, distinct, authorize):
        data = record.model_dump(mode="json") if record else None
        digest = signature([operation, data, identifier, expected, distinct])

        def commit(db):
            db.execute("BEGIN IMMEDIATE")
            authorize()
            prior = db.execute(
                "SELECT digest,response FROM knowledge_requests WHERE key=?", (key,)
            ).fetchone()
            if prior:
                if prior["digest"] != digest:
                    raise ValueError("conflict")
                return json.loads(prior["response"])
            stamp = now()
            if operation == "save":
                located = any(
                    data[k]
                    for k in (
                        "system",
                        "station",
                        "body",
                        "signal",
                        "market_id",
                        "system_address",
                        "body_id",
                    )
                )
                candidates = [
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM knowledge_entries WHERE archived=0 AND category=? AND place=? AND (? OR title_key=?) ORDER BY id LIMIT 20",
                        (data["category"], place(data), located, normal(data["title"])),
                    )
                ]
                if candidates and not distinct:
                    response = {
                        "status": "candidates",
                        "ids": candidates,
                        "revision": None,
                    }
                    db.execute(
                        "INSERT INTO knowledge_requests VALUES(?,?,?)",
                        (key, digest, json.dumps(response)),
                    )
                    authorize()
                    return response
                entry_id, revision, created = uuid4().hex, 1, stamp
            else:
                row = lookup(db, identifier)
                if row["revision"] != expected or (
                    operation == "archive" and row["archived"]
                ):
                    raise ValueError("conflict")
                entry_id, revision, created = identifier, expected + 1, row["created"]
            content = json.dumps(data, ensure_ascii=False) if data else row["content"]
            current = data or json.loads(content)
            archived = operation == "archive"
            db.execute(
                """INSERT INTO knowledge_entries VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,category=excluded.category,
                place=excluded.place,title_key=excluded.title_key,content=excluded.content,archived=excluded.archived,updated=excluded.updated""",
                (
                    entry_id,
                    revision,
                    current["category"],
                    place(current),
                    normal(current["title"]),
                    content,
                    archived,
                    created,
                    stamp,
                ),
            )
            db.execute(
                "INSERT INTO knowledge_history VALUES(?,?,?,?,?)",
                (entry_id, revision, content, archived, stamp),
            )
            source = current["source"]
            db.execute(
                "INSERT INTO knowledge_sources VALUES(?,?,?,?,?,?,?,?)",
                (
                    entry_id,
                    revision,
                    source["kind"],
                    source["url"],
                    source["description"],
                    current["verification"],
                    current["observed_at"],
                    current["verified_at"],
                ),
            )
            db.execute("DELETE FROM knowledge_terms WHERE id=?", (entry_id,))
            terms = {
                (entry_id, field, normal(v))
                for field in (
                    "system",
                    "station",
                    "body",
                    "signal",
                    "tags",
                    "materials",
                )
                for v in (
                    current[field]
                    if isinstance(current[field], list)
                    else [current[field]]
                )
                if v
            }
            terms.add(
                (
                    entry_id,
                    "text",
                    normal(
                        " ".join(
                            filter(
                                None,
                                [
                                    current["title"],
                                    current["notes"],
                                    current["method"],
                                    current["system"],
                                    current["station"],
                                    *current["materials"],
                                    *current["tags"],
                                ],
                            )
                        )
                    ),
                )
            )
            db.executemany("INSERT INTO knowledge_terms VALUES(?,?,?)", sorted(terms))
            response = {
                "status": {"save": "saved", "update": "updated", "archive": "archived"}[
                    operation
                ],
                "ids": [entry_id],
                "revision": revision,
            }
            db.execute(
                "INSERT INTO knowledge_requests VALUES(?,?,?)",
                (key, digest, json.dumps(response)),
            )
            authorize()
            return response

        return self.store.run(commit)

    def archived_receipt(self, key, identifier, revision):
        digest = signature(["archive", None, identifier, revision, False])
        with self.store.reader() as db:
            prior = db.execute(
                "SELECT digest,response FROM knowledge_requests WHERE key=?", (key,)
            ).fetchone()
            if prior and prior[0] != digest:
                raise ValueError("conflict")
            return json.loads(prior[1]) if prior else None

    def title(self, identifier, revision):
        def read(db):
            row = lookup(db, identifier)
            if revision != row["revision"] or row["archived"]:
                raise ValueError("conflict")
            return json.loads(row["content"])["title"]

        return self.store.run(read)

    def revision(self, identifier, revision):
        def read(db):
            row = db.execute(
                """SELECT h.id,h.revision,h.archived,h.content,e.created,h.changed AS updated
                         FROM knowledge_history h JOIN knowledge_entries e ON e.id=h.id WHERE h.id=? AND h.revision=?""",
                (identifier, revision),
            ).fetchone()
            if not row:
                raise ValueError("not_found")
            return {"entries": [as_entry(row)], "next_cursor": None}

        return self.store.run(read)

    def search(self, filters, archived, cursor, limit):
        with self.store.reader() as db:
            import pysqlite3

            db.row_factory = pysqlite3.Row
            db.execute("BEGIN")
            version = db.execute("SELECT max(rowid) FROM knowledge_history").fetchone()[
                0
            ]
            key = signature([version, filters, archived])
            offset, _ = position(cursor, key)
            where, args = ["archived=?"], [archived]
            for field, value in filters.items():
                if value is None:
                    continue
                if field in {"category", "id"}:
                    where.append(field + "=?")
                    args.append(value)
                else:
                    where.append(
                        "EXISTS (SELECT 1 FROM knowledge_terms t WHERE t.id=e.id AND t.kind=? AND "
                        + ("instr(t.term,?)>0)" if field == "text" else "t.term=?)")
                    )
                    args.extend([field, normal(value)])
            rows = db.execute(
                "SELECT * FROM knowledge_entries e WHERE "
                + " AND ".join(where)
                + " ORDER BY id LIMIT ? OFFSET ?",
                (*args, limit + 1, offset),
            ).fetchall()
            entries = []
            size = 0
            for row in rows[:limit]:
                cost = len(row["content"].encode())
                if entries and size + cost > 40000:
                    break
                size += cost
                entries.append(as_entry(row))
            return {
                "entries": entries,
                "next_cursor": continuation(key, offset + len(entries))
                if len(rows) > len(entries)
                else None,
            }

    def expedition(self, cmd, verify):
        """One immutable start and at most one end. Never write game facts here."""
        def write(db):
            db.execute("BEGIN IMMEDIATE")
            scope = verify(db)
            stamp = now()
            latest = db.execute(
                "SELECT id,started,ended FROM knowledge_expeditions WHERE scope=? ORDER BY started DESC LIMIT 1",
                (scope,),
            ).fetchone()
            if cmd.action == "begin_expedition":
                name = cmd.trip_name.strip()
                if not name or not name.isprintable():
                    raise ValueError("invalid_argument")
                if latest and (not latest["ended"] or latest["ended"] > stamp):
                    raise ValueError("conflict")
                cursor = db.execute(
                    "INSERT INTO knowledge_expeditions(scope,name,started,goal) VALUES(?,?,?,?)",
                    (scope, name, stamp, cmd.goal_cr),
                )
                return str(cursor.lastrowid)
            if (cmd.action != "end_expedition" or not latest or latest["ended"]
                    or str(latest["id"]) != cmd.entry or latest["started"] > stamp):
                raise ValueError("stale_target")
            db.execute("UPDATE knowledge_expeditions SET ended=? WHERE scope=? AND id=?",
                       (stamp, scope, latest["id"]))
            return cmd.entry
        return self.store.run(write)

    def mark_surface(self, cmd, verify):
        def write(db):
            db.execute("BEGIN IMMEDIATE")
            identity = (verify(db), cmd.system_address, cmd.body_id, cmd.genus)
            if cmd.skipped:
                db.execute("INSERT OR IGNORE INTO knowledge_surface VALUES (?,?,?,?)", identity)
            else:
                db.execute("""DELETE FROM knowledge_surface
                        WHERE scope=? AND address=? AND body=? AND genus=?""", identity)
        self.store.run(write)

    def galaxy_save(self, kind, note, verify):
        """Monotonic recency also gives deletion a compare-and-swap token."""
        if kind == "history":
            query = dict(note["filters"])
            if "services" in query:
                query["services"] = sorted(set(query["services"]))
            identity = signature(normal(json.dumps(query, ensure_ascii=False, sort_keys=True)))
        elif kind == "favorite":
            identity = signature([note["system_address"], note["market_id"]])
        else:
            identity = "last"

        def write(db):
            db.execute("BEGIN IMMEDIATE")
            scope = verify(db)
            db.execute("""INSERT OR REPLACE INTO knowledge_galaxy(scope,kind,identity,content,updated)
                          VALUES(?,?,?,?,?)""", (scope, kind, identity, json.dumps(note, ensure_ascii=False), now()))
            if kind == "history":
                db.execute("""DELETE FROM knowledge_galaxy WHERE seq IN (
                    SELECT seq FROM knowledge_galaxy WHERE scope=? AND kind='history'
                    ORDER BY seq DESC LIMIT -1 OFFSET 30)""", (scope,))
        self.store.run(write)

    def galaxy_remove(self, seq, verify):
        def remove(db):
            db.execute("BEGIN IMMEDIATE")
            scope = verify(db)
            if not db.execute("DELETE FROM knowledge_galaxy WHERE scope=? AND seq=?", (scope, seq)).rowcount:
                raise ValueError("conflict")
        self.store.run(remove)

    @staticmethod
    def galaxy_list(db, scope, shelf, offset=0, seq=None):
        def entry(row):
            return dict(json.loads(row["content"]), kind=row["kind"], updated=row["updated"], key=str(row["seq"]))

        if seq:
            row = db.execute("SELECT * FROM knowledge_galaxy WHERE scope=? AND seq=?", (scope, seq)).fetchone()
            if not row:
                raise ValueError("not_found")
            return entry(row)
        items = []
        if shelf == "favorite" and not offset:
            items.extend(entry(row) for row in db.execute(
                "SELECT * FROM knowledge_galaxy WHERE scope=? AND kind='last'", (scope,)))
        size = 30 if shelf == "history" else 20
        rows = db.execute("""SELECT * FROM knowledge_galaxy WHERE scope=? AND kind=?
            ORDER BY seq DESC LIMIT ? OFFSET ?""", (scope, shelf, size+1, offset)).fetchall()
        items.extend(entry(row) for row in rows[:size])
        return dict(items=items, more=len(rows)>size, offset=offset)
