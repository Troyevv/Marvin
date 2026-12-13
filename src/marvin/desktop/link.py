"""Desktop end of the Server Connected session. No inbound Desktop listener."""

import hashlib
from secrets import compare_digest
from uuid import uuid4

import json

from marvin.core.link import Frame, LIMIT, PATH, STATUS, proof, revision
from marvin.core.metadata import LINK_HOST


class Mismatch(Exception):
    """Stop reconnecting until an explicit new pairing."""


class Link:
    def __init__(self, http, invitation, key, instance, gateway):
        self.http, self.key, self.gateway = http, key, gateway
        self.server, self.device = invitation.device_id, invitation.client.device_id
        self.digest = hashlib.sha256(invitation.link_token.encode()).hexdigest()
        self.instance, self.session, self.sequence = instance, None, 0
        self.revision = None

    async def exchange(self, action, **data):
        frame = Frame(server=self.server, device=self.device, instance=self.instance,
                      session=self.session, action=action, sequence=self.sequence, **data)
        body = frame.model_dump_json(exclude_none=True).encode()
        if len(body) > LIMIT:
            raise ValueError("size_limit")
        headers = {"Host": LINK_HOST, "Accept-Encoding": "identity",
                   "X-Marvin-Proof": self.key.sign(body).hex(), "X-Marvin-Link": proof(self.digest, body)}
        async with self.http.stream("POST", PATH, content=body, headers=headers, timeout=12) as response:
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
            self.session = reply["session"]
            self.sequence += 1
            return reply

    async def catalogue(self):
        items = []
        for tool in await self.gateway.list_tools():
            grant = self.gateway.grants[tool.name]
            try:
                self.gateway.probe.check(grant)
            except ValueError:
                continue
            items.append(dict(name=tool.name, grant=grant,
                              read=bool(tool.annotations and tool.annotations.readOnlyHint),
                              schema=tool.inputSchema, description=tool.description or ""))
        return items

    async def announce(self, action):
        tools = await self.catalogue()
        current = revision(tools)
        response = await self.exchange(action, revision=current, tools=tools if current != self.revision else None)
        self.revision = current
        return response

    async def execute(self, call):
        if (call.get("device_id") != self.device or call.get("name") != STATUS or call.get("arguments") != {}
                or call["revision"] != revision(await self.catalogue())):
            return {"request_id": call["request_id"], "ok": False}
        result = await self.gateway.call_tool(STATUS, {})
        # FastMCP returns (content, structuredContent) for typed tools.
        ok = isinstance(result, tuple) and result[1].get("status") == "ok"
        return {"request_id": call["request_id"], "ok": ok}

    async def check(self):
        reply = await self.announce("check")
        if not (call := reply.get("call")):
            return False
        result = await self.execute(call)
        reply = await self.exchange("reply", result=result)
        return result["ok"] and reply.get("verified") is True
