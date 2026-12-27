"""Stable ordinary Gateway tools. Never derive a destination from a display name."""

import asyncio
import json
import time
from hashlib import sha256
from uuid import uuid4

from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import Field, field_validator

from marvin.core.config import Model
from marvin.core.link import canonical, encode
from marvin.core.metadata import DeviceID, Digest
from marvin.core.storage import audit
from .shell import admin_session
from . import household, measurements, phone_inbox, watch_tools, briefing_tools


class Discovery(Model):
    profile_id: DeviceID | None = None


class Profiles(Model):
    pass


class Profile(Model):
    profile_id: DeviceID


class Target(Model):
    device_id: str = Field(pattern=r"^(?:[0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$")
    normalize = field_validator("device_id")(canonical)


class DeviceStatus(Target):
    profile_id: DeviceID | None = None


class DeviceHistory(DeviceStatus):
    start: float = Field(ge=0, le=253402300799, description="Inclusive receipt time in Unix seconds")
    end: float = Field(gt=0, le=253402300799, description="Exclusive receipt time in Unix seconds")


class Page(Target):
    cursor: Digest | None = None


class Schema(Target):
    tool_name: str = Field(min_length=1, max_length=128)


class Call(Schema):
    expected_revision: Digest
    arguments: dict


METHODS = {
    "marvin_list_profiles": (Profiles, "List household profile IDs and display names. Profiles group devices, "
                                       "they do not authenticate a person. Ask which profile if unclear."),
    "marvin_get_profile": (Profile, "Read one household profile by profile_id and its personal and shared devices. "
                                     "Use the device_id of the intended target for subsequent calls."),
    "marvin_list_devices": (Discovery, "Discover devices and availability. Each device includes profile_id and profile_name "
                                       "(null for shared or unassigned devices, check shared). Use names for display only. "
                                       "Start here to reach a Windows PC "
                                       "through Marvin Server if direct Marvin returns HTTP 429 (MCP SSE probe). "
                                       "Optional profile_id filters to personal and shared devices, not an access grant. "
                                       "Ask if ambiguous. Never substitute a device."),
    "marvin_get_device_status": (DeviceStatus, "Read only the latest measurement, units, online state and freshness. "
                                 "Pass device_id and, for personal devices, the explicit owner profile_id from "
                                 "marvin_list_profiles. Ask if unclear. Missing metrics are unavailable, never zero."),
    "marvin_get_device_history": (DeviceHistory, "Request history separately for device_id. Personal devices require "
                                  "explicit owner profile_id. Ask if unclear. Pass start and end as Unix seconds "
                                  "for up to seven days. Up to 120 minute samples newest first by receipt. Use "
                                  "next_end as the next exclusive end with the same start. Gaps are not zero."),
    "marvin_list_device_tools": (Page, "List one selected device's tools and current catalogue_revision. Follow next_cursor."),
    "marvin_get_device_tool_schema": (Schema, "Read the input schema, effect and example for a selected device tool before calling."),
    "marvin_call_device_tool": (Call, "Call a tool on the explicitly selected device. Use its current catalogue_revision as expected_revision. "
                                  "Pass arguments matching the discovered schema. Respect local approvals. Never retry a lost effect. "
                                  "Use the same device for operations and jobs."),
}


def visible(devices):
    if admin_session.get() is not None:
        return []
    try:
        devices.app.core.registry.check("server_read")
    except ValueError:
        return []
    return [Tool(name=name, description=description, inputSchema=model.model_json_schema(),
                 annotations=ToolAnnotations(readOnlyHint=model is not Call, openWorldHint=model is Call))
            for name, (model, description) in METHODS.items()]


def result(device, request_id, *, reply=None, error=None, **data):
    content = []
    if reply is not None:
        data = dict(reply.structuredContent or {})
        content = list(reply.content)
        if content and content[0].type == "text" and reply.structuredContent:
            try:
                if json.loads(content[0].text) == data:
                    content.pop(0)
            except ValueError:
                pass
    if data.get("request_id") and data["request_id"] != request_id:
        data["source_request_id"] = data["request_id"]
    data.update(device_id=device, request_id=request_id)
    if error:
        data.update(code=error, status="error")
    content.insert(0, TextContent(type="text", text=encode(data).decode()))
    return CallToolResult(content=content, structuredContent=data, isError=bool(error or reply and reply.isError))


def example(schema):
    if "examples" in schema and schema["examples"]:
        return schema["examples"][0]
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("anyOf"):
        return example(schema["anyOf"][0])
    if schema.get("type") == "object":
        return {key: example(value) for key, value in schema.get("properties", {}).items()
                if key in schema.get("required", [])}
    if schema.get("type") == "array":
        return [example(schema.get("items", {}))]
    return {"integer": schema.get("minimum", 1), "number": schema.get("minimum", 1),
            "boolean": False}.get(schema.get("type"), "<value>")


async def catalogue(devices, device):
    if device == devices.server:
        rev, tools = await asyncio.to_thread(devices.app.gateway.catalogue_snapshot)
        local = {item.spec.name: dict(name=item.spec.name, description=item.spec.description,
                                        schema=item.public.inputSchema, grant=item.spec.grant,
                                        read=bool(item.spec.annotations and item.spec.annotations.readOnlyHint))
                     for item in tools}
        if devices.watch.enabled():
            extra = watch_tools.catalogue()
            if devices.watch.briefings.profiles:
                extra.update(briefing_tools.catalogue())
            local.update(extra)
            rev = sha256(encode([rev, devices.watch.policy["generation"], extra])).hexdigest()
        return rev, local
    live = devices.sessions.get(device)
    if not live or not live.active or not live.fresh() or not devices.valid(live.row):
        raise ValueError("source_unavailable")
    return live.revision, live.tools


def page(device, rev, tools, cursor):
    def tag(i):
        return sha256(f"{device}:{rev}:{i}".encode()).hexdigest()

    names = sorted(tools)
    start = 0 if cursor is None else next((i for i in range(20, len(names), 20) if tag(i) == cursor), None)
    if start is None:
        raise ValueError("stale_revision")
    return dict(tools=names[start:start+20], catalogue_revision=rev,
                next_cursor=tag(start+20) if start+20 < len(names) else None)


def device_reading(devices, query):
    device = query.device_id
    family = devices.store.run(household.read)
    if device == devices.server:
        if query.profile_id is not None and query.profile_id not in family.profiles:
            raise ValueError("invalid_argument")
        watch = devices.watch
        if not watch.enabled() or watch.policy["paused"] or not watch.policy["resources"]:
            raise ValueError("source_unavailable")
        key, online = watch.policy["generation"], True
    else:
        row = next((r for r in devices.clients() if r.device_id == device and r.link_digest), None)
        if not row or not devices.valid(row):
            raise ValueError("source_unavailable")
        key = measurements.authorize(family, row, query.profile_id)
        session = devices.sessions.get(device)
        online = bool(session and session.row == row and session.active and session.fresh())
    at = time.time()
    if isinstance(query, DeviceHistory):
        view = devices.store.run(measurements.history, device, key, query.start, query.end, at)
    else:
        view = devices.store.run(measurements.status, device, key, online, at)
    return dict(view, online=online, units=measurements.UNITS, as_of=at,
                missing_fields="unavailable or not shared by the device")


async def handle(devices, method, arguments):
    gateway = devices.app.gateway
    request_id = uuid4().hex
    target = devices.server
    label = "Marvin Server"
    try:
        if admin_session.get() is not None:
            raise ValueError("permission_denied")
        epoch = gateway.probe.check("server_read")
        query = METHODS[method][0].model_validate(arguments)
        if isinstance(query, Profiles):
            family = devices.store.run(household.read)
            gateway.probe.check("server_read", epoch)
            return result(target, request_id, profiles=[dict(profile_id=key, name=name)
                                                       for key, name in family.profiles.items()])
        if isinstance(query, (Discovery, Profile)):
            _, local = await catalogue(devices, target)
            family = devices.store.run(household.read)
            if query.profile_id and query.profile_id not in family.profiles:
                raise ValueError("invalid_argument")
            entries = [dict(device_id=target, device_label=label, available=True, capabilities=sorted(local),
                            profile_id=None, profile_name=None, shared=True, kind="server")]
            for row in devices.roster(family):
                if query.profile_id and not row["shared"] and row["profile_id"] != query.profile_id:
                    continue
                live = devices.sessions.get(row["device_id"])
                entries.append(dict(device_id=row["device_id"], device_label=row["label"],
                                    available=row["online"], busy=row["busy"], last_seen=row["last_seen"],
                                    profile_id=row["profile_id"], profile_name=family.profiles.get(row["profile_id"]),
                                    shared=row["shared"], kind=row["kind"],
                                    capabilities=sorted(live.tools) if row["online"] else []))
            gateway.probe.check("server_read", epoch)
            if isinstance(query, Profile):
                return result(target, request_id, profile_id=query.profile_id,
                              name=family.profiles[query.profile_id], devices=entries)
            return result(target, request_id, devices=entries)
        target = query.device_id
        if isinstance(query, DeviceStatus):
            data = device_reading(devices, query)
            gateway.probe.check("server_read", epoch)
            devices.store.run(audit, "device.history" if isinstance(query, DeviceHistory) else "device.status",
                              target + "/" + request_id)
            return result(target, request_id, **data)
        if target != devices.server:
            label = next((row["label"] for row in devices.roster() if row["device_id"] == target), "")
        rev, tools = await catalogue(devices, target)
        gateway.probe.check("server_read", epoch)
        if isinstance(query, Page):
            return result(target, request_id, **page(target, rev, tools, query.cursor))
        name = query.tool_name
        if isinstance(query, Call) and query.expected_revision != rev:
            raise ValueError("stale_revision")
        if name not in tools or name in METHODS:
            raise ValueError("unsupported")
        item = tools[name]
        if not isinstance(query, Call):
            schema = item["schema"]
            sample = example(schema)
            if (target != devices.server and name in phone_inbox.TOOLS
                    and getattr(devices.sessions[target].row, "kind", None) in ("phone", "tablet")):
                schema = phone_inbox.TOOLS[name].model_json_schema()
                sample = phone_inbox.example(name, devices.store.run(household.read), devices.sessions[target].row)
            return result(target, request_id, input_schema=schema, description=item["description"],
                          effect="read" if item["read"] else "change", example=sample,
                          catalogue_revision=rev)
        devices.store.run(audit, "device.call", target + "/" + request_id)
        if target == devices.server:
            if name in watch_tools.TOOLS or name in briefing_tools.TOOLS:
                if name in briefing_tools.TOOLS:
                    request = briefing_tools.TOOLS[name][0].model_validate(query.arguments)
                    data = devices.watch.briefings.handle(request)
                else:
                    data = watch_tools.handle(devices.watch, name, query.arguments)
                gateway.probe.check("server_read", epoch)
                devices.store.run(audit, "device.result", target + "/" + request_id)
                return result(target, request_id, **data)
            reply = await gateway.call_tool(name, query.arguments, request_id=request_id)
        else:
            call = devices.dispatch(target, name, rev, query.arguments)
            call["request_id"] = request_id
            reply = await devices.forward(call, epoch)
        gateway.probe.check("server_read", epoch)
        devices.store.run(audit, "device.error" if reply.isError else "device.result", target + "/" + request_id)
        return result(target, request_id, reply=reply)
    except (ValueError, KeyError, TypeError, OSError, TimeoutError) as exc:
        code = str(exc) if str(exc) in {*gateway.errors, "stale_revision"} else "invalid_argument"
        return result(target, request_id, error=code, device_label=label)
