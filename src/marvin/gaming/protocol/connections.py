"""Owner-only binding and live permits. No capabilities come from game data."""

import json
from pathlib import Path
import re
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import Field, model_validator

from marvin.core.config import Model

from .models import Id, Key
from .adapters import ADAPTERS, EFFECTS
from .xcom2 import LOG_SUFFIX, is_log

MAX_CONNECTIONS = 16
MAX_STREAMS = 16
PER_CONNECTION = 8


class Target(Model, frozen=True):
    producer: Key
    stream: Key
    location: str = Field(max_length=1024, repr=False)
    identity: tuple[int, int] | None = None
    version: int = 1
    connection: Key | None = None


class Permit(Model, frozen=True):
    collect: bool = False
    local: bool = False
    external: bool = False
    notify: bool = False
    refresh: bool = False
    effects: list[Key] = Field(default_factory=list, max_length=32)

    @model_validator(mode="before")
    @classmethod
    def previous(cls, data):
        if isinstance(data, dict) and ("priority" in data or "pause" in data):
            data = dict(data)
            data["effects"] = [name for name in ("priority","pause") if data.pop(name,False)]
        return data

    def allows(self, right):
        if right in EFFECTS:
            return right in self.effects
        return right != "effects" and right in Permit.model_fields and getattr(self,right)

    def public(self):
        return self.model_dump(exclude={"effects"}) | {name:True for name in self.effects}


class Binding(Model, frozen=True):
    id: Key
    game: Id
    adapter: Key
    target: Target
    permit: Permit
    epoch: Key

    @property
    def source(self):
        return self.target.connection or self.id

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
        self.file_warnings = {}
        self.initial_offsets = {}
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
            if (item.adapter not in ADAPTERS or item.driver.transport == "jobs" or item.target.version != 1
                    or item.driver.transport == "api" and (item.target.stream not in item.driver.feeds
                        or (item.game,item.target.producer) != (item.driver.game,item.driver.producer))):
                raise ValueError("unsupported_version")
            self.items[item.id] = item

    def resolve(self, source, stream=None):
        matches = [i for i in tuple(self.items.values()) if i.source == source
                   and (stream is None or i.target.stream == stream)]
        if len(matches) > 1:
            raise ValueError("invalid_argument")
        return matches[0] if matches else None

    def authorize(self, item, right, generation=None):
        stamp = self.access.generation(self.grant)
        if (not self.active or self.items.get(item.id) is not item or not item.permit.allows(right)
                or right in EFFECTS and right not in item.driver.commands
                or generation is not None and generation != stamp):
            raise ValueError("permission_denied")
        return stamp

    def bind(self, game, adapter, location="", producer="", stream="main"):
        driver = ADAPTERS.get(adapter)
        if not driver or driver.transport == "jobs" or adapter == "x4_live" and not getattr(self, "x4", None):
            raise ValueError("invalid_argument")
        identity = None
        if driver.transport == "lines":
            path = Path(location)
            suffixes = {LOG_SUFFIX} if adapter == "journal" and is_log(game, producer) else {".jsonl", ".ndjson"}
            if path.suffix.lower() not in suffixes:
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
        elif driver.transport == "pipe":
            if not getattr(self, "stellaris", None) or stream != driver.default_stream:
                raise ValueError("unsupported_version")
            game, producer, location = driver.game, driver.producer, ""
        elif driver.transport == "private":
            endpoint(location)
        else:
            stream = driver.default_stream if stream == "main" else stream
            if stream not in driver.feeds:
                raise ValueError("invalid_argument")
            game, producer, location = driver.game, driver.producer, ""
        return Binding(id=uuid4().hex, game=game, adapter=adapter, epoch=uuid4().hex,
                       target=Target(producer=producer, stream=stream, location=location, identity=identity),
                       permit=Permit(collect=True, local=True))

    def configure(self, cmd):
        generation = self.access.generation(self.grant)
        fresh = []
        if cmd.action == "connect":
            streams = cmd.streams or [cmd.stream]
            driver = ADAPTERS.get(cmd.adapter)
            if (not driver or len(streams) > PER_CONNECTION
                    or len(streams) > 1 and driver.transport not in ("api","private")):
                raise ValueError("invalid_argument")
            for name in streams:
                item = self.bind(cmd.game_id, cmd.adapter, cmd.folder, cmd.producer, name)
                if fresh:
                    item = item.model_copy(update={"target":item.target.model_copy(update={"connection":fresh[0].id})})
                fresh.append(item)
        with self.lock:
            if not self.active or self.access.generation(self.grant) != generation:
                raise ValueError("permission_denied")
            if fresh:
                if (len({i.source for i in self.items.values()}) >= MAX_CONNECTIONS
                        or len(self.items) + len(fresh) > MAX_STREAMS):
                    raise ValueError("resource_limit")
                def identity(i):
                    return i.game, i.adapter, i.target.model_copy(update={"connection":None})
                known = {identity(i) for i in self.items.values()}
                for item in fresh:
                    if identity(item) in known:
                        raise ValueError("conflict")
                    known.add(identity(item))
                self.store.run(lambda db: db.executemany("INSERT INTO connections VALUES(?,?,?,?,?,?,NULL)",
                    [(i.id, i.game, i.adapter, i.target.model_dump_json(), i.permit.model_dump_json(), i.epoch)
                     for i in fresh]))
                changed = fresh
            elif cmd.action == "disconnect":
                changed = [i for i in self.items.values() if i.source == cmd.source_id]
                if not changed:
                    raise ValueError("permission_denied")
                self.store.run(lambda db: [erase(db, i.id) for i in changed])
            elif cmd.action == "x4_access" and type(cmd.enabled) is bool:
                if cmd.right not in ("collect", "local", "external"):
                    raise ValueError("invalid_argument")
                group = [i for i in self.items.values() if i.adapter == "x4_live" and i.source == cmd.source_id]
                if not group:
                    raise ValueError("permission_denied")
                changed = [i.model_copy(update=dict(epoch=uuid4().hex,
                           permit=i.permit.model_copy(update={cmd.right:cmd.enabled})))
                           for i in group if i.permit.allows(cmd.right) != cmd.enabled]
                if not changed:
                    return {"source_id":cmd.source_id}
                def update_group(db):
                    for child in changed:
                        db.execute("UPDATE connections SET permit=?,epoch=? WHERE id=?",
                                   (child.permit.model_dump_json(),child.epoch,child.id))
                        db.execute("DELETE FROM observation_outbox WHERE source_id GLOB ?",(child.id+".*",))
                self.store.run(update_group)
            elif cmd.action == "permit" and type(cmd.enabled) is bool:
                stream = cmd.stream if "stream" in cmd.model_fields_set else None
                item = self.resolve(cmd.source_id, stream)
                if not item:
                    raise ValueError("permission_denied")
                if (item.adapter == "x4_live" and cmd.right in item.driver.actions and cmd.enabled
                        and (item.target.stream != "control" or cmd.right not in self.x4.allowed())):
                    raise ValueError("permission_denied")
                if cmd.right in item.driver.actions:
                    effects = set(item.permit.effects)
                    (effects.add if cmd.enabled else effects.discard)(cmd.right)
                    permit = item.permit.model_copy(update={"effects":sorted(effects)})
                elif cmd.right in ("collect","local","external","notify","refresh"):
                    if cmd.right == "notify" and not self.publisher:
                        raise ValueError("unsupported")
                    permit = item.permit.model_copy(update={cmd.right:cmd.enabled})
                else:
                    raise ValueError("unsupported")
                if permit == item.permit:
                    return {"source_id":item.source}
                item = item.model_copy(update=dict(permit=permit, epoch=uuid4().hex))

                def update(db):
                    db.execute("UPDATE connections SET permit=?,epoch=? WHERE id=?",
                               (permit.model_dump_json(), item.epoch, item.id))
                    db.execute("DELETE FROM observation_outbox WHERE source_id GLOB ?", (item.id + ".*",))
                self.store.run(update)
                changed = [item]
            else:
                raise ValueError("invalid_argument")
            self.cursors.clear()
            for item in changed:
                if cmd.action == "disconnect":
                    del self.items[item.id]
                else:
                    self.items[item.id] = item
                if item.adapter == "x4_live" and hasattr(self, "x4_points"):
                    self.x4_points.pop(item.id, None)
                self.health.pop(item.id, None)
                self.file_warnings.pop(item.id, None)
                self.initial_offsets.pop(item.id, None)
                self.confirmed.pop(item.id, None)
                self.offered.pop(item.id, None)
                if self.changed:
                    self.changed(item.id)
            return {"source_id":changed[0].source}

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
        feed = item.driver.feeds.get(item.target.stream)
        if not 0 <= age <= (5 if item.adapter in ("x4_live", "stellaris_live") else 2*feed.seconds if feed else 60):
            return "stale", True
        return status, False

    def panel(self):
        from .stream import checkpoint
        from .domain import RECORD, summary

        def read(db):
            for item in self.items.values():
                point = checkpoint(db, item) if item.permit.local else None
                status, _ = self.freshness(item, point)
                facts = []
                if point:
                    for (body,) in db.execute("SELECT body FROM live_state WHERE source=? ORDER BY subject LIMIT 4",
                                              (item.id,)):
                        fact = RECORD.validate_json(body)
                        rendered = summary(fact)
                        if item.adapter == "x4_live":
                            rendered["value"] += " · " + fact.subject if fact.subject.isdigit() else ""
                        facts.append(rendered)
                yield dict(id=item.id, source_id=item.source, game=item.game, title=item.driver.title,
                           label=({"fleet":"Флот", "stations":"Станции", "economy":"Экономика",
                                   "control":"Управление"}.get(item.target.stream) if item.adapter == "x4_live"
                                  else item.driver.feeds[item.target.stream].title if item.driver.feeds else item.game),
                           producer=item.target.producer, stream=item.target.stream,
                           status=status, rights=item.permit.public(), actions=(
                               list(item.driver.actions) if item.adapter != "x4_live" else
                               self.x4.allowed() if item.target.stream == "control" and hasattr(self, "x4") else []),
                           labels={name:EFFECTS[name][1] for name in item.driver.actions},
                           facts=facts, point=point.model_dump(include={
                               "observed", "campaign", "branch", "session", "gap", "complete", "position"
                           }) if point else {})

        with self.lock:
            if not self.items:
                return []
            return self.store.run(lambda db: list(read(db)))
