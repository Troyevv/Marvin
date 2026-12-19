"""Public v1 types. Source paths and local configuration have no representation here."""

from typing import Annotated, Literal

from pydantic import Field, model_validator, StrictBool, StrictInt

from marvin.core.config import Model

Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Text = Annotated[str, Field(max_length=256)]
Number = Annotated[int, Field(ge=-(2**53 - 1), le=2**53 - 1)]
Value = Text | Number | bool | None
Timestamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|\+00:00)$")]
Operator = Literal["eq", "in", "contains", "gte", "lte"]
Coverage = Literal["complete", "partial"]


class Sort(Model):
    field: Id
    direction: Literal["asc", "desc"]


class Filter(Model):
    field: Id
    op: Operator
    value: Value | Annotated[list[Value], Field(min_length=1, max_length=20)]


class Page(Model):
    limit: StrictInt = Field(20, ge=1, le=50)
    cursor: str | None = Field(None, min_length=1, max_length=128)


class Games(Page):
    game_id: Id | None = None
    running_only: StrictBool = False


class Source(Model):
    source_id: Id


class Snapshot(Source):
    snapshot_id: Id | None = None


class Query(Page, Snapshot):
    view_id: Id
    columns: list[Id] | None = Field(None, min_length=1, max_length=20)
    filters: list[Filter] = Field(default_factory=list, max_length=8)
    sort: list[Sort] = Field(default_factory=list, max_length=2)


class Refresh(Source):
    idempotency_key: Key


class Capability(Model):
    kind: Literal["snapshots", "live_telemetry", "commands"]
    state: Literal["available", "unavailable"]
    reason: str | None = None


class SourceState(Source):
    game_id: Id
    label: str
    state: Literal["needs_access", "waiting", "indexing", "ready", "error", "paused", "unavailable"]
    capabilities: list[Capability]
    latest_snapshot_id: Id | None
    saved_at: Timestamp | None


class Game(Model):
    game_id: Id
    title: str
    installed: bool
    running: bool
    profile_state: Literal["available", "missing", "unsupported"]
    capabilities: list[Capability]
    sources: list[SourceState]


class GamePage(Model):
    items: list[Game]
    next_cursor: str | None


class SnapshotRef(Source):
    snapshot_id: Id
    saved_at: Timestamp | None
    observed_at: Timestamp
    game_elapsed_seconds: Number | None
    game_version: str | None
    profile_version: str
    completeness: Coverage
    limitations: list[str]


class ImportStatus(Model):
    state: str
    progress_percent: int | None = Field(ge=0, le=100)
    reason: str | None
    task_id: Id | None


class Status(Model):
    source: SourceState
    latest_snapshot: SnapshotRef | None
    last_observed_at: Timestamp | None
    newer_completed_save: bool | None
    freshness: Literal["latest_known", "newer_available", "unknown"]
    import_: ImportStatus | None = Field(alias="import")


class Decision(Source):
    disposition: Literal["queued", "already_running", "unchanged", "waiting_for_save", "deferred"]
    task_id: Id | None
    latest_snapshot_id: Id | None
    reason: str | None


class Column(Model):
    field_id: Id
    label: Text
    type: Literal["string", "integer", "decimal", "boolean", "enum", "timestamp"] = "string"
    nullable: bool = True
    unit: Text | None = None
    filter_ops: list[Operator] = ["eq", "in", "contains"]
    sortable: bool = True
    enum_values: list[Text] | None = Field(None, max_length=32)


class Cell(Model):
    field_id: Id
    value: Value
    unknown_reason: str | None = None

    @model_validator(mode="after")
    def reason(self):
        if self.value is None and not self.unknown_reason:
            raise ValueError("unknown_reason")
        return self


class Row(Model):
    row_id: Id
    cells: list[Cell]


class View(Model):
    view_id: Id
    title: Text
    view_schema_version: int = 1
    fields: list[Column] = Field(min_length=1, max_length=20)
    default_sort: list[Sort] = Field(default_factory=list, max_length=2)
    completeness: Coverage = "complete"
    limitations: list[str] = []


class Views(Model):
    snapshot: SnapshotRef
    views: list[View]


class Section(Model):
    section_id: Id
    title: Text
    fields: list[Column]
    rows: list[Row] = Field(max_length=10)
    total_rows: int | None
    truncated: bool


class Overview(Model):
    snapshot: SnapshotRef
    overview_schema_version: int = 1
    sections: list[Section]


class Rows(Model):
    snapshot_id: Id
    view_id: Id
    view_schema_version: int
    items: list[Row]
    next_cursor: str | None
