"""One catalogue and authorization boundary for every runtime tool."""

import logging
import asyncio
import inspect
import time
from collections import deque
from contextlib import contextmanager
from uuid import uuid4
from contextvars import ContextVar

call_id = ContextVar("marvin_call_id", default=None)

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ValidationError

from marvin.core.models import now
from .access import GrantDenied
from .dependencies import track_grants


class ArgumentIssue(ValueError):
    def __init__(self, field, reason):
        super().__init__("invalid_argument")
        self.field, self.reason = field, reason


class Failure(BaseModel):
    schema_version: str = "1"
    status: str = "error"
    request_id: str
    code: str
    message: str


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


def _analysis_denial(cause, phase, catalog):
    if isinstance(cause, GrantDenied) and cause.grant in {"jobs", "system_file_analysis", "system_file_metadata"}:
        right = catalog.permissions.get(cause.grant)
        if right and cause.reason in {"missing", "paused"}:
            state = "приостановлено" if cause.reason == "paused" else "не выдано"
            return f" Разрешение «{right.title}» ({cause.grant}) {state}. Откройте Настройки → Доступ → Система."
        if cause.reason in {"generation_changed", "revoked"}:
            return " Разрешение отозвано или изменилось во время запроса. Проверьте доступ и повторите запрос."
        return " Проверьте доступность модуля и политику текущего профиля."
    if phase in {"primary", "final"}:
        return " Проверьте подключение к локальной панели и текущий профиль."
    return " Проверьте выбранную область и доступ к ней в разделе Настройки → Доступ → Система."


class Gateway(FastMCP):
    def __init__(self, *args, probe, **kwargs):
        self.probe = probe
        self.errors = ERRORS.copy()
        self.registering = None
        self.grants = {}
        self.parameters = {}
        self.conditions = {}
        self.dot_calls = deque()
        super().__init__(*args, **kwargs)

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

    async def list_tools(self):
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

    async def call_tool(self, name, arguments):
        phase = "primary"
        reply = None
        request_id = uuid4().hex
        tunnel = getattr(self.probe.window, "tunnel", None)
        tag = None
        if tunnel is not None:
            try:
                request = self.get_context().request_context.request
            except ValueError:
                request = None
            if request is not None:
                tag = request.headers.get("x-marvin-transport")
                tunnel.request_received(tag, request_id, name)
        try:
            grant = self.grants.get(name)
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
            journal = getattr(self.probe.window, "journal", None)
            if journal is not None:
                await asyncio.to_thread(journal.record)
            epoch = self.probe.check(grant)
            if name == "marvin_list_tasks" and arguments and any(
                key in arguments and type(arguments[key]) is not int for key in ("cursor", "limit")
            ):
                raise ValueError("invalid_argument")
            if arguments and arguments.keys() - self.parameters[name]:
                raise ValueError("invalid_argument")
            with track_grants(self.probe.access, grant, epoch) as permissions:
                phase = "provider"
                token = call_id.set(request_id)
                try:
                    async with asyncio.timeout(40):
                        reply = await super().call_tool(name, arguments)
                finally:
                    call_id.reset(token)
                permissions.verify(self.probe.check)
                success = not getattr(reply, "isError", False)
                if getattr(self, "dot", None) and grant.startswith("dot_"):
                    await asyncio.to_thread(
                        self.dot.record, "tool.ok" if success else "tool.failed", name
                    )
                    permissions.verify(self.probe.check)
            if success:
                self.probe.window.last_call = now()
            if tunnel is not None:
                tunnel.request_finished(
                    tag, request_id, "succeeded" if success else "failed"
                )
            return reply
        except Exception as exc:  # noqa: BLE001 - Only stable codes cross the MCP boundary.
            code = "source_unavailable"
            cause = exc
            problem = ""
            while cause is not None:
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
            if code == "permission_denied" and grant == "system_file_metadata":
                if reply is not None:
                    phase = "final"
                problem = _analysis_denial(cause, phase, self.probe.access.catalog)
                logging.getLogger(__name__).info(
                    "file_analysis transport_id=%s phase=gateway_%s reason=%s",
                    request_id, phase, cause.reason if isinstance(cause, GrantDenied) else code)
            error = Failure(request_id=request_id, code=code, message=self.errors[code] + problem)
            return CallToolResult(
                isError=True,
                content=[TextContent(type="text", text=error.model_dump_json())],
                structuredContent=error.model_dump(),
            )
