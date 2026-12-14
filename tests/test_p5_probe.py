"""The local peer is not evidence of live ChatGPT discovery or webhook delivery."""

import asyncio
import base64
import json
import secrets
import unittest
from uuid import UUID

import httpx

from p5_probe import NAME, TOOL, experiment, png


class EarlyContracts(unittest.IsolatedAsyncioTestCase):
    async def run_probe(self, check):
        self.events = {}

        def peer(sub, body, event_id, check):
            check()
            if "challenge" in body:
                return 200, json.dumps({"challenge": body["challenge"]}).encode()
            self.events[body["data"]["device_id"]] = (sub.id, body["data"])
            return 204, b""

        async with experiment(sender=peer) as self.lab:
            self.pc, self.laptop = self.lab.devices
            self.client = await self.enterAsyncContext(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.lab), base_url="http://127.0.0.1:8766",
                headers={"accept": "application/json, text/event-stream"}))

            await check()

    async def rpc(self, method, **params):
        response = await self.client.post("/mcp", headers={"x-marvin-transport": self.lab.origin},
                                          json=dict(jsonrpc="2.0", id=1, method=method, params=params))
        response.raise_for_status()
        return response.json()

    async def call(self, name, **arguments):
        return (await self.rpc("tools/call", name=name, arguments=arguments))["result"]

    async def test_stable_discovery_and_typed_content(self):
        await self.run_probe(self.stable_discovery_and_typed_content)

    async def stable_discovery_and_typed_content(self):
        self.assertEqual((await self.client.post("/mcp", json={})).status_code, 403)
        init = await self.rpc("initialize", protocolVersion="2025-11-25",
                              capabilities={}, clientInfo=dict(name="probe", version="1"))
        self.assertIn("events", init["result"]["capabilities"])
        before = await self.rpc("tools/list")
        self.assertEqual(len(before["result"]["tools"]), 5)
        for index, device in enumerate(self.lab.devices):
            if index:
                self.lab.add()
            listing = (await self.call("marvin_list_devices"))["structuredContent"]["devices"]
            self.assertEqual([d["device_id"] for d in listing], self.lab.devices[:index + 1])
            page = (await self.call("marvin_list_device_tools", device_id=device))["structuredContent"]
            schema = (await self.call("marvin_get_device_tool_schema", device_id=device,
                                      tool_name=page["tools"][0]))["structuredContent"]
            self.assertEqual(schema["catalogue_revision"], page["catalogue_revision"])
            for mode in schema["input_schema"]["properties"]["mode"]["enum"]:
                args = dict(device_id=device, tool_name=TOOL, expected_revision=page["catalogue_revision"],
                            arguments={"mode": mode})
                reply = await self.call("marvin_call_device_tool", **args)
                self.assertEqual(reply["isError"], mode == "error")
                self.assertEqual(reply["structuredContent"]["device_id"], device)
                self.assertEqual(json.loads(reply["content"][0]["text"]), reply["structuredContent"])
                if mode == "image":
                    self.assertEqual(reply["content"][1]["type"], "image")
                    self.assertEqual(reply["content"][1]["data"], png(index))
                if mode == "error":
                    self.assertEqual(reply["structuredContent"]["error"], "test_error")
        self.assertEqual(await self.rpc("tools/list"), before)
        args.update(device_id=self.pc)
        stale = await self.call("marvin_call_device_tool", **args)
        self.assertEqual(stale["structuredContent"]["error"], "stale_revision")
        del args["device_id"]
        self.assertTrue((await self.call("marvin_call_device_tool", **args))["isError"])

    async def test_same_event_two_devices_and_correlated_answers(self):
        await self.run_probe(self.same_event_two_devices_and_correlated_answers)

    async def same_event_two_devices_and_correlated_answers(self):
        catalog = (await self.rpc("events/list"))["result"]["events"]
        self.assertEqual(catalog[0]["inputSchema"]["required"], ["device_id"])
        self.assertIn("error", await self.rpc("events/subscribe", name=NAME))
        self.lab.add()
        routes = list(self.lab.routes.values())
        params = [dict(name=NAME, arguments={"device_id": device},
                       delivery=dict(mode="webhook", url="https://example.org/p5",
                                     secret="whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()))
                  for device in self.lab.devices]
        tasks = [asyncio.create_task(self.rpc("events/subscribe", **p)) for p in params]
        async with asyncio.timeout(12):
            while not all(r.channel.pending_url for r in routes):
                await asyncio.sleep(.01)
        for r in reversed(routes):
            r.channel.approve(r.channel.pending_url, r.channel.describe()["proposal_token"])
        subscriptions = [(await task)["result"]["id"] for task in tasks]
        self.assertNotEqual(*subscriptions)
        keys = await asyncio.gather(*(r.channel.submit("P5 " + r.label) for r in routes))
        await asyncio.gather(*(j for r in routes for j in r.channel.jobs))
        for i, device in enumerate(self.lab.devices):
            sid, event = self.events[UUID(device).hex]
            self.assertEqual((sid, event["request_id"]), (subscriptions[i], keys[i]))
            args = dict(request_id=keys[i], device_id=event["device_id"], reply_token=event["reply_token"],
                        answer="P5 OK")
            for bad in (dict(device_id=self.lab.devices[1-i]), dict(request_id=keys[1-i]),
                        dict(reply_token=secrets.token_urlsafe(32))):
                self.assertTrue((await self.call("dot_answer_request", **(args | bad)))["isError"])
            reply = await self.call("dot_answer_request", **args)
            self.assertEqual(reply["structuredContent"]["state"], "answered")
            self.assertEqual(reply["structuredContent"]["device_id"], event["device_id"])
            self.assertIn("result", await self.rpc("events/unsubscribe", **params[i]))
            self.assertIsNone(routes[i].channel.sub)
            self.assertTrue((await self.call("dot_answer_request", **args))["isError"])
