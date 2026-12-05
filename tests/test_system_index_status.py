"""The local report and the public MCP result must describe the same observation."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

import httpx
from jsonschema import validate

from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.system.file_index import FileIndex
from marvin.system.file_scope import FileScope
from marvin.system.monitor_tools import register


class IndexStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scope = FileScope(profile)
        self.token = self.scope.select(self.root)
        access = LocalAccess()
        access.module("system", True)
        access.configure({"system_file_metadata"})
        probe = SimpleNamespace(access=access, window=SimpleNamespace(), check=access.require)
        module = SimpleNamespace(files=SimpleNamespace(scope=self.scope), probe=probe,
                                 jobs=SimpleNamespace(profile=profile), state="running")
        module.index = self.index = FileIndex(module)
        self.gateway = Gateway("Index contract", probe=probe, stateless_http=True, json_response=True)
        register(self.gateway, module)
        self.addAsyncCleanup(self.index.stop)

    async def until(self, state):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            data = await asyncio.to_thread(self.index.report, self.token, 24)
            if data["state"] == state:
                return data
            await asyncio.sleep(.04)
        self.fail(f"Missing {state}, last state {data['state']}")

    async def read_tool(self):
        return await self.gateway.call_tool("system_get_file_index", {"scope_id": self.token})

    async def test_same_snapshot_survives_pause_and_revocation(self):
        (self.root / "work").mkdir()
        (self.root / "work" / "report.txt").write_bytes(b"12345")
        self.index.start()
        local = await self.until("ready")
        wire = (await self.read_tool())[1]
        self.assertEqual(wire["data"], local)
        self.assertEqual(wire["meta"]["completeness"], "complete")
        self.assertEqual(local["schema_version"], 2)
        self.assertEqual(local["file_count"], 1)
        self.assertEqual(local["directory_count"], 1)
        self.assertEqual(local["categories"], [{"bytes": 5, "category": "Документы", "count": 1}])
        self.assertEqual(local["folders"], [{"path": "work", "bytes": 5}])
        self.index.command(self.token, "pause")
        paused = await self.until("paused")
        response = (await self.read_tool())[1]
        self.assertEqual(response["data"], paused)
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["updated"], local["updated"])
        self.assertEqual(response["meta"]["completeness"], "partial")
        self.scope.revoke(self.token)
        denied = await self.read_tool()
        self.assertTrue(denied.isError)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")
        self.assertNotIn("report.txt", str(denied))

    async def test_http_catalogue_and_empty_index_shape(self):
        app = self.gateway.streamable_http_app()
        tool = "system_get_file_index"
        published = json.loads((Path(__file__).resolve().parents[1] / "docs/integration/system-tools.json").read_text(encoding="utf-8"))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
            headers={"accept": "application/json, text/event-stream"}
        ) as client:
            async def rpc(method, params):
                response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                response.raise_for_status()
                return response.json()["result"]

            catalogue = (await rpc("tools/list", {}))["tools"]
            schema = next(item for item in catalogue if item["name"] == tool)
            self.assertEqual(schema, published["tools"][tool])
            validate(published["examples"][tool], schema["inputSchema"])
            reply = (await rpc("tools/call", {"name": tool, "arguments": {"scope_id": self.token}}))["structuredContent"]
            validate(reply, schema["outputSchema"])
            self.assertEqual(reply["data"], self.index.report(self.token, 24))
            self.assertIsNone(reply["data"]["file_count"])
            self.assertIsNone(reply["data"]["logical_bytes"])
            self.assertEqual(reply["meta"]["completeness"], "partial")

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                     "requires standard POSIX permission semantics")
    async def test_cached_name_below_newly_unlistable_ancestor(self):
        # Traversal of a known path still succeeds; the denied ancestor's names
        # must disappear from the ranking before the next filesystem pass.
        hidden = self.root / "team"
        nested = hidden / "reports"
        nested.mkdir(parents=True)
        (nested / "quarterly.txt").write_bytes(b"12345")
        (self.root / "public.txt").write_bytes(b"1")
        self.index.start()
        await self.until("ready")
        hidden.chmod(0o111)
        self.addCleanup(hidden.chmod, 0o700)
        exposed = (await self.read_tool())[1]["data"]
        self.assertEqual(exposed["state"], "partial")
        self.assertGreater(exposed["withheld_paths"], 0)
        self.assertEqual([row["path"] for row in exposed["files"]], ["public.txt"])
        self.assertFalse(exposed["folders"])
        self.assertNotIn("quarterly", json.dumps(exposed))


    @unittest.skipUnless(os.name == "nt", "requires Windows DACLs")
    async def test_ranking_reads_recheck_native_directory_access(self):
        import win32security as security
        from marvin.system.index_visibility import redact_unreadable_paths

        nested = self.root / "restricted"
        nested.mkdir()
        (nested / "report.txt").write_bytes(b"private metadata")
        (self.root / "public.txt").write_bytes(b"ok")
        self.index.start()
        previous = await self.until("ready")
        flags = security.DACL_SECURITY_INFORMATION
        original = security.GetFileSecurity(str(nested), flags)
        try:
            security.SetNamedSecurityInfo(str(nested), security.SE_FILE_OBJECT,
                                          flags | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                          None, None, security.ACL(), None)
            redacted = redact_unreadable_paths(self.scope, self.token, previous)
            self.assertEqual(redacted["state"], "partial")
            self.assertGreater(redacted["withheld_paths"], 0)
            self.assertEqual([row["path"] for row in redacted["files"]], ["public.txt"])
            self.assertFalse(redacted["folders"])
        finally:
            security.SetNamedSecurityInfo(str(nested), security.SE_FILE_OBJECT, flags,
                                          None, None, original.GetSecurityDescriptorDacl(), None)


class IndexPanelTests(unittest.TestCase):
    def test_visual_state_and_actions_in_both_profiles(self):
        folder = os.environ.get("MARVIN_95_CAPTURE_DIR")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
        else:
            folder = self.enterContext(tempfile.TemporaryDirectory())
        child = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("index_status_capture.py")), folder],
                               env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                                                 "PYTHONUTF8": "1"},
                               capture_output=True, encoding="utf-8", timeout=45)
        self.assertEqual(child.returncode, 0, child.stderr)
        for warning in ("TypeError:", "ReferenceError:", "Cannot assign", "Binding loop"):
            self.assertNotIn(warning, child.stderr)
