"""One catalogue and authorization boundary for every runtime tool."""

import asyncio
import inspect
import json
import time
from collections import deque
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ValidationError

from marvin.core.models import now
from .dependencies import PublicationGuard, bind_publication, server_command, track_grants
from .groups import ProviderTool, compile_tool
from .results import call_id as call_id


class ArgumentIssue(ValueError):
    def __init__(self, field, reason):
        super().__init__("invalid_argument")
        self.field, self.reason = field, reason


class PermissionIssue(ValueError):
    """Public guidance for an access boundary other than the local grant switch."""

    def __init__(self, message):
        super().__init__("permission_denied")
        self.message = message


class Failure(BaseModel):
    schema_version: str = "1"
    status: str = "error"
    request_id: str
    code: str
    message: str

    def as_result(self):
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=self.model_dump_json(exclude_none=True))],
            structuredContent=self.model_dump(exclude_none=True),
        )


class ServerFailure(Failure):
    device_id: str


ERRORS = {
    "quota_unknown": "Доступный остаток квоты Codex неизвестен.",
    "briefing_changed": "Вышел новый брифинг. Перечитайте его и пересмотрите изменяемые карточки.",
    "stale_observation": "В карточке уже есть наблюдение того же времени или новее.",
    "expired": "Срок актуальности события истёк.",
    "size_limit": "Выберите меньшую область в физических пикселях.",
    "permission_denied": "Проверьте разрешение в локальной панели.",
    "approval_required": "Marvin ожидает решения в открывающемся локальном окне.",
    "conflict": "Сверьте сохранённый план и ключ повтора.",
    "stale_target": "Цель изменилась. Подготовьте новый план.",
    "expired_plan": "Срок истёк. Подготовьте новый план.",
    "invalid_argument": "Проверьте параметры по схеме инструмента.",
    "unsupported": "Действие недоступно в этой среде.",
    "source_unavailable": "Проверьте состояние источника в Marvin.",
    "needs_review": "Сверьте фактическое состояние перед новым запросом.",
    "timeout": "Истёк срок запроса. Проверьте состояние в Marvin.",
    "quiet_hours": "Действуют тихие часы.",
    "busy": "Дождитесь ответа на предыдущий запрос.",
    "queue_full": "Завершите ожидающие операции.",
    "cancelled": "Операция остановлена.",
    "helper_unavailable": "Посмотрите состояние исполнителя в панели Marvin. При необходимости выберите «Повторить подготовку».",
}


DEVICE_ROUTING = (
    "Unless the user requires direct access, prefer Marvin Server for a Windows PC, especially if "
    "direct Marvin returns HTTP 429 (MCP SSE probe). When available, start with marvin_list_devices "
    "to find the same PC. Ask if the target is ambiguous. "
    "Use marvin_list_device_tools, marvin_get_device_tool_schema and marvin_call_device_tool "
    "with that device_id and its current catalogue_revision. Never replay a change whose outcome is unknown."
)


class Gateway(FastMCP):
    def __init__(self, *args, probe, device_id=None, **kwargs):
        self.device_id = device_id
        self.devices = None
        self._groups = {}
        self.probe = probe
        self.errors = ERRORS.copy()
        if device_id is not None:
            self.errors.update(permission_denied="Проверьте локальные права сервера.",
                               stale_target="Инструмент изменился. Обновите список инструментов.")
        self.registering = None
        self.grants = {}
        self.parameters = {}
        self.conditions = {}
        self.dot_calls = deque()
        super().__init__(*args, **kwargs)

    def streamable_http_app(self):
        app = super().streamable_http_app()
        app.add_middleware(PublicationGuard)
        return app

    def command_generation(self):
        if generation := server_command.get():
            return generation
        tunnel = getattr(self.probe.window, "tunnel", None)
        try:
            request = self.get_context().request_context.request
        except ValueError:  # In-process calls (including P5) have no local tunnel hop.
            return None
        if tunnel is not None and request is not None:
            return tunnel.command_generation(request.headers)
        return None

    def admit_dot_call(self):
        # Shared endpoint; account/client names do not partition the budget.
        moment = time.monotonic()
        while self.dot_calls and self.dot_calls[0] <= moment - 60:
            self.dot_calls.popleft()
        if len(self.dot_calls) >= 120:
            raise ValueError("busy")
        self.dot_calls.append(moment)

    @contextmanager
    def provider(self, owner):
        existing = set(self.grants)
        self.registering = owner
        try:
            yield
        except Exception:
            for name in set(self.grants) - existing:
                self.remove_tool(name)
                del self.grants[name], self.parameters[name], self.conditions[name]
            raise
        finally:
            self.registering = None

    def guarded(self, grant, *, conditions=(), **kwargs):
        if self.device_id is not None:
            raise ValueError("invalid_tool_registration")

        def register(fn):
            owner = self.probe.access.catalog.owners.get(grant)
            name = kwargs.get("name") or fn.__name__
            if owner is None or name in self.grants or (self.registering and owner != self.registering):
                raise ValueError(f"invalid_tool_registration: {name}")
            registered = self.tool(**kwargs)(fn)
            self.parameters[name] = frozenset(inspect.signature(fn).parameters)
            self.grants[name] = grant
            self.conditions[name] = conditions
            return registered

        return register

    def primary_grant(self, name):
        grant = self.grants.get(name)
        # Some read-only providers admit multiple projections of the same tool.
        # The handler checks every right needed for the requested fields.
        if name in {"steam_status", "steam_get_game"} and grant:
            for candidate in (grant, *(g for _, g, mode in self.conditions[name] if mode == "instead_of_primary")):
                if self.probe.access.live[candidate].value:
                    return candidate
        return grant

    def input_schema(self, tool):
        schema = {**tool.inputSchema, "additionalProperties": False}
        # Some tool clients import each property independently and discard $defs.
        # Publish self-contained parameters. FastMCP still validates the original model.
        definitions = schema.pop("$defs", {})
        def expand(node, parents=()):
            if isinstance(node, list):
                return [expand(v, parents) for v in node]
            if not isinstance(node, dict):
                return node
            if "$ref" in node:
                key = node["$ref"].removeprefix("#/$defs/")
                if key not in definitions or key in parents:
                    raise ValueError(f"unresolvable public input schema: {tool.name}/{key}")
                return {**expand(definitions[key], (*parents, key)),
                        **expand({k:v for k,v in node.items() if k != "$ref"}, parents)}
            return {k:expand(v, parents) for k,v in node.items() if k != "discriminator"}
        return expand(schema)

    def remove_group(self, owner):
        with self.probe.access.lock:
            self._groups.pop(owner, None)

    def _check_binding(self, binding, epoch=None):
        # Caller holds the policy lock. A module restart invalidates the entire
        # previous group, even when its permanent grants have resumed.
        access = self.probe.access
        if self._groups.get(binding.owner, {}).get(binding.spec.name) is not binding:
            raise ValueError("stale_target")
        if self.probe.operation_owner(binding.spec.name) not in (None, binding.owner):
            raise ValueError("permission_denied")
        access.require_module(binding.owner, binding.epoch)
        for grant in (binding.spec.grant, *binding.spec.requires):
            self.probe.check(grant, epoch)
        if binding.spec.check_current is not None:
            binding.spec.check_current()

    def replace_group(self, module, tools: tuple[ProviderTool, ...]):
        if self.device_id is None:
            raise ValueError("unsupported")
        access = self.probe.access
        owner = module.manifest.name
        with access.lock:
            self.probe.validate_provider(module, tools)
            epoch = access.require_module(owner)
            for spec in tools:
                for grant in (spec.grant, *spec.requires):
                    self.probe.check(grant, epoch)
            previous = self._groups.get(owner)

        # Pydantic schema generation may run provider code. Never publish a
        # partial group, or keep the access lock while building it.
        staged = {}
        for spec in tools:
            if spec.name in staged:
                raise ValueError("duplicate_tool")
            item = compile_tool(owner, epoch, spec)
            # A manifest already supplies a self-contained schema. Its property
            # names (including "discriminator") are data, not schema keywords.
            if owner != "n8n" or not spec.name.startswith("marvin_server_wf_") or "$defs" in item.public.inputSchema:
                item.public.inputSchema = self.input_schema(item.public)
            staged[spec.name] = item

        with access.lock:
            self.probe.validate_provider(module, tools)
            access.require_module(owner, epoch)
            if previous is not self._groups.get(owner):
                raise ValueError("conflict")
            for name, item in staged.items():
                if item.spec.check_current is not None:
                    item.spec.check_current()
                for grant in (item.spec.grant, *item.spec.requires):
                    self.probe.check(grant, epoch)
                if (self.probe.operation_owner(name) is None
                        and any(name in group for key, group in self._groups.items() if key != owner)):
                    raise ValueError("duplicate_tool")
                if previous and name in previous:
                    item.check_replacement(previous[name])
            self._groups[owner] = staged

    def _visible(self):
        visible = []
        with self.probe.access.lock:
            for group in self._groups.values():
                for item in group.values():
                    try:
                        self._check_binding(item)
                    except ValueError:
                        continue
                    visible.append(item)
        return sorted(visible, key=lambda item: item.spec.name)

    def catalogue_revision(self):
        return self.catalogue_snapshot()[0]

    def catalogue_snapshot(self):
        """Hash exactly the bindings visible to this route at one point in time."""
        if self.device_id is not None and (provider := self.probe.workflow_provider):
            provider.refresh_tools()
        visible = self._visible()
        schemas = [(item.public.model_dump(mode="json"), item.owner, item.spec.revision,
                    item.spec.grant, item.spec.requires) for item in visible]
        return sha256(json.dumps(schemas, sort_keys=True).encode()).hexdigest(), visible

    async def _dispatch(self, binding, arguments, epoch):
        inputs = binding.inputs.model_validate(arguments, strict=True)
        with self.probe.access.lock:
            self._check_binding(binding, epoch)
        data = await binding.spec.handler(inputs)
        return binding.response(data, self.device_id)

    def read_tool_spec(self, name, grant):
        """One enabled read-only tool, using the same schema as tools/list."""
        if self.grants.get(name) != grant:
            return None
        tool = self._tool_manager.get_tool(name)
        if tool is None or not tool.annotations or not tool.annotations.readOnlyHint:
            return None
        return self._assistant_spec(name, tool)

    def x4_dispatch_spec(self, name):
        """Only queue commands. No arbitrary writes, operations decisions or game effects."""
        if (name not in ("marvin_gaming_x4_create_delivery", "marvin_gaming_x4_manage_delivery")
                or self.grants.get(name) != "gaming_read"):
            return None
        tool = self._tool_manager.get_tool(name)
        if not tool:
            return None
        return self._assistant_spec(name, tool)

    def _assistant_spec(self, name, tool):
        from mcp.types import Tool
        schema = self.input_schema(Tool(name=name, inputSchema=tool.parameters))
        return dict(type="function", name=name, description=tool.description, inputSchema=schema)

    async def list_tools(self):
        if self.device_id is not None:
            if provider := self.probe.workflow_provider:
                await asyncio.to_thread(provider.refresh_tools)
            ordinary = [item.public.model_copy(deep=True) for item in self._visible()]
            return ordinary + (self.devices.public_tools() if self.devices else [])
        return [
            tool.model_copy(
                update={
                    "inputSchema": self.input_schema(tool)
                }
            )
            for tool in await super().list_tools()
            if tool.name in self.grants
            and self.probe.access.enabled(self.probe.access.catalog.owners[self.grants[tool.name]])
        ]

    async def call_tool(self, name, arguments, *, request_id=None):
        if self.devices and name in self.devices.methods:
            return await self.devices.handle(name, arguments)
        request_id = request_id or uuid4().hex
        window = getattr(self.probe, "window", None)
        tunnel = getattr(window, "tunnel", None)
        tag = None
        if tunnel is not None:
            try:
                request = self.get_context().request_context.request
            except ValueError:
                request = None
            if request is not None:
                tag = request.headers.get("x-marvin-transport")
                tunnel.request_received(tag, request_id, name)
        provider = reply = None
        try:
            binding = None
            grant = self.primary_grant(name)
            if self.device_id is not None:
                workflows = self.probe.workflow_provider
                if workflows is not None and name == "marvin_server_get_info":
                    # Prepare the visible schemas off the event loop before hashing them.
                    await asyncio.to_thread(workflows.refresh_tools)
                route = self.probe.operation_owner(name)
                if workflows is not None and route != "linux" and workflows.handles(name):
                    provider = workflows
                    await asyncio.to_thread(provider.refresh_tools)
                with self.probe.access.lock:
                    binding = next((group[name] for owner, group in self._groups.items()
                                    if name in group and route in (None, owner)), None)
                    if binding is None and provider is not None:
                        raise ValueError(provider.missing_code(name))
                if binding is None:
                    raise ValueError("unsupported")
                grant = binding.spec.grant
            if getattr(tunnel, "testing", False) is True:
                raise ValueError("permission_denied")
            if (
                name == "marvin_show_message"
                and arguments
                and (arguments.get("notification") is not None or arguments.get("initiative") is not None)
            ):
                grant = "dot_notify"
            if (
                name == "marvin_get_message_status"
                and arguments
                and isinstance(arguments.get("message_id"), str)
                and arguments["message_id"].startswith("notify:")
            ):
                grant = "dot_notify"
            if arguments and ((name == "marvin_show_message" and arguments.get("dot_request") is not None) or
                (name == "marvin_get_message_status" and isinstance(arguments.get("message_id"),str) and arguments["message_id"].startswith("dot:"))):
                grant = "dot_events"
            if grant and grant.startswith("dot_"):
                self.admit_dot_call()
            if grant is None:
                raise ValueError("unsupported")
            journal = getattr(window, "journal", None)
            if journal is not None:
                await asyncio.to_thread(journal.record)
            epoch = self.probe.check(grant)
            if binding:
                with self.probe.access.lock:
                    self._check_binding(binding, epoch)
            if name == "marvin_list_tasks" and arguments and any(
                key in arguments and type(arguments[key]) is not int for key in ("cursor", "limit")
            ):
                raise ValueError("invalid_argument")
            if not binding and arguments and arguments.keys() - self.parameters[name]:
                raise ValueError("invalid_argument")
            with track_grants(self.probe.access, grant, epoch) as permissions:
                token = call_id.set(request_id)
                try:
                    async with asyncio.timeout(40):
                        if binding:
                            reply = await self._dispatch(binding, arguments, epoch)
                        else:
                            reply = await super().call_tool(name, arguments)
                        await bind_publication(permissions, self)
                finally:
                    call_id.reset(token)
                if binding:
                    with self.probe.access.lock:
                        self._check_binding(binding, epoch)
                        permissions.verify(self.probe.check)
                else:
                    permissions.verify(self.probe.check)
                success = not getattr(reply, "isError", False)
                if getattr(self, "dot", None) and grant.startswith("dot_"):
                    await asyncio.to_thread(
                        self.dot.record, "tool.ok" if success else "tool.failed", name
                    )
                    permissions.verify(self.probe.check)
            if success and window is not None:
                window.last_call = now()
            if tunnel is not None:
                tunnel.request_finished(
                    tag, request_id, "succeeded" if success else "failed"
                )
            return reply
        except Exception as exc:  # noqa: BLE001 - Only stable codes cross the MCP boundary.
            if provider is not None:
                return provider.failure(exc, request_id, name, completed=reply).as_result()
            code = "source_unavailable"
            cause = exc
            problem = ""
            guidance = None
            while cause is not None:
                if isinstance(cause, PermissionIssue):
                    code, guidance = "permission_denied", cause.message
                    break
                if isinstance(cause, ArgumentIssue):
                    problem = f" {cause.field} ({cause.reason})."
                    code = "invalid_argument"
                    break
                if isinstance(cause, ValidationError):
                    # Only public parameter names and validator categories; never echo input or loc tails.
                    fields = []
                    for item in cause.errors(include_input=False, include_context=False, include_url=False):
                        loc = item["loc"]
                        if loc and loc[0] in self.parameters.get(name, ()):
                            fields.append(f"{loc[0]} ({item['type']})")
                    if fields:
                        problem = " " + ", ".join(dict.fromkeys(fields)) + "."

                    code = "invalid_argument"
                    break
                if isinstance(cause, TimeoutError):
                    code = "timeout"
                    break
                if isinstance(cause, ValueError) and str(cause) in self.errors:
                    code = str(cause)
                    break
                cause = cause.__cause__
            if tunnel is not None:
                tunnel.request_finished(tag, request_id, code)
            if (
                getattr(self, "dot", None)
                and grant
                and grant.startswith("dot_")
                and code != "busy"
            ):
                await asyncio.to_thread(self.dot.record, "tool." + code, name)
            error = Failure(request_id=request_id, code=code, message=guidance or self.errors[code] + problem)
            if self.device_id is not None:
                error = ServerFailure(**error.model_dump(), device_id=self.device_id)
            return error.as_result()
