"""Bounded game profiles, no XPath, plugins, URLs or policy."""

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.system.file_scope import open_file, is_link, filesystem_errors
from .models import Id, View
from .decoder import DECODERS
from .paradox import GAMES

Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z_0-9.-]{0,63}$")]
Selector = Annotated[str, Field(pattern=r"^[A-Za-z_][\w.-]*(/[A-Za-z_][\w.-]*){0,15}$", max_length=180)]
BUNDLED = Path(__file__).with_name("x4.json")

# Windows Known Folder IDs. An omitted folder requires a local picker.
FOLDERS = {
    "Documents": "fdd39ad0-238f-46af-adb4-6c85480369c7",
    "LocalLow": "a520a1a4-1780-4ff6-bd18-167343c5af16",
    "LocalAppData": "f1b32785-6fba-4fcf-9d55-7b8e7f157091",
    "RoamingAppData": "3eb685db-65f9-4cf6-a03a-e3ef65729f3d",
    "SavedGames": "4c5c32ff-bb9d-43b0-b5b4-2d72e54eaaa4",
}

# Only full digests were stored in the early X4 builds. Bind them to the
# unchanged file rules of that profile, independently of later view revisions.
LEGACY_X4_RULES = "220e96bd508da3080bc0e7a9b3c0430037195d5a8fb0c20db2c92ac299c8df8f"
LEGACY_X4 = {
    "ac764a60a8a764ca6d579d6e86462165c7b912a8621f7deb80acefe62596268a",
    "1a5aaa236b003d64bfea00a36ff68f570691e9fdfbd5231f7221f141ce5a02d6",
}


class Record(Model):
    view: View
    path: Selector
    fields: dict[Name, Annotated[str, Field(pattern=r"^@?[A-Za-z_][\w.-]{0,63}$|^#$")]]


class Profile(Model):
    schema_version: Literal[1]
    game_id: Name
    title: Annotated[str, Field(pattern=r"^[^/\\:\x00-\x1f]+(: [^/\\:\x00-\x1f]+)?$", max_length=90)]
    version: Id
    app_id: int | None = Field(None, gt=0, le=4294967295)
    binaries: list[Name] = Field(min_length=1, max_length=8)
    folder: Name | None = None
    root: list[str] = Field(default_factory=list, max_length=6)
    suffix: str = Field(pattern=r"^\.[a-z0-9]{1,10}(\.gz)?$")
    temporary: list[Name] = Field(max_length=10)
    decoder: Name
    compression: Literal["gzip", "plain", "auto"]
    metadata: Selector
    version_path: Selector
    # Evidence from tested saves, not an allow-list of release numbers.
    versions: list[Id] = Field(min_length=1, max_length=20)
    records: list[Record] = Field(max_length=10)
    projection: Name = "records"
    binary_folder: Name | None = Field(default=None, exclude_if=lambda value: value is None)

    save_depth: int = Field(0, ge=0, le=3, exclude_if=lambda depth: depth == 0)

    def has_binary(self, path):
        if self.binary_folder:
            path = path / self.binary_folder
            if not path.is_dir() or is_link(path.lstat()):
                return False
        return any((path / name).is_file() and not is_link((path / name).lstat()) for name in self.binaries)

    @model_validator(mode="after")
    def validate_profile(self):
        if self.decoder == "jomini-v1" and (self.projection != self.game_id or self.projection not in GAMES or self.records):
            raise ValueError("invalid_projection")
        if (self.decoder == "jomini-v1") != (self.compression == "auto"):
            raise ValueError("invalid_compression")
        if self.decoder not in DECODERS:
            raise ValueError("unknown_decoder")
        if bool(self.root) != bool(self.folder) or (self.folder and self.folder not in FOLDERS):
            raise ValueError("invalid_root")
        if any(
            part != "*" and not re.fullmatch(r"[\w-][\w .-]{0,62}[\w-]|[\w-]", part) for part in self.root
        ):
            raise ValueError("invalid_root")
        if self.root.count("*") > 1 or "*" in self.root[:1] + self.root[-1:]:
            raise ValueError("invalid_root")
        if any(
            "://" in s or "\\" in s
            for record in self.records
            for s in [
                record.view.title,
                *(f.label for f in record.view.fields),
                *(f.unit or "" for f in record.view.fields),
            ]
        ):
            raise ValueError("invalid_label")
        if self.projection == "records" and not self.records:
            raise ValueError("missing_views")
        if len({r.view.view_id for r in self.records}) != len(self.records):
            raise ValueError("invalid_views")
        for record in self.records:
            if any(
                other is not record and (record.path + "/").startswith(other.path + "/")
                for other in self.records
            ):
                raise ValueError("ambiguous_selector")
            fields = record.view.fields
            if len(fields) != len(record.fields) or set(record.fields) != {f.field_id for f in fields}:
                raise ValueError("invalid_fields")
            if any(s.field not in record.fields for s in record.view.default_sort):
                raise ValueError("invalid_sort")
            for f in fields:
                if f.type == "enum" and not f.enum_values:
                    raise ValueError("invalid_enum")
                if f.type != "string" and "contains" in f.filter_ops:
                    raise ValueError("invalid_operator")
                if set(f.filter_ops) & {"gte", "lte"} and f.type not in ("integer", "decimal", "timestamp"):
                    raise ValueError("invalid_operator")
        return self

    @property
    def binding(self):
        # Only version changes can retain an approved source. A selector,
        # decoder, file rule or game change always requires a new decision.
        stable = self.model_dump_json(exclude={"version", "versions"})
        return hashlib.sha256(stable.encode()).hexdigest() + ":" + self.fingerprint

    def accepts_binding(self, stored):
        rules, _, revision = stored.partition(":")
        # A bundled source already grants the pinned folder and its descendants.
        # Only migrate the original flat traversal, never arbitrary file rules.
        candidates = [self]
        if self.projection != "records" and self.save_depth:
            candidates.append(self.model_copy(update={"save_depth": 0}))
        return any(
            (len(revision) == 64 and rules == profile.binding.partition(":")[0])
            or stored == profile.fingerprint
            or (
                stored in LEGACY_X4
                and profile.binding.partition(":")[0] == LEGACY_X4_RULES
            )
            for profile in candidates
        )

    @property
    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def load(directory):
    builtin = Profile.model_validate_json(BUNDLED.read_bytes())
    profiles = {builtin.game_id: builtin}
    for item in json.loads(BUNDLED.with_name("paradox").joinpath("profiles.json").read_bytes()):
        profile = Profile.model_validate(item)
        profiles[profile.game_id] = profile
    errors = []
    if directory.exists() and is_link(directory.lstat()):
        return profiles, ["invalid_root"]
    for path in sorted(directory.glob("*.json"))[:32]:
        try:
            with filesystem_errors(), open_file(path) as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("profile_size")
            profile = Profile.model_validate_json(raw)
            if profile.projection != "records" or any(
                p.game_id == profile.game_id or (profile.app_id is not None and p.app_id == profile.app_id)
                for p in profiles.values()
            ):
                raise ValueError("profile_conflict")
            profiles[profile.game_id] = profile
        except (ValueError, OSError):
            errors.append(path.name)
    return profiles, errors
