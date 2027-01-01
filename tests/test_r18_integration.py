"""Real profile, local IPC and HTTP catalogue across build and lifecycle changes."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path

import httpx
from PySide6.QtCore import QCoreApplication

from marvin.core import ipc
from marvin.core.config import Settings, load, save
from marvin.core.storage import Store, SCHEMAS


class IntegratedProfile(unittest.TestCase):
    def setUp(self):
        self.qt = QCoreApplication.instance() or QCoreApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "profile"
        self.profile.mkdir()
        self.source = Path(__file__).resolve().parents[1] / "src"

    @contextmanager
    def running(self, source=None):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = os.environ | {"PYTHONPATH": str(source or self.source),
                            "ELITE_JOURNAL_DIR": str(self.root / "journals"),
                            "MARVIN_CODEX_EXECUTABLE": str(self.root / "unavailable.exe")}
        with (self.root / "runtime-output.log").open("ab") as log:
            child = subprocess.Popen([sys.executable, "-m", "marvin", "--headless", "--profile",
                                      str(self.profile), "--port", str(port)], cwd=self.root,
                                     env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 90
                last_error = None
                while time.monotonic() < deadline:
                    self.assertIsNone(child.poll(), "Runtime exited during startup")
                    try:
                        status = ipc.request(self.profile, "status")
                    except PermissionError as exc:
                        # Windows may temporarily deny the first open during endpoint publication.
                        if exc.filename != str(self.profile / "instance.json"):
                            raise
                        last_error = exc
                    except (FileNotFoundError, ConnectionError) as exc:
                        last_error = exc
                    else:
                        break
                    time.sleep(.05)
                else:
                    self.fail(f"Runtime did not publish its endpoint ({last_error}): " + (self.root / "runtime-output.log").read_text(errors="replace")[-2500:])
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                    def tools(with_schemas=False):
                        reply = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                                            json={"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}})
                        items = reply.json()["result"]["tools"]
                        names = [tool["name"] for tool in items]
                        self.assertEqual(len(names), len(set(names)))
                        return {tool["name"]: tool for tool in items} if with_schemas else set(names)
                    yield status, tools
            finally:
                if child.poll() is None:
                    try:
                        if (self.profile / "instance.json").exists():
                            ipc.request(self.profile, "shutdown")
                        child.wait(timeout=15)
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.wait()
            self.assertEqual(child.returncode, 0)

    def test_all_subsystems_and_independent_restart(self):
        represented = {"edgpt":"edgpt_get_source_health", "codex":"codex_get_availability",
                       "dot":"dot_get_events", "system":"system_prepare_probe_markers",
                       "desktop":"desktop_get_screenshot", "steam":"steam_status","gaming":"gaming_list_games"}
        with self.running() as (status, tools):
            self.assertEqual({m["name"] for m in status["modules"]}, represented.keys())
            self.assertNotIn("steam_status", tools())
            for name in ("dot", "codex", "steam", "gaming"):
                ipc.request(self.profile, "module", name=name, running=True)
            self.assertTrue(set(represented.values()) <= tools())
            catalogue = tools(with_schemas=True)
            steam = {"steam_status", "steam_list_library", "steam_get_game", "steam_list_wishlist",
                     "steam_get_price_history", "steam_list_sessions", "steam_get_activity_stats", "steam_list_news"}
            self.assertEqual({name for name in catalogue if name.startswith("steam_")}, steam)
            gaming = {"gaming_list_games", "gaming_get_source_status", "gaming_get_overview",
                      "gaming_list_views", "gaming_query_view", "gaming_request_refresh"}
            self.assertEqual({name for name in catalogue if name.startswith("gaming_")}, gaming)
            live = {"marvin_gaming_" + suffix for suffix in ("list_sources", "query_state", "query_history", "request_refresh",
                    "list_actions", "prepare_action", "get_action", "x4_deliveries", "x4_create_delivery", "x4_manage_delivery")}
            self.assertEqual({name for name in catalogue if name.startswith("marvin_gaming_")}, live)
            gaming |= live
            self.assertIn("codex_analyze_screenshot", catalogue)
            initiative = {"dot_request_file_analysis","dot_get_discovery_scope","dot_begin_research","dot_complete_research","dot_investigate_event","dot_propose_probe_operation","dot_get_delegation_availability",
                          "dot_delegate_event","dot_get_delegation","dot_cancel_delegation",
                          "dot_get_latest_briefing","dot_update_briefing_for_event"}
            self.assertTrue(initiative <= catalogue.keys())
            diagnostics = {"system_collect_snapshot", "system_get_snapshot",
                           "system_list_snapshots", "system_get_observations", "system_get_current_load", "system_get_process_history", "system_get_file_index", "system_request_file_index_analysis"}
            from jsonschema import validate
            published = json.loads((self.source.parent / "docs/integration/system-tools.json").read_text(encoding="utf8"))
            self.assertEqual(diagnostics, set(published["tools"]))
            lifecycle = json.loads((self.source.parent / "docs/integration/lifecycle-tools.json").read_text(encoding="utf8"))
            commands = json.loads((self.source.parent / "docs/integration/command-tools.json").read_text(encoding="utf8"))
            for name, schema in commands["tools"].items():
                self.assertEqual(catalogue[name], schema)
                validate(commands["examples"][name], schema["inputSchema"])
            command = catalogue["system_prepare_command"]["inputSchema"]
            validate(commands["session_followup"], command)
            self.assertNotIn("use_session", commands["session_followup"])
            self.assertNotIn("use_session", command["required"])
            self.assertIn("automatically", catalogue["system_prepare_command"]["description"])
            for name, schema in lifecycle["tools"].items():
                self.assertEqual(catalogue[name], schema)
                validate(lifecycle["examples"][name], schema["inputSchema"])
            for name in diagnostics:
                self.assertEqual(catalogue[name], published["tools"][name])
                validate(published["examples"][name], catalogue[name]["inputSchema"])
            self.assertTrue(diagnostics <= catalogue.keys())
            files = json.loads((self.source.parent / "docs/integration/file-tools.json").read_text(encoding="utf8"))
            for name, schema in files["tools"].items():
                self.assertEqual(catalogue[name], schema)
            for name, example in files["examples"].items():
                validate(example, catalogue[name]["inputSchema"])
            edgpt_contract = json.loads((self.source.parent / "docs/integration/edgpt-r23-tools.json").read_text(encoding="utf8"))
            for name, metadata in edgpt_contract["tools"].items():
                schema = metadata.copy()
                if "outputSchemaRef" in schema:
                    schema["outputSchema"] = edgpt_contract["outputSchemas"][schema.pop("outputSchemaRef")]
                self.assertEqual(catalogue[name], schema, name)
                validate(edgpt_contract["examples"][name], schema["inputSchema"])
            self.assertEqual(len(catalogue.keys() - gaming - steam - initiative - diagnostics - commands["tools"].keys() - lifecycle["tools"].keys() - edgpt_contract["tools"].keys() - files["examples"].keys()), 41)
            transition = ipc.request(self.profile, "module", name="codex", running=False, wait=False)
            self.assertEqual(transition["state"], "stopping")
            self.assertNotIn("codex_analyze_screenshot", tools())
            ipc.request(self.profile, "module", name="codex", running=True)
            baseline_dir = self.source.parent / "docs/audit/mcp-2026-12-03/schemas"
            for source in ("main", "pr40", "pr41", "pr42"):
                prior = json.loads((baseline_dir / f"{source}.json").read_text(encoding="utf8"))
                for name, previous in prior.items():
                    with self.subTest(baseline=source, tool=name):
                        self.assertIn(name, catalogue)
                        old = previous["inputSchema"]
                        current = catalogue[name]["inputSchema"]
                        self.assertLessEqual(set(old.get("properties", {})), set(current.get("properties", {})))
                        self.assertLessEqual(set(current.get("required", [])), set(old.get("required", [])))
            for name in ("dot", "codex", "edgpt", "steam", "gaming"):
                ipc.request(self.profile, "module", name=name, running=False)
                names = tools()
                self.assertNotIn(represented[name], names)
                self.assertTrue({v for k,v in represented.items() if k != name} <= names)
                ipc.request(self.profile, "module", name=name, running=True)
            ipc.request(self.profile, "module", name="dot", running=False)
        with self.running() as (status, tools):
            states = {m["name"]:m["state"] for m in status["modules"]}
            self.assertEqual(states["dot"], "stopped")
            self.assertEqual(states["codex"], "running")
            self.assertNotIn(represented["dot"], tools())

    def test_build_without_optional_packages_opens_mixed_profile(self):
        reduced = self.root / "reduced"
        shutil.copytree(self.source / "marvin", reduced / "marvin",
                        ignore=shutil.ignore_patterns("codex","dot","edgpt","steam","gaming","__pycache__"))
        policy = self.profile / "access-policy.json"
        policy.write_text('{"allowed":["read","dot_read","codex","edgpt_read"]}')
        with self.running(reduced) as (status, tools):
            self.assertEqual({m["name"] for m in status["modules"]}, {"system","desktop"})
            self.assertIn("desktop_get_screenshot", tools())
            self.assertFalse(any(n.startswith(("codex_", "edgpt_", "dot_", "steam_", "gaming_")) for n in tools()))
        inactive = json.loads((self.profile / "access-policy.modules.json").read_text())["inactive"]
        self.assertEqual(set(inactive), {"dot_read","codex","edgpt_read"})
        self.assertFalse((self.profile / "edgpt.sqlite").exists())
        self.assertFalse((self.profile / "steam.sqlite").exists())
        with self.running():
            self.assertEqual(json.loads(policy.read_text())["allowed"], ["read"])

    def test_broken_provider_cannot_disable_core_or_sibling_services(self):
        reduced = self.root / "damaged"
        shutil.copytree(self.source / "marvin", reduced / "marvin",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (reduced / "marvin/codex/module.py").write_text("raise ImportError('missing component')")
        with self.running(reduced) as (_, tools):
            result = ipc.request(self.profile, "module", name="codex", running=True)
            self.assertEqual(result["state"], "degraded")
            self.assertNotIn("codex_get_availability", tools())
            ipc.request(self.profile, "module", name="dot", running=True)
            self.assertTrue({"dot_get_events", "desktop_get_screenshot",
                             "edgpt_get_source_health"} <= tools())
            task = ipc.request(self.profile, "job_start", kind="verify_storage", key="a" * 32)
            ipc.request(self.profile, "job_cancel", id=task["task_id"])

    def test_historical_application_id_backup_restore_and_wrong_store(self):
        with closing(Store(self.profile, "codex")) as store:
            store.run(lambda db: db.execute("INSERT INTO preferences VALUES ('model','kept')"))
            store.run(lambda db: db.execute("pragma application_id=0x4D5604"))
        legacy = self.profile / "codex.sqlite"
        wrong = self.profile / "dot.sqlite"
        shutil.copyfile(legacy, wrong)
        before = wrong.read_bytes()
        with self.assertRaises(ValueError):
            Store(self.profile, "dot")
        self.assertEqual(wrong.read_bytes(), before)
        with closing(Store(self.profile, "codex")) as store:
            backup = self.profile / "backups/before-v1/codex.sqlite"
            self.assertTrue(backup.exists())
            store.restore(backup)
            self.assertEqual(store.db.execute("SELECT value FROM preferences").fetchone()[0], "kept")
            self.assertEqual(store.db.execute("pragma application_id").fetchone()[0], SCHEMAS["codex"][0])
            store.run(lambda db: db.execute("pragma user_version=255"))
        before = legacy.read_bytes()
        with self.assertRaises(ValueError):
            Store(self.profile, "codex")
        self.assertEqual(legacy.read_bytes(), before)

    def test_settings_keep_unknown_fields_and_reject_downgrade(self):
        path = self.profile / "settings.json"
        path.write_text('{"version":1,"added":42,"route":{"extra_flag":true}}')
        save(self.profile, Settings())
        self.assertEqual(json.loads(path.read_text())["added"], 42)
        self.assertTrue(json.loads(path.read_text())["route"]["extra_flag"])
        self.assertTrue((self.profile / "settings.previous.json").exists())
        path.write_text('{"version":2,"added":43}')
        with self.assertRaises(ValueError):
            load(self.profile)
        with self.assertRaises(ValueError):
            save(self.profile, Settings())
        self.assertEqual(path.read_text(), '{"version":2,"added":43}')


class SystemMonitorLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_panel_and_gateway_share_live_counters_across_system_restart(self):
        import asyncio
        from types import SimpleNamespace
        from marvin.core.jobs import Jobs
        from marvin.core.modules import EventBus, Registry
        from marvin.mcp.access import LocalAccess
        from marvin.mcp.gateway import Gateway
        from marvin.runtime import Management

        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stores = {name: self.enterContext(closing(Store(profile, name))) for name in ("core", "system", "edgpt")}
        access = LocalAccess(profile)
        # Stand in for a live local panel. Use real IPC commands, dispatcher,
        # Gateway, stores and sampling worker without a second UI process.
        window = SimpleNamespace(panel_token="f" * 64, is_alive=lambda: True)
        probe = SimpleNamespace(access=access, check=access.require, window=window)
        registry = Registry(stores, EventBus(), access, Jobs(stores, profile), probe)
        gateway = Gateway("monitor-lifecycle", probe=probe)
        registry.register_tools(gateway)
        owner = SimpleNamespace(registry=registry, windows=window)
        await registry.change("system", True)
        self.addAsyncCleanup(registry.change, "system", False)
        dashboard = ipc.MonitorRead(op="system_monitor", panel_token=window.panel_token)
        for category in ("disks", "temperatures", "gpu", "services", "applications"):
            await Management.dispatch(owner, ipc.MonitorSetting(op="system_monitor_setting",
                                      panel_token=window.panel_token, category=category, enabled=False))

        async def sample():
            access.set_grant("system_inventory", True)
            async with asyncio.timeout(15):
                while True:
                    panel = await Management.dispatch(owner, dashboard)
                    response = (await gateway.call_tool("system_get_current_load", {}))[1]
                    data = response["data"]
                    if data["measuredAt"] and data["measuredAt"] == panel.get("measuredAt"):
                        break
                    await asyncio.sleep(.05)
            for key in ("cpu", "ram", "ramTotal"):
                self.assertIsNotNone(data[key])
                self.assertEqual(data[key], panel[key])
            self.assertNotIn("disks", panel)
            self.assertIn("diskRead:disabled", response["meta"]["limitations"])
            return data["measuredAt"]

        before = await sample()
        await registry.change("system", False)
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            await Management.dispatch(owner, dashboard)
        await registry.change("system", True)
        self.assertTrue((await gateway.call_tool("system_get_current_load", {})).isError)
        self.assertGreater(await sample(), before)
