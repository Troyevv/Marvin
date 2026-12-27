"""One subscribed Beelink, no desktop processes and two identically named owners."""
import asyncio
import base64
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from uuid import uuid4

from jsonschema import Draft202012Validator

from marvin.core.event_schema import BRIEFING, BRIEFING_EVENT
from marvin.core.link import Measurement, DesktopDot
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.server import briefing_tools as tools, editions, household, measurements
from marvin.server.descriptor import CATALOG
from marvin.server.watch import Watch


def uid():
    return str(uuid4())


def card(name):
    return dict(category=name, title="Status", text="Details", provenance="Test",
                severity="info", availability="available")


class Family(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(path, "core", schemas=CATALOG.schemas)))
        self.store.run(measurements.initialize)
        self.access = LocalAccess(catalog=CATALOG)
        self.access.set_policy("server_read", "always")
        registry = NS(core=self.store, access=self.access, check=self.access.require)
        self.a, self.b, self.c = uid(), uid(), uid()
        self.rows = [NS(device_id=uid(), kind=k, digest=str(i)*64)
                     for i, k in enumerate(("phone", "tablet", "phone", "tv", "windows"))]
        self.family = household.Household(profiles={self.a:"Same", self.b:"Same", self.c:"Third"},
            assignments={r.device_id: household.Assignment(credential=r.digest, owner=p)
                for r, p in zip(self.rows, (self.a, self.a, self.b, "shared", self.a))})
        self.store.run(lambda db: db.execute("INSERT INTO local_preferences VALUES ('server.household',?)",
                                            (self.family.model_dump_json(),)))
        sessions = {r.device_id: NS(row=r,tools={"android_get_system_load":dict(read=True)}) for r in self.rows[:4]}
        self.devices = NS(server=uid(), store=self.store, app=NS(core=NS(registry=registry)), clients=lambda:self.rows,
            sessions=sessions, roster=lambda family:[dict(device_id=r.device_id, kind=r.kind, label=r.kind,
            online=r.device_id in sessions) for r in self.rows])
        self.watch = self.devices.watch = Watch(self.devices)
        self.watch.configure(dict(resources=True, units=[], n8n=False, devices={}, share={}, zone="UTC"))
        self.watch.state["facts"] = dict(observed=time.time(), cpu=1, readings=[
            dict(target=self.rows[2].device_id, state="online"), dict(target="docker", state="active")])
        for r in self.rows[:4]:
            self.store.run(measurements.save, r.device_id, measurements.binding(self.family, r),
                           Measurement(observed=time.time(), battery=81))
        self.channel = ch = self.watch.briefings
        self.sent = []
        self.code = 200

        def send(sub, body, event_id, check):
            check()
            if "challenge" in body:
                return 200, json.dumps(body).encode()
            self.sent.append(body)
            return self.code, b""

        ch.sender = send
        ch.configure(self.a, "09:00")
        self.params = dict(name=BRIEFING, arguments={}, ttlMs=None, delivery=dict(mode="webhook",
            url="https://example.org/family", secret="whsec_"+base64.b64encode(b"a"*32).decode()))
        pending = asyncio.create_task(ch.rpc("events/subscribe", self.params))
        async with asyncio.timeout(3):
            while not ch.pending_url and not pending.done():
                await asyncio.sleep(.01)
        if not pending.done():
            ch.approve(ch.pending_url, ch.indefinite_token)
        await pending
        self.assertNotEqual(ch.file.path, self.watch.file.path)
        self.addCleanup(ch.reset, forget=False)

    def event(self):
        return {k:v for k,v in self.sent[-1]["data"].items() if k in tools.Receipt.model_fields}

    def read(self, index, known=None):
        row = self.rows[index]
        profile = self.family.group(row)["profile_id"]
        return self.store.run(editions.deliver, self.family, row, self.rows, known, self.channel.policy(profile))

    async def test_manual_single_edition_while_windows_offline(self):
        ch = self.channel
        ch.request(self.a, device=self.rows[0].device_id, nonce=uid())
        ch.request(self.a, device=self.rows[1].device_id, nonce=uid())
        await ch.tick()
        await ch.tick()
        self.assertEqual(len(self.sent), 1)
        event = self.sent[0]["data"]
        Draft202012Validator(tools.definition(BRIEFING_EVENT)["payloadSchema"]).validate(event)
        self.assertNotIn("profile_id", BRIEFING_EVENT["payloadSchema"]["properties"])
        self.assertEqual(event["profile_name"], "Same")
        corr = self.event()
        for key, value in (("profile_id", self.b), ("reply_token","1"*64), ("request_id","2"*32)):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                ch.handle(tools.Read(correlation={**corr, key:value}))
        reply = tools.Publish(correlation=corr, cards=[card("devices"), card("server")])
        with self.assertRaisesRegex(ValueError, "stale_target"):
            ch.handle(reply)
        info = ch.handle(tools.Read(correlation=corr))["context"]
        self.assertEqual(info["allowed"], ["devices","server"])
        self.assertEqual(len(info["devices"]), 2)
        for row in self.rows[2:]:
            self.assertNotIn(row.device_id, json.dumps(info))
        for name in ("steam", "system", "devices"):
            with self.assertRaisesRegex(ValueError, "invalid_argument"):
                ch.handle(tools.Publish(correlation=corr, cards=[*reply.cards, card(name)]))
        result = ch.handle(reply)
        self.assertEqual(ch.handle(reply), result)
        self.assertEqual(self.read(0), self.read(1))
        self.assertEqual(self.read(0)["edition"]["briefing_id"],result["briefing_id"])
        self.assertNotIn("edition", self.read(1, self.read(0)["revision"]))
        for index in (2,3):
            self.assertIsNone(self.read(index)["revision"])
        self.watch.pause(True)
        self.assertIsNone(self.read(0)["revision"])
        self.watch.pause(False)
        ch.configure(self.a,None)
        self.assertIsNone(self.read(0)["revision"])

    async def test_retry_restart_and_profile_transfer(self):
        ch = self.channel
        self.code = 503
        ch.request(self.a)
        await ch.tick()
        task = ch.profiles[self.a]["task"]
        task["due"] -= 70
        self.watch.save()
        ch.reset(forget=False)
        self.watch = self.devices.watch = Watch(self.devices)
        ch2 = self.watch.briefings
        ch2.sender = ch.sender
        self.code = 200
        await ch2.tick()
        self.assertEqual(self.sent[0], self.sent[1])
        corr = self.event()
        ch2.handle(tools.Read(correlation=corr))
        self.store.run(household.change, 0, {r.device_id:r.digest for r in self.rows},
                       "assign", self.rows[0].device_id, self.b)
        with self.assertRaisesRegex(ValueError,"stale_target"):
            ch2.handle(tools.Publish(correlation=corr, cards=[card("devices"), card("server")]))
        ch2.reset()

    async def test_scheduling_manual_mode_and_three_profiles(self):
        ch = self.channel
        for profile in (self.b,self.c):
            ch.configure(profile,"09:00")
        ch.profiles[self.c]["manual"] = True
        from marvin.server.briefings import local
        now = local(time.time()).replace(hour=8, minute=59, second=59).timestamp()
        with patch("time.time",return_value=now):
            await ch.tick()
            self.assertFalse(self.sent)
        with patch("time.time",return_value=now+1):
            for _ in range(4):
                await ch.tick()
            self.assertEqual([e["data"]["profile_id"] for e in self.sent],[self.a,self.b])
            ch.request(self.c)
            await ch.tick()
            self.assertEqual(self.event()["profile_id"], self.c)
        ch.reset()
        self.assertTrue(all(i["task"]["state"] == "cancelled" for i in ch.profiles.values()))

    async def test_personal_reports_not_in_general_server_summary(self):
        from marvin.server import personal_findings as private, watch_tools
        from marvin.core.receiver import Subscription
        watch = self.watch
        row = self.rows[0]
        self.channel.profiles[self.a]["research"] = True
        watch.sub = Subscription("test","https://example.org/hook",b"x"*32,watch.permission_generation(),None)
        for live in self.devices.sessions.values():
            live.active, live.fresh = True, lambda:True
        now = time.time()
        def add(at, n):
            self.store.run(measurements.discard,row.device_id)
            self.store.run(measurements.save,row.device_id,measurements.binding(self.family,row),
                           Measurement(observed=at, battery=n,charging=False))
            private.observe(watch,time.time())

        add(now-65, 12)
        add(now-65, 12)
        self.assertEqual(next(private.events(watch))["phase"], "observing")
        add(now-5, 11)
        with patch("marvin.server.watch.quiet",return_value=False):
            event = watch.pending(now)
            self.assertIsNone(watch.pending(now))
        corr = dict(device_id=watch.device, event_id=event["id"],reply_token=watch.token(event["id"]))
        facts = watch_tools.handle(watch,"dot_investigate_event",dict(correlation=corr))
        self.assertEqual(facts["profile_id"],self.a)
        self.assertEqual(facts["readings"]["battery"],11)
        args = dict(initiative=corr,title="Low charge",
                    rich_response=dict(version=1,blocks=[dict(type="markdown",text="Charge the phone")]))
        receipt = watch_tools.handle(watch,"marvin_show_message",args)
        self.assertEqual(receipt,watch_tools.handle(watch,"marvin_show_message",args))
        self.assertFalse(watch.summary().findings)
        at = receipt["received"]
        self.assertEqual(len(private.feed(watch,self.family,self.a,at,True)),1)
        self.assertEqual(private.feed(watch,self.family,self.a,at,True),private.feed(watch,self.family,self.a,at,False))
        self.assertFalse(private.feed(watch,self.family,self.b,at,True))
        self.assertFalse(private.feed(watch,self.family,self.a,at+private.WEEK,True))
        private.expire(watch,at+private.WEEK)
        self.assertFalse(self.channel.profiles[self.a]["reports"])
        private.forget(watch,row.device_id)
        self.assertFalse(private.feed(watch,self.family,self.a,at,True))

    async def test_catalogue_and_pc_scope(self):
        for name, item in tools.catalogue().items():
            schema = item["schema"]
            sample = schema["examples"][0]
            Draft202012Validator(schema).validate(sample)
            tools.TOOLS[name][0].model_validate(sample)
        pc = self.rows[-1]
        self.devices.sessions[pc.device_id] = NS(row=pc, tools={"dot_get_context":dict(read=True)},
            desktop_dot=DesktopDot(profile_id=self.a, generation=0, categories=["steam","system","server"], frequency="daily"))
        self.channel.request(self.a)
        await self.channel.tick()
        info = self.channel.handle(tools.Read(correlation=self.event()))["context"]
        self.assertEqual(set(info["allowed"]), {"devices","server","system","steam"})
        self.devices.sessions.clear()
        with self.assertRaisesRegex(ValueError,"stale_target"):
            self.channel.handle(tools.Publish(correlation=self.event(), cards=[card("steam"),card("server"),card("devices")]))
