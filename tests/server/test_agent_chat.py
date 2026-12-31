"""Native portal bridge boundary. No installed portal or live queue required."""
import asyncio
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from marvin.core.link import AgentRequest
from marvin.server import agent_chat as chat, enrollment, household, phone_inbox


def uid():
    return str(uuid4())


class PhoneChat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.row = enrollment.Paired.model_construct(device_id=uid(), digest="a"*64, kind="phone")
        self.assignment = dict(profile_id=uid(), assignment="initial")
        self.store = SimpleNamespace(run=lambda fn, *args: {
            household.read: object(), phone_inbox.scope: self.assignment}[fn])
        self.scope = chat.identity(self.store, self.row)["assignment"]
        self.thread = uid()

    def test_arguments(self):
        plan = dict(action="approve", id=uid(), request=uid(), scope=self.scope, thread=self.thread, ticket="a"*64)
        AgentRequest(**plan)
        for name in ("ticket", "request", "scope", "thread", "id"):
            with self.assertRaises(ValueError):
                AgentRequest(**{k: v for k, v in plan.items() if k != name})
        for inject in (dict(text="change"), dict(known="a"*64), dict(owner=True),
                       dict(profile=uid()), dict(device=uid()), dict(action="sync")):
            with self.assertRaises(ValueError):
                AgentRequest(**(plan | inject))
        for bad in (" ", "😀"*3001):
            with self.assertRaises(ValueError):
                AgentRequest(action="send", scope=self.scope, thread=uid(), text=bad, model="auto", request=uid())

    async def test_reassign_and_refuse(self):
        query = AgentRequest(action="send", request=uid(), scope=self.scope, thread=self.thread,
                             text="Hello", model="auto")
        with patch.object(chat, "exchange") as bridge:
            for kind in ("tablet", "windows", "tv"):
                self.assertIsNone(await chat.poll(self.store, self.row.model_copy(update={"kind": kind}), query))
            self.assignment = None
            self.assertIsNone(await chat.poll(self.store, self.row, query))
            self.assignment = dict(profile_id=uid(), assignment="123.25")
            self.assertEqual((await chat.poll(self.store, self.row, query))["error"], "stale")
            bridge.assert_not_awaited()
            scope = chat.identity(self.store, self.row)
            self.assertEqual(scope["since"], 123250)

            async def change(packet):
                self.assignment["assignment"] = "125"
                return dict(version=1, owner=False, notices=[])

            bridge.side_effect = change
            self.assertIsNone(await chat.poll(self.store, self.row, AgentRequest(action="sync")))
            bridge.side_effect = TimeoutError
            query.scope = chat.identity(self.store, self.row)["assignment"]
            self.assertEqual((await chat.poll(self.store, self.row, query))["error"], "unknown")
            self.assertEqual(bridge.await_count, 2)

    def test_view_revision_and_plan(self):
        item = dict(id=uid(), thread=self.thread, question="Hi", answer="Hello", status="waiting",
                    created=100, at=200, phase="Waiting", model="auto", steps=[], can_cancel=False,
                    approval=dict(title="Operation", detail="one", expires=45000, ticket="b"*64),
                    rich_response=dict(version=1, blocks=[dict(type="divider")]))
        response = dict(version=1, owner=True, thread=self.thread, notices=[], jobs=[item])
        read = AgentRequest(action="read", thread=self.thread, scope=self.scope)
        first = chat.clean(response, read, self.scope)
        self.assertIn("rich_response", first["jobs"][0])
        read.known = first["known"]
        self.assertTrue(chat.clean(response, read, self.scope)["unchanged"])
        item["rich_response"] = dict(version=1, blocks=[dict(type="script")])
        fallback = chat.clean(response, read, self.scope)["jobs"][0]
        self.assertNotIn("rich_response", fallback)
        self.assertEqual(fallback["answer"], "Hello")
        for invalid in (dict(thread=uid()), dict(owner=False), dict(token="private")):
            with self.assertRaises(ValueError):
                chat.clean(response | invalid, read, self.scope)

    @unittest.skipUnless(hasattr(asyncio, "start_unix_server"), "Unix only")
    async def test_socket(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "chat.sock"
        self.enterContext(patch.object(chat, "SOCKET", path))
        got = []
        async def answer(reader, writer):
            got.append(json.loads(await reader.readline()))
            writer.write(b'{"version":1,"owner":false,"notices":[]}\n')
            await writer.drain()
            writer.close()
        await self.enterAsyncContext(await asyncio.start_unix_server(answer, path))
        path.chmod(0o660)
        query = AgentRequest(action="sync")
        self.assertFalse((await chat.poll(self.store, self.row, query))["owner"])
        self.assertEqual(got[0]["assignment"], self.scope)
        path.chmod(0o666)
        self.assertEqual((await chat.poll(self.store, self.row, query))["error"], "unavailable")
        self.assertEqual(len(got), 1)

    def test_lan_presence(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(chat, "MEMBERS", root))
        profile = self.assignment["profile_id"]
        chat.mark_presence(SimpleNamespace(), self.row, profile, "192.168.1.10")
        tag = sha256((self.row.device_id + "/" + profile).encode()).hexdigest()
        self.assertEqual(next(root.iterdir()).read_text(), "192.168.1.10 " + tag)
