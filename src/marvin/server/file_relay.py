"""Live, bounded hand-off between two authenticated P5 sessions. No disk spool."""

import asyncio
import base64
from dataclasses import dataclass, field
import re
import time
from uuid import uuid4

from marvin.core.link import FILE_CHUNK, FILE_LIMIT, filename


@dataclass
class Transfer:
    sender: object
    recipient: object
    name: str
    size: int
    id: str = field(default_factory=lambda: uuid4().hex)
    phase: str = "offered"
    offset: int = 0
    block: bytes = b""
    digest: str = ""
    deadline: float = field(default_factory=lambda: time.monotonic() + 120)
    changed: asyncio.Event = field(default_factory=asyncio.Event)

    def signal(self):
        self.deadline = time.monotonic() + 90
        self.changed.set()
        self.changed = asyncio.Event()


class Relay:
    def __init__(self, devices):
        self.devices = devices
        self.active = {}

    async def cleanup(self):
        while True:
            await asyncio.sleep(5)
            self.sweep()

    def live(self, session):
        try:
            return bool(session and self.devices.sessions.get(session.row.device_id) is session
                    and session.files and session.active and session.fresh() and self.devices.valid(session.row))
        except (OSError, ValueError):
            return False

    def remove(self, transfer):
        for peer in (transfer.sender, transfer.recipient):
            device = peer.row.device_id
            if self.active.get(device) is transfer:
                del self.active[device]
        transfer.block = b""
        transfer.signal()

    def sweep(self):
        for item in list(self.active.values()):
            if (time.monotonic() >= item.deadline or not self.live(item.sender)
                    or not self.live(item.recipient)):
                self.remove(item)

    def incoming(self, session):
        t = self.active.get(session.row.device_id)
        if t and t.recipient is session and t.phase == "offered":
            return dict(id=t.id, sender=t.sender.row.device_id, label=t.sender.label, name=t.name, size=t.size)

    async def request(self, session, data):
        op = data.get("op")
        device = session.row.device_id
        if not self.live(session):
            raise PermissionError
        if op == "offer":
            self.sweep()
            target = data.get("target")
            peer = self.devices.sessions.get(target)
            if device == target or not self.live(peer):
                return {"error": "offline"}
            if device in self.active or target in self.active:
                return {"error": "busy"}
            size = data["size"]
            if type(size) is not int or not 0 <= size <= FILE_LIMIT:
                raise ValueError
            item = Transfer(session, peer, filename(data["name"]), size)
            self.active[device] = self.active[target] = item
            return dict(id=item.id, state=item.phase)

        item = self.active.get(device)
        if not item or item.id != data.get("id"):
            return {"error": "closed"}
        sending = item.sender is session
        if not sending and item.recipient is not session:
            raise PermissionError
        while True:
            self.devices.app.core.registry.check("server_read")
            if self.active.get(device) is not item:
                return {"error": "closed"}
            if (time.monotonic() >= item.deadline or not self.live(item.sender)
                    or not self.live(item.recipient)):
                self.remove(item)
                return {"error": "offline"}
            if op == "cancel":
                self.remove(item)
                return {"state": "cancelled"}
            if op == "accept" and not sending and item.phase == "offered":
                item.phase = "sending"
                item.signal()
                return {"state": "sending"}
            if op == "wait" and sending:
                if item.phase in ("sending", "saved"):
                    if item.phase == "saved":
                        self.remove(item)
                    return {"state": item.phase}
            elif op in ("put", "finish") and sending and item.phase == "sending":
                if data["offset"] != item.offset:
                    raise ValueError
                if not item.block:
                    if op == "finish":
                        if item.offset != item.size or not re.fullmatch("[a-f0-9]{64}", data["digest"]):
                            raise ValueError
                        item.digest = data["digest"]
                        item.phase = "verifying"
                    else:
                        if len(data["data"]) > (FILE_CHUNK + 2) // 3 * 4:
                            raise ValueError
                        raw = base64.b64decode(data["data"], validate=True)
                        if not 0 < len(raw) <= min(FILE_CHUNK, item.size - item.offset):
                            raise ValueError
                        item.block = raw
                        item.offset += len(raw)
                    item.signal()
                    return {"offset": item.offset}
            elif op == "get" and not sending and item.phase in ("sending", "verifying"):
                if data["offset"] != item.offset - len(item.block):
                    raise ValueError
                if item.block:
                    encoded = base64.b64encode(item.block).decode()
                    item.block = b""
                    item.signal()
                    return {"data": encoded}
                if item.phase == "verifying":
                    return {"digest": item.digest}
            elif op == "saved" and not sending and item.phase == "verifying" and data["digest"] == item.digest:
                item.phase = "saved"
                item.signal()
                return {"state": "saved"}
            else:
                raise PermissionError
            try:
                await asyncio.wait_for(item.changed.wait(), 3)
            except TimeoutError:
                return {"retry": True}
