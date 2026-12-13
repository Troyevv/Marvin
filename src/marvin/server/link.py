"""Loopback peer of restricted OpenSSH clients. One live session per paired ID."""

import asyncio
import json
import secrets
import socket
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_ssh_public_key
from starlette.datastructures import Headers
from starlette.responses import Response

from marvin.core.link import Frame, LIMIT, PATH, STATUS, encode, proof, revision
from marvin.core.metadata import LINK_HOST, LINK_PORT
from marvin.core.models import now
from marvin.core.storage import audit
from .n8n.runtime import serve
from .pairing import devices
from .shell import admin_session


def record(db, row, action="", label=None):
    """The owner file grants access. SQLite can narrow it, never grant it."""
    name = "desktop." + row.device_id
    stored = db.execute("SELECT value FROM local_preferences WHERE name=?", (name,)).fetchone()
    data = json.loads(stored[0]) if stored else {}
    if data.get("credential") != row.digest:
        data = dict(device_id=row.device_id, label=row.label, credential=row.digest,
                    admitted=True, last_seen=None)
    if not data["admitted"]:
        raise PermissionError
    if action:
        if action == "rename":
            data["label"] = label
        if action == "revoke":
            data["admitted"] = False
        data["last_seen"] = now()
        db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (name, json.dumps(data)))
        if action != "seen":
            audit(db, "desktop." + action, row.device_id)
    return data


@dataclass
class Session:
    row: object
    instance: str
    label: str
    session: str = field(default_factory=lambda: str(uuid4()))
    seen: float = field(default_factory=time.monotonic)
    last_seen: str = field(default_factory=now)
    sequence: int = 0
    tools: dict = field(default_factory=dict)
    revision: str = ""
    checking: str = ""
    verified: bool = False
    active: bool = False

    def fresh(self):
        return time.monotonic() - self.seen < 15

    def catalogue(self, frame):
        if frame.tools is not None:
            tools = {item["name"]: item for item in frame.tools}
            if len(tools) != len(frame.tools) or revision(frame.tools) != frame.revision:
                raise ValueError
            self.tools, self.revision = tools, frame.revision
        if not self.revision or frame.revision != self.revision:
            raise ValueError


class Devices:
    def __init__(self, app, clients=devices):
        self.app, self.clients = app, clients
        self.server = app.core.device_id
        self.store = app.core.registry.core
        self.sessions = {}

    def valid(self, row):
        return row in self.clients() and self.store.run(record, row)["admitted"]

    def roster(self):
        result = []
        for row in self.clients():
            if not row.link_digest:
                continue
            try:
                entry = self.store.run(record, row)
            except PermissionError:
                continue
            live = self.sessions.get(row.device_id)
            online = bool(live and live.row == row and live.active and live.fresh())
            result.append(dict(device_id=row.device_id, label=entry["label"], online=online,
                               last_seen=live.last_seen if live and live.row == row else entry["last_seen"],
                               tools=len(live.tools) if online else None))
        return result

    def dispatch(self, device_id, name, expected_revision, arguments, *, probe=False):
        self.app.core.registry.check("server_read")
        live = self.sessions.get(device_id)
        if not live or not live.fresh() or not self.valid(live.row) or not (probe or live.active):
            raise ValueError("source_unavailable")
        if expected_revision != live.revision or name not in live.tools:
            raise ValueError("stale_target")
        if not probe or name != STATUS or arguments != {} or not live.tools[name]["read"]:
            raise ValueError("permission_denied")
        return dict(device_id=device_id, name=name, arguments=arguments,
                    revision=expected_revision, request_id=uuid4().hex)

    async def accept(self, frame, row):
        live = self.sessions.get(frame.device)
        if frame.action == "open":
            if frame.session or frame.sequence or live and live.fresh() and live.row == row:
                return None
            info = self.store.run(record, row, "open")
            live = self.sessions[frame.device] = Session(row, frame.instance, info["label"])
        if (not live or live.row != row or not live.fresh() or live.instance != frame.instance
                or frame.action != "open" and frame.session != live.session
                or frame.sequence != live.sequence):
            return None
        live.sequence += 1
        live.seen, live.last_seen = time.monotonic(), now()
        response = dict(server=self.server, device=frame.device, session=live.session)
        if frame.action == "check":
            live.catalogue(frame)
            live.checking = ""
            live.verified = live.active = False
            if ((await self.app.status()).ready and STATUS in live.tools
                    and self.app.core.registry.access.live["server_read"].value):
                call = self.app.gateway.devices.dispatch(frame.device, STATUS, live.revision, {}, probe=True)
                live.checking = call["request_id"]
                response["call"] = call
        elif frame.action == "reply":
            result = frame.result or {}
            if not live.checking or result.get("request_id") != live.checking:
                raise ValueError
            live.checking = ""
            self.app.core.registry.check("server_read")
            response["verified"] = live.verified = result.get("ok") is True
        elif frame.action == "poll":
            if not live.verified:
                raise ValueError
            live.catalogue(frame)
            live.active = True
            await asyncio.sleep(2)
        elif frame.action == "rename":
            if not frame.label:
                raise ValueError
            self.store.run(record, row, "rename", frame.label)
            live.label = frame.label
        elif frame.action in ("revoke", "close"):
            self.store.run(record, row, frame.action)
            del self.sessions[frame.device]
            return response
        if self.sessions.get(frame.device) is not live or not self.valid(row):
            raise PermissionError
        response["devices"] = self.roster()
        return response

    async def respond(self, scope, receive):
        headers = Headers(scope=scope)
        if (scope["client"][0] != "127.0.0.1" or scope["method"] != "POST"
                or scope["raw_path"] != PATH.encode() or scope["query_string"]
                or headers.getlist("host") != [LINK_HOST]
                or any(k in {"forwarded", "origin", "x-real-ip"} or k.startswith(("x-forwarded-", "x-marvin-transport",
                                                                                  "x-marvin-origin")) for k in headers)):
            raise PermissionError
        raw = bytearray()
        async with asyncio.timeout(6):
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    raise ValueError
                raw.extend(message["body"])
                if len(raw) > LIMIT:
                    raise ValueError
                if not message.get("more_body"):
                    break
        frame = Frame.model_validate_json(raw)
        row = next((r for r in self.clients() if r.device_id == frame.device), None)
        mac, = headers.getlist("x-marvin-link")
        signature, = headers.getlist("x-marvin-proof")
        if (not row or row.version != 2 or not row.link_digest or frame.server != self.server
                or not secrets.compare_digest(mac, proof(row.link_digest, raw))):
            raise PermissionError
        load_ssh_public_key(row.key.encode()).verify(bytes.fromhex(signature), bytes(raw))
        self.store.run(record, row)
        result = await self.accept(frame, row)
        if not result:
            return Response(status_code=409)
        data = encode(result)
        return Response(data, media_type="application/json", headers={"X-Marvin-Link": proof(row.link_digest, data, raw)})

    async def __call__(self, scope, receive, send):
        token = admin_session.set(None)
        try:
            response = await self.respond(scope, receive)
        except (InvalidSignature, PermissionError, FileNotFoundError):
            response = Response(status_code=403)
        except (TypeError, ValueError, KeyError, TimeoutError, RecursionError):
            response = Response(status_code=400)
        finally:
            admin_session.reset(token)
        response.headers["Cache-Control"] = "private, no-store"
        await response(scope, receive, send)


@asynccontextmanager
async def listener(app, *, port=LINK_PORT, clients=devices):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        app.gateway.devices = Devices(app, clients)
        try:
            async with serve(app.gateway.devices, sock):
                yield sock.getsockname()[1]
        finally:
            app.gateway.devices = None
