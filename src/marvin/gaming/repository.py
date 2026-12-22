"""Gaming owns the grants, decisions and immutable snapshot pointers in its Store."""

from datetime import datetime, UTC
import json
from pathlib import Path
from uuid import uuid4

from marvin.core.models import now
from marvin.system.file_scope import FileScope

from .imports import Budget, Source
from .models import SnapshotRef


class Repository:
    def __init__(self, store):
        self.store = store
        self.directory = store.path.parent

    def execute(self, sql, *params):
        return self.store.run(lambda db: db.execute(sql, params).fetchall())

    def restore(self, profiles):
        rows = self.execute("""SELECT s.*,p.metadata FROM gaming_registry r JOIN sources s
                                ON r.id=s.id AND r.adapter='save' AND r.binding=s.profile LEFT JOIN snapshots p
                                ON p.source=s.id AND s.latest=p.id""")
        sources = {}
        for row in rows:
            profile = profiles.get(row["game"])
            if not profile:
                continue
            binding = profile.binding
            if binding != row["profile"]:
                stored = row["profile"]
                if not profile.accepts_binding(stored):
                    continue
                # Reconsider the same candidate once after expanding compatibility.
                # Preserve pauses, resource refusals, scope identity and the last good snapshot.
                row = dict(row)
                if stored != profile.fingerprint:
                    row["stamp"] = None
                    if row["failure"] == "unsupported_version" or (
                        row["failure"] == "unsupported_format" and row["detail"] == "missing_fields"
                    ):
                        row.update(rejected=None, failure=None, limited=None, detected=None, detail=None)
                self.execute(
                    """UPDATE sources SET profile=?,stamp=?,rejected=?,failure=?,limited=?,detected=?,detail=?
                       WHERE id=? AND profile=?""",
                    binding,
                    row["stamp"],
                    row["rejected"],
                    row["failure"],
                    row["limited"],
                    row["detected"],
                    row["detail"],
                    row["id"],
                    stored,
                )
            scope = FileScope(self.directory)
            root = Path(row["root"])
            token = row["id"]
            scope.entries[token] = root, tuple(json.loads(row["identity"]))
            budget = None
            for key in ("budget", "backup"):
                try:
                    raw = json.loads(row[key])
                    if not isinstance(raw, dict) or set(raw) != set(Budget.model_fields):
                        continue
                    budget = Budget.model_validate(raw)
                    break
                except ValueError:
                    pass
            sources[token] = Source(
                token,
                profile,
                scope,
                token,
                root,
                budget,
                bool(row["automatic"]),
                bool(row["remote"]),
                json.loads(row["metadata"]) if row["metadata"] else None,
                row["stamp"],
                row["rejected"],
                row["failure"] if budget else "budget_invalid",
                detected=row["detected"],
                detail=row["detail"],
            )
            sources[token].remote_epoch = row["remote_epoch"]
            if row["limited"]:
                try:
                    sources[token].limited = Budget.model_validate_json(row["limited"])
                except ValueError:
                    sources[token].budget = None
                    sources[token].failure = "budget_invalid"
        return sources

    def allow(self, profile, path):
        scope = FileScope(self.directory)
        token = scope.select(path)
        root = scope.current(token)[0]
        with scope.pinned(".", token, directory=True):
            identity = json.dumps(scope.identity_for(token))
        budget = Budget()

        def save(db):
            old = db.execute(
                "SELECT id FROM sources WHERE game=? AND root=?", (profile.game_id, str(root))
            ).fetchone()
            if old:
                self.delete(db, old[0])
            db.execute(
                """INSERT INTO sources(id,game,root,identity,profile,budget,backup)
                          VALUES(?,?,?,?,?,?,?)""",
                (
                    token,
                    profile.game_id,
                    str(root),
                    identity,
                    profile.binding,
                    budget.model_dump_json(),
                    budget.model_dump_json(),
                ),
            )
            return old

        old = self.store.run(save)
        return Source(token, profile, scope, token, root, budget), old[0] if old else None

    @staticmethod
    def delete(db, source_id):
        for table in ("snapshots", "decisions"):
            db.execute(f"DELETE FROM {table} WHERE source=?", (source_id,))
        db.execute("DELETE FROM sources WHERE id=?", (source_id,))

    def projection(self, source_id, snapshot_id, cursor=False):
        with self.store.reader() as db:
            row = db.execute(
                "SELECT metadata,projection FROM snapshots WHERE source=? AND id=?", (source_id, snapshot_id)
            ).fetchone()
        if not row:
            raise ValueError("cursor_expired" if cursor else "snapshot_unavailable")
        return json.loads(row[0]), json.loads(row[1])

    def publish(self, source, stamp, digest, body, check):
        def commit(db):
            check()
            if body is None:
                saved = db.execute(
                    "SELECT metadata FROM snapshots WHERE source=? AND digest=?", (source.id, digest)
                ).fetchone()
                if not saved:
                    raise ValueError("snapshot_unavailable")
                ref = json.loads(saved[0])
            else:
                stored = body
                projection = json.loads(body)
                if source.profile.projection == "stellaris" and source.latest:
                    from .paradox.stellaris import extend_history
                    previous = db.execute("SELECT projection FROM snapshots WHERE source=? AND id=?",
                                          (source.id, source.latest["snapshot_id"])).fetchone()
                    if previous and extend_history(projection, json.loads(previous[0])):
                        stored = json.dumps(projection, ensure_ascii=False, separators=(",", ":")).encode()
                if projection.get("saved_from_file"):
                    modified = json.loads(stamp)["modified_ns"]
                    projection["saved"] = datetime.fromtimestamp(modified / 1e9, UTC).isoformat()
                limits = sorted({item for view in projection["views"] for item in view["limitations"]})
                partial = bool(limits)
                if not projection.get("version_verified", True):
                    limits.append("version_unverified")
                ref = SnapshotRef(
                    source_id=source.id,
                    snapshot_id=uuid4().hex,
                    saved_at=projection["saved"],
                    observed_at=source.observed or now(),
                    game_elapsed_seconds=projection["elapsed"],
                    game_version=projection["version"],
                    profile_version=source.profile.version,
                    limitations=limits,
                    completeness="partial" if partial else "complete",
                ).model_dump()
                db.execute(
                    "INSERT INTO snapshots VALUES(?,?,?,?,?)",
                    (ref["snapshot_id"], source.id, digest, json.dumps(ref), stored),
                )
            db.execute(
                """UPDATE sources SET latest=?,stamp=?,rejected=NULL,failure=NULL,limited=NULL,
                   detected=NULL,detail=NULL WHERE id=?""",
                (ref["snapshot_id"], stamp, source.id),
            )
            db.execute(
                """DELETE FROM snapshots WHERE source=? AND id<>? AND rowid NOT IN
                       (SELECT rowid FROM snapshots WHERE source=? AND id<>? ORDER BY rowid DESC LIMIT 2)""",
                (source.id, ref["snapshot_id"], source.id, ref["snapshot_id"]),
            )
            if db.execute("SELECT sum(length(projection)) FROM snapshots").fetchone()[0] > 128 * 1024**2:
                raise ValueError("resource_limit")
            check()
            return ref

        source.latest = self.store.run(commit)
        source.stamp = stamp
        source.failure = source.rejected = source.limited = source.detail = source.detected = None
        source.pending = source.verified = False
        if body is not None:
            source.counts["publish"] += 1
