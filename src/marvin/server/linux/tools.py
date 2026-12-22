"""Public §6 contracts. The existing Gateway validates both sides and tracks grants."""

import asyncio
from threading import BoundedSemaphore

from mcp.types import ToolAnnotations
from pydantic import ValidationError

from marvin.mcp.groups import ProviderTool
from . import protected, sources, system
from .system import Empty, Page, Rows


def tools(core):
    slots = BoundedSemaphore(4)

    def collect(grant, read, *args):
        if not slots.acquire(blocking=False):
            raise ValueError("busy")
        try:
            core.registry.check(grant)
            try:
                return read(*args)
            except ValidationError:
                raise ValueError("source_unavailable") from None
        finally:
            slots.release()

    async def summary(query: Empty) -> system.Summary:
        return await asyncio.to_thread(collect, "server_system_read", system.summary)

    async def processes(query: system.ProcessQuery) -> Rows[system.Process]:
        return await asyncio.to_thread(collect, "server_system_read", system.processes, query)

    async def services(query: Page) -> Rows[sources.Service]:
        return await asyncio.to_thread(collect, "server_system_read", sources.services, query)

    async def diagnostic(query: sources.DiagnosticQuery) -> sources.Diagnostic:
        return await asyncio.to_thread(collect, "server_system_read", sources.diagnostic, query)

    async def logs(query: sources.LogQuery) -> sources.Journal:
        return await asyncio.to_thread(collect, "server_logs_read", sources.logs, query)

    async def network(query: Empty) -> system.Network:
        return await asyncio.to_thread(collect, "server_network_read", system.network)

    async def ports(query: Page) -> Rows[system.Port]:
        return await asyncio.to_thread(collect, "server_network_read", system.ports, query)

    async def containers(query: Empty) -> Rows[sources.Container]:
        return await asyncio.to_thread(collect, "server_container_read", protected.containers)

    async def n8n(query: Empty) -> sources.Readiness:
        source = core.operations.registration.source
        result = await asyncio.to_thread(collect, "server_container_read", sources.readiness,
                                         source.port if source else 5678)
        if core.registry.workflow_provider is None:
            result.limitations.append("workflow_provider_unavailable")
        return result

    async def config(query: sources.ConfigQuery) -> sources.Config:
        return await asyncio.to_thread(collect, "server_config_read", sources.config)

    def tool(name, grant, handler, help_text):
        return ProviderTool(
            "marvin_server_" + name, grant,
            f"{help_text} Requires {grant}. Read only, repeat for a new observation. "
            "Check meta.observed_at (UTC), completeness and limitations. "
            "Errors: permission_denied, invalid_argument, source_unavailable, unsupported, busy, stale_target.",
            handler, annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                                 idempotentHint=True, openWorldHint=False))

    return (
        tool("system_summary", "server_system_read", summary,
             "Pass {} for 100 ms CPU %, RAM and / bytes, 1/5/15 min load, uptime s and hottest CPU sensor °C."),
        tool("list_processes", "server_system_read", processes,
             'Visible processes, e.g. {"limit":10,"sort":"ram"}. PID ascending or descending RSS bytes '
             "or lifetime user+system CPU seconds, ties by PID. Start time UTC. Live pages may drift."),
        tool("list_services", "server_system_read", services,
             "Read systemd load, active and sub states of marvin_server and marvin_tunnel in alias order."),
        tool("run_diagnostic", "server_system_read", diagnostic,
             "Run only uptime_summary (human uptime) or journal_disk_usage (system journal size), 3 s, 512 bytes."),
        tool("read_logs", "server_logs_read", logs,
             'Newest first, last 24 h, e.g. {"source":"marvin_server","limit":5}. Only known events survive '
             "redaction. Repeat source with cursor. n8n requires the journald Docker driver."),
        tool("network_summary", "server_network_read", network,
             "Pass {} for local links by name, IP addresses and default route presence by IP family. vpn_egress names the last managed IPv4 path, blocked or null. It does not prove delivery."),
        tool("list_ports", "server_network_read", ports,
             "Listening TCP and unconnected UDP sockets by protocol, local address, port and PID if visible."),
        tool("list_containers", "server_container_read", containers,
             "Pass {} for allowed n8n container state. Uptime in seconds, health if configured."),
        tool("n8n_status", "server_container_read", n8n,
             "Pass {} for local n8n HTTP readiness. 200 ready, 503 not ready, otherwise unknown. No redirects."),
        tool("read_config", "server_config_read", config,
             'Pass {"resource_id":"ssh_client"} for SHA-256, size and allowlisted boolean directives in file '
             "order. Does not resolve Host or Include. File limit 32768 bytes."),
    )
