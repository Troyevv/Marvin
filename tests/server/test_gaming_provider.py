"""Non-root installed Server, real owner socket and authenticated loopback Gateway."""

import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest

import httpx

from marvin.server.operator import exchange


class GamingProvider(unittest.TestCase):
    def test_journal_restart_and_revoke(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = root / "profile"
        operator = root / "operator.sock"
        journal = root / "game.jsonl"
        batch = dict(version=1, producer="peer", stream="main", game="example", campaign="world",
                     branch="one", session="run", stream_epoch=1, revision=1, through=1,
                     snapshot=True, complete=True, records=[dict(version=1, subject="stock", position=1,
                     occurred_ms=None, kind="measurement", value=7, unit="count")])
        journal.write_text(json.dumps(batch)+"\n")
        for attempt in range(2):
            with subprocess.Popen([sys.executable, "-I", "-m", "marvin.server", "--profile", profile, "--gaming"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=root, env={"PATH":os.defpath}) as child:
                try:
                    self.assertTrue(select.select([child.stdout],[],[],10)[0])
                    line = child.stdout.readline()
                    if not line:
                        self.fail(child.communicate(timeout=5)[1])
                    device = json.loads(line)
                    if not attempt:
                        for grant in ("server_gaming","server_operations"):
                            exchange(operator, "policy.grant", dict(grant=grant, scope="always"))
                        sid = exchange(operator, "gaming.connect", dict(adapter="journal", producer="peer",
                            game_id="example",folder=str(journal)))["source_id"]
                        exchange(operator,"gaming.permit",dict(source_id=sid,right="external",enabled=True))
                    with httpx.Client(trust_env=False, headers={"Accept":"application/json, text/event-stream",
                        "X-Marvin-Origin":(profile/"mcp-route.key").read_text()}) as client:
                        def call():
                            response = client.post(f"http://127.0.0.1:{device['port']}/mcp",json=dict(jsonrpc="2.0",
                                id=1,method="tools/call",params=dict(name="marvin_server_gaming_query_state",
                                arguments=dict(source_id=sid))))
                            return response.json()["result"]
                        deadline = time.monotonic()+5
                        while True:
                            result = call()
                            self.assertFalse(result.get("isError"),result)
                            data = result["structuredContent"]["data"]
                            if data["items"] or time.monotonic() > deadline:
                                break
                            time.sleep(.05)
                        self.assertEqual(data["origin"]["device_id"],device["device_id"])
                        self.assertEqual([r["value"] for r in data["items"]],[7])
                        if attempt:
                            self.assertEqual(data["origin"]["view_revision"],revision)
                            exchange(operator,"gaming.disconnect",dict(source_id=sid))
                            self.assertTrue(call()["isError"])
                        revision = data["origin"]["view_revision"]
                finally:
                    child.terminate()
                    child.wait(timeout=8)


class OwnerAction(unittest.IsolatedAsyncioTestCase):
    async def test_pause_only_from_host(self):
        import asyncio
        import hmac
        from unittest.mock import patch

        from marvin.server.gaming import Gaming
        from marvin.server.operator import dispatch
        from marvin.server.runtime import open_core
        from marvin.server.shell import admin_session

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = "x"*32
        self.enterContext(patch.dict(os.environ, MARVIN_GAMING_second=key))
        effects = []
        identity = dict(version=1, producer="second", stream="main", game="other", stream_epoch=4, session="turn")

        def respond(request):
            route = request.url.path.split("/")[-1]
            data = json.loads(request.content)
            def sign(direction, raw):
                prefix = f"{direction}\n{route}\n{data['nonce']}\n".encode()
                return hmac.digest(key.encode(), prefix+raw, "sha256").hex()
            self.assertEqual(sign("request",request.content),request.headers["X-Gaming-Signature"])
            if route == "hello":
                answer = dict(**identity, first=1,last=1,game_version="1",producer_version="1",
                              facts_version=1,actions=["pause"])
            elif route in ("snapshot","changes"):
                records = [dict(version=1,position=1,subject="turn",kind="measurement",value=4,
                                occurred_ms=None,unit="count")] if route == "snapshot" else []
                answer = dict(**identity,campaign="world",branch="alternate",revision=7,through=1,
                              snapshot=bool(records),complete=True,records=records)
            else:
                if route == "action":
                    self.assertEqual((data["branch"],data["revision"]), ("alternate",7))
                    effects.append(data["effect"])
                answer = dict(operation_id=data["operation_id"],digest=data["digest"],status="applied",revision=8)
            raw = json.dumps(answer).encode()
            return httpx.Response(200,headers={"X-Gaming-Signature":sign("response",raw)},stream=httpx.ByteStream(raw))

        client = httpx.AsyncClient
        self.enterContext(patch.object(httpx,"AsyncClient",lambda **kw: client(transport=httpx.MockTransport(respond),**kw)))
        with open_core(root / "server") as core:
            async with core.registry.provider(Gaming(core)) as gaming:
                await core.jobs.start()
                try:
                    for grant in ("server_gaming","server_operations"):
                        core.set_policy(grant,"session")
                    sid = gaming.manage("connect",dict(adapter="producer",game_id="other",
                        producer="second",folder="https://example.invalid"))["source_id"]
                    for right in ("pause","external"):
                        gaming.manage("permit",dict(source_id=sid,right=right,enabled=True))
                    await asyncio.to_thread(gaming.publish)
                    async with asyncio.timeout(5):
                        while gaming.connections.health.get(sid) != "ready":
                            await asyncio.sleep(.05)
                    gateway = core.registry.gateway
                    async def call(name, **args):
                        reply = await gateway.call_tool("marvin_server_gaming_"+name,dict(source_id=sid,**args))
                        self.assertFalse(reply.isError, reply.content)
                        return reply.structuredContent["data"]
                    invalid = await gateway.call_tool("marvin_server_gaming_query_history",
                                                       dict(source_id=sid,cursor="missing"))
                    self.assertTrue(invalid.isError)
                    self.assertEqual(invalid.structuredContent["code"],"cursor_expired")
                    token = admin_session.set("admin")
                    try:
                        denied = await gateway.call_tool("marvin_server_gaming_list_actions",dict(source_id=sid))
                        self.assertTrue(denied.isError)
                    finally:
                        admin_session.reset(token)
                    offer = (await call("list_actions"))["origin"]
                    self.assertEqual(offer["actions"],["pause"])
                    step = dict(effect="pause",subject="turn",value=1)
                    plan = await call("prepare_action",**step,view_revision=offer["view_revision"],idempotency_key="stop")
                    oid = plan["operation_id"]
                    decision = dict(command="gaming.approve",args=dict(id=oid,digest=plan["digest"]))
                    with self.assertRaisesRegex(ValueError,"permission_denied"):
                        dispatch(None,os.geteuid()+1,decision,core)
                    self.assertEqual(effects,[])
                    await asyncio.to_thread(dispatch,None,os.geteuid(),decision,core)
                    async with asyncio.timeout(5):
                        while core.operations.get(oid).state in ("approved","running"):
                            await asyncio.sleep(.05)
                    result = await call("get_action",operation_id=oid)
                    self.assertEqual(result["state"],"succeeded",result)
                    self.assertEqual(result["receipt"]["revision"],8)
                    self.assertEqual(effects,[step])
                finally:
                    await core.jobs.stop()
