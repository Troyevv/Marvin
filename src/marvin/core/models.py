"""Shared runtime timestamps and message delivery contract."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel


def now() -> str:
    return datetime.now(UTC).isoformat()


class Receipt(BaseModel):
    message_id: str
    status: Literal["accepted"]
    delivery: Literal["queued", "displayed", "dismissed", "expired", "stored"]
