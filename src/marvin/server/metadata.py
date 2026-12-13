"""Read-only loopback projection of the ordinary (non-admin) Gateway catalogue."""

import asyncio
import re
import secrets
import socket
import time
from contextlib import asynccontextmanager
from hashlib import sha256
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_ssh_public_key
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from marvin.core.metadata import HOST, PORT, Device, Page, Tool, proof
from marvin.core.models import now
from .linux import Linux
from .n8n.runtime import serve
from .pairing import devices
from .shell import admin_session


def project(binding):
    spec, tool = binding.spec, binding.public
    return Tool(name=spec.name, title=tool.title or spec.name, description=spec.description,
                permissions=[spec.grant, *spec.requires],
                effect="read" if spec.annotations and spec.annotations.readOnlyHint else "change",
                input_schema=tool.inputSchema, output_schema=tool.outputSchema or {})


def page(server, client, revision, tools, query, etag):
    args = parse_qsl(query, keep_blank_values=True, max_num_fields=2, strict_parsing=True)
    params = dict(args)
    size = params.get("limit", "20")
    if len(args) != len(params) or params.keys() - {"limit", "cursor"} or not re.fullmatch("([1-9]|1[0-9]|20)", size):
        raise ValueError
    limit = int(size)

    def cursor(offset):
        return sha256(f"v1:{server}:{client}:{revision}:{limit}:{offset}".encode()).hexdigest()

    start = 0
    if "cursor" in params:
        if not re.fullmatch("[a-f0-9]{64}", params["cursor"]):
            raise ValueError
        start = next((i for i in range(limit, len(tools), limit) if cursor(i) == params["cursor"]), None)
        if start is None:
            return Response(status_code=409)
    tag = '"' + cursor(start) + '"'
    if etag == [tag]:
        return Response(status_code=304, headers={"ETag": tag})
    end = start + limit
    result = Page(version=1, device_id=server, catalogue_revision=revision,
                  items=[project(item) for item in tools[start:end]],
                  next_cursor=cursor(end) if end < len(tools) else None)
    return JSONResponse(result.model_dump(), headers={"ETag": tag})


class Metadata:
    def __init__(self, app, clients=devices):
        self.app, self.clients = app, clients
        self.server = app.core.device_id

    def authenticate(self, headers, target):
        def one(name):
            value, = headers.getlist(name)
            return value

        auth = one("authorization")
        if not re.fullmatch("Bearer md1_[0-9a-f]{64}", auth):
            return
        token = auth[7:]
        digest = sha256(token.encode()).hexdigest()
        client = one("x-marvin-desktop")
        stamp = one("x-marvin-time")
        if not re.fullmatch("[0-9]{10}", stamp) or abs(time.time() - int(stamp)) > 120:
            return
        signature = bytes.fromhex(one("x-marvin-proof"))
        for row in self.clients():
            if row.device_id == client and secrets.compare_digest(row.digest, digest):
                key = load_ssh_public_key(row.key.encode())
                key.verify(signature, proof(self.server, client, token, target, stamp))
                if row.link_digest:
                    from .link import record
                    self.app.core.registry.core.run(record, row)
                return row

    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope)
        path = scope["path"]
        result = Response(status_code=403)
        if (scope["method"] != "GET" or path not in ("/v1/device", "/v1/tools")
                or scope["raw_path"] != path.encode() or len(scope["query_string"]) > 160):
            result = Response(status_code=404)
        elif (scope["client"][0] == "127.0.0.1" and headers.getlist("host") == [HOST]
              and not any(k in {"forwarded", "origin", "x-real-ip", "x-marvin-transport", "x-marvin-origin"}
                          or k.startswith("x-forwarded-") for k in headers)):
            session = admin_session.set(None)
            try:
                query = scope["query_string"].decode("ascii")
                target = path + ("?" + query if query else "")
                row = self.authenticate(headers, target)
                if row:
                    try:
                        response = await self.read(path, query, row.device_id, headers.getlist("if-none-match"))
                    except (ValueError, OSError):
                        response = Response(status_code=503)
                    if row == self.authenticate(headers, target):
                        result = response
            except (InvalidSignature, ValueError, OSError):
                pass
            finally:
                admin_session.reset(session)
        result.headers["Cache-Control"] = "private, no-store"
        await result(scope, receive, send)

    async def read(self, path, query, client, etag):
        status = await self.app.status()
        if path == "/v1/device":
            if query:
                return Response(status_code=400)
            device = Device(version=1, device_id=self.server, instance_id=self.app.core.instance_id,
                            label="Marvin Server", state="connected" if status.ready else "degraded",
                            observed_at=now())
            return JSONResponse(device.model_dump())
        if not status.ready:
            return Response(status_code=503)
        linux = self.app.core.registry.modules.get("linux")
        if isinstance(linux, Linux):
            await asyncio.to_thread(linux.publish, None)
        gateway = self.app.gateway
        revision, tools = await asyncio.to_thread(gateway.catalogue_snapshot)
        try:
            return page(self.server, client, revision, tools, query, etag)
        except ValueError:
            return Response(status_code=400)


@asynccontextmanager
async def listener(app, *, port=PORT, clients=devices):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        async with serve(Metadata(app, clients), sock):
            yield sock.getsockname()[1]
