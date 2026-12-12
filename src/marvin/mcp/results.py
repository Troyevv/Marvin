"""Shared typed response envelope, independent of the Windows probe."""

from contextvars import ContextVar
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from marvin.core.models import now

call_id = ContextVar("marvin_call_id", default=None)


class Metadata(BaseModel):
    source: str
    source_time: str | None
    observed_at: str | None
    generated_at: str
    revision: str | None
    completeness: Literal["complete", "partial"]
    limitations: list[str]


class Result[T](BaseModel):
    schema_version: Literal["1"] = "1"
    request_id: str = Field(default_factory=lambda: call_id.get() or uuid4().hex)
    status: Literal["ok"] = "ok"
    data: T
    meta: Metadata
    error: None = None


def result(data, source, observed_at=None, revision=None):
    return Result(
        data=data,
        meta={
            "source": source,
            "source_time": observed_at,
            "observed_at": observed_at,
            "generated_at": now(),
            "revision": revision,
            "completeness": "complete",
            "limitations": [] if observed_at else ["source_time_unavailable"],
        },
    )
