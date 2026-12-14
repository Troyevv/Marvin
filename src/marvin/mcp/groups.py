"""Compile a trusted provider's typed handler and public schema together."""

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import get_type_hints

from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import BaseModel, Field

from marvin.core.config import Model

from .results import Result, result


class Observed(Model):
    """Provider observation, independent of the time the envelope is generated."""

    source: str
    observed_at: str
    limitations: list[str] = Field(default_factory=list)


class ServerResult[T](Result[T]):
    device_id: str


@dataclass(frozen=True)
class ProviderTool[Input: BaseModel, Output: BaseModel]:
    name: str
    grant: str
    description: str
    handler: Callable[[Input], Awaitable[Output]]
    revision: int = 1
    requires: tuple[str, ...] = ()
    annotations: ToolAnnotations | None = None
    # A synchronous snapshot check under LocalAccess.lock. No I/O or schema generation.
    check_current: Callable[[], None] | None = None


@dataclass(frozen=True)
class Binding:
    owner: str
    epoch: int
    spec: ProviderTool
    public: Tool
    inputs: type[BaseModel]
    outputs: type[BaseModel]

    def check_replacement(self, old):
        changed = (self.public.inputSchema != old.public.inputSchema
                   or self.public.outputSchema != old.public.outputSchema
                   or self.spec.grant != old.spec.grant or self.spec.requires != old.spec.requires)
        if self.spec.revision < old.spec.revision or (changed and self.spec.revision == old.spec.revision):
            raise ValueError("incompatible_tool_revision")

    def response(self, data, device_id):
        # A malformed provider response is a source error, never a client error.
        if type(data) is not self.outputs:
            raise ValueError("source_unavailable")
        try:
            checked = self.outputs.model_validate(data.model_dump(by_alias=True, warnings="error"), strict=True)
            if isinstance(checked, Observed):
                envelope = result(checked, checked.source, checked.observed_at, str(self.spec.revision))
                envelope.meta.limitations = checked.limitations
                if checked.limitations:
                    envelope.meta.completeness = "partial"
            else:
                envelope = result(checked, self.owner, revision=str(self.spec.revision))
            reply = ServerResult[self.outputs](data=checked, meta=envelope.meta,
                                               request_id=envelope.request_id, device_id=device_id)
            return CallToolResult(
                content=[TextContent(type="text", text=reply.model_dump_json(by_alias=True, warnings="error"))],
                structuredContent=reply.model_dump(mode="json", by_alias=True, warnings="error"),
            )
        except Exception:
            raise ValueError("source_unavailable") from None


def check_schema(schema, *, dynamic_field=None, parameter_map=False, bounded=False):
    """Require closed, typed objects throughout the public provider contract."""
    for name, definition in schema.get("$defs", {}).items():
        check_schema(definition, dynamic_field="properties" if parameter_map and name == "Parameter" else None)
    if "$ref" in schema:
        if not schema["$ref"].startswith("#/$defs/"):
            raise ValueError("invalid_tool_schema")
    elif schema.get("type") == "object":
        extra = schema.get("additionalProperties")
        if extra is not False:
            if (not bounded or not isinstance(extra, dict)
                    or type(schema.get("maxProperties")) is not int or not 0 <= schema["maxProperties"] <= 32):
                raise ValueError("invalid_tool_schema")
            check_schema(extra, bounded=True)
        for name, field in schema.get("properties", {}).items():
            check_schema(field, bounded=name == dynamic_field)
    elif schema.get("type") == "array":
        check_schema(schema.get("items", {}), bounded=bounded)
    elif "anyOf" in schema or "oneOf" in schema:
        for option in schema.get("anyOf", schema.get("oneOf")):
            check_schema(option, bounded=bounded)
    elif schema.get("type") not in {"string", "boolean", "integer", "number", "null"}:
        raise ValueError("invalid_tool_schema")


def compile_tool(owner, epoch, spec):
    handler = spec.handler
    params = tuple(inspect.signature(handler).parameters.values())
    if (not inspect.iscoroutinefunction(handler) or len(params) != 1
            or params[0].kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.POSITIONAL_ONLY)
            or type(spec.revision) is not int or spec.revision < 1 or not spec.description.strip()
            or type(spec.requires) is not tuple):
        raise ValueError("invalid_tool_registration")
    hints = get_type_hints(handler)
    inputs, outputs = hints.get(params[0].name), hints.get("return")
    for model in (inputs, outputs):
        if (not inspect.isclass(model) or not issubclass(model, BaseModel)
                or model.model_config.get("extra") != "forbid"):
            raise ValueError("invalid_tool_schema")
    schema = inputs.model_json_schema()
    stable_run = owner == "n8n" and spec.name == "marvin_server_run_workflow"
    prepare = owner == "n8n" and spec.name == "marvin_server_prepare_workflow"
    lookup = owner == "n8n" and spec.name == "marvin_server_get_operation"
    describe = owner == "n8n" and spec.name == "marvin_server_get_workflow_schema"
    check_schema(schema, dynamic_field="input" if stable_run or prepare else None)
    check_schema(outputs.model_json_schema(mode="serialization"),
                 dynamic_field="result" if stable_run or lookup else None, parameter_map=describe)
    public = Tool(
        name=spec.name, description=spec.description,
        inputSchema=schema,
        outputSchema=ServerResult[outputs].model_json_schema(mode="serialization"),
        annotations=spec.annotations.model_copy(deep=True) if spec.annotations else None,
    )
    return Binding(owner, epoch, spec, public, inputs, outputs)
