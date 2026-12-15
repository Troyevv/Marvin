"""Steam v1. All timestamps are UTC. Unknown facts are explicit on the wire."""

from datetime import UTC, date, datetime
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_serializer,
    model_validator,
)

T = TypeVar("T")
AppId = Annotated[int, Field(strict=True, gt=0, le=4294967295)]
GameKey = Annotated[str, Field(pattern=r"^steam:[1-9][0-9]{0,9}$")]
Country = Literal["KZ", "DE", "JP", "US"]
CURRENCIES = {"KZ": "KZT", "DE": "EUR", "JP": "JPY", "US": "USD"}
NewsType = Literal["patch", "update", "dlc", "event", "announcement"]
Source = Literal[
    "steam_web", "steam_wishlist", "steam_store", "steam_news", "steam_local", "windows_process", "nbk"
]
Reason = Literal["not_reported", "privacy_limited", "unsupported", "unavailable", "not_observed"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(Model):
    source: Source
    observed_at: AwareDatetime
    source_at: AwareDatetime | None = None
    url: str | None = None


class Fact(Model, Generic[T]):
    value: T | None
    reason: Reason | None
    evidence: Evidence | None

    @model_validator(mode="after")
    def consistent(self):
        if (self.value is None) != (self.reason is not None):
            raise ValueError("invalid_fact")
        return self


def fact(value=None, evidence=None, reason="not_reported"):
    return dict(value=value, reason=reason if value is None else None, evidence=evidence)


def utc(ts):
    return datetime.fromtimestamp(ts, UTC)


class Status(Model):
    source: Source
    state: Literal[
        "fresh",
        "stale",
        "privacy_limited",
        "offline",
        "rate_limited",
        "invalid_credentials",
        "unverified",
        "disabled",
        "not_observed",
    ]
    observed_at: AwareDatetime | None = None
    last_attempt_at: AwareDatetime | None = None
    retry_at: AwareDatetime | None = None
    reason: str | None = None


class Readiness(Model):
    library: list[Status] | None
    activity: list[Status] | None
    wishlist: list[Status] | None
    news: list[Status] | None
    store: list[Status] | None
    country: Country | None
    language: str | None


class Money(Model):
    """Amount = minor / 10**scale in currency."""

    minor: int = Field(strict=True, ge=0)
    currency: str = Field(pattern="^[A-Z]{3}$")
    scale: int = Field(ge=0, le=3)


class Price(Model):
    country: Country
    currency: str
    current: Money
    reference: Money | None
    discount_pct: int | None = Field(ge=0, le=100)
    previous_observed: Money | None
    previous_observed_at: AwareDatetime | None
    observed_at: AwareDatetime
    offer: Literal["base_game"] = "base_game"


class Interval(Model):
    start: AwareDatetime = Field(alias="from")
    to: AwareDatetime


class Minimum(Interval):
    amount: Money
    observed_at: AwareDatetime


class History(Model):
    country: Country
    currency: str
    points: list[Price]
    gaps: list[Interval]
    retained_from: AwareDatetime | None
    minimum_observed: Minimum | None


class Quote(Model):
    """Decimal RUB per 1 KZT. A budget estimate only."""

    base: Literal["KZT"] = "KZT"
    quote: Literal["RUB"] = "RUB"
    source: Literal["manual", "nbk"]
    rate: str
    adjustment_pct: str
    effective_rate: str
    valid_until: AwareDatetime
    effective_date: date | None = None
    checked_at: AwareDatetime | None = None
    published_at: AwareDatetime | None = None
    configured_at: AwareDatetime | None = None
    source_url: str | None = None


class DisplayFx(Model):
    state: Literal["available", "unavailable", "disabled"]
    reason: (
        Literal["expired", "missing", "invalid_quote", "unsupported_pair", "permission_denied", "disabled"]
        | None
    ) = None
    quote: Quote | None = None


class Estimate(Model):
    amount: Money
    estimated: Literal[True] = True


class Tag(Model):
    id: AppId
    label: str


class Metadata(Model):
    app_id: AppId
    game_key: GameKey
    title: Fact[str]
    genres: Fact[list[Tag]]
    categories: Fact[list[Tag]]
    cover_url: Fact[str]
    store_url: str
    availability: Fact[Literal["paid", "free", "coming_soon", "released_unknown_price", "unavailable"]]


class LibraryFacts(Model):
    owned: Fact[bool]
    installed: Fact[bool]
    lifetime_minutes: Fact[int]
    last_played_at: Fact[AwareDatetime]


class LibraryGame(LibraryFacts):
    metadata: Metadata


class OptionalEstimate(Model):
    @model_serializer(mode="wrap")
    def serialize_estimate(self, handler):
        result = handler(self)
        for key in ("display_estimate", "price"):
            if key not in self.model_fields_set:
                result.pop(key, None)
        return result


class WishlistGame(OptionalEstimate):
    metadata: Metadata
    added_at: Fact[AwareDatetime]
    release_state: Fact[Literal["coming_soon", "released", "early_access", "unavailable"]]
    release_label: Fact[str]
    price: Fact[Price]
    display_estimate: Estimate | None = None


class Achievement(Model):
    id: str
    name: Fact[str]
    description: Fact[str]
    unlocked: Fact[bool]
    unlocked_at: Fact[AwareDatetime]
    hidden: Fact[bool]


class AchievementPage(Model):
    unlocked: Fact[int]
    total: Fact[int]
    items: list[Achievement]
    next_cursor: str | None


class Game(OptionalEstimate):
    metadata: Metadata
    library: LibraryFacts | None
    achievements: AchievementPage | None
    price: Fact[Price] | None = None
    display_estimate: Estimate | None = None


class Session(Model):
    session_id: str
    game_key: GameKey
    device_id: str
    state: Literal["running", "completed", "interrupted"]
    started_at: Fact[AwareDatetime]
    ended_at: Fact[AwareDatetime]
    last_seen_at: AwareDatetime
    observed_seconds: int
    evidence_quality: Literal["confirmed", "partial"]
    coverage_gaps: list[Interval]


class Totals(Model):
    session_count: int
    observed_seconds: int


class Bucket(Interval, Totals):
    pass


class GameStats(Totals):
    game_key: GameKey


class Stats(Totals):
    scope_from: AwareDatetime
    scope_to: AwareDatetime
    coverage_from: AwareDatetime | None
    by_bucket: list[Bucket]
    coverage_gaps: list[Interval]
    top_games: list[GameStats]


class News(Model):
    news_id: str
    app_ids: list[AppId]
    original_id: str
    title: str = Field(max_length=300)
    excerpt: str | None = Field(max_length=600)
    publisher: str | None
    published_at: Fact[AwareDatetime]
    type: NewsType
    url: str
    official_evidence: Literal["steam_announcement"] = "steam_announcement"
    evidence: Evidence
    read: bool = False


class Response(Model, Generic[T]):
    schema_version: Literal[1] = 1
    device_id: str
    account_ref: str
    status: Literal["ok", "partial", "unavailable"]
    data: T | None
    sources: list[Status]
    next_cursor: str | None = None
    display_fx: DisplayFx | None = Field(None, exclude_if=lambda value: value is None)
