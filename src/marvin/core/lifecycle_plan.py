"""Versioned data exchanged by the System provider and Core Operations."""
from typing import Annotated, Literal

from pydantic import Field

from .config import Model
from .file_plan import Hash, Identifier, ShortPath

Method = Literal["launch", "close", "terminate", "uninstall"]
Kind = Literal["processes", "applications"]


class LifecycleStep(Model, frozen=True):
    method: Method
    target_id: Hash
    name: ShortPath
    source: ShortPath
    identity: ShortPath
    executable: ShortPath | None = None
    pid: int | None = None
    # Decimal FILETIME ticks preserve 100 ns precision across Qt/JSON clients.
    created_ticks: str | None = None
    version: str | None = None
    publisher: str | None = None
    package_code: str | None = None


class LifecyclePlan(Model, frozen=True):
    version: Literal[3] = 3
    action: Literal["application_lifecycle"] = "application_lifecycle"
    operation_id: Identifier
    profile: Hash
    steps: tuple[LifecycleStep]
    expires: int
    idempotency_key: str
    reversible: Literal[False] = False
    rollback_of: None = None
    elevation: Literal[False] = False
    risk: Literal["start_program", "request_close", "unsaved_data_loss", "remove_program"]
