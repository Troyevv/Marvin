"""Disposable P5 wire experiment. No production Gateway, device calls or user profiles."""

import asyncio
import base64
import hmac
import json
import secrets
import struct
import zlib
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from starlette.responses import PlainTextResponse

from marvin.core.storage import Store
from marvin.dot.events import DEFINITION, NAME, Requests
from marvin.dot.service import Service, put
from marvin.mcp.access import LocalAccess
from marvin.mcp.dot_events import install_events

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
TOOL = "test_read"
SCHEMA = {"type": "object", "properties": {"mode": {"enum": ["text", "image", "error"]}},
          "required": ["mode"], "additionalProperties": False}


def png(index):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    color = (b"\x00\x66\xff", b"\xff\x99\x00")[index]
    raster = (b"\0" + color * 64) * 64
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
                            + chunk(b"IDAT", zlib.compress(raster)) + chunk(b"IEND", b"")).decode()


def result(device, error=None, image=None, **data):
    body = dict(device_id=device, request_id=uuid4().hex, **data)
    if error:
        body["error"] = error
    content = [TextContent(type="text", text=json.dumps(body))]
    if image is not None:
        content.append(ImageContent(type="image", mimeType="image/png", data=png(image)))
    return CallToolResult(content=content, structuredContent=body, isError=bool(error))


class Probe:
    isolated = False
    briefings = proactive = None

    def __init__(self, stack, sender, devices, report):
        self.origin = secrets.token_hex(32)
        self.server = str(uuid4())
        self.stack, self.sender, self.report = stack, sender, report
        self.devices = devices
        self.routes = {}
        self.add()
        self.mcp = FastMCP("Marvin Server Test", stateless_http=True, json_response=True,
                           max_request_body_size=65536)
        register(self)
        self.app = self.mcp.streamable_http_app()
        # install_events consumes settings, a transport guard and three trace sinks.
        gate = SimpleNamespace(settings=self.mcp.settings, admit_dot_call=lambda: None,
                               probe=SimpleNamespace(check=self.routes[devices[0]].access.require,
                                                     window=SimpleNamespace(tunnel=self)))
        self.events = install_events(self.app, gate, self)

    def add(self):
        index = len(self.routes)
        device = self.devices[index]
        path = Path(self.stack.enter_context(TemporaryDirectory()))
        access = LocalAccess(path)
        access.module("dot", True)
        access.set_policy("dot_events", "always")
        core, dot = Store(path, "core"), Store(path, "dot")
        self.stack.callback(core.close)
        self.stack.callback(dot.close)
        dot.run(put, "device", UUID(device).hex)
        channel = Requests(Service(dot, core), access.require, self.sender,
                           authority=access.grant_identity, generation=access.generation)
        self.stack.push_async_callback(channel.close)
        self.stack.callback(channel.reset)
        self.routes[device] = SimpleNamespace(label=("Test-PC", "Test-Laptop")[index], access=access,
                                              channel=channel, revision=uuid4().hex, index=index)
        if not index:
            self.briefings, self.proactive = channel.briefings, channel.proactive
            self.name = NAME

    def current_transport(self, tag):
        return tag is not None and hmac.compare_digest(tag.encode(), self.origin.encode())

    def trace(self, stage, detail=""):
        self.report(stage, detail)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            tags = [v for k, v in scope["headers"] if k == b"x-marvin-transport"]
            if len(tags) != 1 or not hmac.compare_digest(tags[0], self.origin.encode()):
                return await PlainTextResponse("Forbidden", 403)(scope, receive, send)
        return await self.events(scope, receive, send)

    async def rpc(self, method, params, *, check_transport):
        if method == "events/list":
            schema = dict(type="object", required=["device_id"], additionalProperties=False,
                          properties={"device_id": {"type": "string", "format": "uuid"}})
            return {"events": [dict(DEFINITION, inputSchema=schema)]}
        args = params.get("arguments")
        if not isinstance(args, dict) or set(args) != {"device_id"}:
            raise ValueError("invalid_argument")
        route = self.routes.get(str(UUID(args["device_id"])))
        if not route or params.get("name") != NAME:
            raise ValueError("invalid_argument")
        local = dict(params, arguments={})
        if method == "events/subscribe":
            ttl = params.get("ttlMs")
            if ttl is not None and (type(ttl) is not int or ttl <= 0):
                raise ValueError("invalid_argument")
            local["ttlMs"] = min(ttl or 900000, 900000)
        receipt = await route.channel.rpc(method, local, check_transport=check_transport)
        self.report(route.label, method)
        return receipt


@asynccontextmanager
async def experiment(sender=None, devices=None, report=lambda *args: None):
    async with AsyncExitStack() as stack:
        ids = devices or [str(uuid4()), str(uuid4())]
        if len(set(ids)) != 2 or any(str(UUID(i)) != i for i in ids):
            raise ValueError("invalid test identities")
        probe = Probe(stack, sender, ids, report)
        async with probe.app.router.lifespan_context(probe.app):
            yield probe


def register(probe):
    mcp = probe.mcp

    @mcp.tool(annotations=READ)
    def marvin_list_devices() -> CallToolResult:
        """Discover current synthetic targets on every use. Ask the user if the target is ambiguous."""
        probe.report("devices", len(probe.routes))
        return result(probe.server, devices=[dict(device_id=k, device_label=v.label, available=True,
                                                  capabilities=[TOOL]) for k, v in probe.routes.items()])

    @mcp.tool(annotations=READ)
    def marvin_list_device_tools(device_id: str, cursor: str | None = None) -> CallToolResult:
        """List synthetic reads and the current revision for a selected device."""
        route = probe.routes.get(device_id)
        if not route or cursor is not None:
            return result(probe.server, "invalid_argument")
        probe.report(route.label, "tools")
        return result(device_id, tools=[TOOL], catalogue_revision=route.revision, next_cursor=None)

    @mcp.tool(annotations=READ)
    def marvin_get_device_tool_schema(device_id: str, tool_name: str) -> CallToolResult:
        """Look up the selected device's test_read schema before calling."""
        route = probe.routes.get(device_id)
        if not route or tool_name != TOOL:
            return result(probe.server, "invalid_argument")
        probe.report(route.label, "schema")
        return result(device_id, input_schema=SCHEMA, effect="read", example={"mode": "text"},
                      catalogue_revision=route.revision)

    @mcp.tool(annotations=READ)
    def marvin_call_device_tool(device_id: str, tool_name: str, expected_revision: str,
                                arguments: dict) -> CallToolResult:
        """Call only test_read on the explicitly selected device, with its current schema and revision."""
        route = probe.routes.get(device_id)
        if not route:
            return result(probe.server, "invalid_argument")
        if route.revision != expected_revision:
            return result(device_id, "stale_revision")
        mode = arguments.get("mode")
        if tool_name != TOOL or set(arguments) != {"mode"} or mode not in ("text", "image", "error"):
            return result(device_id, "invalid_argument")
        probe.report(route.label, mode)
        return result(device_id, "test_error" if mode == "error" else None,
                      route.index if mode == "image" else None, label=route.label)

    @mcp.tool()
    async def dot_answer_request(request_id: str, device_id: str, reply_token: str, answer: str) -> CallToolResult:
        """Return a short synthetic answer to the same marvin.request.created event. Never display tokens."""
        try:
            route = probe.routes[str(UUID(device_id))]
            if not 0 < len(answer) <= 64:
                raise ValueError
            receipt = await asyncio.to_thread(route.channel.complete, request_id, route.channel.device,
                                              reply_token, answer)
        except (ValueError, KeyError, TypeError):
            return result(probe.server, "permission_denied")
        probe.report(route.label, receipt.state)
        return result(device_id, state=receipt.state, event_id=request_id)
