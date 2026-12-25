"""Bounded v3 snapshot views; node data is returned only as a requested page."""

from typing import Literal
from pydantic import Field
from marvin.core.config import Model


class AnalysisReceipt(Model):
    request_id: str
    snapshot_id: str | None = None
    state: str
    scope_id: str
    directory: str
    reason: str | None = None


class AnalysisEntry(Model):
    node_id: int
    parent_id: int | None
    file_id: str
    path: str
    directory: bool
    complete: bool
    partial: bool
    temporary_candidate: bool
    logical_bytes: int
    allocated_bytes: int | None
    file_count: int
    directory_count: int
    modified_ns: int | None
    created_ns: int | None
    category: str
    error: int


class AnalysisSummary(Model):
    revision: int
    node_id: int
    logical_bytes: int
    allocated_bytes: int | None
    file_count: int
    directory_count: int
    error: int
    complete: bool
    partial: bool
    category_bytes: dict[str, int]
    category_files: dict[str, int]
    size_model: Literal["logical_per_entry"]
    allocation_model: Literal["per_entry"]
    allocated_unique_bytes: int | None
    allocated_unknown_files: int | None


class AnalysisView(AnalysisReceipt):
    schema_version: Literal[3] = 3
    snapshot_reused: bool | None = Field(None, description=(
        "True if this request joined another request's running or completed scan. "
        "False for the original request, including retries with the same key. Null without a snapshot."))
    created_at: float | None = None
    completed_at: float | None = None
    revision: int = 0
    aggregate_basis: Literal["scan_interval"] = "scan_interval"
    fresh: bool = Field(False, description="No change detected since scan start. Contributors may have lost access since observation.")
    visibility: Literal["verified", "partial", "unverified"] = "unverified"
    progress: dict[str, int | str | None] | None = None
    coverage: dict[str, int] | None = None
    memory: dict[str, int] | None = None
    timings: dict[str, float | None] | None = None
    summary: AnalysisSummary | None = None
    items: list[AnalysisEntry] = Field(description="Paths and identities checked for current metadata access before publication. Sizes are scan observations.")
    next_offset: int | None
    total_matches: int | None = None
