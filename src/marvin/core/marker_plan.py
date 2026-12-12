"""Data-only contract of the Windows acceptance action."""

from typing import Annotated, Literal

from pydantic import Field

from .config import Model

Slot = Literal["A", "B"]
Scope = Literal["user", "machine"]
Value = Annotated[int, Field(strict=True, ge=0, le=1)]


class Step(Model, frozen=True):
    slot: Slot
    before: Value | None
    after: Value | None
