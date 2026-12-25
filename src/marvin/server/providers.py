"""Only the built-in server catalog can own provider tools."""

import re
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, AsyncIterator

from marvin.core.modules import Module, Registry

if TYPE_CHECKING:
    from marvin.mcp.groups import ProviderTool


# Public names from §§5–6. The workflow namespace is the only dynamic one.
_GRANTS = {
    **{"gaming_" + action: "server_gaming" for action in (
        "list_sources", "query_state", "query_history", "request_refresh",
        "list_actions", "prepare_action", "get_action")},
    "get_info": "server_read",
    "administer": "server_admin",
    "run_command": "server_command",
    "get_shell_operation": "server_command",
    "cancel_shell_operation": "server_command",
    "confirm_access": "server_command",
    "prepare_root_script": "server_command",
    "get_operation": "server_command",
    "list_operations": "server_operations",
    "cancel_operation": "server_command",
    "find_workflows": "server_workflow_catalog",
    "get_workflow_schema": "server_workflow_catalog",
    "run_workflow": "server_workflow_read",
    "prepare_workflow": "server_workflow_change",
    "system_summary": "server_system_read",
    "list_processes": "server_system_read",
    "list_services": "server_system_read",
    "read_logs": "server_logs_read",
    "network_summary": "server_network_read",
    "list_ports": "server_network_read",
    "list_containers": "server_container_read",
    "n8n_status": "server_container_read",
    "run_diagnostic": "server_system_read",
    "read_config": "server_config_read",
    "prepare_config_edit": "server_config_change",
    "prepare_service_action": "server_service_change",
    "prepare_container_action": "server_container_change",
}


class ServerRegistry(Registry):
    def __init__(self, stores, bus, access, device_id):
        super().__init__(stores, bus, access)
        self.device_id = device_id
        self._gateway = None
        self.workflow_problem = False

    @property
    def gateway(self):
        # Opening the profile alone does not need to import the MCP SDK.
        if self._gateway is None:
            from marvin.mcp.gateway import DEVICE_ROUTING, Gateway

            gateway = Gateway(
                "Marvin Server", probe=self, device_id=self.device_id, instructions=DEVICE_ROUTING,
                host="127.0.0.1", stateless_http=True, json_response=True,
                max_request_body_size=64 * 1024, log_level="WARNING",
            )
            with self.access.lock:
                if self._gateway is None:
                    self._gateway = gateway
        return self._gateway

    @property
    def workflow_provider(self):
        module = self.modules.get("n8n")
        if module is not None and module.state == "running":
            from .n8n.provider import WorkflowProvider

            if isinstance(module, WorkflowProvider):
                return module
        return None

    def check(self, grant, epoch=None):
        return self.access.require(grant, epoch)

    @staticmethod
    def operation_owner(name):
        # The origin credential was checked by Transport. Arguments never
        # select a route, and a closed admin session cannot fall back to n8n.
        if name.startswith("marvin_server_gaming_"):
            from .shell import admin_session

            return "linux" if admin_session.get() is not None else "gaming"
        if name in ("marvin_server_get_operation", "marvin_server_cancel_operation"):
            from .shell import admin_session

            return "linux" if admin_session.get() is not None else "n8n"
        return None

    def validate_provider(self, module: Module, tools: tuple["ProviderTool", ...]):
        owner = module.manifest.name
        if (self.modules.get(owner) is not module or module.state != "running"
                or module.manifest != self.catalog.modules.get(owner) or type(tools) is not tuple):
            raise ValueError("invalid_provider")
        for spec in tools:
            if (not spec.name.startswith("marvin_server_") or self.catalog.owners.get(spec.grant) != owner
                    or any(self.catalog.owners.get(g) not in {owner, "core"} for g in spec.requires)):
                raise ValueError("invalid_tool_registration")
            name = spec.name.removeprefix("marvin_server_")
            if re.fullmatch(r"wf_[a-z][a-z0-9_]{0,39}", name):
                if spec.grant not in {"server_workflow_read", "server_workflow_change"}:
                    raise ValueError("invalid_tool_registration")
            elif owner == "n8n" and name in ("get_operation", "cancel_operation", "list_operations"):
                if spec.grant != "server_workflow_change":
                    raise ValueError("invalid_tool_registration")
            elif _GRANTS.get(name) != spec.grant:
                raise ValueError("invalid_tool_registration")
            if self.catalog.permissions[spec.grant].risk == "control":
                scoped = (owner == "linux" and (spec.grant == "server_command" or
                          spec.grant == "server_admin" and spec.requires == ("server_command",))
                          and getattr(module, "unified", False) and spec.check_current == module.route)
                if ((owner != "core" and not scoped and "server_operations" not in spec.requires)
                        or (spec.annotations and spec.annotations.readOnlyHint and name not in ("get_operation", "get_shell_operation", "list_operations"))):
                    raise ValueError("invalid_tool_registration")

    async def change(self, name, running, *, suspend=False):
        # LocalAccess invalidates tickets before the first await inside stop.
        try:
            return await super().change(name, running, suspend=suspend)
        finally:
            if self._gateway is not None and not self.access.enabled(name):
                self._gateway.remove_group(name)

    @asynccontextmanager
    async def provider(self, module: Module) -> AsyncIterator[Module]:
        """Trusted composition owns the instance. Registry isolates lifecycle failures."""
        if (not isinstance(module, Module) or type(module.manifest.api_version) is not int
                or type(module.manifest.version) is not int):
            raise ValueError("invalid_provider")
        name = module.manifest.name
        if name == "n8n":
            from .n8n.provider import WorkflowProvider

            if isinstance(module, WorkflowProvider) and module.registry is not self:
                raise ValueError("invalid_provider")
        async with self.lifecycle:
            self.register(module)
        try:
            async with self.lifecycle:
                await self.change(name, True)
            yield module
        finally:
            async with self.lifecycle:
                try:
                    await self.change(name, False)
                finally:
                    self.modules.pop(name)
