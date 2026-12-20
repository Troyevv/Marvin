"""Owner-only binding and live permits. No capabilities come from game data."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model

from .models import Id, Key


@dataclass(frozen=True)
class Adapter:
    title: str
    transport: str
    actions: tuple[str, ...] = ()


ADAPTERS = {
    "save": Adapter("Сохранение", "jobs"),
    "journal": Adapter("Журнал", "lines"),
    "telemetry": Adapter("Телеметрия", "lines"),
    "api": Adapter("Guild Wars 2 · сборка", "gw2"),
    "producer": Adapter("Внешний источник", "private", ("priority", "pause")),
}


class Target(Model, frozen=True):
    producer: Key
    stream: Key
    location: str = Field(max_length=1024, repr=False)
    identity: tuple[int, int] | None = None
    version: int = 1


class Permit(Model, frozen=True):
    collect: bool = False
    local: bool = False
    external: bool = False
    notify: bool = False
    refresh: bool = False
    priority: bool = False
    pause: bool = False


class Binding(Model, frozen=True):
    id: Key
    game: Id
    adapter: Key
    target: Target
    permit: Permit
    epoch: Key

    @property
    def driver(self):
        return ADAPTERS[self.adapter]


def endpoint(value):
    parts = urlsplit(value)
    if (not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?", value)
            or not parts.hostname or parts.port == 0
            or (parts.scheme == "http" and parts.hostname != "127.0.0.1")):
        raise ValueError("invalid_argument")
    return value


def erase(db, sid):
    for table in ("live_state", "live_facts", "live_anchor"):
        db.execute(f"DELETE FROM {table} WHERE source=?", (sid,))
    db.execute("DELETE FROM observation_outbox WHERE source_id GLOB ?", (sid + ".*",))
    db.execute("DELETE FROM connections WHERE id=?", (sid,))


def restore_connections(stage, current):
    # Reuse only a currently trusted target. No active authority from a backup.
    approved = set(map(tuple, current.execute("SELECT id,game,adapter,target FROM connections")))
    for row in stage.execute("SELECT id,game,adapter,target FROM connections").fetchall():
        if tuple(row) not in approved:
            erase(stage, row[0])
    stage.execute("DELETE FROM observation_outbox")
    stage.execute("UPDATE connections SET permit=?,epoch=lower(hex(randomblob(16)))",
                  (Permit().model_dump_json(),))


class Connections:
    def __init__(self, store, access, *, grant="gaming_read", device="local", file_scope=None):
        self.store, self.access, self.grant, self.device = store, access, grant, device
        self.file_scope = file_scope
        self.lock = RLock()
        self.items = {}
        self.health = {}
        self.cursors = {}
        self.changed = None
        self.active = True
        self.publisher = None
        self.actions = None
        self.confirmed = {}
        self.offered = {}
        rows = store.run(lambda db: db.execute("SELECT * FROM connections").fetchall())
        for row in rows:
            item = Binding(id=row["id"], game=row["game"], adapter=row["adapter"],
                           target=Target.model_validate_json(row["target"]),
                           permit=Permit.model_validate_json(row["permit"]), epoch=row["epoch"])
            if item.adapter not in ADAPTERS or item.adapter == "save" or item.target.version != 1:
                raise ValueError("unsupported_version")
            self.items[item.id] = item

    def authorize(self, item, right, generation=None):
        stamp = self.access.generation(self.grant)
        if (not self.active or self.items.get(item.id) is not item or not getattr(item.permit, right)
                or generation is not None and generation != stamp):
            raise ValueError("permission_denied")
        return stamp

    def bind(self, game, adapter, location="", producer="", stream="main"):
        driver = ADAPTERS.get(adapter)
        if not driver or driver.transport == "jobs":
            raise ValueError("invalid_argument")
        identity = None
        if driver.transport == "lines":
            path = Path(location)
            if path.suffix.lower() not in {".jsonl", ".ndjson"}:
                raise ValueError("invalid_argument")
            if self.file_scope:
                scope = self.file_scope(self.store.path.parent)
                token = scope.select(str(path.parent))
                identity = tuple(scope.identity_for(token))
                with scope.pinned(path.name, token) as leaf:
                    location = str(leaf)
            else:
                parent = path.parent
                if (not path.is_absolute() or path.resolve(strict=True) != path
                        or path.is_relative_to(self.store.path.parent.resolve())
                        or path.parts[1] in {"proc","sys","dev","etc","run"}):
                    raise ValueError("permission_denied")
                info = parent.stat()
                identity = (info.st_dev, info.st_ino)
        elif driver.transport == "private":
            endpoint(location)
        else:
            game, producer, location, stream = "gw2", "arena", "", "build"
        return Binding(id=uuid4().hex, game=game, adapter=adapter, epoch=uuid4().hex,
                       target=Target(producer=producer, stream=stream, location=location, identity=identity),
                       permit=Permit(collect=True, local=True))

    def configure(self, cmd):
        generation = self.access.generation(self.grant)
        fresh = None
        if cmd.action == "connect":
            fresh = self.bind(cmd.game_id, cmd.adapter, cmd.folder, cmd.producer, cmd.stream)
        with self.lock:
            item = fresh or self.items.get(cmd.source_id)
            if not self.active or not item or self.access.generation(self.grant) != generation:
                raise ValueError("permission_denied")
            if fresh:
                if len(self.items) >= 16:
                    raise ValueError("resource_limit")
                if any(i.game == item.game and i.adapter == item.adapter and i.target == item.target
                       for i in self.items.values()):
                    raise ValueError("conflict")
                self.store.run(lambda db: db.execute("INSERT INTO connections VALUES(?,?,?,?,?,?,NULL)",
                    (item.id, item.game, item.adapter, item.target.model_dump_json(),
                     item.permit.model_dump_json(), item.epoch)))
            elif cmd.action == "disconnect":
                self.store.run(erase, item.id)
                del self.items[item.id]
            elif cmd.action == "permit" and cmd.right in Permit.model_fields and type(cmd.enabled) is bool:
                if cmd.right in ("priority", "pause") and cmd.right not in item.driver.actions:
                    raise ValueError("unsupported")
                permit = item.permit.model_copy(update={cmd.right: cmd.enabled})
                item = item.model_copy(update=dict(permit=permit, epoch=uuid4().hex))

                def update(db):
                    db.execute("UPDATE connections SET permit=?,epoch=? WHERE id=?",
                               (permit.model_dump_json(), item.epoch, item.id))
                    db.execute("DELETE FROM observation_outbox WHERE source_id GLOB ?", (item.id + ".*",))
                self.store.run(update)
            else:
                raise ValueError("invalid_argument")
            if cmd.action != "disconnect":
                self.items[item.id] = item
            self.cursors.clear()
            self.health.pop(item.id, None)
            self.confirmed.pop(item.id, None)
            self.offered.pop(item.id, None)
            if self.changed:
                self.changed(item.id)
            return {"source_id": item.id}

    def lease(self):
        from hashlib import sha256
        return sha256(str(self.access.grant_identity(self.grant)).encode()).hexdigest()[:24]

    def check_event(self, kind, subject):
        sid, permit, epoch, lease = subject.split(".")
        item = self.items.get(sid)
        if not item or item.epoch != permit or not item.permit.notify or self.lease() != lease:
            raise ValueError("permission_denied")
        self.authorize(item, "external")

    def freshness(self, item, point):
        from datetime import UTC, datetime

        status = self.health.get(item.id, "waiting") if item.permit.collect else "paused"
        if status != "ready" or not point:
            return status, True
        verified = self.confirmed.get(item.id, point.observed)
        age = (datetime.now(UTC) - datetime.fromisoformat(verified)).total_seconds()
        if not 0 <= age <= (7200 if item.adapter == "api" else 60):
            return "stale", True
        return status, False

    def panel(self):
        from .stream import checkpoint, Fact

        def read(db):
            for item in self.items.values():
                point = checkpoint(db, item) if item.permit.local else None
                status, _ = self.freshness(item, point)
                facts = []
                if point:
                    for (body,) in db.execute("SELECT body FROM live_state WHERE source=? ORDER BY subject LIMIT 4",
                                              (item.id,)):
                        fact = Fact.model_validate_json(body)
                        facts.append(dict(subject=fact.subject, value=fact.value, unit=fact.unit))
                yield dict(id=item.id, game=item.game, title=item.driver.title,
                           producer=item.target.producer, stream=item.target.stream,
                           status=status, rights=item.permit.model_dump(), actions=list(item.driver.actions),
                           facts=facts, point=point.model_dump(include={
                               "observed", "campaign", "branch", "session", "gap", "complete", "position"
                           }) if point else {})

        with self.lock:
            if not self.items:
                return []
            return self.store.run(lambda db: list(read(db)))
