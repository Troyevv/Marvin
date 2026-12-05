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
    entries_per_second: float | None = Field(None, ge=0, description="Observed processing rate in directory entries per second.")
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
