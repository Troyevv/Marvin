"""Versioned, bounded data crossing the Dot boundary."""

from datetime import UTC, datetime
from typing import Annotated, Literal, get_args
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from marvin.core.rich_response import RichResponse

from marvin.core.notification import Category, Notification

CATEGORIES = get_args(Category)
Severity = Literal["info", "warning", "critical"]
Freshness = Literal["fresh", "stale", "unknown"]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
Cursor = Annotated[int, Field(ge=0, le=2**63 - 1)]
Limit = Annotated[int, Field(ge=1, le=50)]


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


class Rule(Contract):
    threshold: int = Field(95, ge=1, le=100)
    hysteresis: int = Field(5, ge=1, le=50)
    duration: int = Field(60, ge=0, le=3600)
    cooldown: int = Field(600, ge=30, le=86400)

    @model_validator(mode="after")
    def reachable_reset(self):
        if self.hysteresis > self.threshold:
            raise ValueError("invalid_argument")
        return self


class Preferences(Contract):
    auto_show_answers: bool = True
    monitoring: bool = True
    allowed: list[Category] = Field(default_factory=list, max_length=7)
    categories: list[Category] = Field(
        default_factory=lambda: list(CATEGORIES), max_length=7
    )
    briefing: bool = True
    steam_briefing: bool = Field(False, strict=True)
    frequency: Literal["daily", "always", "new"] = "daily"
    generation_timeout: int = Field(180, ge=30, le=900)
    generation_retries: int = Field(2, ge=0, le=2)
    wait_seconds: int = Field(3, ge=0, le=15)
    quiet_start: int = Field(22, ge=0, le=23)
    quiet_end: int = Field(7, ge=0, le=23)
    rule: Rule = Field(default_factory=Rule)


class SourceLink(Contract):
    label: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def web_link(cls, value):
        target = urlsplit(value)
        if (
            target.port == 0
            or target.scheme not in {"https", "http"}
            or not target.hostname
            or target.username is not None
            or target.password is not None
            or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value)
        ):
            raise ValueError("invalid_argument")
        return value


class Card(Contract):
    category: Category
    title: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=650)
    provenance: str = Field(min_length=1, max_length=100)
    observed_at: AwareDatetime | None
    severity: Severity = "info"
    availability: Literal["available", "last_known", "unavailable"] = "available"
    fresh_for_seconds: int = Field(3600, ge=1, le=86400)
    rich_response: RichResponse | None = None
    links: list[SourceLink] = Field(default_factory=list, max_length=8)
    event_ids: list[Key] = Field(default_factory=list, max_length=32)


class Report(Contract):
    version: Literal[1]
    briefing_id: Key
    generated_at: AwareDatetime
    valid_until: AwareDatetime
    timezone: str = Field(max_length=64)
    cards: list[Card] = Field(min_length=1, max_length=7)

    @field_validator("timezone")
    @classmethod
    def timezone_known(cls, value):
        # Windows may have no IANA database. UTC is always available.
        if value != "UTC":
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                from PySide6.QtCore import QTimeZone

                if not QTimeZone.isTimeZoneIdAvailable(value.encode()):
                    raise ValueError("invalid_argument") from None
        return value

    @model_validator(mode="after")
    def consistent(self):
        if (
            len({c.category for c in self.cards}) != len(self.cards)
            or self.generated_at > datetime.now(UTC)
            or not 0 < (self.valid_until - self.generated_at).total_seconds() <= 86400
            or any(
                c.observed_at and c.observed_at > self.generated_at for c in self.cards
            )
        ):
            raise ValueError("invalid_argument")
        return self


class Event(Contract):
    event_id: Key
    source: Key
    kind: Key
    category: Category
    severity: Severity
    observed_at: AwareDatetime | None
    received_at: AwareDatetime
    valid_until: AwareDatetime | None
    freshness: Freshness
    revision: int
    completeness: Literal["complete", "partial"]
    source_state: Literal["available", "unavailable", "unknown"] = "unknown"
    summary: str
    value: float | None


class Page(Contract):
    events: list[Event]
    cursor: int
    history_gap: bool
    retained_after: int
    has_more: bool


class Context(Contract):
    categories: dict[Category, Event | None]


class Published(Contract):
    briefing_id: Key
    received_at: AwareDatetime


EditionRevision = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class LatestBriefing(Contract):
    revision: EditionRevision | None
    report: Report | None


class BriefingStatus(Contract):
    latest: Published | None
    freshness: Freshness


class RemoteSettings(Contract):
    allowed: list[Category]
    monitoring: bool
    version: Literal[1] = 1


class VisionInfo(Contract):
    provider: Literal["dot_probe"] = "dot_probe"
    modes: list[Literal["single_image"]] = ["single_image"]
    readiness: Literal["consent_required", "permission_denied"]
    source: Literal["marvin_dot_synthetic_probe"] = "marvin_dot_synthetic_probe"
    timeout_seconds: int
    max_bytes: int
    max_concurrent: Literal[1] = 1
    errors: tuple[str, ...] = (
        "permission_denied",
        "busy",
        "timeout",
        "source_unavailable",
    )
    media_type: Literal["image/png"] = "image/png"
    cancellation: Literal["local_denial_or_grant_revocation"] = (
        "local_denial_or_grant_revocation"
    )
