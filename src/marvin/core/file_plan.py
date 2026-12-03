"""Public immutable operation contracts. Implementations are bound by composition."""

from typing import Annotated, Literal

from pydantic import Field
from .config import Model

FileAction = Literal[
    "create_text",
    "replace_text",
    "copy",
    "move",
    "recycle",
    "delete",
    "empty_recycle",
    "cleanup_batch",
    "create_directory",
    "remove_empty_directory",
]
ShortPath = Annotated[str, Field(min_length=1, max_length=2048)]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class FileIdentity(Model, frozen=True):
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int


class DirectoryIdentity(Model, frozen=True):
    path: ShortPath
    device: int
    inode: int


class FileStep(Model, frozen=True):
    method: FileAction
    path: ShortPath
    destination: ShortPath | None = None
    before: FileIdentity | None
    content_hash: Hash | None = None
    bytes: int = Field(ge=0)
    recycle_item: str | None = None
    cleanup_source: Literal["scan", "recycle_bin"] | None = None
    manifest_hash: Hash | None = None
    target_count: int | None = Field(default=None, ge=1)


class FilePlan(Model, frozen=True):
    version: Literal[2] = 2
    operation_id: Identifier
    profile: Hash
    action: Literal["file_changes"] = "file_changes"
    scope: ShortPath
    selection: Identifier
    directories: tuple[DirectoryIdentity, ...]
    steps: Annotated[tuple[FileStep, ...], Field(min_length=1, max_length=32)]
    expires: int
    rollback_of: Identifier | None = None
    idempotency_key: str
    risk: Literal["files", "irreversible_files"]
    elevation: Literal[False] = False
    reversible: bool
