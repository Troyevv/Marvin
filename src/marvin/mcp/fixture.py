"""Single-owner synthetic fixture and message receipts. No caller-selected paths."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

Marker = Literal["amber", "blue"]
Delivery = Literal["queued", "displayed"]


def now() -> str:
    return datetime.now(UTC).isoformat()


class FixtureState(BaseModel):
    fixture_id: str
    marker: Marker
    revision: int
    changed_at: str


class Receipt(BaseModel):
    message_id: str
    status: Literal["accepted"]
    delivery: Delivery


class Fixture:
    def __init__(self, directory: Path, owner: tuple[str, str, str]):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        namespace = hashlib.sha256(json.dumps(owner).encode()).hexdigest()
        self.path = directory / (namespace + ".sqlite")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1), fixture_id TEXT,
                    marker TEXT, revision INTEGER, changed_at TEXT);
                CREATE TABLE IF NOT EXISTS writes (key TEXT PRIMARY KEY, marker TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, payload TEXT, delivery TEXT);
            """)
            db.execute(
                "INSERT OR IGNORE INTO state VALUES (1, ?, 'amber', 0, ?)",
                (uuid4().hex, now()),
            )

    @staticmethod
    def _read(db: sqlite3.Connection) -> FixtureState:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT fixture_id, marker, revision, changed_at FROM state"
        ).fetchone()
        return FixtureState(**row)

    def read(self) -> FixtureState:
        with closing(sqlite3.connect(self.path)) as db:
            return self._read(db)

    def write(
        self, key: str, marker: Marker, authorize: Callable[[], int]
    ) -> FixtureState:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            authorize()
            prior = db.execute(
                "SELECT marker, result FROM writes WHERE key=?", (key,)
            ).fetchone()
            if prior:
                if prior[0] != marker:
                    raise ValueError("conflict")
                return FixtureState.model_validate_json(prior[1])
            db.execute(
                "UPDATE state SET marker=?, revision=revision+1, changed_at=?",
                (marker, now()),
            )
            result = self._read(db)
            db.execute(
                "INSERT INTO writes VALUES (?, ?, ?)",
                (key, marker, result.model_dump_json()),
            )
            return result

    def accept(
        self, message_id: str, payload: str, authorize: Callable[[], int]
    ) -> Receipt:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            authorize()
            db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?, ?, 'queued')",
                (message_id, payload),
            )
            stored, delivery = db.execute(
                "SELECT payload, delivery FROM messages WHERE id=?", (message_id,)
            ).fetchone()
            if stored != payload:
                raise ValueError("conflict")
            return Receipt(message_id=message_id, status="accepted", delivery=delivery)

    def acknowledge(self, message_id: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE messages SET delivery='displayed' WHERE id=?", (message_id,)
            )

    def status(self, message_id: str) -> Receipt:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT delivery FROM messages WHERE id=?", (message_id,)
            ).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            return Receipt(message_id=message_id, status="accepted", delivery=row[0])
