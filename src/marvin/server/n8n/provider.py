"""Explicit, in-process n8n provider for the existing ServerRegistry."""

import asyncio
from threading import Lock
from typing import Annotated, Literal

from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError, WithJsonSchema, create_model, field_serializer

from marvin.core.config import Model
from marvin.core.modules import Module
from marvin.core.operations import Digest
from marvin.mcp.gateway import ServerFailure
from marvin.mcp.groups import ProviderTool

from .catalogue import CatalogueError, Page, Revision, WorkflowCatalogue, WorkflowSchema
from .execution import READ, WorkflowError
from .manifest import INPUT_BYTES, OUTPUT_BYTES, PublishedManifest, Slug
from .publication import CHANGED, UNVERIFIED

CATALOG = "server_workflow_catalog"
FIND = "marvin_server_find_workflows"
SCHEMA = "marvin_server_get_workflow_schema"
RUN = "marvin_server_run_workflow"
NAMED = "marvin_server_wf_"
DISCOVERY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
REQUEST = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
RUN_HELP = (
    "Pass expected_revision from get_workflow_schema and its exact input object (16 KiB). "
    "Returns workflow_id, revision and result (32 KiB) per output_schema. Read only. "
    "Requires server_workflow_read. On stale_revision fetch the schema again. "
    "On workflow_* or needs_review check the outcome by request_id. Never retry automatically."
)


class Find(Model):
    query: str = Field(default="", max_length=80)
    cursor: Digest | None = None
    limit: int = Field(default=20, ge=1, le=20)


class Describe(Model):
    workflow_id: Slug


class Schema(WorkflowSchema):
    # Parameter rejects explicit nulls. Publish the same compact schema used by P2-A.
    @field_serializer("input_schema", "output_schema")
    def compact(self, value, info):
        return value.model_dump(mode=info.mode, exclude_none=True)


def _payload_schema(limit):
    # The stable tool cannot enumerate registrations. Describe the finite JSON
    # shape only. Execution.run applies the selected P2-A validators in both paths.
    values = [{"type": kind} for kind in ("boolean", "string", "number")]
    for _ in range(4):
        item = {"anyOf": values}
        obj = {"type": "object", "maxProperties": 32, "additionalProperties": item}
        values = [*values[:3], obj, {"type": "array", "maxItems": limit, "items": item}]
    return dict(obj, description=f"Closed by the selected workflow schema. Up to {limit} UTF-8 JSON bytes.")


class Run(Describe):
    expected_revision: Revision
    input: Annotated[dict, WithJsonSchema(_payload_schema(INPUT_BYTES))]


class Output(Describe):
    revision: Revision
    result: Annotated[dict, WithJsonSchema(_payload_schema(OUTPUT_BYTES))]


class WorkflowFailure(ServerFailure):
    dispatched: bool
    unknown: bool
    domain_code: Literal["invalid_domain_input"] | None = None


_MESSAGES = {
    "workflow_not_found": "Workflow не найден.",
    "workflow_disabled": "Workflow отключён.",
    "stale_revision": "Редакция изменилась. Получите актуальную схему.",
    CHANGED: "Публикация изменилась. Требуется новая редакция.",
    UNVERIFIED: "Не удалось проверить опубликованную редакцию.",
    "n8n_unavailable": "Источник n8n недоступен.",
    "workflow_auth_failed": "Ошибка авторизации workflow.",
    "workflow_endpoint_unavailable": "Опубликованный обработчик недоступен.",
    "workflow_timeout": "Истёк срок выполнения workflow.",
    "workflow_invalid_response": "Ответ workflow не прошёл проверку.",
    "workflow_failed": "Workflow сообщил об ошибке.",
    "size_limit": "Превышен допустимый размер данных workflow.",
    "busy": "Достигнут лимит одновременных вызовов.",
    "invalid_argument": "Проверьте параметры по схеме workflow.",
    "needs_review": "Требуется сверка состояния.",
    "permission_denied": "Проверьте локальные права сервера.",
    "stale_target": "Набор инструментов изменился.",
    "source_unavailable": "Не удалось получить результат workflow.",
}


class WorkflowProvider(Module):
    def __init__(self, catalogue: WorkflowCatalogue):
        self.registry = catalogue._registry
        super().__init__(self.registry.catalog.modules["n8n"], {})
        self.catalogue = catalogue
        self._build = Lock()
        self._published = None

    @staticmethod
    def handles(name):
        return name in (FIND, SCHEMA, RUN) or name.startswith(NAMED)

    def missing_code(self, name):
        # Never disclose the existence or class of a hidden registration.
        if self._published is None:
            return "needs_review"
        if name.startswith(NAMED):
            self.registry.check(CATALOG)
            self.registry.check(READ)
            return "workflow_not_found"
        return "permission_denied"

    def failure(self, exc, request_id, name, *, completed):
        # Never use exception text as a public message or copy the cause chain.
        # The final Gateway permission check can reject an already completed POST.
        dispatched = completed and (name == RUN or name.startswith(NAMED))
        unknown = False
        domain = None
        code = "source_unavailable"
        if isinstance(exc, TimeoutError):
            code = "workflow_timeout"
            unknown = True
        elif isinstance(exc, ValidationError):
            code = "invalid_argument"
        elif type(exc) in (WorkflowError, CatalogueError, ValueError):
            if exc.args and type(exc.args[0]) is str and exc.args[0] in _MESSAGES:
                code = exc.args[0]
            if type(exc) is WorkflowError:
                dispatched = exc.dispatched is True
                unknown = exc.unknown is True
                if code == "workflow_failed" and exc.domain_code == "invalid_domain_input":
                    domain = "invalid_domain_input"
        message = _MESSAGES[code]
        if unknown:
            message += " Исход неизвестен. До сверки повтор запрещён."
        return WorkflowFailure(request_id=request_id, device_id=self.registry.device_id,
                               code=code, message=message, dispatched=dispatched, unknown=unknown,
                               domain_code=domain)

    def _generation(self):
        access = self.registry.access
        return (access.module_changed_at["n8n"].value,
                access.changed_at[CATALOG].value, access.changed_at[READ].value)

    def refresh_tools(self):
        # Serialize builders only. Never build Pydantic models under the policy lock.
        access = self.registry.access
        with self._build:
            try:
                with access.lock:
                    if self.registry.workflow_provider is not self:
                        return
                    snapshot = self.catalogue.snapshot
                    generation = self._generation()
                    if (self._published and self._published[0] is snapshot
                            and self._published[1] == generation):
                        return
                    grants = set()
                    for grant in (CATALOG, READ):
                        try:
                            self.registry.check(grant)
                        except ValueError:
                            continue
                        grants.add(grant)
                    visible = self.catalogue._visible() if CATALOG in grants and READ in grants else ()

                def check_current():
                    # Called under the same lock at publication, dispatch (including
                    # the last check before POST), and result delivery.
                    if self.registry.workflow_provider is not self or self._generation() != generation:
                        raise ValueError("permission_denied")
                    if self.catalogue.snapshot is not snapshot:
                        raise ValueError("stale_revision")

                tools = tuple(self._tools(grants, visible, check_current))
                self.registry.gateway.replace_group(self, tools)
                self._published = snapshot, generation
            except Exception:
                # A broken catalogue or compilation only takes down this source.
                with access.lock:
                    self._published = None
                    if self.registry.workflow_provider is self:
                        self.registry.gateway.remove_group("n8n")

    async def _find(self, args: Find) -> Page:
        return await asyncio.to_thread(self.catalogue.find, args.query, cursor=args.cursor, limit=args.limit)

    async def _schema(self, args: Describe) -> Schema:
        schema = await asyncio.to_thread(self.catalogue.schema, args.workflow_id)
        return Schema.model_validate(schema.model_dump(exclude_none=True))

    def _tools(self, grants, visible, check_current):
        if CATALOG in grants:
            yield ProviderTool(
                FIND, CATALOG,
                "Find active permitted workflows by substring of ID, title or description. "
                "Optional query (0–80 characters), limit (1–20), cursor from the previous page. "
                "Returns items with id, revision, title, description, effect, next cursor and catalogue_revision. "
                "Requires server_workflow_catalog. Safe to repeat. On invalid_argument restart pagination.",
                self._find, annotations=DISCOVERY, check_current=check_current)
            yield ProviderTool(
                SCHEMA, CATALOG,
                "Pass workflow_id from find_workflows to get input_schema, output_schema, revision, "
                "state, permission, tool_name and examples. Only enabled read workflows can run. "
                "Requires server_workflow_catalog. Safe to repeat. On workflow_not_found search again.",
                self._schema, annotations=DISCOVERY, check_current=check_current)
        if READ in grants:
            yield self._run_tool(check_current)
            for manifest in visible:
                if manifest.effect == "read":
                    yield self._run_tool(check_current, manifest)

    def _run_tool(self, check_current, manifest: PublishedManifest | None = None):
        name = RUN
        description = "Run a registered read workflow by workflow_id from find_workflows. " + RUN_HELP
        inputs, outputs = Run, Output
        revision, requires = 1, ()
        if manifest is not None:
            name = NAMED + manifest.id
            description = (f"{manifest.title}. {manifest.description} "
                           "Also requires server_workflow_catalog. " + RUN_HELP)
            revision, requires = manifest.revision, (CATALOG,)
            schemas = manifest.normalized()
            inputs = create_model(
                "NamedInput", __base__=Model,
                expected_revision=(Annotated[int, Field(json_schema_extra={"const": revision})], ...),
                input=(Annotated[dict, WithJsonSchema(schemas["input_schema"])], ...))
            outputs = create_model(
                "NamedOutput", __base__=Output,
                result=(Annotated[dict, WithJsonSchema(schemas["output_schema"])], ...))

        async def run(args: inputs) -> outputs:
            if manifest is not None and args.expected_revision != revision:
                raise ValueError("stale_revision")
            slug = manifest.id if manifest is not None else args.workflow_id
            reply = await asyncio.to_thread(self.catalogue.execution.run, slug, args.expected_revision,
                                            args.input, check_current=check_current)
            return outputs(workflow_id=reply.workflow_id, revision=reply.revision, result=reply.data)

        return ProviderTool(name, READ, description, run, revision=revision, requires=requires,
                            annotations=REQUEST, check_current=check_current)
