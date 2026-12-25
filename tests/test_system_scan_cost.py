"""Real ordinary-token RAM analysis through Core Jobs and the shared service.

The native early gate owns larger paired fixtures. This bounded integration
checks full coverage, consumer reuse and absence of file-record persistence.
"""

import asyncio
from collections import deque
from contextlib import ExitStack
import json
import os
from pathlib import Path
import statistics
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psutil


class ReuseTrace:
    """Bounded test-only observations; never add a status/check/poll call."""

    LIMIT = 32

    def __init__(self, analysis, enter):
        from marvin.system.snapshot_visibility import SnapshotVisibility

        self.analysis, self.enter = analysis, enter
        self.lock = threading.RLock()
        self.events, self.last, self.polls, self.guards = deque(maxlen=self.LIMIT), {}, {}, {}
        self.natives = {}
        self.count, self.phase = 0, "initial"
        factory = analysis.guard_factory or SnapshotVisibility

        def guard_factory(*args, **kwargs):
            guard = factory(*args, **kwargs)
            label = f"guard{len(self.guards) + 1}"
            self.guards[id(guard)] = label
            for name in ("security", "attributes", "data", "names"):
                watch = getattr(guard, name)
                if watch is not None:
                    source = label + "." + name
                    self.observe(watch, "poll", source,
                                 lambda value, source=source, names=name == "names": self.poll(source, value, names))
            self.observe(guard, "check", label + ".check",
                         lambda value: self.record(label + ".check", dict(value), transition=True))
            return guard

        enter(patch.object(analysis, "guard_factory", guard_factory))
        original_native_factory = analysis.native_factory

        def native_factory(*args, **kwargs):
            native = original_native_factory(*args, **kwargs)
            label = f"native{len(self.natives) + 1}"
            self.natives[id(native)] = label
            self.observe(native, "status", label + ".status",
                         lambda value: self.record(label + ".status",
                                                   {key: value[key] for key in ("state", "error", "revision", "entries")},
                                                   transition=True))
            return native

        enter(patch.object(analysis, "native_factory", native_factory))
        original_find = analysis._find

        def find(request):
            result = original_find(request)
            access = analysis.module.probe.access
            with access.lock:
                metadata_epoch = access.changed_at["system_file_metadata"].value
            candidates = [dict(snapshot_id=s.identifier, selection=s.selection, epoch=s.epoch,
                               guard=self.guards.get(id(s.guard)), native=self.natives.get(id(s.native)),
                               native_observed=self.last.get(self.natives.get(id(s.native), "") + ".status"),
                               native_error=self.last.get(self.natives.get(id(s.native), "") + ".status.error"),
                               guard_observed=self.last.get(self.guards.get(id(s.guard), "") + ".check"),
                               completed=s.completed is not None)
                          for s in analysis.snapshots.values()]
            self.record("find", dict(request={key: request[key] for key in
                                              ("selection", "epoch", "admission", "local", "force", "origin")},
                                     metadata_epoch=metadata_epoch, candidates=candidates,
                                     selected=result.identifier if result else None))
            return result

        enter(patch.object(analysis, "_find", find))

    def observe(self, owner, method, source, note):
        original = getattr(owner, method)

        def observed(*args, **kwargs):
            try:
                value = original(*args, **kwargs)
            except Exception as exc:
                with self.lock:
                    self.last.pop(source, None)
                self.record(source + ".error", dict(kind=type(exc).__name__, errno=getattr(exc, "errno", None),
                                                    winerror=getattr(exc, "winerror", None)), transition=True)
                raise
            with self.lock:
                self.last.pop(source + ".error", None)
            note(value)
            return value

        self.enter(patch.object(owner, method, observed))

    def record(self, source, value, *, transition=False):
        with self.lock:
            if transition and self.last.get(source) == value:
                return
            self.last[source] = value
            self.count += 1
            self.events.append(dict(sequence=self.count, phase=self.phase, source=source, value=value))

    def poll(self, source, value, names):
        with self.lock:
            counts = self.polls.setdefault(source, dict(calls=0, positive_calls=0, notices=0))
            counts["calls"] += 1
            if value:
                counts["positive_calls"] += 1
                counts["notices"] += len(value) if names else 0
                if counts["positive_calls"] == 1:
                    self.record(source, dict(positive=True, notice_count=len(value) if names else None))

    def evidence(self, original, scoped):
        def report(value):
            result = {key: value.get(key) for key in
                      ("request_id", "snapshot_id", "state", "fresh", "visibility", "reason", "revision", "coverage")}
            result["mode"] = (value.get("progress") or {}).get("mode")
            return result

        with self.analysis.lock:
            retained = list(self.analysis.snapshots)
            attached = {key: self.analysis.requests.get(value["request_id"])
                        for key, value in (("original", original), ("scoped", scoped))}
        with self.lock:
            return dict(original=report(original), scoped=report(scoped), retained_snapshot_ids=retained,
                        original_present=original["snapshot_id"] in retained, attached=attached,
                        trace=list(self.events), omitted_events=max(0, self.count - self.LIMIT),
                        last_find=self.last.get("find"),
                        observed_polls={key: dict(value) for key, value in self.polls.items()})


class ReuseDiagnostics(unittest.TestCase):
    def fixture(self):
        guard = SimpleNamespace(**{name: SimpleNamespace(poll=Mock(return_value=False))
                                   for name in ("security", "attributes", "data", "names")})
        guard.check = Mock(return_value=dict(fresh=True, visibility="verified", reason=None, change_generation=0))
        native = SimpleNamespace(status=Mock(return_value=dict(state="completed", error=0, revision=3, entries=10)))
        access = SimpleNamespace(lock=threading.RLock(), changed_at={"system_file_metadata": SimpleNamespace(value=7)})
        analysis = SimpleNamespace(lock=threading.RLock(), guard_factory=Mock(return_value=guard), native_factory=Mock(return_value=native),
                                   _find=Mock(return_value=None),
                                   module=SimpleNamespace(probe=SimpleNamespace(access=access)), snapshots={}, requests={})
        return analysis, guard

    def test_records_existing_calls_without_polling_or_disclosing_names(self):
        analysis, guard = self.fixture()
        factory, check, names, security = analysis.guard_factory, guard.check, guard.names.poll, guard.security.poll
        native_factory = analysis.native_factory
        native, status = native_factory.return_value, native_factory.return_value.status
        names.return_value = [(1, "do-not-log-this-name")]
        snapshot = SimpleNamespace(identifier="snapshot", selection="scope", epoch=7, guard=guard, native=native, completed=1)
        analysis.snapshots["snapshot"] = snapshot
        analysis.requests["request"] = "snapshot"
        analysis._find.return_value = snapshot
        request = dict(selection="scope", epoch=7, admission="immediate", local=True, force=False, origin="mcp")
        with ExitStack() as stack:
            trace = ReuseTrace(analysis, stack.enter_context)
            self.assertIs(analysis.guard_factory(), guard)
            self.assertIs(analysis.native_factory(), native)
            self.assertIs(native.status(), status.return_value)
            self.assertIs(native.status(), status.return_value)
            self.assertIs(guard.check(), check.return_value)
            self.assertIs(guard.check(), check.return_value)
            self.assertIs(guard.names.poll(), names.return_value)
            self.assertIs(analysis._find(request), snapshot)
            report = dict(request_id="request", snapshot_id="snapshot")
            evidence = trace.evidence(report, report)
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(native_factory.call_count, 1)
            self.assertEqual(status.call_count, 2)
            self.assertEqual(check.call_count, 2)
            self.assertEqual(names.call_count, 1)
            security.assert_not_called()
            self.assertEqual(evidence["observed_polls"]["guard1.names"], dict(calls=1, positive_calls=1, notices=1))
            self.assertEqual([event["source"] for event in evidence["trace"]],
                             ["native1.status", "guard1.check", "guard1.names", "find"])
            self.assertEqual(evidence["trace"][-1]["value"]["selected"], "snapshot")
            self.assertTrue(evidence["original_present"])
            self.assertNotIn("do-not-log-this-name", json.dumps(evidence))

    def test_find_status_failures_are_observed_without_extra_reads(self):
        from marvin.system.file_analytics import FileAnalytics

        analysis, guard = self.fixture()
        native, status = analysis.native_factory.return_value, analysis.native_factory.return_value.status
        analysis.module.probe.access.generation = Mock(return_value=7)
        analysis._find = FileAnalytics._find.__get__(analysis)
        analysis._idle_expired = FileAnalytics._idle_expired.__get__(analysis)
        analysis.IDLE_SECONDS = FileAnalytics.IDLE_SECONDS
        snapshot = SimpleNamespace(identifier="snapshot", selection="scope", epoch=7, directory=".",
                                   guard=guard, native=native, completed=1, accessed=time.monotonic())
        analysis.snapshots["snapshot"] = snapshot
        request = dict(directory="g1", selection="scope", epoch=7, admission="immediate", local=True, force=False, origin="mcp")
        status.side_effect = [OSError(5, "do-not-log-this-path"),
                              dict(state="failed", error=5, revision=3, entries=10),
                              dict(state="completed", error=0, revision=3, entries=10)]
        check = guard.check
        with ExitStack() as stack:
            trace = ReuseTrace(analysis, stack.enter_context)
            analysis.guard_factory()
            analysis.native_factory()
            self.assertIsNone(analysis._find(request))
            self.assertIsNone(analysis._find(request))
            self.assertIs(analysis._find(request), snapshot)
            self.assertEqual(status.call_count, 3)
            self.assertEqual(check.call_count, 2)
            events = list(trace.events)
            self.assertEqual([event["value"]["state"] for event in events if event["source"] == "native1.status"],
                             ["failed", "completed"])
            self.assertEqual(events[0]["source"], "native1.status.error")
            self.assertEqual(events[0]["value"]["errno"], 5)
            findings = [event["value"] for event in events if event["source"] == "find"]
            self.assertEqual(findings[0]["candidates"][0]["native_error"]["errno"], 5)
            self.assertEqual(findings[1]["candidates"][0]["native_observed"]["state"], "failed")
            self.assertIsNone(findings[2]["candidates"][0]["native_error"])
            self.assertNotIn("do-not-log-this-path", json.dumps(events))

    def test_trace_is_bounded_and_preserves_original_exceptions(self):
        analysis, guard = self.fixture()
        failure = OSError(5, "do-not-log-this-path")
        check = guard.check
        with ExitStack() as stack:
            trace = ReuseTrace(analysis, stack.enter_context)
            analysis.guard_factory()
            for number in range(100):
                check.return_value = dict(fresh=False, visibility="partial", reason=None, change_generation=number)
                guard.check()
            check.side_effect = failure
            with self.assertRaises(OSError) as caught:
                guard.check()
            self.assertIs(caught.exception, failure)
            self.assertEqual(check.call_count, 101)
            evidence = trace.evidence(dict(request_id="request", snapshot_id="snapshot"),
                                      dict(request_id="related", snapshot_id="other"))
            self.assertEqual(len(evidence["trace"]), trace.LIMIT)
            self.assertEqual(evidence["omitted_events"], 101 - trace.LIMIT)
            self.assertNotIn("do-not-log-this-path", json.dumps(evidence))


class ProbePauseBoundary(unittest.TestCase):
    def test_running_to_paused_between_observations_is_acknowledged(self):
        import native_snapshot_windows as probe

        scan, evidence = Mock(), {}
        scan.status.side_effect = [{"state": "running"}, {"state": "paused"}]
        with patch.object(probe.time, "perf_counter", return_value=.1), patch.object(probe.time, "sleep"):
            probe.wait_running_visibility_pause(scan, 0, evidence)
        self.assertEqual(scan.status.call_count, 2)
        self.assertEqual(evidence["pause_last_status"], {"state": "paused"})

    def test_terminal_states_still_fail_and_preserve_the_last_observation(self):
        import native_snapshot_windows as probe

        for state in ("completed", "cancelled", "failed", "resource_limit"):
            with self.subTest(state=state):
                scan, evidence = Mock(), {}
                scan.status.return_value = {"state": state}
                with patch.object(probe.time, "perf_counter", return_value=.1), self.assertRaises(AssertionError):
                    probe.wait_running_visibility_pause(scan, 0, evidence)
                self.assertEqual(evidence["pause_last_status"], {"state": state})

    def test_original_three_second_deadline_still_fails_while_running(self):
        import native_snapshot_windows as probe

        scan, evidence = Mock(), {}
        scan.status.return_value = {"state": "running"}
        with patch.object(probe.time, "perf_counter", return_value=3), self.assertRaises(AssertionError):
            probe.wait_running_visibility_pause(scan, 0, evidence)
        self.assertEqual(evidence["pause_last_status"], {"state": "running"})


def counters():
    process = psutil.Process()
    with process.oneshot():
        cpu, memory, io = process.cpu_times(), process.memory_info(), process.io_counters()
    return dict(cpu_seconds=cpu.user + cpu.system, rss_bytes=memory.rss,
                private_bytes=getattr(memory, "private", memory.vms),
                process_read_bytes=io.read_bytes, process_write_bytes=io.write_bytes)


class ServiceFixture:
    def __init__(self, root, profile):
        from marvin.core.jobs import Jobs
        from marvin.core.storage import Store
        from marvin.mcp.access import LocalAccess
        from marvin.system.file_service import Files
        from marvin.system.native_directory_scan import require_ordinary_token

        if os.getenv("MARVIN_QA_ELEVATED") == "1":
            import ctypes
            if not ctypes.windll.shell32.IsUserAnAdmin():
                raise AssertionError("Expected an elevated Windows runner")
            require_ordinary_token(local_snapshot=True)
            try:
                require_ordinary_token()
            except PermissionError:
                pass
            else:
                raise AssertionError("Legacy and remote scans must remain ordinary")
        else:
            require_ordinary_token()
        self.stores = {name: Store(profile, name) for name in ("core", "system")}
        self.access = LocalAccess()
        self.access.configure({"jobs", "system_file_metadata", "system_file_analysis"})
        self.jobs = Jobs(self.stores, profile)
        module = SimpleNamespace(store=self.stores["system"], jobs=self.jobs, state="running",
                                 probe=SimpleNamespace(check=self.access.require, access=self.access))
        self.files = module.files = Files(module)
        self.token = self.files.scope.select(root)
        self.tasks = []

    async def start(self, directory=".", key="measurement", force=False):
        identifier = await self.files.submit(directory, key, self.token, local=True, force=force)
        claimed = self.stores["core"].run(self.jobs.claim)
        if claimed is not None:
            task = asyncio.create_task(self.jobs.run_provider(claimed[0], claimed[1], claimed[3]))
            self.tasks.append(task)
        return identifier

    async def report(self, identifier, **kwargs):
        return await asyncio.to_thread(self.files.analysis.report, identifier, self.token, **kwargs)

    async def complete(self, identifier, *, timeout=60):
        started = time.perf_counter()
        while time.perf_counter() - started < timeout:
            value = await self.report(identifier)
            if value["state"] == "completed" and value.get("summary") is not None:
                return value
            if value["state"] in {"failed", "cancelled", "resource_limit", "expired", "unverified"}:
                raise AssertionError((value["state"], value.get("reason")))
            await asyncio.sleep(.01)
        raise AssertionError("shared file analysis did not publish its full available snapshot")

    async def close(self):
        await self.files.analysis.stop()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        for store in self.stores.values():
            store.close()


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_TEST_NTFS_ROOT"), "Disposable ordinary NTFS integration")
class ScanCost(unittest.IsolatedAsyncioTestCase):
    async def test_console_and_file_provider_keep_ordinary_authority(self):
        import ctypes
        import sys
        from marvin.core import ordinary
        from marvin.core.tunnel_client import cli, client_workspace

        high = os.getenv("MARVIN_QA_ELEVATED") == "1"
        self.assertEqual(ordinary.elevated(), high)
        if high:
            with self.assertRaises(PermissionError):
                cli(sys.executable, ["--version"], os.environ)
            with self.assertRaises(PermissionError), ordinary.ordinary_access():
                self.fail("High provider reached")
            return
        with self.assertRaisesRegex(ValueError, "test"):
            with ordinary.ordinary_access():
                self.assertFalse(ctypes.windll.shell32.IsUserAnAdmin())
                raise ValueError("test")
        self.assertEqual(bool(ctypes.windll.shell32.IsUserAnAdmin()), high)
        program = ("import ctypes,win32api,win32security as s,os,pathlib;"
                   "pathlib.Path(os.environ['TUNNEL_CLIENT_PROFILE_DIR'],'proof').touch();"
                   "t=s.OpenProcessToken(win32api.GetCurrentProcess(),8);"
                   "sid=s.GetTokenInformation(t,s.TokenIntegrityLevel)[0];"
                   "print(ctypes.windll.shell32.IsUserAnAdmin(),sid.GetSubAuthority(sid.GetSubAuthorityCount()-1))")
        with client_workspace(dir=os.environ["MARVIN_TEST_NTFS_ROOT"]) as tmp:
            env = dict(os.environ, TUNNEL_CLIENT_PROFILE_DIR=tmp)
            code, data = await asyncio.to_thread(cli, sys.executable, ["-I", "-c", program], env)
            self.assertTrue((Path(tmp) / "proof").is_file(), data[:160])
        self.assertEqual(code, 0, data[:160])
        admin, level = map(int, data.split())
        self.assertEqual(admin, 0)
        self.assertLessEqual(level, 0x2000)
        print("ORDINARY_CHILD " + json.dumps(dict(parent_admin=high, child_admin=admin, integrity=level)), flush=True)

    async def test_block_publication_private_ids_live_access_and_revocation(self):
        from native_snapshot_windows import denied
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"])))
        root, outside = base / "approved", base / "private"
        inside = root / "protected"
        inside.mkdir(parents=True)
        outside.mkdir()
        for folder in (inside, outside):
            secret = folder / "source.txt"
            secret.write_bytes(b"private" * 4096)
            os.link(secret, root / (folder.name + "-alias.txt"))
        ordinary = root / "first.txt"
        ordinary.write_bytes(b"one")
        os.link(ordinary, root / "second.txt")
        (root / "public.txt").write_bytes(b"two")
        fixture = ServiceFixture(root, Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addAsyncCleanup(fixture.close)
        policy = fixture.files.scope.private_roots
        policy.add(inside)
        policy.add(outside)
        if os.getenv("MARVIN_QA_ELEVATED") == "1":
            with self.assertRaisesRegex(ValueError, "ordinary_token_required"):
                await fixture.files.submit(".", "remote", fixture.token)
        identifier = await fixture.start()
        report = await fixture.complete(identifier)
        analysis = fixture.files.analysis
        snapshot = analysis.snapshots[report["snapshot_id"]]
        self.assertTrue(snapshot.native.historical)
        self.assertEqual({row["path"] for row in report["items"]}, {"first.txt", "second.txt", "public.txt"})
        self.assertEqual(report["summary"]["logical_bytes"], 9)
        self.assertEqual(report["summary"]["category_bytes"]["documents"], 9)
        self.assertEqual(report["progress"]["files"], 3)
        self.assertEqual(report["coverage"]["policy_excluded"], 3)
        self.assertEqual(report["summary"]["allocated_unique_bytes"],
                         sum(row["allocated_bytes"] for row in report["items"] if row["path"] != "first.txt"))
        self.assertEqual((await fixture.report(identifier, kind="files", name_contains="alias"))["items"], [])
        fixture.access.configure({"jobs", "system_file_metadata", "system_file_analysis", "operations", "system_file_changes"})
        gateway = Gateway("analysis", probe=fixture.files.module.probe)
        file_tools.register(gateway, fixture.files)
        elevated = os.getenv("MARVIN_QA_ELEVATED") == "1"
        for mask in (0x80, 0x20000):
            with self.subTest(mask=mask), denied(ordinary, mask) as evidence:
                self.assertTrue(evidence["matches"])
                filtered = await fixture.report(identifier, kind="files")
                self.assertEqual([row["path"] for row in filtered["items"]], ["public.txt"])
                self.assertIsNone(filtered["total_matches"])
                self.assertIsNone(filtered["next_offset"])
                self.assertEqual(filtered["summary"], report["summary"])
                if not elevated:
                    reply = await gateway.call_tool("system_get_file_analysis",
                        dict(request_id=identifier, scope_id=fixture.token, view="files"))
                    self.assertIsInstance(reply, tuple, str(reply))
                    public = reply[1]["data"]
                    self.assertEqual([row["path"] for row in public["items"]], ["public.txt"])
                    self.assertEqual(public["summary"]["logical_bytes"], 3)
                    self.assertEqual(public["summary"]["category_files"]["documents"], 1)
                    self.assertIsNone(public["summary"].get("allocated_unique_bytes"))
                    self.assertIsNone(public.get("progress"))
                    self.assertNotIn("first.txt", str(reply))
                    self.assertNotIn("second.txt", str(reply))
                    totals = await gateway.call_tool("system_get_file_analysis",
                        dict(request_id=identifier, scope_id=fixture.token, view="summary"))
                    self.assertIsInstance(totals, tuple, str(totals))
                    checked = totals[1]["data"]
                    self.assertEqual(checked["summary"]["logical_bytes"], 3)
                    self.assertEqual(checked["summary"]["file_count"], 1)
                    self.assertTrue(checked["summary"]["partial"])
                    self.assertIsNone(checked["summary"].get("allocated_unique_bytes"))
                    self.assertIsNone(checked.get("progress"))
                    self.assertNotIn("first.txt", str(totals))
        for method, arguments in [
            ("system_get_file_analysis", dict(request_id=identifier)),
            ("system_get_file_analysis", dict(request_id=identifier, view="summary")),
            ("system_find_files", dict(scan_id=identifier)),
            ("system_get_file_index", {}),
            ("system_prepare_cleanup", dict(idempotency_key="a"*32, scan_id=identifier,
                                             mode="all_scan_candidates", paths=[])),
            ("system_prepare_cleanup", dict(idempotency_key="b"*32, scan_id=identifier,
                                             mode="temporary", paths=["not-a-candidate.tmp"])),
        ]:
            reply = await gateway.call_tool(method, dict(arguments, scope_id=fixture.token))
            if elevated:
                self.assertEqual(reply.structuredContent["code"], "snapshot_visibility_unavailable", method)
                self.assertNotIn("public.txt", reply.model_dump_json())
                self.assertNotIn("logical_bytes", reply.model_dump_json())
            elif method == "system_prepare_cleanup":
                self.assertTrue(reply.isError)
                self.assertNotIn("public.txt", reply.model_dump_json())
            else:
                self.assertIsInstance(reply, tuple, str(reply))
                data = reply[1]["data"]
                self.assertEqual(data["snapshot_id"], report["snapshot_id"])
                self.assertEqual(data["summary"]["logical_bytes"], 9)
                self.assertNotIn("alias.txt", str(reply))
        # Ordinary atomic profile writes change names without contributing
        # anything to this snapshot. A new protected alias is different.
        (outside / "new.json").write_bytes(b"private")
        os.replace(outside / "new.json", outside / "settings.json")
        await asyncio.sleep(.1)
        refreshed = await fixture.report(identifier)
        self.assertEqual(refreshed["summary"], report["summary"],
                         (refreshed["state"], refreshed.get("reason"), snapshot.guard.reason))
        os.link(ordinary, outside / "late-link")
        await asyncio.sleep(.1)
        self.assertIsNone((await fixture.report(identifier))["summary"])
        self.assertNotIn(snapshot.identifier, analysis.snapshots)
        await asyncio.gather(*fixture.tasks)
        identifier = await fixture.start(key="policy-replacement", force=True)
        report = await fixture.complete(identifier)
        snapshot = analysis.snapshots[report["snapshot_id"]]
        self.assertEqual(report["summary"]["logical_bytes"], 3)
        policy.discard(outside)
        policy.add(outside)
        revoked = await fixture.report(identifier)
        self.assertIsNone(revoked["summary"])
        self.assertEqual(revoked["items"], [])
        self.assertNotIn(snapshot.identifier, analysis.snapshots)

    async def test_preexisting_profile_and_all_aliases_excluded_through_mcp(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"])))
        child = root / "saved-profile"
        nested = child / "nested"
        nested.mkdir(parents=True)
        (child / "core.sqlite").touch()
        (child / "settings.json").touch()
        (nested / "data.bin").write_bytes(b"hidden")
        for name in ("alias1", "alias2"):
            os.link(nested / "data.bin", root / name)
        (root / "visible.txt").write_bytes(b"visible")
        fixture = ServiceFixture(root, Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addAsyncCleanup(fixture.close)
        if os.getenv("MARVIN_QA_ELEVATED") == "1":
            report = await fixture.complete(await fixture.start())
        else:
            gateway = Gateway("analysis", probe=fixture.files.module.probe)
            file_tools.register(gateway, fixture.files)
            args = dict(scope_id=fixture.token)
            reply = await gateway.call_tool("system_request_file_analysis",
                                            dict(args, idempotency_key="scan-with-profile"))
            identifier = reply[1]["data"]["request_id"]
            claim = fixture.stores["core"].run(fixture.jobs.claim)
            await fixture.jobs.run_provider(claim[0], claim[1], claim[3])
            reply = await gateway.call_tool("system_get_file_analysis",
                                            dict(args, request_id=identifier, view="children"))
            report = reply[1]["data"]
            totals = await gateway.call_tool("system_get_file_analysis",
                                             dict(args, request_id=identifier, view="summary"))
            self.assertEqual(totals[1]["data"]["summary"]["logical_bytes"], 7)
        self.assertEqual(report["state"], "completed")
        self.assertEqual([row["path"] for row in report["items"]], ["visible.txt"])
        self.assertEqual(report["summary"]["logical_bytes"], 7)
        self.assertEqual(report["summary"]["file_count"], 1)
        self.assertTrue(report["summary"]["partial"])
        self.assertGreaterEqual(report["coverage"]["policy_excluded"], 1)

    async def test_unlistable_private_child_excludes_unproven_aliases(self):
        from native_snapshot_windows import denied

        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"])))
        root, private = base / "approved", base / "private"
        root.mkdir()
        locked = private / "locked"
        locked.mkdir(parents=True)
        (locked / "private.bin").write_bytes(b"secret")
        os.link(locked / "private.bin", root / "outside.bin")
        (root / "visible.txt").write_bytes(b"visible")
        fixture = ServiceFixture(root, Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addAsyncCleanup(fixture.close)
        fixture.files.scope.private_roots.add(private)
        with denied(locked, 1):
            report = await fixture.complete(await fixture.start())
            self.assertEqual([row["path"] for row in report["items"]], ["visible.txt"])
            self.assertEqual(report["summary"]["logical_bytes"], 7)
            self.assertTrue(report["summary"]["partial"])
            self.assertGreaterEqual(report["coverage"]["policy_excluded"], 1)

    async def test_marker_after_ready_closes_entire_generation(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"])))
        child = root / "folder"
        child.mkdir()
        (child / "core.sqlite").write_bytes(b"previous")
        os.link(child / "core.sqlite", root / "alias")
        fixture = ServiceFixture(root, Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addAsyncCleanup(fixture.close)
        identifier = await fixture.start()
        report = await fixture.complete(identifier)
        self.assertEqual(report["summary"]["file_count"], 2)
        (child / "settings.json").write_bytes(b"{}")
        await asyncio.sleep(.1)
        revoked = await fixture.report(identifier)
        self.assertIsNone(revoked["summary"])
        self.assertFalse(revoked["items"])
        self.assertFalse(fixture.files.analysis.snapshots)

    def check_product_limits(self, fixture):
        from marvin.system.native_file_snapshot import NativeFileSnapshot
        from marvin.system.snapshot_visibility import SnapshotVisibility

        process = psutil.Process()

        def run(cancel):
            with SnapshotVisibility(fixture.files.scope, fixture.token) as guard:
                with NativeFileSnapshot(fixture.files.scope, fixture.token, workers=4,
                                        protected_roots=guard.prepare_historical(),
                                        memory_limit_bytes=(64 if cancel else 8) * 1024**2) as scan:
                    if cancel:
                        scan.cancel()
                    deadline = time.monotonic() + 10
                    status = scan.status()
                    while status["state"] == "running" and time.monotonic() < deadline:
                        time.sleep(.005)
                        status = scan.status()
                    self.assertEqual(status["state"], "cancelled" if cancel else "resource_limit")
                    self.assertEqual(status["active_workers"], 0)
                    self.assertEqual(status["files"], 0)
                    self.assertLessEqual(status["memory_peak_bytes"], status["memory_limit_bytes"])
                    with self.assertRaises(OSError):
                        scan.view("files")
                    return status["memory_peak_bytes"]

        peak = run(False)
        run(True)  # Warm the same close path before sampling handle counts.
        before = process.num_handles()
        for _ in range(12):
            run(True)
        after = process.num_handles()
        self.assertLessEqual(after, before + 1)
        print("FILE_ANALYSIS_LIMITS " + json.dumps(dict(peak_at_8mib=peak, cancellations=12,
                                                       handles_before=before, handles_after=after)), flush=True)

    async def measure_mcp(self, fixture, identifier, report, files, logical):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools
        from marvin.system.snapshot_publication import _add, _reset

        gateway = Gateway("analysis", probe=fixture.files.module.probe)
        file_tools.register(gateway, fixture.files)
        args = dict(request_id=identifier, scope_id=fixture.token, view="files", limit=50)
        timings = {}

        async def read(key, **query):
            start = time.perf_counter()
            reply = await gateway.call_tool("system_get_file_analysis", args | query)
            self.assertIsInstance(reply, tuple, str(reply))
            data = json.loads(json.dumps(reply[1]))["data"]
            timings[key] = timings.get(key, 0) + round(1000 * (time.perf_counter() - start), 2)
            self.assertEqual(data["snapshot_id"], report["snapshot_id"])
            return data

        def previous_files_total(snapshot, node, page, check):
            # Reproduce the 769 first-file-page cost on this very same sealed
            # tree. No folders on this page and no denied rows in this fixture.
            summary = page["summary"]
            _reset(summary)
            offset, deadline = 0, time.monotonic() + 8
            while offset < 4096 and time.monotonic() < deadline:
                check()
                raw = snapshot.native.query("files", node, page["revision"], offset, 256)
                checked = snapshot.guard.revalidate_rows(raw)
                self.assertEqual(len(checked["items"]), 256)
                for row in checked["items"]:
                    _add(summary, row)
                offset += 256
            summary.update(complete=False, partial=True)
            return "verification_budget"

        with patch("marvin.system.file_analytics.page_totals", previous_files_total):
            old = await read("before")
        first = await read("first")
        self.assertEqual(old["items"], first["items"])
        self.assertLessEqual(old["summary"]["file_count"], 4096)
        self.assertEqual(first["reason"], "page_only")
        self.assertEqual(first["summary"]["file_count"], 50)
        second = await read("second", revision=first["revision"], offset=first["next_offset"])
        self.assertFalse({r["path"] for r in first["items"]} & {r["path"] for r in second["items"]})
        found = await read("search", name_contains="f013.txt")
        self.assertTrue(found["items"])
        self.assertTrue(all(r["logical_bytes"] == 14 for r in found["items"]))
        child = await read("nested", directory="g1", view="children")
        self.assertEqual(len(child["items"]), 16)
        for directory, divisor in [(".", 1), ("g1", 4)]:
            cursor = 0
            key = "whole" if divisor == 1 else "subtree"
            while True:
                totals = await read(key, view="summary", directory=directory, offset=cursor,
                                    revision=report["revision"])
                cursor = totals.get("next_offset")
                if cursor is None:
                    break
                self.assertEqual(totals["reason"], "summary_in_progress")
                self.assertIsNone(totals.get("summary"))
            summary = totals["summary"]
            self.assertEqual(summary["file_count"], files // divisor)
            self.assertEqual(summary["logical_bytes"], logical // divisor)
            self.assertEqual(summary["category_files"]["documents"], files // divisor)
            self.assertTrue(summary["complete"])
            self.assertFalse(summary["partial"])
        print("MCP_RAM_MS " + json.dumps(timings, separators=(",", ":")), flush=True)

    async def test_full_shared_snapshot_without_record_persistence(self):
        with tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"]) as tree, tempfile.TemporaryDirectory() as profile:
            root = Path(tree)
            files, logical = 8192, 0
            for group in range(4):
                for folder in range(16):
                    directory = root / f"g{group}" / f"d{folder:02}"
                    directory.mkdir(parents=True)
                    for number in range(128):
                        size = number + 1
                        (directory / f"f{number:03}.txt").write_bytes(b"x" * size)
                        logical += size
            fixture = ServiceFixture(root, Path(profile))
            try:
                reuse_trace = ReuseTrace(fixture.files.analysis, self.enterContext)
                before = counters()
                started = time.perf_counter()
                identifier = await fixture.start()
                first = None
                while True:
                    report = await fixture.report(identifier, kind="children", limit=256)
                    elapsed = time.perf_counter() - started
                    self.assertLess(elapsed, 60)
                    self.assertNotIn(report["state"], {"failed", "cancelled", "resource_limit", "expired", "unverified"}, report.get("reason"))
                    summary = report.get("summary")
                    groups = {row["path"]: row["logical_bytes"] for row in report["items"] if row["directory"]}
                    if first is None and summary and summary["file_count"] >= 1024 and sum(value >= logical / 8 for value in groups.values()) >= 2:
                        first = elapsed
                    if report["state"] == "completed" and summary:
                        complete = elapsed
                        break
                    await asyncio.sleep(.01)
                scan_resources = counters()
                self.assertIsNotNone(first)
                self.assertEqual((summary["file_count"], summary["directory_count"], summary["logical_bytes"]), (files, 69, logical))
                self.assertEqual(summary["category_files"]["documents"], files)
                self.assertTrue(summary["complete"])
                self.assertFalse(summary["partial"])
                self.assertFalse(any(report["coverage"].values()))
                self.assertIsNone(report["progress"]["total_entries"])
                self.assertEqual(report["progress"]["mode"], "requested")

                # Both related requests attach to the same completed native tree.
                reuse_trace.phase = "related"
                related = await fixture.start("g1", "related")
                scoped = await fixture.complete(related)
                print("FILE_ANALYSIS_REUSE " + json.dumps(reuse_trace.evidence(report, scoped), separators=(",", ":")), flush=True)
                self.assertEqual(scoped["snapshot_id"], report["snapshot_id"])
                self.assertEqual(scoped["summary"]["file_count"], files // 4)
                original = fixture.files.analysis.snapshots[report["snapshot_id"]].native.status()
                self.assertTrue(fixture.files.analysis.snapshots[report["snapshot_id"]].native.historical)
                self.assertEqual(original["page_facts"], files)
                self.assertEqual(original["live_size_reads"], 0)
                drilldown = []
                observed = set()
                pending = ["."]
                while pending:
                    directory = pending.pop()
                    offset, revision = 0, 0
                    while True:
                        query_start = time.perf_counter()
                        page = await fixture.report(identifier, directory=directory, kind="children", offset=offset,
                                                    revision=revision, limit=256)
                        drilldown.append(time.perf_counter() - query_start)
                        self.assertIsNotNone(page.get("summary"))
                        revision = page["revision"]
                        for row in page["items"]:
                            self.assertNotIn(row["path"], observed)
                            observed.add(row["path"])
                            if row["directory"]:
                                pending.append(row["path"])
                        if page["next_offset"] is None:
                            break
                        offset = page["next_offset"]
                self.assertEqual(len(observed), files + 68)
                if os.getenv("MARVIN_QA_ELEVATED") != "1":
                    await self.measure_mcp(fixture, identifier, report, files, logical)
                after = fixture.files.analysis.snapshots[report["snapshot_id"]].native.status()
                self.assertEqual(after["reader_page_ns"], original["reader_page_ns"])
                self.assertEqual(after["entries"], original["entries"])
                self.assertEqual(len(fixture.files.analysis.snapshots), 1)
                tables = fixture.stores["system"].run(lambda db: {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")})
                self.assertFalse(tables & {"file_entries", "file_scans", "file_scan_progress", "nodes", "pending"})
                self.assertFalse(Path(profile, "file-index.sqlite").exists())
                measured = counters()
                print("FILE_ANALYSIS_COST " + json.dumps(dict(
                    permission_context="administrator" if os.getenv("MARVIN_QA_ELEVATED") == "1" else "ordinary user",
                    fixture="8192 files / 69 directories", shared_snapshot=True,
                    first_useful_seconds=first, full_publication_seconds=complete,
                    traversal_seconds=report["timings"]["traversal_seconds"],
                    drilldown_median_ms=1000 * statistics.median(drilldown),
                    drilldown_p95_ms=1000 * sorted(drilldown)[int(.95 * (len(drilldown) - 1))],
                    files=files, directories=69, logical_bytes=logical, coverage=report["coverage"],
                    accounted_memory=report["memory"],
                    scan_resource_delta={key: scan_resources[key] - value for key, value in before.items()},
                    query_resource_delta={key: measured[key] - value for key, value in scan_resources.items()},
                    physical_user_acceptance=False, io_definition="per-process IO, not device traffic")), flush=True)
                await asyncio.gather(*fixture.tasks)
                fixture.access.set_grant("system_file_metadata", False)
                fixture.access.set_grant("system_file_metadata", True)
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await fixture.report(identifier)
                await asyncio.to_thread(fixture.files.analysis.expire)
                self.assertFalse(fixture.files.analysis.snapshots)
                await asyncio.to_thread(self.check_product_limits, fixture)
            finally:
                await fixture.close()
