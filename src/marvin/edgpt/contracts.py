"""Public version-one EDGPT query and commander notebook models."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, HttpUrl, model_validator

from marvin.core.config import Model

Short = Annotated[str, Field(min_length=1, max_length=256)]
Scope = Annotated[
    str,
    Field(
        min_length=1,
        max_length=2048,
        description="Opaque commander/world/save scope returned by edgpt_list_sessions.",
    ),
]
Cursor = Annotated[
    str,
    Field(
        max_length=180,
        description="Opaque continuation from an identical query. Restart on stale_cursor.",
    ),
]
Limit = Annotated[
    int,
    Field(
        ge=1,
        le=50,
        strict=True,
        description="Maximum records or fragments per page, 1–50.",
    ),
]
Section = Literal[
    "commander",
    "ships",
    "fleet",
    "inventory",
    "engineers",
    "missions",
    "navigation",
    "economy",
    "combat",
    "exploration",
    "carrier",
    "powerplay",
    "colonisation",
]
Category = Literal[
    "raw_trader",
    "manufactured_trader",
    "encoded_trader",
    "farming_site",
    "combat_zone",
    "engineer",
    "ship_shop",
    "module_shop",
    "exobiology",
    "favorite_place",
    "note",
]
Labels = Annotated[list[Short], Field(max_length=32)]


class Source(Model):
    kind: Literal["personal_observation", "external", "user_note"]
    url: HttpUrl | None = None
    description: Short | None = None

    @model_validator(mode="after")
    def external_url(self):
        if self.kind == "external" and self.url is None:
            raise ValueError("external sources require a URL")
        return self


class Knowledge(Model):
    category: Category
    title: Short
    system: Short | None = None
    station: Short | None = None
    body: Short | None = None
    signal: Short | None = None
    system_address: Short | None = None
    market_id: Short | None = None
    body_id: Short | None = None
    materials: Labels = Field(default_factory=list)
    method: Short | None = None
    efficiency: float | None = Field(default=None, allow_inf_nan=False)
    unit: Short | None = None
    notes: Annotated[str, Field(max_length=4096)] = ""
    tags: Labels = Field(default_factory=list)
    source: Source
    verification: Literal[
        "unverified", "personally_verified", "externally_reported"
    ] = "unverified"
    observed_at: Annotated[AwareDatetime, Field(strict=False)] | None = None
    verified_at: Annotated[AwareDatetime, Field(strict=False)] | None = None

    @model_validator(mode="after")
    def check_evidence(self):
        if self.verification == "personally_verified" and (
            self.source.kind != "personal_observation" or not self.verified_at
        ):
            raise ValueError("personal verification needs a dated personal observation")
        if (
            self.verification == "externally_reported"
            and self.source.kind != "external"
        ):
            raise ValueError("externally reported findings require an external source")
        if self.efficiency is not None and not self.unit:
            raise ValueError("efficiency needs a unit")
        return self


class KnowledgeEntry(Model):
    id: str
    revision: int
    archived: bool
    created: str
    updated: str
    days_since_verification: int | None
    record: Knowledge


class KnowledgeResult(Model):
    status: Literal["saved", "updated", "archived", "candidates"]
    ids: list[str]
    revision: int | None


class KnowledgePage(Model):
    entries: list[KnowledgeEntry]
    next_cursor: str | None


class Provenance(Model):
    seq: int
    source: int
    filename: str
    position: int | None
    kind: str
    event: str | None
    source_time: str | None
    observed_at: str
    prefix_hash: str | None


class Collector(Model):
    state: str
    source_available: bool | None = None
    game_running: bool | None = None


type GameValue = (
    dict[str, GameValue] | list[GameValue] | str | int | float | bool | None
)


class QueryRow(Model):
    kind: str
    key: str
    owner: str | None = None
    quality: str
    freshness: str | None = None
    provenance: Provenance | None = None
    # Values are normalized by the named projection. Large values use JSON Pointer fragments.
    value: GameValue = Field(
        description="Normalized fields for this record kind. For current rows value.value is the domain payload, field_observations maps fields to source seq, unit is CR, t or count when applicable. Activity rows include action, details, session and origin."
    )
    path: str | None = None
    text_offset: int | None = None


class GamePage(Model):
    scope: str | None
    revision: int
    archive_revision: int
    up_to_date: bool
    collector: Collector
    session_status: str | None
    source_time: str | None
    observed_at: str | None
    limitations: list[str]
    rows: list[QueryRow]
    next_cursor: str | None


class ReportReceipt(Model):
    task_id: str
