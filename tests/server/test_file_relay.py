"""Paired devices use signed frames, with explicit receiver consent for every file."""

import asyncio
import base64
import hashlib
import unittest

import test_link
from marvin.core.link import FILE_CHUNK, FILE_LIMIT, STATUS


class FileRelay(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    attach = test_link.Devices.attach
    post = test_link.Devices.post

    async def connect(self):
        self.devices = self.app.gateway.devices
        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        self.pairs = [await self.attach(i, tools) for i in [0, 1]]
        self.seq = [0, 0]
        self.origin, self.target = [args["device_id"] for args, _ in self.pairs]
        await asyncio.gather(*(self.poll(i) for i in [0, 1]))

    async def poll(self, i, step=3):
        args, session = self.pairs[i]
        return (await self.post(i, "poll", session, step, revision=args["expected_revision"],
                                result={"file_transfer": 1})).raise_for_status().json()

    async def file(self, i, op, status=200, **args):
        self.seq[i] += 1
        response = await self.post(i, "files", self.pairs[i][1], self.seq[i], result=dict(op=op, **args))
        self.assertEqual(response.status_code, status, op)
        if status == 200:
            return response.json()["transfer"]

    async def test_consent_replay_offsets_and_receipt(self):
        await self.connect()
        raw = b"x" * FILE_CHUNK
        data = base64.b64encode(raw).decode()
        digest = hashlib.sha256(raw).hexdigest()
        offer = await self.file(0, "offer", target=self.target, size=len(raw), name="Фото.png")
        ticket = offer["id"]
        self.seq[0] -= 1
        await self.file(0, "cancel", 403, id=ticket)
        await self.file(0, "put", 403, id=ticket, offset=0, data=data)
        await self.file(0, "accept", 403, id=ticket)
        await self.file(1, "get", 403, id=ticket, offset=0)
        self.assertEqual((await self.file(0, "offer", target=self.target, size=1, name="b"))["error"], "busy")
        self.assertFalse(self.devices.relay.active[self.target].block)
        incoming = (await self.poll(1, 4))["incoming_file"]
        self.assertEqual(incoming["sender"], self.origin)
        self.assertEqual(incoming["id"], ticket)
        await self.file(1, "accept", id=ticket)
        self.assertEqual((await self.file(0, "wait", id=ticket))["state"], "sending")
        await self.file(0, "put", 400, id=ticket, offset=1, data=data)
        await self.file(0, "put", id=ticket, offset=0, data=data)
        await self.file(0, "put", 400, id=ticket, offset=0, data=data)
        self.assertEqual((await self.file(1, "get", id=ticket, offset=0))["data"], data)
        await self.file(0, "finish", id=ticket, digest=digest, offset=len(raw))
        self.assertEqual((await self.file(1, "get", id=ticket, offset=len(raw)))["digest"], digest)
        await self.file(1, "saved", 403, id=ticket, digest="f"*64)
        await self.file(1, "saved", id=ticket, digest=digest)
        self.assertEqual((await self.file(0, "wait", id=ticket))["state"], "saved")
        self.assertFalse(self.devices.relay.active)

    async def test_invalid_offer_decline_expiry_and_disconnect(self):
        await self.connect()
        for name in ("..", "../outside", "NUL.txt", "a:b", "a\\b", "bad\u202efile"):
            await self.file(0, "offer", 400, target=self.target, size=1, name=name)
        await self.file(0, "offer", 400, target=self.target, size=FILE_LIMIT+1, name="big")
        for reason in ("cancel", "expiry", "close"):
            ticket = (await self.file(0, "offer", target=self.target, size=1, name="a.txt"))["id"]
            if reason == "cancel":
                await self.file(1, "cancel", id=ticket)
            elif reason == "expiry":
                self.devices.relay.active[self.target].deadline = 0
                self.devices.relay.sweep()
            else:
                await self.file(1, "accept", id=ticket)
                await self.file(0, "put", id=ticket, offset=0, data="YQ==")
                (await self.post(1, "close", self.pairs[1][1], 4)).raise_for_status()
            self.assertFalse(self.devices.relay.active)
            self.assertEqual((await self.file(0, "wait", id=ticket))["error"], "closed")
        self.assertEqual((await self.file(0, "offer", target=self.target, size=0, name="a"))["error"], "offline")
