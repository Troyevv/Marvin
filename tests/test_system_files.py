"""Every effect uses disposable, explicitly selected test files."""
import asyncio
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marvin.core.jobs import Jobs
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.system.file_operations import Change
from marvin.system.file_service import Files
from marvin.system.file_scope import open_file


class FileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack=self.enterContext(ExitStack())
        self.root=Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        profile=Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stores={n:Store(profile,n) for n in ("core","system")}
        for store in self.stores.values(): stack.callback(store.close)
        access=self.access=LocalAccess()
        self.grants={"operations","system_file_changes","system_file_read","system_file_metadata","jobs"}
        access.configure(self.grants)
        self.window=SimpleNamespace(call=lambda *a: True)
        jobs=Jobs(self.stores,profile)
        module=SimpleNamespace(store=self.stores["system"],jobs=jobs,state="running",
                               probe=SimpleNamespace(check=access.require,access=access,window=self.window))
        self.files=Files(module)
        self.ops=jobs.operations=Operations(self.stores["core"],self.stores["system"],lambda e:access.require("operations",e))
        self.ops.register_provider("file_changes",self.files.operations)
        self.files.scope.select(str(self.root))

    def plan(self,*changes,key="test",**kw):
        return self.files.operations.prepare(self.ops,key,list(changes),self.access.require("operations"),**kw)

    def run_plan(self,op):
        self.ops.decide(op.plan.operation_id,op.digest,True)
        op=self.ops.get(op.plan.operation_id)
        self.ops.execute(op.task_id)
        return self.ops.get(op.plan.operation_id)

    def test_create_copy_move_restore_and_retry(self):
        created=self.plan(Change(method="create_text",path="a.txt",text="данные"))
        self.assertFalse((self.root/"a.txt").exists())
        self.assertEqual(self.run_plan(created).state,"succeeded")
        self.assertEqual(self.plan(Change(method="create_text",path="a.txt",text="данные")).plan,created.plan)
        for method,dest in (("copy","b.txt"),("move","c.txt")):
            op=self.plan(Change(method=method,path="a.txt",destination=dest),key=method)
            self.assertEqual(self.run_plan(op).state,"succeeded")
            undo=self.ops.rollback(op.plan.operation_id,method+"-undo",self.access.require("operations"))
            self.assertEqual(self.run_plan(undo).state,"succeeded")
            self.assertFalse((self.root/dest).exists())
        self.assertEqual((self.root/"a.txt").read_text(encoding="utf8"),"данные")

    def test_partial_stale_no_replay_and_updated_rollback(self):
        a,b=self.root/"a.txt",self.root/"b.txt"
        a.write_text("before"); b.write_text("old")
        op=self.plan(Change(method="delete",path="b.txt"),Change(method="replace_text",path="a.txt",text="after"))
        b.write_text("changed since approval")
        done=self.run_plan(op)
        self.assertEqual(done.steps,["skipped","applied"])
        self.assertEqual(done.state,"partially_succeeded")
        self.ops.execute(done.task_id)
        self.assertEqual(b.read_text(),"changed since approval")
        a.write_text("subsequent change")
        with self.assertRaisesRegex(ValueError,"stale_target"):
            self.ops.rollback(op.plan.operation_id,"rollback",self.access.require("operations"))

    def test_recovery_after_effect_and_revocation(self):
        a=self.root/"a.txt"; a.write_text("some")
        op=self.plan(Change(method="delete",path="a.txt"))
        self.ops.decide(op.plan.operation_id,op.digest,True)
        def interrupt(*args):
            a.unlink()
            raise KeyboardInterrupt
        with patch.object(self.files.operations,"apply",side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        self.ops.recover()
        self.assertEqual(self.ops.get(op.plan.operation_id).state,"needs_review")
        a.write_text("new")
        self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        self.assertEqual(a.read_text(),"new")
        denied=self.plan(Change(method="delete",path="a.txt"),key="denied")
        self.ops.decide(denied.plan.operation_id,denied.digest,False)
        self.assertEqual(self.ops.get(denied.plan.operation_id).state,"cancelled")

    async def test_range_consent_each_transfer_substitution_and_denial(self):
        path=self.root/"text.txt";path.write_bytes(b"abcdef")
        calls=[]
        self.window.call=lambda *args: calls.append(args) or True
        for _ in range(2):
            data=await self.files.read("text.txt",2,3)
            self.assertEqual(base64.b64decode(data["data"]),b"cde")
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0][-1]["file"],str(path))
        self.window.call=lambda *a: False
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            await self.files.read("text.txt",0,3)
        def swap(*args):
            path.rename(self.root/"saved.txt");path.write_text("replacement")
            return True
        self.window.call=swap
        with self.assertRaisesRegex(ValueError,"stale_target"):
            await self.files.read("text.txt",0,3)
        self.window.call=lambda *a:self.access.configure(set()) or True
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            await self.files.read("text.txt",0,3)

    async def test_scan_cleanup_and_exclusions(self):
        old=self.root/"old.tmp"; old.write_bytes(b"temp")
        os.utime(old,(time.time()-9*86400,)*2)
        (self.root/"notes.txt").write_bytes(b"private"*100)
        with patch("marvin.system.file_scope.tempfile.gettempdir",return_value=str(self.root)):
            identifier=await self.files.submit(".","scan")
            req=json.loads(self.files.jobs.core.run(lambda db:db.execute("SELECT params FROM jobs WHERE id=?",(identifier,)).fetchone())[0])
            await self.files.execute_scan(identifier,req,lambda _:asyncio.sleep(0))
            page=self.files.find(identifier,"",0,False,0,20)
            self.assertEqual(page["summary"]["logical_bytes"],704)
            self.assertEqual([x["path"] for x in page["items"] if x["provider"]],["old.tmp"])
            plan=self.plan(Change(method="delete",path="old.tmp"),scan=identifier)
            self.assertFalse(plan.plan.reversible)
            self.assertEqual(self.run_plan(plan).state,"succeeded")
            self.assertTrue((self.root/"notes.txt").is_file())
            with self.assertRaises(ValueError):
                self.plan(Change(method="delete",path="notes.txt"),scan=identifier,key="bad")

    def test_boundary_and_hardlinks(self):
        for name in ("../outside.txt","/absolute.txt","C:evil","test:stream","CON","trailing."):
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.plan(Change(method="create_text",path=name,text="x"))
        p=self.root/"original.txt";p.write_text("keep")
        os.link(p,self.root/"hard.txt")
        with self.assertRaises(ValueError):
            self.plan(Change(method="delete",path="hard.txt"))
        if os.name!="nt":
            (self.root/"link").symlink_to(self.root,target_is_directory=True)
            with self.assertRaises(ValueError):
                self.plan(Change(method="create_text",path="link/new.txt",text="x"))

    @unittest.skipUnless(os.name=="nt","requires Windows shell and sharing semantics")
    def test_real_recycle_scoped_empty_and_locked_target(self):
        a=self.root/"r32-test.txt"; a.write_text("fixture")
        with open_file(a,write=True):
            op=self.plan(Change(method="delete",path=a.name),key="lock")
            self.assertEqual(self.run_plan(op).steps,["skipped"])
        op=self.plan(Change(method="recycle",path=a.name),key="recycle")
        self.assertEqual(self.run_plan(op).state,"succeeded")
        self.assertFalse(a.exists())
        empty=self.plan(key="empty",empty=True)
        self.assertEqual([s.path for s in empty.plan.steps],[a.name])
        self.assertEqual(self.run_plan(empty).state,"succeeded")
