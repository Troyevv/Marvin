"""Desktop end of the Server Connected session. No inbound Desktop listener."""

import asyncio
import hashlib
import json
from secrets import compare_digest, token_hex

from jsonschema import Draft202012Validator
from mcp.types import CallToolResult

from marvin.core.event_schema import registration_attempt
from marvin.core.link import canonical, DesktopDot, Edition, Publication, Frame, LIMIT, PATH, STATUS, proof, revision
from marvin.core.metadata import LINK_HOST
from .enroll import PrivateInvitation
from marvin.mcp.dependencies import delivery_checks, server_command, verify_delivery


class Mismatch(Exception):
    """Stop reconnecting until an explicit new pairing."""


class Link:
    def __init__(self, http, invitation, key, instance, gateway):
        self.http, self.key, self.gateway = http, key, gateway
        self.host = http.base_url.netloc.decode() if isinstance(invitation, PrivateInvitation) else LINK_HOST
        self.server, self.device = invitation.device_id, invitation.client.device_id
        self.digest = hashlib.sha256(invitation.link_token.encode()).hexdigest()
        self.instance, self.session, self.sequence = instance, None, 0
        # A local generation per authenticated connection, never supplied by a caller.
        self.command_generation = "server:" + token_hex(16)
        self.file_sequence = 0
        self.portal_request = None
        self.remote = None
        self.files = False
        self.share_profile = None
        self.supports_briefings = False
        self.family_dot = self.share_dot = self.server_briefing = False
        self.phone = None
        self.supports_tasks = self.tasks_requested = False
        self.sent_publication = None
        self.measurements = False
        self.measurement_generation = 0
        self.measurement_minute = self.sent_minute = None
        self.metrics = {}
        self.revision = None
        self.peer_catalogues = {}
        self.requests = getattr(gateway, "requests", None)
        self.binding = hashlib.sha256((self.server + self.device + self.digest).encode()).hexdigest()

    async def exchange(self, action, **data):
        sequence = self.sequence
        if action == "files":
            self.file_sequence += 1
            sequence = self.file_sequence
        frame = Frame(server=self.server, device=self.device, instance=self.instance,
                      session=self.session, action=action, sequence=sequence, **data)
        body = frame.model_dump_json(exclude_none=True).encode()
        if len(body) > LIMIT:
            raise ValueError("size_limit")
        headers = {"Host": self.host, "Accept-Encoding": "identity",
                   "X-Marvin-Proof": self.key.sign(body).hex(), "X-Marvin-Link": proof(self.digest, body)}
        extra = {}
        if self.remote:
            headers.update({"Content-Type": "application/json", "X-Marvin-Device": self.device})
            extra["extensions"] = {"trace": self.remote.verify_leaf}
        async with self.http.stream("POST", PATH, content=body, headers=headers, timeout=12, **extra) as response:
            if response.status_code == 403:
                raise Mismatch("access")
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_raw():
                raw.extend(chunk)
                if len(raw) > LIMIT:
                    raise ValueError("size_limit")
            if not compare_digest(proof(self.digest, raw, body), response.headers.get("X-Marvin-Link", "")):
                raise Mismatch("device")
            reply = json.loads(raw)
            if (not isinstance(reply, dict) or reply.get("server") != self.server
                    or reply.get("device") != self.device or not reply.get("session")
                    or self.session and self.session != reply["session"]):
                raise Mismatch("device")
            if action == "open":
                self.supports_tasks = reply.get("profile_tasks") == 1
                self.supports_briefings = reply.get("profile_briefing") == 1
                self.family_dot = reply.get("family_dot") == 1
                self.server_briefing = reply.get("server_briefing") is True
                self.measurements = reply.get("measurements") == 1
                self.files = reply.get("file_transfer") == 1
            if action != "files":
                self.session = reply["session"]
                self.sequence += 1
            return reply

    async def catalogue(self):
        items = []
        for tool in await self.gateway.list_tools():
            grant = self.gateway.primary_grant(tool.name)
            if grant.startswith("dot_") and (not self.requests or self.requests.isolated):
                continue
            try:
                self.gateway.probe.check(grant)
            except ValueError:
                continue
            items.append(dict(name=tool.name, grant=grant,
                              read=bool(tool.annotations and tool.annotations.readOnlyHint),
                              schema=tool.inputSchema, description=tool.description or ""))
        return sorted(items, key=lambda item: item["name"])

    def measurement_fields(self, tools):
        fields = dict(measurement_generation=self.measurement_generation)
        reader = getattr(self.gateway, "device_measurement", None)
        try:
            if not reader or not any(t["name"] == "system_get_current_load" for t in tools):
                raise ValueError("permission_denied")
            sample = reader(self.measurement_minute != self.sent_minute)
            if sample:
                fields["measurement"] = sample
                self.sent_minute = self.measurement_minute
        except ValueError:
            fields["withdraw_measurements"] = True
            self.sent_minute = None
        return fields

    async def publication(self, tools):
        if not self.share_profile:
            return None
        reader = getattr(self.gateway, "share_edition", None)
        edition = None
        if reader and {"dot_get_latest_briefing", "dot_get_context"} <= {t["name"] for t in tools}:
            try:
                edition = await reader()
            except ValueError:
                # A disabled source or lost grant withdraws this PC's copy.
                pass
        update = Publication(profile_id=self.share_profile, generation=self.measurement_generation, edition=edition)
        if update != self.sent_publication:
            self.sent_publication = update
            return update

    async def family_fields(self, tools):
        if not self.share_dot or not self.share_profile or not self.requests or self.requests.isolated:
            return {}
        read = getattr(self.gateway, "share_dot", None)
        if not read or not {"dot_get_latest_briefing", "dot_get_context"} <= {t["name"] for t in tools}:
            return {}
        try:
            config = await read()
        except ValueError:
            return {}
        if not config:
            return {}
        args = dict(briefing_reader=True, desktop_dot=DesktopDot(
            profile_id=self.share_profile, generation=self.measurement_generation, **config))
        channel = self.requests.briefings
        if channel.family_profile == self.share_profile:
            args.update(known_briefing=channel.family_revision, briefing_refresh=channel.family_request,
                        known_findings=channel.family_status.get("findings_revision"),
                        briefing_profile=self.share_profile)
        return args

    def receive_family(self, response, metrics):
        self.share_dot = response.get("share_dot") is True
        if self.server_briefing and not response.get("server_briefing"):
            self.sent_publication = None
        self.server_briefing = response.get("server_briefing") is True
        if not self.requests or self.requests.isolated:
            return
        channel = self.requests.briefings
        channel.family_mode(self.server_briefing)
        info = response.get("briefing") or {}
        config = metrics.get("desktop_dot")
        status = response.get("family_dot")
        if (not self.server_briefing or not status or not config or config.profile_id != self.share_profile
                or config.generation != self.measurement_generation or info.get("profile_id") != self.share_profile):
            channel.clear_family()
            return
        revision = info.get("revision")
        if revision != channel.family_revision or channel.family_profile != self.share_profile:
            channel.family_edition = Edition.model_validate(info["edition"]) if info.get("edition") else None
        channel.family_profile = self.share_profile
        channel.family_revision = revision if channel.family_edition else None
        if (channel.family_status.get("findings_revision") == status.get("findings_revision")
                and "findings" not in status):
            status["findings"] = channel.family_status.get("findings", [])
        channel.family_status = status
        if status.get("received") == channel.family_request:
            channel.family_request = None

    async def announce(self, action):
        tools = await self.catalogue()
        current = revision(tools, self.session)
        events = []
        if self.requests and not self.requests.isolated and action == "poll":
            for channel in (self.requests, self.requests.briefings, self.requests.proactive):
                try:
                    channel.permission_generation()
                except ValueError:
                    continue
                events.append(channel.name)
        # Only acknowledge revisions received in this authenticated session. Older
        # servers never return them and reject unknown request fields.
        known = {device: rev for device, (rev, _) in self.peer_catalogues.items()}
        publication = await self.publication(tools) if self.supports_briefings and not self.server_briefing and action == "poll" else None
        metrics = self.measurement_fields(tools) if self.measurements and action == "poll" else {}
        if self.supports_tasks and self.measurements and action == "poll":
            metrics["task_source"] = True
            if (self.tasks_requested and self.share_profile
                    and any(t["name"] == "marvin_list_tasks" for t in tools)):
                try:
                    metrics["task_lines"] = await self.gateway.share_tasks()
                except (ValueError, OSError):
                    pass
        if self.portal_request and action == "poll":
            metrics["portal_request"] = self.portal_request
        if self.phone and action == "poll":
            metrics["pc_review"] = await asyncio.to_thread(self.phone.exchange, self)
        if self.family_dot and action == "poll":
            metrics.update(await self.family_fields(tools))
        if publication is not None:
            metrics["publication"] = publication
        response = await self.exchange(action, **metrics, revision=current, tools=tools if current != self.revision else None,
                                       result={"file_transfer": 1} if self.files and action == "poll" else None,
                                       events=events, known_catalogues=known if known and action == "poll" else None)
        if action == "poll" and not response.get("call"):
            if self.measurements:
                self.share_profile = next((r.get("profile_id") for r in response["devices"]
                                           if r["device_id"] == self.device), None)
                self.tasks_requested = response.get("tasks_requested") is True
                self.measurement_generation = response["measurement_generation"]
                self.measurement_minute = response["measurement_minute"]
                self.metrics = response.setdefault("metrics", self.metrics)
                if self.phone and "phone_access" in response:
                    packet = response["phone_access"]
                    await asyncio.to_thread(self.phone.exchange, self, dict(phones=packet.get("phones",[]),
                                                                         decision=packet.get("decision")))
                    if packet.get("decision"):
                        self.gateway.commands.module.jobs.wake.set()
                if self.family_dot:
                    self.receive_family(response, metrics)
            updated = {}
            for entry in response["devices"]:
                if not entry["online"] or not (rev := entry.get("catalogue_revision")):
                    continue
                device = entry["device_id"]
                if "catalogue" not in entry:
                    if known.get(device) != rev:
                        raise ValueError("missing_catalogue")
                    entry["catalogue"] = self.peer_catalogues[device][1]
                updated[device] = (rev, entry["catalogue"])
            self.peer_catalogues = updated
        self.revision = current
        return response

    async def execute(self, call, allowed, *, probe=False):
        request_id = call["request_id"]
        if "event_method" in call and not probe:
            return await self.event(call, allowed)
        name, args = call["name"], call["arguments"]
        tools = await self.catalogue()
        item = next((t for t in tools if t["name"] == name), None)
        if not allowed() or call["device_id"] != self.device or probe and (name != STATUS or args != {}):
            return {"request_id": request_id, "error": "permission_denied"}
        if not item or call["revision"] != revision(tools, self.session):
            return {"request_id": request_id, "error": "stale_revision"}
        if isinstance(args, dict):
            for source in (args, args.get("correlation"), args.get("dot_request"), args.get("initiative")):
                if isinstance(source, dict) and "device_id" in source:
                    try:
                        if canonical(source["device_id"]) != self.device:
                            raise ValueError
                    except (ValueError, TypeError, AttributeError):
                        return {"request_id": request_id, "error": "permission_denied"}
        if not isinstance(args, dict) or not Draft202012Validator(item["schema"]).is_valid(args):
            return {"request_id": request_id, "error": "invalid_argument"}
        command = name in ("system_prepare_command", "system_get_command_result")
        token = server_command.set(self.command_generation if command and not probe else None)
        try:
            value = await self.gateway.call_tool(name, args, request_id=request_id)
        finally:
            server_command.reset(token)
        if isinstance(value, tuple):
            value = CallToolResult(content=value[0], structuredContent=value[1])
        elif not isinstance(value, CallToolResult):
            value = CallToolResult(content=value)
        if probe:
            ok = not value.isError and (value.structuredContent or {}).get("status") == "ok"
            return {"request_id": request_id, "ok": ok}
        reply = value.model_dump(mode="json", by_alias=True, exclude_none=True)
        return {"request_id": request_id, "reply": reply}

    async def event(self, call, allowed):
        def check():
            if (not allowed() or not self.requests or self.requests.isolated
                    or self.requests.transport_paused or self.requests.transport != self.binding
                    or canonical(self.requests.device) != self.device or self.device != call["device_id"]
                    or self.revision != call["revision"]):
                raise ValueError("permission_denied")

        token = registration_attempt.set(call["request_id"][:12])
        try:
            check()
            if call["event_method"] not in ("events/subscribe", "events/unsubscribe"):
                raise ValueError("invalid_argument")
            receipt = await self.requests.rpc(call["event_method"], call["params"], check_transport=check)
            check()
            return dict(request_id=call["request_id"], receipt=receipt)
        except (ValueError, OSError, TypeError, KeyError) as error:
            reason = str(error)
            if reason not in ("permission_denied", "invalid_argument", "approval_required", "challenge_failed",
                              "busy", "storage_unavailable", "timeout"):
                reason = "invalid_argument"
            return dict(request_id=call["request_id"], error=reason)
        finally:
            registration_attempt.reset(token)

    async def respond(self, call, allowed):
        with delivery_checks() as checks:
            worker = asyncio.create_task(self.execute(call, allowed))
        try:
            while not worker.done():
                await asyncio.wait((worker,), timeout=3)
                if not allowed():
                    raise ConnectionError
                if not worker.done():
                    await self.exchange("heartbeat")
            result = worker.result()
            try:
                await verify_delivery(checks)
            except Exception:
                result = {"request_id": call["request_id"], "error": "permission_denied"}
            if allowed():
                await self.exchange("reply", result=result)
                if "error" not in result:
                    from marvin.mcp.dependencies import delivery_complete
                    delivery_complete(checks)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def check(self):
        reply = await self.announce("check")
        if not (call := reply.get("call")):
            return False
        result = await self.execute(call, lambda: True, probe=True)
        reply = await self.exchange("reply", result=result)
        return result.get("ok") and reply.get("verified") is True
