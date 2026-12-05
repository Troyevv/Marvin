"""Public, read-only file index snapshot shared by the panel and MCP."""

from typing import Literal

from pydantic import Field

from marvin.core.config import Model


class RankedDirectory(Model):
    path: str
    bytes: int


class RankedPath(RankedDirectory):
    allocated: int | None = None


class Category(Model):
    category: str
    bytes: int
    count: int


class Space(Model):
    bytes: int
    unknown: int


class Hour(Model):
    hour: int
    used: int
    free: int


class SpaceSample(Model):
    observed: float
    used: int
    free: int


class IndexWork(Model):
    """Committed work since instrumentation began for this scope. Contains no names."""
    since: int = Field(ge=0, description="Unix seconds when these counters began for this scope.")
    pending_deep: int = Field(ge=0, description="Queued directories requiring recursive reconciliation.")
    pending_shallow: int = Field(ge=0, description="Queued directories requiring a single-directory listing.")
    sweeps_pending: int = Field(ge=0, description="Directories awaiting reconciliation of previous index rows.")
    inaccessible_directories: int = Field(ge=0, description="Directories currently tracked in the retry registry.")
    new_names: int = Field(ge=0, description="Visits which inserted a previously absent name.")
    changed_names: int = Field(ge=0, description="Visits which replaced previously indexed metadata.")
    unchanged_names: int = Field(ge=0, description="Visits which found the previously indexed metadata unchanged.")
    enumerate_seconds: float = Field(ge=0, description="Worker wall seconds fetching completed metadata batches.")
    apply_seconds: float = Field(ge=0, description="Worker wall seconds enriching and applying completed batches before commit.")
    prune_seconds: float = Field(ge=0, description="Worker wall seconds reconciling previous rows before commit.")
    checkpoint_present: bool = Field(description="The scope has a saved USN journal identity and position.")
    journal_advances: int | None = Field(None, ge=0, description="Committed USN cursor advances since measurement began. Whole-volume scopes only.")
    journal_at_tail: bool | None = Field(None, description="The last sampled cursor reached the then-observed end. Whole-volume scopes only.")
    journal_sample_at: float | None = Field(None, description="Unix seconds of the last cursor advance or tail-state transition.")


class IndexAnalytics(Model):
    schema_version: Literal[2] = 2
    state: Literal["waiting", "indexing", "ready", "partial", "paused", "unavailable", "error"]
    stage: str | None = Field(None, description="Current operation, e.g. attach, enumerate, journal, reconcile or prune.")
    reason: str | None = Field(None, description="Path-free reason for the last state transition.")
    system_code: int | None = Field(None, description="Numeric OS or SQLite error code when supplied by the failing operation.")
    mechanism: str | None = None
    paused: bool = Field(False, description="Locally requested pause, retained across restarts.")
    rebuilt_after_damage: bool = False
    error: str | None = None
    updated: float | None = Field(None, description="Unix seconds of the last successful reconciliation.")
    retry_at: float | None = Field(None, description="Unix seconds of the next automatic retry.")
    entries_per_second: float | None = Field(None, ge=0, description="Committed directory entries visited per elapsed second, including revisits and time spent in reconciliation. Null outside active indexing or before the first measurement.")
    work: IndexWork | None = Field(None, description="Path-free committed counters for the permitted scope; historical visits before measurement are excluded.")
    processed: int | None = Field(None, ge=0, description="Entries visited, including revisits. This is a work counter.")
    skipped: int | None = Field(None, ge=0, description="Directories currently known to have incomplete coverage.")
    file_count: int | None = Field(None, ge=0, description="Unique indexed file names in this scope.")
    directory_count: int | None = Field(None, ge=0, description="Unique indexed directory names below the selected root.")
    logical_bytes: int | None = Field(None, ge=0, description="Logical length in bytes, counted per file name.")
    withheld_paths: int = Field(0, ge=0, description="Ranking rows suppressed because metadata access could not be confirmed at read time.")
    physical: Space | None = None
    categories: list[Category] = Field(default_factory=list)
    folders: list[RankedDirectory] = Field(default_factory=list)
    files: list[RankedPath] = Field(default_factory=list)
    temporary_files: list[RankedPath] = Field(default_factory=list)
    growth: list[RankedDirectory] = Field(default_factory=list)
    latest: SpaceSample | None = None
    history: list[Hour] = Field(default_factory=list)


def snapshot(data):
    """Produce the same versioned values for all consumers of FileIndex.report()."""
    if data.get("directory_count") is not None and "categories" in data:
        categories = data.get("categories", [])
        data = dict(data, file_count=sum(row["count"] for row in categories),
                    logical_bytes=sum(row["bytes"] for row in categories))
    return IndexAnalytics.model_validate(data).model_dump()
