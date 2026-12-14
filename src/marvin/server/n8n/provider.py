"""Explicit, in-process n8n provider for the existing ServerRegistry."""

from marvin.core.language import messages, tr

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
from .change import CHANGE, OPERATIONS, ListQuery, Lookup, Receipt, Receipts
from .execution import READ, WorkflowError
from .manifest import INPUT_BYTES, OUTPUT_BYTES, PublishedManifest, Slug
from .publication import CHANGED, UNVERIFIED

CATALOG = "server_workflow_catalog"
FIND = "marvin_server_find_workflows"
SCHEMA = "marvin_server_get_workflow_schema"
RUN = "marvin_server_run_workflow"
PREPARE = "marvin_server_prepare_workflow"
GET = "marvin_server_get_operation"
CANCEL = "marvin_server_cancel_operation"
LIST = "marvin_server_list_operations"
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


Key = Annotated[str, Field(min_length=1, max_length=128, description="Unique key per intended change")]


class Prepare(Run):
    idempotency_key: Key


class Outcome(Receipt):
    result: Annotated[dict, WithJsonSchema(_payload_schema(OUTPUT_BYTES))] | None


class Output(Describe):
    revision: Revision
    result: Annotated[dict, WithJsonSchema(_payload_schema(OUTPUT_BYTES))]


class WorkflowFailure(ServerFailure):
    dispatched: bool
    unknown: bool
    domain_code: Literal["invalid_domain_input"] | None = None


@messages
def _MESSAGES():
    return {
        "conflict": tr("server.n8n.provider", "Key already bound to another request."),
        "queue_full": tr("server.n8n.provider", "Wait for decisions on previous operations."),
        "workflow_not_found": tr("server.n8n.provider", "Workflow not found."),
        "workflow_disabled": tr("server.n8n.provider", "Workflow disabled."),
        "stale_revision": tr("server.n8n.provider", "Revision changed. Get current schema."),
        CHANGED: tr("server.n8n.provider", "Publication changed. New revision required."),
        UNVERIFIED: tr("server.n8n.provider", "Could not verify published revision."),
        "n8n_unavailable": tr("server.n8n.provider", "n8n source unavailable."),
        "workflow_auth_failed": tr("server.n8n.provider", "Workflow authorisation error."),
        "workflow_endpoint_unavailable": tr("server.n8n.provider", "Published handler unavailable."),
        "workflow_timeout": tr("server.n8n.provider", "Workflow timed out."),
        "workflow_invalid_response": tr("server.n8n.provider", "Workflow response failed verification."),
        "workflow_failed": tr("server.n8n.provider", "Workflow reported an error."),
        "size_limit": tr("server.n8n.provider", "Workflow data size limit exceeded."),
        "busy": tr("server.n8n.provider", "Concurrent call limit reached."),
        "invalid_argument": tr("server.n8n.provider", "Check parameters against workflow schema."),
        "needs_review": tr("server.n8n.provider", "State review required."),
        "permission_denied": tr("server.n8n.provider", "Check local server permissions."),
        "stale_target": tr("server.n8n.provider", "Tool set changed."),
        "source_unavailable": tr("server.n8n.provider", "Could not get workflow result."),
    }


class WorkflowProvider(Module):
    def __init__(self, catalogue: WorkflowCatalogue):
        self.registry = catalogue._registry
        super().__init__(self.registry.catalog.modules["n8n"], {})
        self.catalogue = catalogue
        self.changes = catalogue._operations.changes
        self._build = Lock()
        self._published = None

    @staticmethod
    def handles(name):
        return name in (FIND, SCHEMA, RUN, PREPARE, GET, CANCEL, LIST) or name.startswith(NAMED)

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
        dispatched = completed is not None and (name == RUN or (
            name.startswith(NAMED) and "result" in completed.structuredContent["data"]))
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
            message += tr("server.n8n.provider", " Outcome unknown. Do not retry before verification.")
        return WorkflowFailure(request_id=request_id, device_id=self.registry.device_id,
                               code=code, message=message, dispatched=dispatched, unknown=unknown,
                               domain_code=domain)

    def _generation(self):
        access = self.registry.access
        return (access.module_changed_at["n8n"].value,
                *(access.changed_at[g].value for g in (CATALOG, READ, CHANGE, OPERATIONS)),
                self.changes.available(self.catalogue))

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
                    for grant in (CATALOG, READ, CHANGE, OPERATIONS):
                        try:
                            self.registry.check(grant)
                        except ValueError:
                            continue
                        grants.add(grant)
                    visible = self.catalogue._visible() if CATALOG in grants else ()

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
                "state, permission, tool_name and examples. Run enabled read workflows or prepare changes for owner approval. "
                "Requires server_workflow_catalog. Safe to repeat. On workflow_not_found search again.",
                self._schema, annotations=DISCOVERY, check_current=check_current)
        if READ in grants:
            yield self._run_tool(check_current)
            for manifest in visible:
                if manifest.effect == "read":
                    yield self._run_tool(check_current, manifest)

        if {CHANGE, OPERATIONS} <= grants and self.changes.available(self.catalogue):
            yield self._prepare_tool(check_current)
            for manifest in visible:
                if manifest.effect == "change":
                    yield self._prepare_tool(check_current, manifest)
            for name, handler, help_text in (
                (GET, self._get, "Read by operation_id. On success result follows the registered output_schema. "
                 "Safe to repeat. Check dispatched and reconciled. On needs_review verify independently."),
                (CANCEL, self._cancel, "Cancel by operation_id before dispatch. Safe to repeat. "
                 "After dispatch this only reports state and cannot undo the change."),
                (LIST, self._list, "List permitted n8n operations in creation order, no payloads. "
                 "Optional limit 1–20. Pass next_cursor until null, even after an empty page. Safe to repeat."),
            ):
                yield ProviderTool(name, CHANGE, help_text + " Requires server_operations and server_workflow_change.",
                                   handler, requires=(OPERATIONS,), check_current=check_current,
                                   annotations=ToolAnnotations(readOnlyHint=name != CANCEL,
                                                               destructiveHint=False, idempotentHint=True))

    async def _get(self, args: Lookup) -> Outcome:
        return Outcome(**await asyncio.to_thread(self.changes.receipt, args.operation_id, include_result=True))

    async def _cancel(self, args: Lookup) -> Receipt:
        return await asyncio.to_thread(self.changes.receipt, args.operation_id, cancel=True)

    async def _list(self, args: ListQuery) -> Receipts:
        return await asyncio.to_thread(self.changes.listing, args)

    def _prepare_tool(self, check_current, manifest=None):
        name, inputs, revision, requires = PREPARE, Prepare, 1, (OPERATIONS,)
        description = "Prepare a registered change by workflow_id from find_workflows. "
        if manifest:
            name, revision = NAMED + manifest.id, manifest.revision
            requires = (OPERATIONS, CATALOG)
            description = f"{manifest.title}. {manifest.description} Also requires server_workflow_catalog. "
            inputs = create_model(
                "NamedChange", __base__=Model,
                expected_revision=(Annotated[int, Field(json_schema_extra={"const": revision})], ...),
                input=(Annotated[dict, WithJsonSchema(manifest.normalized()["input_schema"])], ...),
                idempotency_key=(Key, ...))

        async def prepare(args: inputs) -> Receipt:
            if manifest and args.expected_revision != revision:
                raise ValueError("stale_revision")
            slug = manifest.id if manifest else args.workflow_id
            op = await asyncio.to_thread(self.changes.prepare, slug, args.expected_revision, args.input,
                                         args.idempotency_key, check_current)
            return await asyncio.to_thread(self.changes.receipt, op.plan.operation_id)

        return ProviderTool(name, CHANGE, description +
                            "Pass expected_revision and input per get_workflow_schema (16 KiB, no secrets). "
                            "Requires server_operations and server_workflow_change. Same idempotency_key and "
                            "parameters return one operation, changed parameters conflict. No execution before "
                            "independent owner approval at approval_url. Check state via marvin_server_get_operation "
                            "using operation_id. Never retry an unknown effect with a new key.",
                            prepare, revision=revision, requires=requires, check_current=check_current,
                            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                                        idempotentHint=True, openWorldHint=True))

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
