"""Only bounded XML paths and typed fields, no XPath, plugins, URLs or policy."""

import hashlib
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.system.file_scope import open_file, is_link, filesystem_errors
from .models import Id, View

Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z_0-9.-]{0,63}$")]
Selector = Annotated[str, Field(pattern=r"^[A-Za-z_][\w.-]*(/[A-Za-z_][\w.-]*){0,15}$", max_length=180)]
BUNDLED = Path(__file__).with_name("x4.json")


class Record(Model):
    view: View
    path: Selector
    fields: dict[Name, Annotated[str, Field(pattern=r"^@?[A-Za-z_][\w.-]{0,63}$|^#$")]]


class Profile(Model):
    schema_version: Literal[1]
    game_id: Name
    title: Annotated[str, Field(pattern=r"^[^/\\:\x00-\x1f]+(: [^/\\:\x00-\x1f]+)?$", max_length=90)]
    version: Id
    app_id: int = Field(gt=0, le=4294967295)
    binaries: list[Name] = Field(min_length=1, max_length=8)
    folder: Literal["Documents", "LocalLow"]
    root: list[str] = Field(min_length=1, max_length=6)
    suffix: str = Field(pattern=r"^\.[a-z0-9]{1,10}(\.gz)?$")
    temporary: list[Name] = Field(max_length=10)
    decoder: Literal["xml-v1"]
    compression: Literal["gzip", "plain"]
    metadata: Selector
    version_path: Selector
    versions: list[Id] = Field(min_length=1, max_length=20)
    records: list[Record] = Field(max_length=10)
    projection: Name = "records"

    @model_validator(mode="after")
    def validate_profile(self):
        if any(
            part != "*" and not re.fullmatch(r"[\w-][\w .-]{0,62}[\w-]|[\w-]", part) for part in self.root
        ):
            raise ValueError("invalid_root")
        if self.root.count("*") > 1 or self.root[0] == "*" or self.root[-1] == "*":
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
    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def load(directory):
    builtin = Profile.model_validate_json(BUNDLED.read_bytes())
    profiles = {builtin.game_id: builtin}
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
                p.game_id == profile.game_id or p.app_id == profile.app_id for p in profiles.values()
            ):
                raise ValueError("profile_conflict")
            profiles[profile.game_id] = profile
        except (ValueError, OSError):
            errors.append(path.name)
    return profiles, errors
