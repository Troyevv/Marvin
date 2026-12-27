import asyncio
import base64
import json
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_link

from marvin.core.event_schema import SIGNIFICANT_NAME
from marvin.core.server_watch import Facts, Reading
from marvin.server.watch import Watch, initial
from marvin.server.watch_owner import panel
from marvin.server.watch_sources import observe


def sample(at, **states):
    return Facts(observed=at, readings=[Reading(target=k, state=v) for k, v in states.items()])


class Sampling(unittest.TestCase):
    def test_hot_start_resources(self):
        for key, threshold in (("disk", 90), ("cpu", 98), ("ram", 95), ("temperature", 90)):
            with self.subTest(key=key):
                state = initial()
                def read(t, value):
                    observe(state, Facts(observed=t, readings=[], **{key: value}))
                for t in (0, 45, 90, 119):
                    read(t, threshold)
                    self.assertFalse(state["events"])
                for t in (120, 165, 210):
                    read(t, threshold)
                self.assertEqual(len(state["events"]), 1)
                event = state["events"][0]
                self.assertEqual((event["target"], event["since"], event["phase"]), (key, 0, "queued"))
                read(255, None)
                read(300, threshold)
                self.assertEqual(event["phase"], "queued")
                read(345, threshold - 1)
                self.assertEqual(event["phase"], "resolved")

    def test_resource_gaps_reset_countdown(self):
        state = initial()
        for t, value in [(0, 95), (60, 96), (90, None), (120, 96), (180, 95), (350, 97), (410, 97)]:
            observe(state, Facts(observed=t, disk=value, readings=[]))
            self.assertFalse(state["events"])
        observe(state, Facts(observed=470, disk=97, readings=[]))
        self.assertEqual([e["since"] for e in state["events"]], [350])

    def test_baseline_recovery_and_dedup(self):
        state = initial()
        for i, status in enumerate(["failed", "active", "unknown", "failed", "active", "failed",
                                    "inactive", "active", "failed", "failed", "failed"]):
            observe(state, sample(i * 45, docker=status))
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["phase"], "queued")
        observe(state, sample(495, docker="active"))
        self.assertEqual(state["events"][0]["phase"], "resolved")

    def test_only_unexpected_disconnect_after_grace(self):
        state = initial()
        key = str(uuid4())
        for i, status in enumerate(["online", "planned", "offline", "online", "offline", "online",
                                    "offline", "offline", "offline", "offline", "offline"]):
            self.assertFalse(state["events"])
            observe(state, sample(i * 45, **{key: status}))
        self.assertEqual(state["events"][0]["group"], "devices")
        observe(state, sample(495))
        self.assertEqual(state["events"][0]["phase"], "resolved")


class Channel(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route

    post = test_link.Devices.post
    attach = test_link.Devices.attach

    async def test_family_channel_gateway_no_windows(self):
        from marvin.core.event_schema import BRIEFING
        from marvin.server import household
        await self.app.status()
        devices = self.app.gateway.devices
        watch = devices.watch
        self.enterContext(patch.object(watch.wake, "set"))
        self.core.set_policy("server_read","always")
        devices.store.run(household.change,0,{},"create","","Family")
        profile, = devices.store.run(household.read).profiles
        watch.configure(dict(units=[], n8n=True, resources=True, devices={}, share={}, zone="UTC"))
        watch.state["facts"] = dict(observed=time.time(),readings=[],cpu=10)
        channel = watch.briefings
        channel.configure(profile,"09:00")
        challenges = {}
        owner = SimpleNamespace(session=lambda token:challenges, shell=SimpleNamespace(core=self.core),origin="https://test")
        path = "/v1/owner/shell/dot"
        waiting = panel(owner, "owner", None, path)
        self.assertNotIn("Refresh", waiting.headers)
        script_nonce = re.search('<script nonce="([^"]+)">', waiting.body.decode())[1]
        self.assertIn(f"script-src 'nonce-{script_nonce}'", waiting.headers["Content-Security-Policy"])
        self.assertIn(b"clearTimeout(timer)", waiting.body)
        sent = []

        def send(sub, body, event, check):
            check()
            if "challenge" in body:
                return 200,json.dumps(body).encode()
            sent.append(body)
            return 200,b""

        channel.sender = send
        params = dict(name=BRIEFING, arguments=dict(device_id=self.core.device_id), ttlMs=None,
                      delivery=dict(mode="webhook",url="https://example.org/family",
                                    secret="whsec_"+base64.b64encode(b"a"*32).decode()))
        request = asyncio.create_task(devices.rpc("events/subscribe",params,check_transport=devices.check_events))
        async with asyncio.timeout(3):
            while not channel.pending_url and not request.done():
                await asyncio.sleep(.01)
        if not request.done():
            proposal = panel(owner,"owner",None,path)
            self.assertNotIn("Refresh", proposal.headers)
            self.assertNotIn(b"<script", proposal.body)
            html = proposal.body.decode()
            nonce = re.search('name="challenge" value="([^"]+)"',html)[1]
            panel(owner,"owner",dict(challenge=nonce,choice="family_accept_"+channel.indefinite_token),path)
        await request
        self.assertIsNone(watch.sub)
        channel.request(profile)
        await channel.tick()
        corr = {k:sent[0]["data"][k] for k in ("profile_id","request_id","device_id","reply_token")}

        async def call(name, **fields):
            target = dict(device_id=self.core.device_id,tool_name=name)
            schema = await self.route("get_device_tool_schema", **target)
            self.assertFalse(schema.isError,schema)
            reply = await self.route("call_device_tool", **target, arguments=dict(correlation=corr,**fields),
                                     expected_revision=schema.structuredContent["catalogue_revision"])
            self.assertFalse(reply.isError,reply)
            return reply.structuredContent

        self.assertEqual((await call("dot_get_context"))["context"]["allowed"],["server"])
        result = await call("dot_publish_briefing",cards=[dict(category="server",title="Health",text="Normal",
                            provenance="Server",severity="info",availability="available")])
        self.assertEqual(result["briefing_id"],corr["request_id"])

    async def test_approved_link_only_and_shutdown(self):
        from marvin.core.link import STATUS
        devices = self.app.gateway.devices
        watch = devices.watch
        self.enterContext(patch.object(watch.wake, "set"))
        self.core.set_policy("server_read", "always")
        row = self.rows[0]
        selected = {row.device_id: row.digest}
        watch.configure(dict(units=[], n8n=True, resources=True, devices=selected, share=selected, zone="UTC"))
        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        args, session = await self.attach(0, tools)
        await watch.tick()
        result = await self.post(0, "poll", session, 3, revision=args["expected_revision"])
        shared = result.json()["server_watch"]
        self.assertNotIn(row.digest, json.dumps(shared))
        self.assertEqual(shared["facts"]["readings"][0]["state"], "not_configured")
        await watch.tick()
        self.assertEqual(watch.summary().facts.readings[-1].state, "online")
        self.assertEqual((await self.post(0, "close", session, 4)).status_code, 200)
        await watch.tick()
        self.assertEqual(watch.summary().facts.readings[-1].state, "planned")
        self.assertIsNone(watch.share(self.rows[1]))
        self.assertFalse(watch.state["events"])

    async def test_server_without_pc(self):
        await self.app.status()
        devices = self.app.gateway.devices
        watch = devices.watch
        self.enterContext(patch.object(watch.wake, "set"))
        self.core.set_policy("server_read", "always")
        challenges = {}
        owner = SimpleNamespace(session=lambda token: challenges, shell=SimpleNamespace(core=self.core), origin="https://test")
        path = "/v1/owner/shell/dot"
        def form(choice, **args):
            html = panel(owner, "owner", None, path).body.decode()
            nonce = re.search('name="challenge" value="([^"]+)"', html)[1]
            return panel(owner, "owner", dict(challenge=nonce, choice=choice, **args), path)
        row = self.rows[0]
        self.assertFalse(watch.enabled())
        with self.assertRaises(ValueError):
            panel(owner, "owner", {"challenge": "wrong", "choice": "enable"}, path)
        form("enable", zone="UTC", n8n="on", **{"share_" + row.device_id: "on"})
        self.assertIsNone(watch.share(self.rows[1]))
        self.assertIsNotNone(watch.share(row))
        # External network is never contacted by this test.
        sent = []
        def send(sub, body, event, check):
            check()
            if "challenge" in body:
                return 200, json.dumps(body).encode()
            sent.append(body)
            return (503 if len(sent) == 1 else 200), b""

        watch.sender = send
        params = dict(name=SIGNIFICANT_NAME, arguments=dict(device_id=self.core.device_id), ttlMs=None,
                      delivery=dict(mode="webhook", url="https://example.org/hook",
                                    secret="whsec_" + base64.b64encode(b"a" * 32).decode()))
        request = asyncio.create_task(devices.rpc("events/subscribe", params, check_transport=devices.check_events))
        async with asyncio.timeout(3):
            while not watch.pending_url and not request.done():
                await asyncio.sleep(.01)
        if request.done():
            await request
        form("approve_" + watch.indefinite_token)
        await request
        self.assertTrue(watch.summary().subscribed)
        # Isolate sample times from the running observer.
        now = time.time()
        for i, value in enumerate(["ready", "not_ready", "not_ready"]):
            observe(watch.state, sample(now + (i - 2) * 45, n8n=value))
        with patch("marvin.server.watch.quiet", return_value=True):
            self.assertIsNone(watch.pending(now))
        with patch("marvin.server.watch.quiet", return_value=False):
            await watch.deliver(watch.pending(now))
            watch.reset(forget=False)
            watch = devices.watch = Watch(devices)
            watch.reconcile()
            watch.sender = send
            await watch.deliver(watch.pending(now + 61))
        self.assertEqual(len(watch.state["budget"]), 1)
        self.assertEqual(sent[0], sent[1])
        self.assertNotIn("n8n", json.dumps(sent[0]["data"].get("readings")))
        corr = {k: sent[0]["data"][k] for k in ("event_id", "device_id", "reply_token")}
        async def call(name, args, rev=None):
            target = dict(device_id=self.core.device_id, tool_name=name)
            schema = await self.route("get_device_tool_schema", **target)
            self.assertFalse(schema.isError, schema)
            return await self.route("call_device_tool", **target, arguments=args,
                                    expected_revision=rev or schema.structuredContent["catalogue_revision"])
        investigate = "dot_investigate_event"
        self.assertTrue((await call(investigate, dict(correlation=corr), "0" * 64)).isError)
        for args in [dict(correlation=dict(corr, device_id=uuid4().hex)), dict(correlation=corr, checks=["logs"]),
                     dict(correlation=corr, checks=["devices"] * 5)]:
            self.assertTrue((await call(investigate, args)).isError)
        read = await call(investigate, dict(correlation=corr))
        self.assertFalse(read.isError, read)
        self.assertEqual(read.structuredContent["incident"]["target"], "n8n")
        report = dict(initiative=corr, title="n8n", rich_response=dict(version=1, blocks=[dict(type="markdown", text="503")]))
        for _ in range(2):
            reply = await call("marvin_show_message", report)
            self.assertFalse(reply.isError, reply)
        self.assertTrue((await call("marvin_show_message", dict(report, title="other"))).isError)
        restored = Watch(devices)
        self.assertEqual(restored.summary().findings[0].title, "n8n")
        restored.reset(forget=False)
        form("pause")
        self.assertTrue(watch.summary().paused)
        form("withdraw")
        self.assertTrue((await call(investigate, dict(correlation=corr))).isError)
        self.core.set_policy("server_read", "denied")
        self.assertIsNone(watch.share(row))
