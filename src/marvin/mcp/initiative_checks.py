"""Bounded read recipes over the same local Gateway as direct calls."""

import asyncio
from datetime import UTC, datetime
from typing import Literal

from marvin.dot.proactive import policy

Check = Literal["load", "processes", "log_headers", "storage", "adapters", "reachability",
                "navigation", "ship", "missions", "source", "modules", "operation",
                "analysis", "task", "displays", "active_window"]

ALLOWED = {
    "system.resource_alert": ("load", "processes"),
    "system.process_growth": ("load", "processes"),
    "system.log_error_cluster": ("log_headers", "load"),
    "system.volume_space": ("storage",),
    "system.free_space_drop": ("storage",),
    "system.disk_health_degraded": ("storage", "log_headers"),
    "system.folder_growth": ("storage",),
    "system.file_analysis_completed": ("analysis", "storage"),
    "system.network_degraded": ("reachability", "adapters"),
    "edgpt.session": ("navigation", "ship", "missions", "source"),
    "edgpt.navigation_risk": ("navigation", "ship", "source"),
    "edgpt.mission_attention": ("missions", "navigation", "source"),
    "edgpt.source_degraded": ("source", "modules"),
    "core.component_failed": ("modules",),
    "core.update_check_failed": ("modules",),
    "core.update_available": ("modules",),
    "core.update_rollback": ("modules",),
    "core.readiness_degraded": ("modules",),
    "core.operation_needs_review": ("operation", "modules"),
    "codex.task_completed": ("task",),
}
TOOLS = {
    "load": "system_get_current_load", "processes": "system_get_process_history",
    "navigation": "edgpt_get_navigation", "ship": "edgpt_get_ship", "missions": "edgpt_get_missions",
    "source": "edgpt_get_source_health", "modules": "marvin_get_status", "operation": "operations_get",
    "analysis": "system_get_file_analysis", "task": "codex_get_task",
    "displays": "desktop_list_displays", "active_window": "desktop_get_active_window",
}
SNAPSHOTS = {"storage": "storage", "adapters": "adapters", "reachability": "reachability", "log_headers": "events"}
DESKTOP = ("displays", "active_window")


def fields(value, path):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from fields(child, path + "." + key)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from fields(child, f"{path}[{i}]")
    elif value is not None:
        yield {"name": path, "value": value}


async def investigate(gateway, engine, correlation, evidence, checks):
    kind = evidence["kind"]
    if len(set(checks)) != len(checks) or any(
        name not in ALLOWED.get(kind, ()) + DESKTOP for name in checks
    ):
        raise ValueError("invalid_argument")

    def verify(db):
        row = engine.correlated(db, correlation)
        if any(name in DESKTOP for name in checks) and "desktop" not in policy(db).sources:
            raise ValueError("permission_denied")
        return row

    async def read(tool, **args):
        reply = await gateway.call_tool(tool, args)
        if getattr(reply, "isError", False):
            raise ValueError(reply.structuredContent["code"])
        return reply[1] if isinstance(reply, tuple) else reply.structuredContent

    async def run(name, row):
        if name in SNAPSHOTS:
            category = SNAPSHOTS[name]
            snapshots = await read("system_list_snapshots", category=category, limit=1)
            items = snapshots["data"]["items"]
            if not items:
                raise ValueError("source_unavailable")
            return await read("system_get_snapshot", category=category, snapshot_id=items[0]["snapshot_id"], limit=8)
        args = {}
        if name in ("navigation", "ship", "missions"):
            if not engine.flight_scope:
                raise ValueError("source_unavailable")
            args = dict(scope=await asyncio.to_thread(engine.flight_scope, row["subject"]), limit=4)
        elif name in ("operation", "task", "analysis"):
            args[{"operation": "operation_id", "task": "task_id", "analysis": "request_id"}[name]] = row["subject"]
            if name == "analysis":
                args["limit"] = 4
        return await read(TOOLS[name], **args)

    for name in checks:
        row = await asyncio.to_thread(engine.service.store.run, verify)
        prefix = "checks." + name
        output = []
        try:
            response = await run(name, row)
            meta = response["meta"]
            status = meta["completeness"]
            data = response["data"]
            if name == "operation" and data:
                data = {key: data[key] for key in ("state", "error", "steps") if key in data}
            if not data or isinstance(data, dict) and data.get("next_offset") is not None:
                status = "partial"
            stamp = meta.get("source_time") or meta.get("observed_at")
            if stamp and (datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds() > 900:
                status = "partial"
                output.append(dict(name=prefix + ".limitation", value="last_known"))
            for fact in fields({"meta": meta, "data": data}, prefix):
                if len(output) >= 100 or len(fact["name"]) > 180 or len(str(fact["value"])) > 1500:
                    status = "partial"
                    output.append(dict(name=prefix + ".limitation", value="size_limit"))
                    break
                output.append(fact)
        except ValueError as exc:
            status = "partial"
            code = str(exc)
            output = [dict(name=prefix + ".limitation", value=code if code in gateway.errors else "source_unavailable")]
        evidence["facts"].append(dict(name=prefix + ".status", value=status))
        evidence["facts"].extend(output)
    await asyncio.to_thread(engine.service.store.run, verify)
