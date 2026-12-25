"""Opt-in headless host. The owner socket is separate from all MCP routes."""

import asyncio
import os
from threading import Lock
from typing import ClassVar, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from marvin.core.config import Model
from marvin.core.modules import Module
from marvin.core.operations import GamingPlan
from marvin.core.storage import Store
from marvin.gaming.protocol.actions import Actions, ACTIONS, Prepare, Status
from marvin.gaming.protocol.domain import RemoteEffect, RemoteArguments
from marvin.gaming.protocol.collect import Supervisor
from marvin.gaming.protocol.connections import Connections
from marvin.gaming.protocol.live_tools import SPECS, HELP, execute, Query, History, Page
from marvin.mcp.groups import ProviderTool
from .operations import OwnerDecision


class Setup(Model):
    adapter: str | None = Field(None, max_length=64)
    producer: str = Field("", max_length=64)
    stream: str = Field("main", max_length=64)
    streams: list[str] = Field(default_factory=list, max_length=8)
    game_id: str = Field("", max_length=128)
    folder: str = Field("", max_length=1024, repr=False)
    source_id: str = Field("", max_length=64)
    right: str | None = Field(None, max_length=64)
    enabled: bool | None = None
    action: Literal["connect", "permit", "disconnect"]


# Only Desktop binds the local Windows pipe. Keep the headless provider closed
# and publish just the commands understood by the signed remote transport.
class ServerQuery(Query):
    stellaris: ClassVar[None] = None


class ServerHistory(History):
    stellaris: ClassVar[None] = None


class ServerPage(Page):
    detail: ClassVar[None] = None


class ServerPrepare(Prepare):
    arguments: RemoteArguments | None = None


class ServerStatus(Status):
    effect: RemoteEffect


def tool(host, name, model, output, description):
    model = {Query: ServerQuery, History: ServerHistory, Prepare: ServerPrepare}.get(model, model)
    output = {Page: ServerPage, Status: ServerStatus}.get(output, output)

    async def handler(query: model) -> output:
        result = await asyncio.to_thread(execute, host.connections, query)
        return output.model_validate(result.model_dump()) if type(result) is not output else result

    requires = ("server_operations",) if name in ACTIONS else ()
    return ProviderTool("marvin_server_gaming_" + name, "server_gaming",
        (description + HELP).replace("gaming_read", "server_gaming").replace("Requires operations", "Requires server_operations"),
        handler, requires=requires, annotations=ToolAnnotations(
            readOnlyHint=not name.startswith(("request", "prepare")), openWorldHint=False))


class Gaming(Module):
    def __init__(self, core):
        super().__init__(core.registry.catalog.modules["gaming"], {})
        self.core = core
        self.store = None
        self.supervisor = None
        self.build = Lock()
        self.visible = None

    def initialize(self):
        registry = self.core.registry
        folder = registry.core.path.parent
        database = folder / "gaming.sqlite"
        if not database.exists():
            database.touch(mode=0o600, exist_ok=False)
        self.store = Store(folder, "gaming", schemas=registry.catalog.schemas, lock=registry.access.lock)
        self.connections = Connections(self.store, registry.access, grant="server_gaming", device=self.core.device_id)
        self.connections.actions = Actions(self, self.core.operations, instance=self.core.instance_id,
                                           operation_grant="server_operations")
        self.tools = tuple(tool(self, name, *spec) for name, spec in (SPECS | ACTIONS).items())

    async def start(self):
        await asyncio.to_thread(self.initialize)
        self.supervisor = Supervisor(self.connections)
        await super().start()

    async def stop(self):
        await super().stop()
        if self.supervisor:
            await self.supervisor.close()
        if self.store:
            await asyncio.to_thread(self.store.close)

    def publish(self):
        registry = self.core.registry
        with self.build:
            with registry.access.lock:
                if self.state != "running":
                    return
                visible = tuple(t for t in self.tools if all(registry.access.live[g].value
                                for g in (t.grant, *t.requires)))
                if visible == self.visible:
                    return
            registry.gateway.errors.update(cursor_expired="Начните с первой страницы.",
                                           resource_limit="Достигнут предел обработки.")
            registry.gateway.replace_group(self, visible)
            self.visible = visible

    def manage(self, action, args):
        registry = self.core.registry
        registry.check("server_gaming")
        if action == "list" and not args:
            return self.connections.panel()
        if action in ("connect", "permit", "disconnect") and "action" not in args:
            return self.connections.configure(Setup(action=action, **args))
        registry.check("server_operations")
        if action in ("show", "approve", "deny") and isinstance(args.get("id"),str):
            operations = self.core.operations
            op = operations.get(args["id"])
            if not isinstance(op.plan, GamingPlan):
                raise ValueError("permission_denied")
            if action == "show" and set(args) == {"id"}:
                return op.model_dump(mode="json")
            if action != "show" and set(args) == {"id","digest"} and args["digest"] == op.digest:
                decision = OwnerDecision(**op.binding(), allow=action == "approve")
                operations.decide(decision, operator_uid=os.geteuid())
                return dict(state=operations.get(args["id"]).state)
            raise ValueError("conflict")
        raise ValueError("invalid_argument")
