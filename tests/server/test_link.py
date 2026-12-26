"""Authenticated ASGI transport against the installed headless Core."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.link import PATH, STATUS, Frame, proof, revision
from marvin.core.metadata import LINK_HOST, Request, public_key
from marvin.server.link import listener
from marvin.server.pairing import add
from marvin.server.runtime import open_core
from marvin.server.transport import local_server


class Devices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = self.enterContext(open_core(path / "state"))
        self.core.set_policy("server_read", "session")
        server, _ = await self.enterAsyncContext(local_server(self.core, 0))
        self.app = server.config.app
        self.rows, self.peers = [], []
        host = public_key(Ed25519PrivateKey.generate().public_key())
        for version in [2, 2, 1]:
            key = Ed25519PrivateKey.generate()
            req = Request(version=version, device_id=str(uuid4()), label="Desktop", key=public_key(key.public_key()))
            self.rows, invite = add(self.rows, req, self.core.device_id, host, 22)
            self.peers.append((invite, key, str(uuid4())))
        port = await self.enterAsyncContext(listener(self.app, port=0, clients=lambda: self.rows))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False))

    def post(self, i, action="open", session=None, sequence=0, signer=None, *, metadata=False, **fields):
        invite, key, instance = self.peers[i]
        token = invite.token if metadata else invite.link_token
        if signer is not None:
            key = self.peers[signer][1]
        body = Frame(server=invite.device_id, device=invite.client.device_id, instance=instance, session=session,
                     sequence=sequence, action=action, **fields).model_dump_json().encode()
        digest = sha256(token.encode()).hexdigest()
        return self.http.post(PATH, content=body, headers={"Host": LINK_HOST, "X-Marvin-Proof": key.sign(body).hex(),
                                                         "X-Marvin-Link": proof(digest, body)})

    async def test_old_scope_key_swap_cross_session_replay_and_revoke(self):
        for i in [0, 2]:
            self.assertEqual((await self.post(i, metadata=True)).status_code, 403)
        self.assertEqual((await self.post(0, signer=1)).status_code, 403)
        a, b = [(await self.post(i)).json()["session"] for i in [0, 1]]
        self.assertEqual((await self.post(1, "close", a, 1)).status_code, 409)
        self.assertEqual((await self.post(0, "rename", a, 1, label="PC")).status_code, 200)
        self.assertEqual((await self.post(0, "revoke", a, 1)).status_code, 409)
        self.assertEqual((await self.post(0, "revoke", a, 2)).status_code, 200)
        self.assertEqual((await self.post(0)).status_code, 403)
        self.assertEqual(len(self.app.gateway.devices.roster()), 1)
        self.assertEqual((await self.post(1, "close", b, 1)).status_code, 200)

    async def test_only_status_in_probe_and_exact_reply(self):
        session = (await self.post(0)).json()["session"]
        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        check = await self.post(0, "check", session, 1, tools=tools, revision=revision(tools, session))
        call = check.json()["call"]
        self.assertEqual(call["name"], STATUS)
        self.assertEqual(call["device_id"], self.rows[0].device_id)
        self.assertFalse(any(row["online"] for row in self.app.gateway.devices.roster()))
        self.assertEqual((await self.post(0, "reply", session, 2, result={"ok": True})).status_code, 400)
        self.rows.pop(0)
        self.assertEqual((await self.post(0, "reply", session, 3,
                                          result={"request_id": call["request_id"], "ok": True})).status_code, 403)

    async def route(self, method, **args):
        return await self.app.gateway.call_tool("marvin_" + method, args)

    async def attach(self, index, tools):
        device = self.rows[index].device_id
        response = await self.post(index)
        session = response.json()["session"]
        rev = revision(tools, session)
        call = (await self.post(index, "check", session, 1, tools=tools, revision=rev)).json()["call"]
        checked = await self.post(index, "reply", session, 2, result={"request_id": call["request_id"], "ok": True})
        self.assertTrue(checked.json()["verified"])
        return dict(device_id=device, tool_name=STATUS, expected_revision=rev, arguments={}), session

    async def test_live_tasks_signed_profile_change_and_disconnect(self):
        import asyncio
        import time
        from marvin.server import household

        devices = self.app.gateway.devices
        store = devices.store
        credentials = {row.device_id: row.digest for row in self.rows}
        store.run(household.change, 0, credentials, "create", "", "One")
        profile, = store.run(household.read).profiles
        pc, reader = [row.device_id for row in self.rows[:2]]
        store.run(household.change, 1, credentials, "assign", pc, profile)
        store.run(household.change, 2, credentials, "assign", reader, profile)
        tools = [dict(name=name, read=True, grant="read", schema={}, description="Read")
                 for name in (STATUS, "marvin_list_tasks")]
        args, session = await self.attach(0, tools)
        query, second = await self.attach(1, tools[:1])
        task = dict(kind="backup", state="running", done=2, total=3, updated=time.time())

        async def send(sequence, generation):
            return (await self.post(0, "poll", session, sequence, revision=args["expected_revision"],
                                    task_source=True, measurement_generation=generation,
                                    task_lines=[task])).raise_for_status().json()

        async def read(sequence):
            reply = await self.post(1, "poll", second, sequence, revision=query["expected_revision"], task_reader=True)
            return next(row for row in reply.raise_for_status().json()["devices"] if row["device_id"] == pc)

        source, result = await asyncio.gather(send(3, 3), read(3))
        self.assertTrue(source["tasks_requested"])
        self.assertEqual(result["task_lines"], [task])
        self.assertNotIn("task_lines", str(devices.roster()))
        roster = await self.route("list_devices")
        self.assertFalse(roster.isError)
        self.assertNotIn("task_lines", str(roster.structuredContent))
        # Reassignment during a pending poll must take effect before delivery.
        pending = asyncio.create_task(read(4))
        await asyncio.wait_for(devices.sessions[reader].poll_open.wait(), 2)
        store.run(household.change, 3, credentials, "assign", reader, "shared")
        self.assertNotIn("task_lines", await pending)
        store.run(household.change, 4, credentials, "assign", reader, profile)
        _, result = await asyncio.gather(send(4, 3), read(5))
        self.assertEqual(result["task_status"], "waiting")
        self.assertNotIn("task_lines", result)
        _, result = await asyncio.gather(send(5, 5), read(6))
        self.assertEqual(result["task_lines"], [task])
        (await self.post(0, "close", session, 6)).raise_for_status()
        result = await read(7)
        self.assertFalse(result["online"])
        self.assertNotIn("task_lines", result)

    async def test_signed_measurement_and_separate_profile_history(self):
        import time
        from marvin.server import household
        from marvin.server.addressed import METHODS
        from jsonschema import Draft202012Validator

        await self.app.status()
        store = self.app.gateway.devices.store
        credentials = {row.device_id: row.digest for row in self.rows}
        store.run(household.change, 0, credentials, "create", "", "One")
        profile, = store.run(household.read).profiles
        device = self.rows[0].device_id
        store.run(household.change, 1, credentials, "assign", device, profile)
        tools = [dict(name=name, read=True, grant="read", schema={}, description="Read")
                 for name in (STATUS, "system_get_current_load")]
        args, session = await self.attach(0, tools)
        moment = time.time()
        response = await self.post(0, "poll", session, 3, revision=args["expected_revision"],
                                   measurement_generation=2, measurement=dict(observed=moment, cpu=31.5),
                                   result={"file_transfer": 1})
        data = response.raise_for_status().json()
        self.assertTrue(data["devices"][0]["files"])
        self.assertEqual(data["metrics"][device]["latest"]["cpu"], 31.5)
        self.assertNotIn("metrics", data["devices"][0])
        target = dict(device_id=device, profile_id=profile)
        for method in ("get_device_status", "get_device_history"):
            fields = {} if method.endswith("status") else dict(start=moment-60, end=moment+60)
            model, _ = METHODS["marvin_" + method]
            example = dict(target, **fields)
            Draft202012Validator(model.model_json_schema()).validate(example)
            model.model_validate(example)
            denied = await self.route(method, device_id=device, **fields)
            self.assertEqual(denied.structuredContent["code"], "permission_denied")
            result = await self.route(method, **example)
            self.assertFalse(result.isError, result)
            reply = result.structuredContent
            if fields:
                self.assertEqual([s["cpu"] for s in reply["samples"]], [31.5])
            else:
                self.assertNotIn("samples", reply)
                self.assertNotIn("trend", reply)
                self.assertTrue(reply["fresh"])
        self.assertTrue((await self.route("get_device_status", **target, start=moment)).isError)
        await self.post(0, "close", session, 4)
        offline = await self.route("get_device_status", **target)
        self.assertEqual(offline.structuredContent["reason"], "offline")
        self.assertEqual(offline.structuredContent["latest"]["observed"], moment)
        store.run(household.change, 2, credentials, "assign", device, "shared")
        empty = await self.route("get_device_history", device_id=device, start=moment-60, end=moment+60)
        self.assertEqual(empty.structuredContent["samples"], [])

    async def test_stable_discovery_and_correct_device_image(self):
        import asyncio
        from marvin.server.shell import admin_session
        from marvin.server.addressed import METHODS
        from mcp.types import CallToolResult, ImageContent

        await self.app.status()
        gateway = self.app.gateway
        before = await gateway.list_tools()
        self.assertTrue(set(METHODS) <= {t.name for t in before})
        token = admin_session.set("admin")
        try:
            self.assertFalse(set(METHODS) & {t.name for t in await gateway.list_tools()})
            self.assertTrue((await self.route("list_devices")).isError)
        finally:
            admin_session.reset(token)
        self.assertTrue((await self.route("list_device_tools")).isError)
        local = self.core.device_id
        page = (await self.route("list_device_tools", device_id=local)).structuredContent
        self.assertIn("marvin_server_get_info", page["tools"])
        missing = await self.route("call_device_tool", device_id=local, tool_name="marvin_server_run_command",
                                   expected_revision=page["catalogue_revision"], arguments={})
        self.assertTrue(missing.isError)
        info = await self.route("call_device_tool", device_id=local, tool_name="marvin_server_get_info",
                                expected_revision=page["catalogue_revision"], arguments={})
        self.assertEqual(info.structuredContent["device_id"], local)
        self.assertFalse(info.isError, info)
        tools = [dict(name=STATUS, read=True, grant="read", schema={"type": "object"}, description="Status")]
        a, b = [await self.attach(i, tools) for i in [0, 1]]
        self.assertNotEqual(a[0]["expected_revision"], b[0]["expected_revision"])
        async with asyncio.TaskGroup() as group:
            polls = [group.create_task(self.post(i, "poll", session, 3, revision=args["expected_revision"]))
                     for i, (args, session) in enumerate([a, b])]
            async with asyncio.timeout(2):
                while not all(s.receiver for s in gateway.devices.sessions.values()):
                    await asyncio.sleep(.01)
            self.assertEqual(before, await gateway.list_tools())
            self.assertEqual(len((await self.route("list_devices")).structuredContent["devices"]), 3)
            wrong = dict(a[0], device_id=b[0]["device_id"])
            self.assertEqual((await self.route("call_device_tool", **wrong)).structuredContent["code"], "stale_revision")
            for i, (args, session) in enumerate([a, b]):
                schema = await self.route("get_device_tool_schema", tool_name=STATUS, device_id=args["device_id"])
                self.assertEqual(schema.structuredContent["effect"], "read")
                task = group.create_task(self.route("call_device_tool", **args))
                call = (await polls[i]).json()["call"]
                self.assertEqual(call["device_id"], args["device_id"])
                reply = CallToolResult(content=[ImageContent(type="image", mimeType="image/png", data="AA==")],
                                       isError=bool(i))
                result = dict(request_id=call["request_id"], reply=reply.model_dump(mode="json", by_alias=True, exclude_none=True))
                self.assertEqual((await self.post(i, "reply", session, 4, result=result)).status_code, 200)
                response = await task
                self.assertEqual(response.isError, bool(i))
                self.assertEqual(response.structuredContent["device_id"], args["device_id"])
                self.assertEqual(response.content[-1], reply.content[0])

    async def test_server_only_before_first_desktop_pairing(self):
        from marvin.server.pairing import devices

        missing = Path(self.enterContext(tempfile.TemporaryDirectory())) / "marvin-desktops.json"
        self.app.gateway.devices.clients = lambda: devices(missing)
        response = await self.route("list_devices")
        self.assertFalse(response.isError, response.structuredContent)
        rows = response.structuredContent["devices"]
        self.assertEqual([row["device_id"] for row in rows], [self.core.device_id])
        missing.write_text("invalid")
        self.assertTrue((await self.route("list_devices")).isError)

    async def test_between_polls_waits_only_for_same_session_and_revision(self):
        import asyncio

        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        args, session = await self.attach(0, tools)
        rev = args["expected_revision"]
        # The idle poll has returned. Desktop is still connected, between HTTP requests.
        self.assertNotIn("call", (await self.post(0, "poll", session, 3, revision=rev)).json())
        task = asyncio.create_task(self.route("call_device_tool", **args))
        await asyncio.sleep(.08)
        self.assertFalse(task.done())
        call = (await self.post(0, "poll", session, 4, revision=rev)).json()["call"]
        reply = dict(request_id=call["request_id"], reply={"isError": False, "content": []})
        self.assertEqual((await self.post(0, "reply", session, 5, result=reply)).status_code, 200)
        self.assertFalse((await task).isError)
        task = asyncio.create_task(self.route("call_device_tool", **args))
        await asyncio.sleep(.08)
        tools[0]["description"] = "New"
        updated = await self.post(0, "poll", session, 6, revision=revision(tools, session), tools=tools)
        self.assertNotIn("call", updated.json())
        self.assertEqual((await task).structuredContent["code"], "stale_revision")
        task = asyncio.create_task(self.route("call_device_tool", **dict(args, expected_revision=revision(tools, session))))
        await asyncio.sleep(.08)
        await self.post(0, "close", session, 7)
        await self.post(0)
        self.assertEqual((await task).structuredContent["code"], "source_unavailable")

    async def test_disconnect_after_delivery_needs_review_and_never_resends(self):
        import asyncio

        args, session = await self.attach(0, [dict(name=STATUS, read=True, grant="read", schema={}, description="Read"),
                                               dict(name="change", read=False, grant="write", schema={}, description="Change")])
        args["tool_name"] = "change"
        poll = asyncio.create_task(self.post(0, "poll", session, 3, revision=args["expected_revision"]))
        async with asyncio.timeout(2):
            while not self.app.gateway.devices.sessions[args["device_id"]].receiver:
                await asyncio.sleep(.01)
        task = asyncio.create_task(self.route("call_device_tool", **args))
        self.assertEqual((await poll).json()["call"]["name"], "change")
        await self.post(0, "close", session, 4)
        self.assertEqual((await task).structuredContent["code"], "needs_review")
        denied = await self.route("call_device_tool", **args)
        self.assertEqual(denied.structuredContent["code"], "source_unavailable")
        self.assertEqual(denied.structuredContent["device_id"], args["device_id"])

    async def test_authenticated_mcp_events_route_all_three_channels(self):
        async with self.app.app.router.lifespan_context(self.app.app):
            await self.events_contract()

    async def events_contract(self):
        import asyncio
        from marvin.core.event_schema import EVENTS

        client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://" + self.app.host,
            headers={"Accept": "application/json, text/event-stream", "X-Marvin-Origin": self.app.key}))

        async def rpc(method, **params):
            response = await client.post("/mcp", json=dict(jsonrpc="2.0", id=1, method=method, params=params))
            self.assertEqual(response.status_code, 200)
            return response.json()

        hello = await rpc("initialize", protocolVersion="2025-11-25", capabilities={},
                          clientInfo=dict(name="lab", version="1"))
        self.assertIn("events", hello["result"]["capabilities"])
        instructions = hello["result"]["instructions"]
        for name in ("HTTP 429", "marvin_list_devices", "marvin_list_device_tools",
                     "marvin_get_device_tool_schema", "marvin_call_device_tool"):
            self.assertIn(name, instructions)
        tools = (await rpc("tools/list"))["result"]["tools"]
        discovery = next(t for t in tools if t["name"] == "marvin_list_devices")
        self.assertIn("HTTP 429", discovery["description"])
        listing = (await rpc("events/list"))["result"]["events"]
        self.assertEqual(set(EVENTS), {event["name"] for event in listing})
        self.assertTrue(all(event["inputSchema"]["required"] == ["device_id"] for event in listing))
        first = next(iter(EVENTS))
        self.assertIn("error", await rpc("events/subscribe", name=first))
        args, session = await self.attach(0, [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")])
        live = self.app.gateway.devices.sessions[args["device_id"]]
        seq = 3
        for event in EVENTS:
            for method in ["events/subscribe", "events/unsubscribe"]:
                poll = asyncio.create_task(self.post(0, "poll", session, seq, revision=args["expected_revision"],
                                                     events=list(EVENTS)))
                async with asyncio.timeout(2):
                    while not live.receiver:
                        await asyncio.sleep(.01)
                wrong = await rpc(method, name=event, arguments=dict(device_id=self.rows[1].device_id))
                self.assertEqual(wrong["error"]["message"], "source_unavailable")
                pending = asyncio.create_task(rpc(method, name=event, arguments=dict(device_id=args["device_id"])))
                call = (await poll).json()["call"]
                self.assertEqual(call["event_method"], method)
                self.assertEqual(call["params"], dict(name=event, arguments={}))
                self.assertEqual(call["device_id"], args["device_id"])
                response = await self.post(0, "reply", session, seq+1, result=dict(request_id=call["request_id"], receipt={}))
                self.assertEqual(response.status_code, 200)
                self.assertEqual((await pending)["result"], {})
                seq += 2
