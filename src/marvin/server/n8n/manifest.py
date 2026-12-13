"""Closed workflow contracts shared by registration and both future MCP entry points."""

from functools import cached_property
import json
from types import MappingProxyType
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import (
    AfterValidator, Field, StringConstraints, TypeAdapter, ValidationError, field_serializer,
    field_validator, model_validator, with_config,
)

from marvin.core.config import Model
from marvin.core.operations import Digest

INPUT_BYTES = 16 * 1024
OUTPUT_BYTES = 32 * 1024
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+$")]
Scalar = str | int | float | bool
Length = Annotated[int, Field(ge=0, le=2**63 - 1)]
KEYWORDS = {
    "object": {"properties", "additionalProperties", "required"},
    "array": {"items", "minItems", "maxItems"},
    "integer": {"minimum", "maximum", "enum"},
    "number": {"minimum", "maximum", "enum"},
    "boolean": {"enum"},
    "string": {"minLength", "maxLength", "enum"},
}


class PayloadError(ValueError):
    """Expose only declared top-level names, never values or caller-defined keys."""

    def __init__(self, code, fields):
        super().__init__(code)
        self.fields = fields


class Parameter(Model, frozen=True, allow_inf_nan=False):
    """Allow only the v1 keywords appropriate to this node's declared type."""

    type: Literal["object", "array", "integer", "number", "boolean", "string"]
    description: Text | None = None
    properties: dict[Annotated[str, Field(min_length=1)], "Parameter"] | None = Field(default=None, max_length=32)
    additionalProperties: bool | None = None
    required: tuple[str, ...] | None = None
    items: "Parameter | None" = None
    minItems: Length | None = None
    maxItems: Length | None = None
    minLength: Length | None = None
    maxLength: Length | None = None
    minimum: int | float | None = None
    maximum: int | float | None = None
    enum: tuple[Scalar, ...] | None = Field(default=None, min_length=1)

    @field_validator("enum", "required", mode="before")
    @classmethod
    def freeze_list(cls, value):
        return tuple(value) if type(value) is list else value

    @field_serializer("properties", mode="wrap")
    def dump_properties(self, value, serialize):
        return serialize(dict(value)) if value is not None else None

    @model_validator(mode="after")
    def check_keywords(self):
        if (self.model_fields_set - KEYWORDS[self.type] - {"type", "description"}
                or any(getattr(self, key) is None for key in self.model_fields_set)):
            raise ValueError("invalid_keyword")
        for low, high in ((self.minimum, self.maximum), (self.minItems, self.maxItems),
                          (self.minLength, self.maxLength)):
            if low is not None and high is not None and low > high:
                raise ValueError("invalid_range")
        if self.type == "integer" and any(
            bound is not None and type(bound) is not int for bound in (self.minimum, self.maximum)
        ):
            raise ValueError("invalid_integer_bound")
        if self.type == "object":
            if self.properties is None or self.additionalProperties is not False:
                raise ValueError("open_object")
            names = self.required or ()
            if len(set(names)) != len(names) or not set(names) <= self.properties.keys():
                raise ValueError("invalid_required")
            object.__setattr__(self, "properties", MappingProxyType(self.properties))
        elif self.type == "array":
            if self.items is None or self.maxItems is None:
                raise ValueError("unbounded_array")
        elif self.enum is not None:
            if len(self._choices) != len(self.enum):
                raise ValueError("duplicate_enum")
            validator = TypeAdapter(self.scalar())
            for value in self.enum:
                validator.validate_python(value, strict=True)
        return self

    @cached_property
    def _choices(self):
        # A number permits both int and float, but each enum entry has its own type.
        return frozenset((type(value), value) for value in self.enum)

    def scalar(self):
        if self.type == "string":
            return Annotated[str, Field(min_length=self.minLength, max_length=self.maxLength)]
        if self.type == "boolean":
            return bool
        numeric = int if self.type == "integer" else int | float
        return Annotated[numeric, Field(ge=self.minimum, le=self.maximum)]

    def annotation(self, depth=1):
        if depth > 4 and self.type in {"object", "array"}:
            raise ValueError("schema_depth")
        if self.type == "object":
            fields = {}
            for name, param in self.properties.items():
                child = param.annotation(depth + 1)
                fields[name] = child if name in (self.required or ()) else NotRequired[child]
            return with_config(extra="forbid", strict=True, allow_inf_nan=False)(TypedDict("Object", fields))
        if self.type == "array":
            child = self.items.annotation(depth + 1)
            return Annotated[list[child], Field(min_length=self.minItems, max_length=self.maxItems)]
        if self.enum is None:
            return self.scalar()

        def member(value):
            if (type(value), value) not in self._choices:
                raise ValueError("invalid_choice")
            return value

        return Annotated[self.scalar(), AfterValidator(member)]

    @cached_property
    def validator(self):
        return TypeAdapter(self.annotation())

    def validate_payload(self, value, limit, code):
        try:
            size = len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())
        except (ValueError, TypeError, RecursionError):
            raise ValueError(code) from None
        if size > limit:
            raise ValueError("size_limit")
        try:
            return self.validator.validate_python(value, strict=True)
        except ValidationError as exc:
            names = {item["loc"][0] for item in exc.errors(include_input=False, include_context=False, include_url=False)
                     if item["loc"] and item["loc"][0] in (self.properties or {})}
            raise PayloadError(code, tuple(sorted(names))) from None


class Manifest(Model, frozen=True):
    schema_version: int = Field(ge=1, le=1)
    id: Slug
    revision: int = Field(ge=1)
    title: Text
    description: Text
    effect: Literal["read", "change"]
    n8n_workflow_id: Identifier
    n8n_published_version_id: Identifier
    credential_ref: Identifier
    webhook_path: str
    timeout_ms: int = Field(default=10_000, ge=1_000, le=30_000)
    input_schema: Parameter
    output_schema: Parameter
    # Only a compatible read can retain an earlier route. Absence keeps v1 bytes unchanged.
    deployment: Digest | None = None

    @property
    def path_revision(self):
        prefix = f"marvin/{self.id}/v"
        suffix = self.webhook_path.removeprefix(prefix)
        if (not self.webhook_path.startswith(prefix) or not suffix.isascii()
                or not suffix.isdecimal() or suffix.startswith("0")):
            raise ValueError("invalid_webhook_path")
        revision = int(suffix)
        if self.deployment is None:
            if revision != self.revision:
                raise ValueError("invalid_webhook_path")
        elif self.effect != "read" or revision >= self.revision:
            raise ValueError("invalid_webhook_path")
        return revision

    @model_validator(mode="after")
    def check_contract(self):
        _ = self.path_revision
        for root in (self.input_schema, self.output_schema):
            if root.type != "object":
                raise ValueError("object_required")
            # Compile once, before any registration can reference the contract.
            _ = root.validator
        return self

    def normalized(self):
        return self.model_dump(mode="json", exclude_none=True)

    def validate_input(self, value):
        return self.input_schema.validate_payload(value, INPUT_BYTES, "invalid_argument")

    def validate_output(self, value):
        return self.output_schema.validate_payload(value, OUTPUT_BYTES, "workflow_invalid_response")


class PublishedManifest(Manifest):
    publication_fingerprint: Digest
