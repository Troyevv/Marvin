"""Loopback peer of restricted OpenSSH clients. One live session per paired ID."""

import asyncio
import json
import secrets
import socket
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from mcp.types import CallToolResult
from cryptography.exceptions import InvalidSignature
from starlette.datastructures import Headers
from starlette.responses import Response

from marvin.core.event_schema import BRIEFING, EVENTS, SIGNIFICANT_NAME
from . import agent_chat, briefing_tools, personal_findings, phone_review
from marvin.core.phone_access import Tickets
from .watch import Watch
from .file_relay import Relay
from marvin.mcp.dot_events import install_events
from marvin.core.link import canonical, Frame, LIMIT, PATH, STATUS, encode, proof, revision
from marvin.core.metadata import LINK_HOST, LINK_PORT
from marvin.core.models import now
from marvin.core.storage import audit
from . import addressed, editions, enrollment, household, measurements, phone_inbox
from .n8n.runtime import serve
from .pairing import devices
from .shell import admin_session


# Concurrent long polls plus short requests and reconnects. Other listeners keep their own limits.
LINK_CONCURRENCY = 48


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
            editions.detach(db, row.device_id, household.read(db).group(row)["profile_id"])
            measurements.discard(db, row.device_id)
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
    version: int
    session: str = field(default_factory=lambda: str(uuid4()))
    seen: float = field(default_factory=time.monotonic)
    last_seen: str = field(default_factory=now)
    sequence: int = 0
    tools: dict = field(default_factory=dict)
    revision: str = ""
    events: tuple = ()
    checking: str = ""
    verified: bool = False
    active: bool = False
    files: bool = False
    file_sequence: int = 0
    measurement_version: tuple | None = None
    task_reader: bool = False
    task_source: bool = False
    task_snapshot: tuple | None = None
    desktop_dot: object | None = None
    poll_open: asyncio.Event = field(default_factory=asyncio.Event)
    waiting: bool = False
    receiver: asyncio.Future | None = None
    answer: asyncio.Future | None = None
    request_id: str = ""

    def fresh(self):
        return time.monotonic() - self.seen < 15

    def catalogue(self, frame):
        if any(name not in EVENTS for name in frame.events):
            raise ValueError
        self.events = tuple(frame.events)
        if frame.tools is not None:
            for item in frame.tools:
                if (set(item) != {"name", "read", "grant", "schema", "description"}
                        or type(item["read"]) is not bool or not isinstance(item["schema"], dict)
                        or not isinstance(item["schema"].get("properties", {}), dict)
                        or any(not isinstance(item[k], str) for k in ("name", "grant", "description"))
                        or not 1 <= len(item["name"]) <= 128 or len(item["grant"]) > 128):
                    raise ValueError
            tools = {item["name"]: item for item in frame.tools}
            if len(tools) != len(frame.tools) or revision(frame.tools, self.session if self.version == 2 else None) != frame.revision:
                raise ValueError
            self.tools, self.revision = tools, frame.revision
        if not self.revision or frame.revision != self.revision:
            raise ValueError


class Devices:
    methods = addressed.METHODS

    def check_events(self):
        if self.app.gateway.devices is not self or admin_session.get() is not None:
            raise ValueError("permission_denied")
        return self.app.core.registry.check("server_read")

    async def rpc(self, method, params, *, check_transport):
        check_transport()
        epoch = self.check_events()
        if method == "events/list":
            schema = dict(type="object", required=["device_id"], additionalProperties=False,
                          properties={"device_id": {"type": "string", "format": "uuid"}})
            definitions = [dict(definition, inputSchema=schema) for definition in EVENTS.values()]
            if self.watch.enabled():
                if self.watch.briefings.profiles:
                    definitions = [briefing_tools.definition(d) if d["name"] == BRIEFING else d for d in definitions]
                for definition in definitions:
                    if definition["name"] == SIGNIFICANT_NAME:
                        definition["description"] += (
                            " For the server device (provider=server), use marvin_get_device_tool_schema and "
                            "marvin_call_device_tool on that server for dot_investigate_event then marvin_show_message. "
                            "No file analysis or separate briefing. Desktop includes the summary automatically.")
            return {"events": definitions}
        args = params.get("arguments")
        name = params.get("name")
        if (method not in ("events/subscribe", "events/unsubscribe") or name not in EVENTS
                or not isinstance(args, dict) or set(args) != {"device_id"} or not isinstance(args["device_id"], str)):
            raise ValueError("invalid_argument")
        try:
            device = canonical(args["device_id"])
        except ValueError:
            raise ValueError("invalid_argument") from None
        if device == self.server and self.watch.enabled() and (
                name == SIGNIFICANT_NAME or name == BRIEFING and (self.watch.briefings.profiles or method == "events/unsubscribe")):
            channel = self.watch if name == SIGNIFICANT_NAME else self.watch.briefings
            result = await channel.rpc(method, dict(params, arguments={}), check_transport=check_transport)
            self.app.core.registry.check("server_read", epoch)
            return result
        live = self.sessions.get(device)
        if not live or not live.active or not live.fresh() or not self.valid(live.row):
            raise ValueError("source_unavailable")
        if name not in live.events:
            raise ValueError("permission_denied")
        request_id = uuid4().hex
        self.store.run(audit, method, device + "/" + request_id)
        call = dict(event_method=method, request_id=request_id, device_id=device,
                    revision=live.revision, params=dict(params, arguments={}))
        result = await self.forward(call, epoch)
        self.app.core.registry.check("server_read", epoch)
        return result

    def public_tools(self):
        return addressed.visible(self)

    async def handle(self, name, arguments):
        return await addressed.handle(self, name, arguments)

    def __init__(self, app, clients=devices):
        self.app, self._legacy = app, clients
        self.private_link = None
        self.private_network = None
        self.server = app.core.device_id
        self.store = app.core.registry.core
        self.store.run(measurements.initialize)
        self.sessions = {}
        self.relay = Relay(self)
        self.tickets = Tickets()
        self.watch = Watch(self)

    def legacy(self):
        try:
            return self._legacy()
        except FileNotFoundError:
            return []

    def enrolled(self):
        return self.store.run(enrollment.registered)

    def clients(self):
        rows = self.legacy()
        reserved = {row.device_id for row in rows}
        return [*rows, *(p for p in self.enrolled() if p.device_id not in reserved)]

    def valid(self, row):
        if isinstance(row, enrollment.Paired) and self.private_link is None:
            return False
        return row in self.clients() and self.store.run(record, row)["admitted"]

    def roster(self, family=None):
        if family is None:
            family = self.store.run(household.read)
        result = []
        try:
            rows = self.clients()
        except FileNotFoundError:
            # The installer creates the Desktop registry on the first pairing.
            return result
        for row in rows:
            if not row.link_digest:
                continue
            try:
                entry = self.store.run(record, row)
            except PermissionError:
                continue
            live = self.sessions.get(row.device_id)
            online = bool(live and live.row == row and live.active and live.fresh())
            if live and live.task_snapshot and (not online or live.task_snapshot[0] != family.generation
                                                or time.monotonic() - live.task_snapshot[1] >= 15):
                live.task_snapshot = None
            result.append(dict(device_id=row.device_id, label=entry["label"], online=online,
                               kind=getattr(row, "kind", "windows"),
                               busy=online and (live.waiting or live.answer is not None),
                               last_seen=live.last_seen if live and live.row == row else entry["last_seen"],
                               tools=len(live.tools) if online else None, **family.group(row)))
        return result

    def dot_poll(self, live, frame):
        row = live.row
        channel = self.watch.briefings
        if not channel.profiles:
            return
        family = self.store.run(household.read)
        profile = family.group(row)["profile_id"]
        if not channel.policy(profile):
            return
        if getattr(row, "kind", "windows") == "windows":
            config = frame.desktop_dot
            if (not config or config.generation != family.generation or config.profile_id != profile
                    or not all(live.tools.get(k, {}).get("read") for k in ("dot_get_context", "dot_get_latest_briefing"))):
                live.desktop_dot = None
                self.store.run(editions.withdraw, profile, row.device_id)
                return
            if getattr(live, "desktop_dot", None) and not set(live.desktop_dot.categories) <= set(config.categories):
                self.store.run(editions.withdraw, profile, row.device_id)
            live.desktop_dot = config
            item = channel.profiles[profile]
            if item["manual"] != (config.frequency == "new"):
                item["manual"] = config.frequency == "new"
                self.watch.save()
        elif row.kind not in ("phone", "tablet"):
            return
        elif frame.withdraw_measurements or not live.tools.get("android_get_system_load", {}).get("read"):
            self.store.run(editions.withdraw, profile, row.device_id)
            personal_findings.forget(self.watch, row.device_id)
        if (frame.briefing_reader and frame.briefing_refresh and frame.briefing_profile == profile
                and frame.measurement_generation == family.generation):
            channel.request(profile, device=row.device_id, nonce=frame.briefing_refresh)

    def dispatch(self, device_id, name, expected_revision, arguments, *, probe=False):
        self.app.core.registry.check("server_read")
        live = self.sessions.get(device_id)
        if not live or not live.fresh() or not self.valid(live.row) or not (probe or live.active):
            raise ValueError("source_unavailable")
        if expected_revision != live.revision or name not in live.tools:
            raise ValueError("stale_target")
        if probe and (name != STATUS or arguments != {} or not live.tools[name]["read"]):
            raise ValueError("permission_denied")
        return dict(device_id=device_id, name=name, arguments=arguments,
                    revision=expected_revision, request_id=uuid4().hex)

    async def forward(self, call, epoch):
        """Hand off once to the authenticated open poll. There is no offline queue."""
        device = call["device_id"]
        live = self.sessions[device]
        if live.answer is not None or live.waiting:
            raise ValueError("busy")
        if not live.receiver or live.receiver.done():
            # Bridge only the HTTP turnaround in this active session. Never replay a delivery.
            live.waiting = True
            try:
                await asyncio.wait_for(live.poll_open.wait(), 1)
            except TimeoutError:
                raise ValueError("source_unavailable") from None
            finally:
                live.waiting = False
            if (self.sessions.get(device) is not live or not live.active or not live.fresh()
                    or not self.valid(live.row) or not live.receiver or live.receiver.done()):
                raise ValueError("source_unavailable")
            if call["revision"] != live.revision:
                raise ValueError("stale_revision")
            if "event_method" in call and call["params"]["name"] not in live.events:
                raise ValueError("permission_denied")
        self.app.core.registry.check("server_read", epoch)
        if call.get("name") in phone_inbox.TOOLS and getattr(live.row, "kind", None) in ("phone", "tablet"):
            family = self.store.run(household.read)
            phone_inbox.prepare(call, self.store.run(phone_inbox.scope, family, live.row))
        live.request_id = call["request_id"]
        live.answer = asyncio.get_running_loop().create_future()
        live.receiver.set_result(call)
        try:
            async with asyncio.timeout(42):
                while not live.answer.done():
                    await asyncio.wait((live.answer,), timeout=1)
                    if self.sessions.get(device) is not live or not live.fresh() or not self.valid(live.row):
                        raise ConnectionError
                if "inbox" in call:
                    family = self.store.run(household.read)
                    if call["inbox"] != self.store.run(phone_inbox.scope, family, live.row):
                        raise ValueError("permission_denied")
                result = live.answer.result()
                if "error" in result:
                    raise ValueError(result["error"])
                if "event_method" in call:
                    return result["receipt"]
                return CallToolResult.model_validate(result["reply"])
        except (OSError, TimeoutError, KeyError):
            if "event_method" in call or live.tools[call["name"]]["read"]:
                raise ValueError("source_unavailable") from None
            raise ValueError("needs_review") from None
        finally:
            live.answer = None
            live.request_id = ""

    async def accept(self, frame, row):
        live = self.sessions.get(frame.device)
        if frame.action == "files":
            # Independent signed sequence. Lost replies abort a transfer without
            # invalidating the command poll or permitting a replay.
            if (not live or not live.active or not live.files or not live.fresh()
                    or frame.version != 2 or frame.instance != live.instance or live.row != row
                    or frame.session != live.session or frame.sequence <= live.file_sequence):
                raise PermissionError
            self.app.core.registry.check("server_read")
            live.file_sequence = frame.sequence
            result = await self.relay.request(live, frame.result or {})
            return dict(server=self.server, device=frame.device, session=live.session, transfer=result)
        if frame.action == "open":
            if frame.session or frame.sequence or live and live.fresh() and live.row == row:
                return None
            info = self.store.run(record, row, "open")
            live = self.sessions[frame.device] = Session(row, frame.instance, info["label"], frame.version)
        if (not live or live.version != frame.version or live.row != row or not live.fresh() or live.instance != frame.instance
                or frame.action != "open" and frame.session != live.session
                or frame.sequence != live.sequence):
            return None
        live.sequence += 1
        live.seen, live.last_seen = time.monotonic(), now()
        response = dict(server=self.server, device=frame.device, session=live.session, addressed=True)
        if frame.action == "open" and frame.version == 2:
            response["file_transfer"] = 1
            response["measurements"] = 1
            response["profile_briefing"] = 1
            family = self.store.run(household.read)
            response["family_dot"] = 1
            response["server_briefing"] = self.watch.briefings.taken(family.group(row)["profile_id"])
            response["profile_tasks"] = 1
            response["phone_access"] = 1
            if isinstance(row, enrollment.Paired) and row.kind == "phone":
                response["agent_chat"] = 1
            if getattr(row, "kind", None) in ("phone", "tablet"):
                response["profile_inbox"] = 1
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
            if live.checking and result.get("request_id") == live.checking:
                live.checking = ""
                self.app.core.registry.check("server_read")
                response["verified"] = live.verified = result.get("ok") is True
            elif (live.active and live.answer and not live.answer.done()
                  and result.get("request_id") == live.request_id):
                live.answer.set_result(result)
            else:
                raise ValueError
        elif frame.action == "poll":
            if not live.verified or live.receiver or live.answer and not live.answer.done():
                raise ValueError
            self.app.core.registry.check("server_read")
            live.catalogue(frame)
            live.active = live.version == 2
            live.task_reader = live.active and frame.task_reader is True
            live.task_source = live.active and frame.task_source is True
            live.task_snapshot = None
            if (live.task_source and frame.task_lines is not None and live.tools.get("marvin_list_tasks", {}).get("read")
                    and getattr(row, "kind", "windows") == "windows"):
                live.task_snapshot = (frame.measurement_generation, time.monotonic(), frame.task_lines)
            live.files = live.active and frame.result == {"file_transfer": 1}
            if live.active and frame.measurement_generation is not None:
                self.store.run(measurements.accept, self.store.run(household.read), row, frame, live.tools)
            if live.active:
                self.dot_poll(live, frame)
                await phone_review.submit(self, live, frame)
            if live.active and frame.publication is not None and not self.watch.briefings.taken(frame.publication.profile_id):
                self.store.run(editions.accept, self.store.run(household.read), row, frame.publication, live.tools)
            live.receiver = asyncio.get_running_loop().create_future()
            live.poll_open.set()
            try:
                delay = 3
                if live.active and frame.agent and getattr(row, "kind", None) == "phone":
                    if frame.agent.request:
                        delay = 0.05
                    elif frame.agent.action == "read":
                        delay = 1.25
                response["call"] = await asyncio.wait_for(live.receiver, delay)
                self.app.core.registry.check("server_read")
            except TimeoutError:
                pass
            finally:
                live.poll_open.clear()
                live.receiver = None
        elif frame.action == "rename":
            if not frame.label:
                raise ValueError
            self.store.run(record, row, "rename", frame.label)
            live.label = frame.label
        elif frame.action in ("revoke", "close"):
            self.store.run(record, row, frame.action)
            if frame.action == "revoke" and isinstance(row, enrollment.Paired):
                self.store.run(enrollment.forget, frame.device, row.digest)
            if frame.action == "revoke":
                phone_review.forget(self, frame.device)
            self.watch.closed(frame.device, frame.action == "revoke")
            del self.sessions[frame.device]
            self.relay.sweep()
            return response
        if self.sessions.get(frame.device) is not live or not self.valid(row):
            raise PermissionError
        if live.active and frame.action == "poll" and frame.agent:
            self.app.core.registry.check("server_read")
            response["agent_chat"] = await agent_chat.poll(self.store, row, frame.agent)
            if self.sessions.get(frame.device) is not live or not self.valid(row):
                raise PermissionError
            self.app.core.registry.check("server_read")
        family = self.store.run(household.read)
        response["devices"] = self.roster(family)
        if live.active and frame.action == "poll" and getattr(row, "kind", None) in ("phone", "tablet"):
            response["inbox"] = self.store.run(phone_inbox.scope, family, row)
            if (call := response.get("call")) and "inbox" in call and call["inbox"] != response["inbox"]:
                # Do not deliver a payload that was routed before reassignment.
                if live.answer and not live.answer.done():
                    live.answer.set_result({"error": "permission_denied"})
                response.pop("call")
        if live.active and frame.action == "poll" and not response.get("call"):
            self.app.core.registry.check("server_read")
            if live.files:
                self.relay.sweep()
                offer = self.relay.incoming(live)
                if offer:
                    owner = family.group(self.sessions[offer["sender"]].row)
                    offer["owner"] = "Общее" if owner["shared"] else family.profiles.get(owner["profile_id"])
                response["incoming_file"] = offer
                for entry in response["devices"]:
                    entry["files"] = bool(entry["online"] and self.sessions[entry["device_id"]].files)
            if frame.phone_point or frame.pc_review is not None:
                response["phone_access"] = phone_review.poll(self,live,frame,family)
            if live.task_source or live.task_reader:
                self.profile_tasks(live, family, response)
            response["profiles"] = family.profiles
            response["server_watch"] = self.watch.share(row)
            channel = self.watch.briefings
            profile = family.group(row)["profile_id"]
            if getattr(row, "kind", "windows") == "windows":
                response["server_briefing"] = channel.taken(profile)
                response["share_dot"] = channel.selected(profile)
            if frame.briefing_reader and getattr(row, "kind", "windows") in {"phone", "tablet", "windows"}:
                if profile and (status := channel.state(profile)):
                    mobile = getattr(row, "kind", "windows") in {"phone", "tablet"}
                    findings = personal_findings.feed(self.watch, family, profile, time.time(), mobile)
                    fingerprint = revision([profile, [r["id"] for r in findings]])
                    response["family_dot"] = dict(status, findings_revision=fingerprint,
                        received=channel.profiles[profile]["seen"].get(row.device_id))
                    if frame.known_findings != fingerprint:
                        response["family_dot"]["findings"] = findings
                admitted = {item["device_id"] for item in response["devices"]}
                clients = [client for client in self.clients() if client.device_id in admitted]
                response["briefing"] = self.store.run(editions.deliver, family, row, clients, frame.known_briefing,
                                                        channel.policy(profile))
            if frame.measurement_generation is not None:
                response["measurement_generation"] = family.generation
                online = {item["device_id"]: item["online"] for item in response["devices"]}
                sources = list(measurements.shared_sources(family, row, self.clients(), online))
                watch = response["server_watch"]
                if watch and not watch["paused"] and self.watch.policy["resources"]:
                    sources.append((self.server, watch["generation"], True))
                at = time.time()
                response["measurement_minute"] = int(at // 60)
                version = self.store.run(measurements.version, sources, at)
                if version != live.measurement_version:
                    response["metrics"] = self.store.run(measurements.dashboard, sources, at)
                    live.measurement_version = version
            for entry in response["devices"]:
                if entry["online"]:
                    peer = self.sessions[entry["device_id"]]
                    entry["catalogue_revision"] = peer.revision
                    if frame.known_catalogues and frame.known_catalogues.get(peer.row.device_id) == peer.revision:
                        continue
                    entry["catalogue"] = [dict(name=t["name"], title=t["name"], description=t["description"][:512],
                                                effect="read" if t["read"] else "change", permissions=[t["grant"]],
                                                inputs=list(t["schema"].get("properties", {}))[:32])
                                          for t in peer.tools.values()]
        return response

    def profile_tasks(self, live, family, response):
        # Resolve both ends again after the long poll. The common MCP roster never includes tasks.
        profile = family.group(live.row)["profile_id"]
        if not profile:
            return
        for entry in response["devices"]:
            if (not entry["online"] or entry["device_id"] == live.row.device_id
                    or entry["profile_id"] != profile):
                continue
            peer = self.sessions[entry["device_id"]]
            if live.task_source and peer.task_reader:
                response["tasks_requested"] = True
            if not live.task_reader or entry["kind"] != "windows":
                continue
            if not peer.task_source:
                entry["task_status"] = "upgrade"
            elif not peer.tools.get("marvin_list_tasks", {}).get("read"):
                entry["task_status"] = "denied"
            else:
                entry["task_status"] = "waiting"
                if peer.task_snapshot:
                    generation, observed, lines = peer.task_snapshot
                    age = time.monotonic() - observed
                    if generation == family.generation and age < 15:
                        entry["task_status"] = "ready"
                        entry["task_ttl_ms"] = int((15 - age) * 1000)
                        entry["task_lines"] = [line.model_dump(exclude_none=True) for line in lines]

    async def respond(self, scope, receive, private_host=None, remote=None):
        headers = Headers(scope=scope)
        if ((not private_host and scope["client"][0] != "127.0.0.1") or scope["method"] != "POST"
                or scope["raw_path"] != PATH.encode() or scope["query_string"]
                or headers.getlist("host") != [private_host or LINK_HOST]
                or any(k in {"forwarded", "origin", "x-real-ip"} or k.startswith(("x-forwarded-", "x-marvin-transport",
                                                                                  "x-marvin-origin")) for k in headers)):
            raise PermissionError
        mac, = headers.getlist("x-marvin-link")
        signature, = headers.getlist("x-marvin-proof")
        if remote:
            if len(mac) != 64 or not 128 <= len(signature) <= 144:
                raise PermissionError
            length, = headers.getlist("content-length")
            if ("transfer-encoding" in headers or not length.isdecimal() or not 1 <= int(length) <= LIMIT
                    or headers.getlist("content-type") != ["application/json"] or "cookie" in headers):
                raise PermissionError
            device, = headers.getlist("x-marvin-device")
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
        # On the public listener, authenticate the exact bytes before decoding any JSON.
        if remote:
            if remote is not self.private_link or len(raw) != int(length):
                raise PermissionError
        else:
            frame = Frame.model_validate_json(raw)
            device = frame.device
        rows = self.enrolled() if private_host else self.legacy()
        row = next((r for r in rows if r.device_id == device), None)
        if remote and not isinstance(row, enrollment.Paired):
            raise PermissionError
        if private_host and row and (not self.private_link or row not in self.clients()):
            raise PermissionError
        if (not row or row.version != 2 or not row.link_digest
                or not secrets.compare_digest(mac, proof(row.link_digest, raw))):
            raise PermissionError
        enrollment.verify(row.key, bytes.fromhex(signature), bytes(raw))
        if remote:
            frame = Frame.model_validate_json(raw)
        if frame.server != self.server or frame.device != device or remote and frame.version != 2:
            raise PermissionError
        self.store.run(record, row)
        result = await self.accept(frame, row)
        if not result:
            return Response(status_code=409)
        link = self.private_link
        if private_host and link and isinstance(row, enrollment.Paired):
            if not remote and frame.action in ("open", "poll"):
                profile = self.store.run(household.read).group(row)["profile_id"]
                agent_chat.mark_presence(self.sessions[frame.device], row, profile, scope["client"][0])
            if frame.action == "open":
                if not remote:
                    result["device_funnel"] = link.funnel
                if link.portal and row.kind != "tv":
                    result["portal"] = 1
            if (link.portal and row.kind != "tv" and frame.action == "poll" and frame.portal_request
                    and (not remote or remote is link) and self.valid(row)):
                result["portal_ticket"] = link.portal.issue(row, frame.portal_request)
        data = encode(result)
        return Response(data, media_type="application/json", headers={"X-Marvin-Link": proof(row.link_digest, data, raw)})

    async def __call__(self, scope, receive, send, *, private_host=None, remote=None):
        token = admin_session.set(None)
        try:
            response = await self.respond(scope, receive, private_host, remote)
        except (InvalidSignature, PermissionError, FileNotFoundError):
            response = Response(status_code=403)
        except (TypeError, ValueError, KeyError, TimeoutError, RecursionError):
            response = Response(status_code=400)
        finally:
            admin_session.reset(token)
        if remote and response.status_code == 400:
            response = Response(status_code=403)
        response.headers["Cache-Control"] = "private, no-store"
        await response(scope, receive, send)


@asynccontextmanager
async def listener(app, *, port=LINK_PORT, clients=devices):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        app.gateway.devices = Devices(app, clients)
        app.events = install_events(app.app, app.gateway, app.gateway.devices)
        watch = app.gateway.devices.watch
        observer = asyncio.create_task(watch.run())
        cleanup = asyncio.create_task(app.gateway.devices.relay.cleanup())
        try:
            async with serve(app.gateway.devices, sock, limit_concurrency=LINK_CONCURRENCY):
                yield sock.getsockname()[1]
        finally:
            cleanup.cancel()
            observer.cancel()
            await asyncio.gather(observer, cleanup, return_exceptions=True)
            watch.briefings.reset(forget=False)
            watch.reset(forget=False)
            app.events = None
            app.gateway.devices = None
