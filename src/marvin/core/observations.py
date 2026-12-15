"""Internal v1 contract shared by trusted providers and the significant event engine."""
import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Callable, Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")]
Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Transition = Literal["point", "entered", "updated", "cleared", "measurement"]


class Facts(BaseModel):
    """Provider subclasses declare every permitted field and its unit."""
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    source_event_id: Key
    kind: Key
    subject_id: Key
    # A monotonically increasing source position per subject, preserved on replay.
    position: Annotated[int, Field(strict=True, ge=0, le=2**63-1)]
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    transition: Transition
    historical: Annotated[bool, Field(strict=True)]
    facts: dict[str, object]
    parent_event_id: Id | None = None

    @model_validator(mode="after")
    def bounds(self):
        if any(t.utcoffset() != timedelta() for t in (self.observed_at, self.expires_at)):
            raise ValueError("non_utc")
        if self.expires_at <= self.observed_at or len(self.canonical().encode()) > 4096:
            raise ValueError("invalid_event")
        return self

    def canonical(self):
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class EventKind:
    name: str
    category: str
    read_permission: str
    transitions: tuple[Transition, ...]
    facts: type[Facts]
    scoped: bool = False


class Receipt(BaseModel):
    status: Literal["accepted", "duplicate"]
    event_id: Id


class Publisher(Protocol):
    def __call__(self, observation: Observation) -> Receipt: ...


# Same connection and transaction as the provider's domain write. Keep the key
# and digest after acknowledgement so a later reimport cannot resurrect it.
OUTBOX_SCHEMA = """CREATE TABLE observation_outbox (
    source_id TEXT PRIMARY KEY, digest TEXT NOT NULL, observation TEXT, status TEXT NOT NULL
)"""


def enqueue(db, observation: Observation):
    if not db.in_transaction:
        raise ValueError("provider_transaction_required")
    body = observation.canonical()
    digest = hashlib.sha256(body.encode()).hexdigest()
    entry = db.execute("SELECT digest FROM observation_outbox WHERE source_id=?",
                       (observation.source_event_id,)).fetchone()
    if entry:
        if entry[0] != digest:
            raise ValueError("conflict")
        return
    db.execute("INSERT INTO observation_outbox VALUES (?,?,?,'pending')",
               (observation.source_event_id, digest, body))


def drain_outbox(store, publish: Publisher, limit=32):
    """Call on startup and domain commit. Retry transient unavailability on readiness."""
    if not 1 <= limit <= 128:
        raise ValueError("invalid_limit")
    rows = store.run(lambda db: db.execute(
        "SELECT source_id,observation FROM observation_outbox WHERE status='pending' ORDER BY rowid LIMIT ?",
        (limit,)).fetchall())
    for source_id, raw in rows:
        try:
            receipt = publish(Observation.model_validate_json(raw))
            Receipt.model_validate(receipt)
            status = "delivered"
        except ValueError as exc:
            status = str(exc)
            if status not in {"expired", "invalid_event", "conflict"}:
                raise
        store.run(lambda db: db.execute(
            "UPDATE observation_outbox SET observation=NULL,status=? WHERE source_id=? AND status='pending'",
            (status, source_id)))
    return len(rows)


def fields(value, path):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from fields(child, path + "." + key if path else key)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from fields(child, f"{path}[{i}]")
    elif value is not None:
        yield {"name": path, "value": value}


class EventRegistry:
    def __init__(self, manifests):
        self.kinds = {}
        for module in manifests:
            for kind in module.event_kinds:
                if (not kind.name.startswith(module.name + ".") or kind.name in self.kinds
                        or not kind.transitions or not issubclass(kind.facts, Facts)):
                    raise ValueError("invalid_event_kind")
                self.kinds[kind.name] = (module.name, kind)

    def bind(self, owner: str, receive: Callable) -> Publisher:
        def publish(observation):
            registered = self.kinds.get(observation.kind)
            if registered is None or registered[0] != owner:
                raise ValueError("invalid_event")
            kind = registered[1]
            if observation.transition not in kind.transitions:
                raise ValueError("invalid_event")
            try:
                kind.facts.model_validate(observation.facts)
            except ValueError:
                raise ValueError("invalid_event") from None
            return receive(owner, kind, observation)
        return publish


WATERMARK_SCHEMA = """CREATE TABLE observation_watermark (
    provider TEXT, kind TEXT, subject_id TEXT, position INTEGER NOT NULL,
    PRIMARY KEY(provider,kind,subject_id)
)"""


def advance(db, provider: str, observation: Observation) -> bool:
    """Inside the engine's inbox transaction. Advance tombstones even for historical facts."""
    if not db.in_transaction:
        raise ValueError("engine_transaction_required")
    changed = db.execute(
        """INSERT INTO observation_watermark VALUES (?,?,?,?)
        ON CONFLICT(provider,kind,subject_id) DO UPDATE SET position=excluded.position
        WHERE excluded.position>observation_watermark.position""",
        (provider, observation.kind, observation.subject_id, observation.position))
    return changed.rowcount == 1 and not observation.historical and observation.parent_event_id is None
