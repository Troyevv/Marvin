"""Exercise the actual P5 listener. Set MARVIN_LAB_CLIENTS=12 or 24 for a load run."""
import asyncio
from collections import Counter
import json
from math import ceil
import os
import time
import unittest
from uuid import uuid4

import psutil
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.link import STATUS
from marvin.core.metadata import Request, public_key
from marvin.server.pairing import add
import test_link


def percentiles(values):
    samples = sorted(values)
    return {f"p{p}": round(samples[ceil(len(samples)*p/100)-1], 2) for p in (50, 95)}


class Household(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route
    post = test_link.Devices.post
    attach = test_link.Devices.attach

    async def test_parallel_household(self):
        count = int(os.environ.get("MARVIN_LAB_CLIENTS", "6"))
        self.assertIn(count, (6, 12, 24))
        self.rows.clear()
        self.peers.clear()
        host = public_key(Ed25519PrivateKey.generate().public_key())
        for i in range(count):
            key = Ed25519PrivateKey.generate()
            req = Request(version=2, device_id=str(uuid4()), label=f"Device {i}", key=public_key(key.public_key()))
            self.rows, invite = add(self.rows, req, self.core.device_id, host, 22)
            self.peers.append((invite, key, str(uuid4())))

        await self.app.status()
        tools = [dict(name=STATUS if not i else f"read_{i}", read=True, grant="read",
                      description="Read the current state of this test source. " * 6,
                      schema={"type": "object", "properties": {"cursor": {"type": "string"}}})
                 for i in range(138)]
        process = psutil.Process()
        memory = [process.memory_info().rss]
        started, cpu = time.perf_counter(), time.process_time()
        attached = [await self.attach(i, tools) for i in range(count)]
        sequences = [3] * count
        status = Counter()
        known = [{} for _ in range(count)]
        cold = []
        latency, discovery, polls, sizes = [], [], [], []

        async def send(i, action, **data):
            args, session = attached[i]
            response = await self.post(i, action, session, sequences[i], **data)
            status[response.status_code] += 1
            response.raise_for_status()
            sequences[i] += 1
            return response

        async def receive(i, idle):
            args, _ = attached[i]
            before = time.perf_counter()
            response = await send(i, "poll", revision=args["expected_revision"], known_catalogues=known[i] or None)
            if idle:
                data = response.json()
                self.assertNotIn("call", data)
                if not known[i]:
                    cold.append(len(response.content))
                    for entry in data["devices"]:
                        self.assertEqual(len(entry["catalogue"]), len(tools))
                        known[i][entry["device_id"]] = entry["catalogue_revision"]
                    self.assertEqual(len(known[i]), count)
                else:
                    polls.append((time.perf_counter() - before)*1000)
                    sizes.append(len(response.content))
                    for entry in data["devices"]:
                        self.assertNotIn("catalogue", entry)
                        self.assertEqual(known[i][entry["device_id"]], entry["catalogue_revision"])
                return
            call = response.json()["call"]
            self.assertEqual(call["device_id"], self.rows[i].device_id)
            self.assertEqual(call["name"], STATUS)
            await send(i, "reply", result=dict(request_id=call["request_id"],
                       reply={"content": [], "structuredContent": {"source": i}}))

        async def read(i):
            before = time.perf_counter()
            result = await self.route("call_device_tool", **attached[i][0])
            self.assertFalse(result.isError, result.structuredContent)
            self.assertEqual(result.structuredContent["source"], i)
            latency.append((time.perf_counter() - before)*1000)

        try:
            idle = await asyncio.gather(*(receive(i, True) for i in range(count)), return_exceptions=True)
            memory.append(process.memory_info().rss)
            for outcome in idle:
                if isinstance(outcome, BaseException):
                    raise outcome
            await asyncio.gather(*(receive(i, True) for i in range(count)))
            self.assertLess(sum(sizes), sum(cold) // 10)
            for _ in range(3):
                before = time.perf_counter()
                roster = await self.route("list_devices")
                online = {d["device_id"] for d in roster.structuredContent["devices"] if d["available"]}
                self.assertEqual(online, {self.core.device_id, *(r.device_id for r in self.rows)})
                discovery.append((time.perf_counter() - before)*1000)
                async with asyncio.TaskGroup() as group:
                    for i in range(count):
                        group.create_task(receive(i, False))
                    async with asyncio.timeout(3):
                        while not all(s.receiver for s in self.app.gateway.devices.sessions.values()):
                            await asyncio.sleep(.01)
                    for i in range(count):
                        group.create_task(read(i))
                memory.append(process.memory_info().rss)
            await send(0, "close")
            old = await self.route("call_device_tool", **attached[0][0])
            self.assertEqual(old.structuredContent["code"], "source_unavailable")
            new, session = await self.attach(0, tools)
            self.assertNotEqual(new["expected_revision"], attached[0][0]["expected_revision"])
            refreshed = await self.post(0, "poll", session, 3, revision=new["expected_revision"],
                                        known_catalogues=known[0])
            changed = [d for d in refreshed.json()["devices"] if "catalogue" in d]
            self.assertEqual([d["device_id"] for d in changed], [new["device_id"]])
            self.assertEqual(changed[0]["catalogue_revision"], new["expected_revision"])
        finally:
            print("ecosystem", json.dumps(dict(
                clients=count, http=dict(status), reads=len(latency),
                elapsed_s=round(time.perf_counter()-started, 3), cpu_s=round(time.process_time()-cpu, 3),
                rss_sample_max_mib=round(max(memory)/2**20, 1), cold_bytes=sum(cold), idle_bytes=sum(sizes),
                poll_ms=percentiles(polls) if polls else None, discovery_ms=percentiles(discovery) if discovery else None,
                read_ms=percentiles(latency) if latency else None)))
