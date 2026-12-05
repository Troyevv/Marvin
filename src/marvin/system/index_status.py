"""Public, read-only file index snapshot shared by the panel and MCP."""

from typing import Literal

from pydantic import Field

from marvin.core.config import Model



class RankedDirectory(Model):
    path: str
    bytes: int


class RankedPath(RankedDirectory):
    allocated: int | None = None


class VerifiedSize(Model):
    path: str = Field(description="Scope-relative file name or first-level folder name.")
    bytes: int = Field(ge=0, description="Verified logical length, or a sum over verified names in this group.")


class VerifiedFolder(Model):
    """All ordinary files in a small folder observed directly at report time."""
    path: str
    bytes: int = Field(ge=0, description="Sum of current logical lengths of all observed files in this folder.")
    file_count: int = Field(ge=0, le=64, description="Number of directly verified regular, single-link files.")


class PreliminaryReport(Model):
    """Independently authorized files from a bounded candidate sample, counted per name."""

    coverage: Literal["verified_sample"] = "verified_sample"
    verified_files: int = Field(ge=1, le=32, description="Number of accessible file names with a matching live identity and observed logical size.")
    logical_bytes: int = Field(ge=0, description="Sum of live logical bytes of those file names. This sample can cover only part of the scope.")
    folders: list[VerifiedSize] = Field(max_length=32, description="Disjoint first-level folders ranked by the sum of verified sample bytes. A dot groups files directly under the scope.")
    files: list[VerifiedSize] = Field(max_length=10, description="Up to ten largest verified files in the sample, ordered by current logical bytes.")


class Category(Model):
    category: str
    bytes: int
    count: int


class Space(Model):
    bytes: int
    unknown: int


class VolumeSpace(Model):
    """Windows volume occupancy measured independently of indexed file names."""
    used: int = Field(ge=0, description="Used bytes reported for the selected whole Windows volume.")
    free: int = Field(ge=0, description="Free bytes reported by Windows for the current user.")
    total: int = Field(ge=0, description="Total bytes reported by Windows for this volume.")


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


class LiveFolder(Model):
    path: str = Field(description="Disjoint first-level folder, relative to the selected scope.")
    logical_bytes: int = Field(ge=0, description="Logical bytes covered by this observation.")
    file_count: int = Field(ge=0)
    coverage: Literal["verified_subtotal", "complete"]


class WallSeconds(Model):
    """Exclusive elapsed seconds on this scope's scheduler/writer timeline."""
    admission: float = Field(ge=0, description="From first local observation of a granted scope to its writer turn, including any index startup or migration.")
    schedule: float = Field(ge=0, description="Queue selection, ticket assignment and ordinary reader scheduling.")
    dispatch: float = Field(ge=0, description="Remainder inside measured scheduler service turns after the named stages.")
    grant: float | None = Field(None, ge=0, description="Writer verification of the ordinary user token, scope and metadata grant.")
    sql_state: float | None = Field(None, ge=0, description="Writer reads of current root state and transaction progress from SQLite.")
    prune_check: float | None = Field(None, ge=0, description="Writer probing the stale-row queue when no sweep was available.")
    ticket_check: float | None = Field(None, ge=0, description="Writer checking the SQLite ticket before consuming a reader page.")
    publication_lock: float | None = Field(None, ge=0, description="Writer waiting to acquire the publication lock before committing.")
    pin: float = Field(ge=0)
    enumerate: float = Field(ge=0)
    wait: float = Field(ge=0)
    sql_apply: float = Field(ge=0)
    sql_commit: float = Field(ge=0)
    prune: float = Field(ge=0)
    publish: float = Field(ge=0)
    journal: float = Field(ge=0)
    idle: float = Field(ge=0)
    unattributed: float = Field(ge=0, description="Actual elapsed time outside independently measured owner spans.")


class ReaderSeconds(Model):
    """Sums across native readers. Backpressure is excluded from worker_seconds."""
    pin: float = Field(ge=0)
    page: float = Field(ge=0)
    size: float = Field(ge=0)
    acl: float = Field(ge=0)
    cache: float = Field(ge=0)
    backpressure: float = Field(ge=0)


class ReaderCounts(Model):
    cache_hits: int = Field(ge=0)
    cache_misses: int = Field(ge=0)
    page_facts: int = Field(ge=0)
    live_size_reads: int = Field(ge=0)


class OrdinaryScan(Model):
    """Policy and measurements for this process's current or most recently completed ordinary scan."""
    background_mode: Literal["background", "game"]
    mode: Literal["background", "game", "requested"]
    mode_reason: Literal["setting", "user", "fullscreen_direct3d"]
    workers: int = Field(ge=1, le=4, description="Reader concurrency budget.")
    backend: str | None = None
    origin: Literal["background", "requested", "cached"] | None = Field(None, description="Cached means the existing committed index was reused; no traversal or durable-build duration is reported. A completed explicit scan measurement survives later background activity.")
    elapsed_seconds: float | None = Field(None, ge=0, description="Measured wall seconds from accepted explicit request or observed background backlog.")
    enumerated: int | None = Field(None, ge=0, description="Entries enumerated during this observation.")
    committed: int | None = Field(None, ge=0, description="Entries committed during this observation.")
    worker_seconds: float | None = Field(None, ge=0, description="Sum of reader service times, overlapping with the owner and other readers.")
    reader_seconds: ReaderSeconds | None = None
    reader_counts: ReaderCounts | None = None
    last_report_seconds: float | None = Field(None, ge=0, description="Duration through snapshot validation and final authorization of a real report. Updated during scanning, or captured once on the first read of an otherwise unobserved completed/cached result. Report and writer can run concurrently.")
    wall_seconds: WallSeconds | None = None
    first_ranking_seconds: float | None = Field(None, ge=0, description="First observed useful ranking of distinct positive-size folders. Includes report polling latency.")
    traversal_seconds: float | None = Field(None, ge=0, description="Elapsed to the latest terminal page accepted by the ordinary reader for a valid directory ticket. Published only once the directory queue and applicable change fence are drained. Excludes subsequent SQLite consumption. Null without a terminal page in this run.")
    durable_seconds: float | None = Field(None, ge=0, description="Elapsed time until the reconciled index and applicable change cursor committed.")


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
    ordinary: OrdinaryScan | None = None
    live_folders: list[LiveFolder] = Field(default_factory=list, description="Largest independently checked first-level branches, largest observed logical subtotal first. Coverage applies per row.")
    preliminary: PreliminaryReport | None = Field(None, description="Bounded read-time sample while indexing or partial. Null when no authorized sample is available.")
    verified_folders: list[VerifiedFolder] = Field(default_factory=list, max_length=3, description="Complete direct listings of accessible leaf directories with up to 64 regular single-link files. Subdirectories, protected members, reparse points, unsupported metadata or incomplete checks exclude the folder. Returned while indexing or partial, independently of the sampled file ranking.")
    volume_space: VolumeSpace | None = Field(None, description="Current whole-volume occupancy in bytes. Requires both metadata and inventory grants. Null for directory scopes.")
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
    if (data.get("directory_count") is not None and "categories" in data
            and "file_count" not in data and "logical_bytes" not in data):
        categories = data.get("categories", [])
        data = dict(data, file_count=sum(row["count"] for row in categories),
                    logical_bytes=sum(row["bytes"] for row in categories))
    return IndexAnalytics.model_validate(data).model_dump()
