import asyncio
import base64
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pysqlite3 as sql
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.storage import SCHEMAS, Store
from marvin.updates import feed, service, transaction as tx
from marvin.pr_testing import session
from marvin.updates.transaction import duplicate_profile, migrate


class InstalledCycleHarness(unittest.TestCase):
    def test_qa_timing_preserves_result_and_failure_without_logging_arguments(self):
        import runpy
        hook = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-qa-hook.py"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.dict(os.environ, MARVIN_QA_EVIDENCE=str(root)):
            self.assertEqual(hook["timed"]("copy_runner", str, "private"), "private")
            with self.assertRaisesRegex(ValueError, "private"):
                hook["timed"]("prepare", int, "private")
        evidence, = root.glob("timing-*.jsonl")
        raw = evidence.read_text(encoding="utf-8")
        self.assertNotIn("private", raw)
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([(r["phase"], r["ok"]) for r in rows], [("copy_runner", True), ("prepare", False)])
        self.assertTrue(all(r["seconds"] >= 0 and r["end"] > 0 for r in rows))

    def test_installed_receipt_requires_ready_report_even_after_a_busy_read(self):
        import runpy
        cycle = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-cycle.py"))
        ready = {"product_ready": True, "builds": [{"artifact": 5}]}
        busy = PermissionError(13, "busy")
        def observe():
            return cycle["ready_receipt"](session.REPORT)
        with patch.object(tx, "read", side_effect=[busy, {"product_ready": False}, ready]) as read:
            self.assertIs(cycle["poll"]("receipt", observe, 30), ready)
            self.assertEqual(read.call_count, 3)
        with patch.object(tx, "read", side_effect=busy), patch.object(time, "monotonic", side_effect=[0, 1, 31]):
            with self.assertRaisesRegex(RuntimeError, "Timeout: receipt .*Acceptance receipt busy"):
                cycle["poll"]("receipt", observe, 30)

    def test_installed_offer_waits_for_its_signed_release_and_fails_closed(self):
        import runpy
        cycle = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-cycle.py"))
        publish = cycle["publish_offer"]
        packages = Path(self.enterContext(tempfile.TemporaryDirectory()))
        control = packages / "control"
        control.mkdir()
        initial, stable = "v0.1.0-preview.31", "v0.1.0"
        (packages / (initial + ".ready")).touch()
        offer = control / "offer"

        def produce_stable(_, ready):
            self.assertFalse(ready())
            self.assertEqual(offer.read_text(), initial)
            (packages / (stable + ".ready")).touch()
            self.assertTrue(ready())

        with patch.dict(os.environ, MARVIN_QA_PREPARING_FIXTURES="1"):
            publish(packages, initial)
            with patch.dict(publish.__globals__, wait=produce_stable):
                publish(packages, stable)
            self.assertEqual(offer.read_text(), stable)
            (packages / "fixtures-failed.txt").write_text("producer failed")
            with self.assertRaisesRegex(ChildProcessError, "producer failed"):
                publish(packages, "v0.1.1-preview.1")
            self.assertEqual(offer.read_text(), stable)

    def test_copy_benchmark_detects_corruption_and_shared_file_identity(self):
        import runpy
        bench = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-copy-benchmark.py"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "source"
        source.mkdir()
        (source / "__pycache__").mkdir()
        (source / "__pycache__" / "skip.pyc").touch()
        (source / "empty").mkdir()
        file = source / "файл тест.dll"
        file.write_bytes(b"original")
        folders, files = bench["inventory"](source)
        self.assertEqual(files, [Path(file.name)])
        reference = {files[0]: bench["fingerprint"](file)}
        for method in ("copytree", "copy2-4"):
            target = root / method
            bench["copy"](method, source, target)
            self.assertFalse((target / "__pycache__").exists())
            def verify():
                return bench["verify"](source, target, reference, folders)
            self.assertEqual(verify()["mtime"], 0)
            new = target / file.name
            new.write_bytes(b"modified")
            with self.assertRaises(AssertionError):
                verify()
            new.unlink()
            with self.assertRaises(AssertionError):
                verify()
            os.link(file, new)
            with self.assertRaises(AssertionError):
                verify()

    def analysis_fixture(self, action):
        import runpy
        from types import SimpleNamespace
        from uuid import uuid4
        from marvin.core.ipc import FileAnalysisView, FileFolder

        hook = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-qa-hook.py"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        lab, evidence = root / "control", root / "evidence"
        lab.mkdir()
        evidence.mkdir()
        folder = lab / "permitted-analysis"
        folder.mkdir()
        command = lab / "panel-action"
        command.write_text(action)
        callbacks, calls = [], []
        panel = SimpleNamespace(grantPolicy=Mock(), inspectionReady=SimpleNamespace(
            connect=callbacks.append, disconnect=callbacks.remove))

        def request(op, fields, **options):
            self.assertTrue(options["trusted"])
            FileFolder(op=op, panel_token="a" * 64, **fields)

        def inspect(op, fields):
            ticket = "inspect-" + uuid4().hex
            FileAnalysisView(op=op, panel_token="a" * 64, key=ticket[8:], **fields)
            calls.append((ticket, fields))
            return ticket

        panel.request = Mock(side_effect=request)
        panel.inspectPage = Mock(side_effect=inspect)
        data = dict(pid=123, modules=[dict(name="system", file_scopes=[])])
        return SimpleNamespace(panel=panel, data=data, folder=folder, evidence=evidence,
                               command=command, calls=calls,
                               drive=lambda: hook["release_analysis"](panel, data, action, lab, evidence),
                               reply=lambda page: callbacks[0](calls[-1][0], page))

    def test_installed_analysis_explicitly_starts_then_reads_the_same_request(self):
        fixture = self.analysis_fixture("analyze-release-files")
        fixture.drive()
        fixture.panel.request.assert_called_once_with("file_folder", {"path": str(fixture.folder)}, trusted=True)
        scope, request = "b" * 32, "c" * 32
        fixture.data["modules"][0]["file_scopes"] = [dict(id=scope, path=str(fixture.folder))]
        fixture.drive()
        self.assertEqual(fixture.calls[-1][1]["action"], "analyze")
        self.assertTrue(fixture.calls[-1][1]["refresh"])
        fixture.reply(dict(state="queued", request_id=request))
        fixture.drive()
        self.assertEqual(fixture.calls[-1][1], dict(scope_id=scope, directory=".", view="children",
                                                  action="read", request_id=request))
        report = dict(state="completed", request_id=request, scope_id=scope, snapshot_id="d" * 32)
        fixture.reply(report)
        self.assertFalse(fixture.command.exists())
        receipt = json.loads((fixture.evidence / "analyze-release-files.json").read_text())
        self.assertEqual(receipt, dict(runtime_pid=123, scope_path=str(fixture.folder), report=report))
        self.assertEqual(fixture.panel.grantPolicy.call_args_list,
                         [unittest.mock.call("system_file_metadata", "session"), unittest.mock.call("jobs", "session")])

    def test_installed_restart_checks_expiry_without_starting_or_reselecting_a_scope(self):
        fixture = self.analysis_fixture("inspect-release-files")
        scope, request = "b" * 32, "c" * 32
        fixture.data["modules"][0]["file_scopes"] = [dict(id=scope, path=str(fixture.folder))]
        (fixture.evidence / "analyze-release-files.json").write_text(json.dumps(dict(
            report=dict(scope_id=scope, request_id=request))))
        fixture.drive()
        self.assertEqual(fixture.calls[-1][1], dict(scope_id=scope, directory=".", view="children", action="read"))
        empty = dict(state="empty", items=[], summary=None)
        fixture.reply(empty)
        fixture.drive()
        self.assertEqual(fixture.calls[-1][1]["request_id"], request)
        self.assertTrue(all(fields["action"] == "read" for _, fields in fixture.calls))
        fixture.reply(dict(error="snapshot_expired"))
        self.assertFalse(fixture.command.exists())
        fixture.panel.request.assert_not_called()
        fixture.panel.grantPolicy.assert_called_once_with("system_file_metadata", "session")
        receipt = json.loads((fixture.evidence / "inspect-release-files.json").read_text())
        self.assertEqual(receipt["latest"], empty)
        self.assertEqual(receipt["previous"], {"error": "snapshot_expired"})

    def test_offline_request_contains_only_id_and_waits_for_exact_rule_state(self):
        import runpy
        cycle = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/update-cycle.py"))
        request = cycle["firewall"]
        packages = Path(self.enterContext(tempfile.TemporaryDirectory()))
        control = packages / "control"
        control.mkdir()
        receipt = packages / "firewall-state"
        signal = control / "firewall-transaction"
        ident = "ab" * 16
        transitions = []

        def apply(_, ready, timeout):
            self.assertFalse(ready(), "accepted stale acknowledgement")
            desired = signal.read_text() if signal.exists() else "off"
            transitions.append(desired)
            receipt.write_text(desired)
            self.assertTrue(ready())

        receipt.write_text("off")
        transaction = packages / "ordinary-user" / "updates" / ident
        with patch.dict(os.environ, MARVIN_QA_RELEASES=str(packages)), patch.dict(request.__globals__, wait=apply):
            request(transaction)
            request(transaction, remove=True)
            with self.assertRaises(ValueError):
                request(packages / "not-a-transaction")
        self.assertEqual(transitions, [ident, "off"])
        self.assertFalse(signal.exists())


class OrdinaryLaunch(unittest.TestCase):
    def test_admin_setting_retired_without_changing_autostart_or_other_preferences(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = root / "user"
        for enabled in (False, True):
            with (patch.multiple(service.tx, WORK=root, PROFILE=profile, installed=lambda: True),
                  patch.object(service.tx, "autostart", return_value=enabled) as run,
                  patch.object(service, "prepare_profile")):
                path = root / "preferences.json"
                expected = dict(channel="Preview", offers={}, notifiedVersions=["previous"])
                service.tx.write(path, dict(expected, admin=True))
                for _ in range(2):
                    settings = service.Updates(Mock(profile=profile), 8765)
                    self.assertEqual(service.tx.read(path), expected)
                    self.assertNotIn("admin", settings.view)
                    self.assertEqual(settings.view["autostart"], enabled)
                self.assertEqual([call.args for call in run.call_args_list], [(), ()])


class UpdateSchedule(unittest.IsolatedAsyncioTestCase):
    async def test_manual_check_sets_next_automatic_deadline(self):
        with patch.object(service.tx, "installed", return_value=False):
            updater = service.Updates(Mock(), 8765)
        updater.restore_history = AsyncMock()
        updater.view["channel"] = "Stable"
        updater.read_story = AsyncMock()
        # Exercise the real check up to the first network boundary.
        with patch.object(service.asyncio, "to_thread", side_effect=feed.UpdateError("offline")):
            with self.assertRaises(feed.UpdateError):
                await updater.check()
        self.assertLess(abs(updater.last_check - time.monotonic()), 1)
        updater.check = AsyncMock()
        async def record(waiter, seconds):
            waiter.close()
            delays.append(seconds)
            raise asyncio.CancelledError
        for channel, retry, expected in (("Stable", None, 43200), ("Preview", None, 1800),
                                         ("Preview", 7200, 7200)):
            updater.view["channel"] = channel
            updater.retry = retry
            delays = []
            with patch.object(service.asyncio, "sleep", new_callable=AsyncMock), patch.object(service.asyncio, "wait_for", record):
                with self.assertRaises(asyncio.CancelledError):
                    await updater.schedule()
            updater.check.assert_not_called()
            self.assertAlmostEqual(delays[0], expected, delta=2)

    async def test_staged_package_needs_a_separate_restart_and_idle_host(self):
        from types import SimpleNamespace
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(session, ROOT=root, ACTIVE=root/"active.json"))
        host = SimpleNamespace(maintenance=False, closing=False, update_blocker=Mock(return_value="активная задача"),
                               windows=SimpleNamespace(is_alive=lambda: False),
                               jobs=SimpleNamespace(stores={}), registry=SimpleNamespace(modules={}),
                               server=SimpleNamespace(should_exit=False))
        with patch.object(service.tx, "installed", return_value=False):
            updater = service.Updates(host, 8765)
        updater.enabled = True
        updater.path = root / "settings.json"
        release = SimpleNamespace(version="v0.2.0", sha256="f"*64,size=2048)
        state = dict(nonce="a"*32)
        with (patch.object(service.tx, "prepare", return_value=(root, state)),
              patch.object(service.tx, "begin") as begin,
              patch.object(service.tx, "wait_for_viewer", return_value=None) as visible):
            await updater.stage(release, False)
            self.assertEqual(updater.view["phase"], "ready")
            updater.action("later", "")
            self.assertTrue(service.tx.read(updater.path)["prepared"]["later"])
            self.assertFalse(updater.view["readyPrompt"])
            with self.assertRaises(feed.UpdateError):
                updater.action("restart","another")
            updater.action("restart",release.sha256)
            await updater.task
            self.assertFalse(host.maintenance or host.closing)
            self.assertIn("активная задача",updater.view["message"])
            begin.assert_not_called()
            host.update_blocker.return_value = ""
            with tx.exclusive(root / "session.lock"):
                updater.action("restart", release.sha256)
                await updater.task
                self.assertIn("приёмка PR", updater.view["message"])
                self.assertFalse(host.maintenance or host.closing)
                self.assertEqual(updater.view["consent"], release.sha256)
                self.assertEqual(updater.view["phase"], "ready")
                begin.assert_not_called()
            updater.action("restart",release.sha256)
            await updater.task
            begin.assert_called_once_with(root,state)
            visible.assert_called_once_with(root, begin.return_value)
            with self.assertRaisesRegex(feed.UpdateError, "уже началась"):
                updater.action("restart", release.sha256)
            self.assertTrue(host.closing and host.server.should_exit)

    async def test_confirmation_during_refresh_requests_fresh_consent(self):
        with patch.object(service.tx, "installed", return_value=False):
            updater = service.Updates(Mock(), 8765)
        updater.enabled = True
        updater.task = asyncio.get_running_loop().create_future()
        updater.view["phase"] = "checking"
        try:
            with self.assertRaisesRegex(feed.UpdateError, "подтвердите"):
                updater.action("install", "previous-offer")
        finally:
            updater.task.cancel()


class SignedUpdates(unittest.TestCase):
    def setUp(self):
        self.body = b"Windows update" * 23000
        private = Ed25519PrivateKey.generate()
        self.key = base64.b64encode(private.public_key().public_bytes_raw())
        self.releases = []
        self.assets = {}
        for tag in ("v0.1.0-preview.10", "v0.1.0-preview.9", "v0.0.9"):
            name = f"MarvinApp-{tag[1:]}-full.nupkg"
            metadata = dict(protocol=1, product="MarvinApp", platform="windows-x64", version=tag,
                            revision="1"*40, channel="Preview" if "-" in tag else "Stable", filename=name,
                            size=len(self.body), unpacked=len(self.body), sha256=hashlib.sha256(self.body).hexdigest(),
                            changes=["Проверка обновления"])
            raw = json.dumps(metadata).encode()
            files = {feed.MANIFEST: raw, feed.MANIFEST + ".sig": base64.b64encode(private.sign(raw)), name: self.body}
            self.releases.append(dict(tag_name=tag, draft=False, prerelease="-" in tag, assets=[dict(name=n) for n in files]))
            self.assets.update({feed.asset_url(tag, n): data for n, data in files.items()})

    def http(self):
        def reply(request):
            if request.url.host == "api.github.com":
                if request.headers.get("If-None-Match") == '"1"':
                    return httpx.Response(304)
                return httpx.Response(200, json=self.releases, headers={"etag": '"1"'})
            return httpx.Response(200, content=self.assets[str(request.url)])
        return httpx.Client(transport=httpx.MockTransport(reply))

    def test_quota_requires_api_host_and_exhausted_remaining_header(self):
        for host, status, headers, expected in (
            ("api.github.com", 403, {"x-ratelimit-remaining": "0"}, "api_quota"),
            ("api.github.com", 429, {"X-RateLimit-Remaining": "0"}, "api_quota"),
            ("api.github.com", 429, {}, "rate_limited"),
            ("api.github.com", 403, {"Retry-After": "60"}, "rate_limited"),
            ("api.github.com", 403, {"X-RateLimit-Remaining": "1"}, "forbidden"),
            ("github.com", 403, {"X-RateLimit-Remaining": "0"}, "forbidden"),
            ("api.github.com", 503, {"X-RateLimit-Remaining": "0"}, "http"),
        ):
            with self.subTest(host=host, status=status, headers=headers):
                request = httpx.Request("GET", "https://" + host + "/")
                self.assertEqual(feed.http_reason(httpx.Response(status, headers=headers, request=request)), expected)

    def test_channels_order_cache_integrity_and_progress(self):
        with self.http() as http, tempfile.TemporaryDirectory() as tmp:
            cache = {}
            stable = feed.discover(http, "v0.0.8", "Stable", self.key, cache)[0]
            self.assertEqual(stable.version, "v0.0.9")
            release = feed.discover(http, stable.version, "Preview", self.key, cache)[0]
            self.assertEqual(release.version, "v0.1.0-preview.10")
            self.assertIsNone(feed.discover(http, release.version, "Stable", self.key))
            progress = []
            target = feed.download(http, release, Path(tmp), progress.append, threading.Event())
            self.assertEqual(target.read_bytes(), self.body)
            self.assertEqual(progress, sorted(progress))
            self.assertEqual(progress[-1], len(self.body))
            self.assets[feed.asset_url(release.version, release.filename)] = b"x" * len(self.body)
            with self.assertRaises(ValueError):
                feed.download(http, release, Path(tmp), progress.append, threading.Event())
            self.assertFalse(target.with_suffix(".part").exists())
            self.assets[feed.asset_url(release.version, feed.MANIFEST)] += b" "
            with self.assertRaises(InvalidSignature):
                feed.discover(http, "v0.0.9", "Preview", self.key)

    def test_worker_rechecks_signature_bytes_nonce_and_last_image_before_apply(self):
        from contextlib import nullcontext

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "runner").mkdir()
        (root / "runner/update-key.txt").write_bytes(self.key)
        release = self.releases[-1]
        for asset in release["assets"]:
            name = asset["name"]
            (root / name).write_bytes(self.assets[feed.asset_url(release["tag_name"], name)])
        manifest = root / feed.MANIFEST
        state = dict(new=tx.read(manifest), nonce="current", stores=[], members={"runtime": [0, 0]})
        package = root / state["new"]["filename"]
        self.enterContext(patch.multiple(tx, CACHE=root, PROFILE=root, WORK=root))
        apply = self.enterContext(patch.object(tx, "apply"))
        raw = manifest.read_bytes()
        manifest.write_bytes(raw + b" ")
        with self.assertRaises(InvalidSignature):
            tx.execute(root, state)
        manifest.write_bytes(raw)
        package.write_bytes(b"x" * len(self.body))
        with self.assertRaisesRegex(feed.UpdateError, "Повреждён пакет"):
            tx.execute(root, state)
        package.write_bytes(self.body)
        tx.write(root / "stopped", {"nonce": "old"})
        self.enterContext(patch.object(tx, "verified", return_value=None))
        with self.assertRaisesRegex(feed.UpdateError, "не подтвердила"):
            tx.execute(root, state)
        tx.write(root / "stopped", {"nonce": "current"})
        for name in ("duplicate_profile", "verify_stage", "validate_package", "archive_updater", "check_space"):
            self.enterContext(patch.object(tx, name))
        with (patch.object(tx, "record") as record, patch.object(tx, "locked_package", return_value=nullcontext()),
              patch.object(tx, "current_blockers", side_effect=[[], [{"role": "unknown"}]])):
            with self.assertRaises(tx.ProcessBlocker):
                tx.execute(root, state)
            record.assert_called_once_with("copy")
        apply.assert_not_called()

    def test_space_before_transfer(self):
        with patch.object(feed.shutil, "disk_usage") as usage:
            usage.return_value.free = feed.MARGIN + 30
            with self.assertRaisesRegex(ValueError, "Недостаточно места"):
                feed.check_space(Path("."), 31)


class DownloadOffer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = SignedUpdates()
        self.source.setUp()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, MARVIN_DEV_RUN=""))
        self.enterContext(patch.multiple(service.tx, WORK=root, CURRENT=root/"current", CACHE=root/"cache",
                                       PROFILE=root/"profile", JOURNAL=root/"journal", installed=lambda: True,
                                       autostart=lambda: False))
        service.tx.CURRENT.mkdir()
        service.tx.PROFILE.mkdir()
        (service.tx.CURRENT / "update-key.txt").write_bytes(self.source.key)
        self.enterContext(patch.object(service, "application_version", return_value="v0.0.8"))
        self.enterContext(patch.object(service, "client", self.source.http))
        self.begin = self.enterContext(patch.object(service.tx, "begin"))
        self.addCleanup(self.begin.assert_not_called)

    def start(self):
        updater = service.Updates(Mock(profile=service.tx.PROFILE, closing=False), 8765)
        updater.read_story = AsyncMock()  # No installed release notes in the disposable profile.
        return updater

    async def test_github_check_episode_survives_restart_until_confirmed_success(self):
        from marvin.core.catalog import CATALOG
        from marvin.core.observations import Receipt, drain_outbox

        core = Store(service.tx.PROFILE, "core")
        self.addCleanup(core.close)
        events = []
        def receive(owner, kind, event):
            events.append(event)
            return Receipt(status="accepted", event_id="a"*32)
        publish = CATALOG.events.bind("core", receive)
        updater = self.start()
        response = None
        def client():
            def reply(request):
                self.assertEqual(request.url.host, "api.github.com")
                return response
            return httpx.Client(transport=httpx.MockTransport(reply))

        async def check(status, headers=None, body=None):
            nonlocal response
            response = httpx.Response(status, headers=headers, json=[] if body is None else body)
            updater.host.jobs.core = core
            with patch.object(service, "client", client), patch.object(service, "download") as download:
                await updater.guard(updater.check())
                download.assert_not_called()
            drain_outbox(core, publish)
            self.assertFalse(updater.view["consent"])

        with self.assertLogs("marvin.updates.service"):
            await check(403, {"X-RateLimit-Remaining":"0"}, {"message":"private"})
            self.assertEqual(updater.view["failedPhase"], "checking")
            self.assertIn("квот", updater.view["message"].lower())
            self.assertIn("HTTP 403", updater.view["diagnostic"])
            self.assertEqual(events[0].kind, "core.update_check_failed")
            self.assertEqual(events[0].facts["reason"], "api_quota")
            self.assertNotIn("private", events[0].canonical())
            updater = self.start()
            await check(403, {"X-RateLimit-Remaining":"0"})
            await check(503)
            await check(200, body={"message":"not a release list"})
            self.assertEqual(len(events), 1)
            await check(200)
            self.assertEqual(updater.view["phase"], "current")
            await check(200)
            await check(403)
            self.assertNotIn("квот", updater.view["message"].lower())
            self.assertEqual(events[-1].facts["reason"], "forbidden")
            await check(403, {"X-RateLimit-Remaining":"7"})
            await check(200)
        self.assertEqual([e.transition for e in events], ["entered", "cleared", "entered", "cleared"])
        self.assertEqual(len({e.source_event_id for e in events}), 4)
        self.assertEqual({e.subject_id for e in events}, {"Stable"})

    async def test_pr_release_does_not_interrupt_test_or_failed_return(self):
        from marvin.pr_testing import session
        profile = service.tx.WORK / "pr-testing/session-aaaaaaaa/profile"
        candidate = service.Updates(Mock(profile=profile), 8765)
        with patch.object(service, "discover", wraps=service.discover) as discover, \
                patch.object(service, "download") as download:
            candidate.start()
            self.assertIsNone(candidate.timer)
            with self.assertRaises(feed.UpdateError):
                candidate.action("install","")
            with patch.object(session.ipc, "request", side_effect=ConnectionError()), self.assertRaises(session.ReturnError):
                session.confirm_product()
            discover.assert_not_called()
            download.assert_not_called()
            with patch.object(session, "_launch_identity", return_value=("owner", 1, 3, False, 8192)), \
                    patch.object(session.ipc, "request", side_effect=[dict(updates=dict(enabled=True),
                    pid=20,ui_pid=21,mcp="listening"),{}]):
                session.confirm_product()
            product = self.start()
            async def stop_after_first_check(waiter, delay):
                waiter.close()
                raise asyncio.CancelledError
            with patch.object(service.random,"uniform",return_value=0), \
                    patch.object(service.asyncio,"wait_for",stop_after_first_check), self.assertRaises(asyncio.CancelledError):
                await product.schedule()
            discover.assert_called_once()
            self.assertEqual(product.view["phase"],"available")
            self.assertEqual(product.view["target"],"v0.0.9")
            download.assert_not_called()

    async def test_offer_survives_restart_offline_and_channel_roundtrip_without_new_consent(self):
        updater = self.start()
        for index in range(10):
            await updater.check()
            self.assertEqual(updater.view["target"], "v0.0.9")
            if not index:
                updater.action("notified", "v0.0.9")
                updater.action("later", "v0.0.9")
            self.assertEqual(updater.view["notified"], "v0.0.9")
        updater = self.start()
        with patch.object(service, "client", side_effect=httpx.ConnectError("secret")), self.assertLogs("marvin.updates.service"):
            await updater.guard(updater.check())
        self.assertEqual(updater.view["knownTarget"], "v0.0.9")
        self.assertTrue(updater.view["checked"])
        self.assertFalse(updater.view["consent"])
        self.assertNotIn("secret", updater.view["diagnostic"])
        await updater.check()
        self.assertEqual(updater.view["notified"], "v0.0.9")
        updater.action("channel", "Preview")
        await updater.task
        self.assertEqual(updater.view["target"], "v0.1.0-preview.10")
        updater.action("later", "v0.0.9")
        self.assertFalse(updater.view["notified"])
        updater.action("notified", updater.view["target"])
        updater.action("channel", "Stable")
        await updater.task
        self.assertEqual(updater.view["notified"], "v0.0.9")
        updater.last_check -= 43201
        updater.action("install", updater.view["consent"])
        await updater.task
        self.assertEqual(updater.view["phase"], "available")
        self.assertFalse(service.tx.CACHE.exists())
        service.tx.write(service.tx.WORK / "result.json", dict(message="Откат", failed=updater.view["consent"]))
        self.assertFalse(self.start().view.get("knownTarget"))

    async def test_cancel_space_permissions_network_and_bad_digest(self):
        updater = self.start()
        await updater.check()
        updater.cancel.set()
        await updater.guard(updater.install())
        self.assertEqual(updater.view["phase"], "available")
        self.assertFalse(updater.view.get("diagnostic"))
        updater.cancel.clear()
        with patch.object(feed.shutil, "disk_usage", return_value=Mock(free=0)), self.assertLogs("marvin.updates.service"):
            await updater.guard(updater.install())
        self.assertEqual(updater.view["failedPhase"], "preflight")
        self.assertIn("доступно 0 МиБ", updater.view["message"])
        with patch.object(service, "prepare_profile", side_effect=PermissionError("private")), self.assertLogs("marvin.updates.service"):
            await updater.guard(updater.install())
        self.assertIn("Нет доступа", updater.view["message"])
        self.assertNotIn("private", updater.view["diagnostic"])

        def interrupted():
            yield b"x"*262144
            raise httpx.ReadError("token")

        with (patch.object(service, "client", return_value=httpx.Client(transport=httpx.MockTransport(
                lambda _: httpx.Response(200, content=interrupted())))),
              self.assertLogs("marvin.updates.service")):
            await updater.guard(updater.install())
        self.assertEqual(updater.view["received"], 262144)
        self.assertEqual(updater.view["total"], len(self.source.body))
        self.assertIn("Загрузка прервана", updater.view["message"])
        self.assertNotIn("token", updater.view["diagnostic"])
        release = updater.offer[0]
        self.source.assets[feed.asset_url(release.version, release.filename)] = b"x"*release.size
        with self.assertLogs("marvin.updates.service"):
            await updater.guard(updater.install())
        self.assertEqual(updater.view["failedPhase"], "verify")
        self.assertIn("SHA-256", updater.view["message"])
        self.assertFalse(updater.prepared or list(service.tx.CACHE.iterdir()))


class ProfileSnapshot(unittest.TestCase):
    def test_preview31_policy_ids_survive_unrelated_session_grant_and_rollback_snapshot(self):
        from marvin.core.catalog import CATALOG
        from marvin.mcp.access import LocalAccess
        from marvin.mcp.policy import PolicyFiles, read_base

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            donor, installed, snapshot = root / "zip-profile", root / "installed", root / "rollback"
            donor.mkdir()
            name = "access-policy.json"
            (donor / name).write_text('{"version":1,"allowed":["read"]}', encoding="utf-8")
            # Wire format written by the packaged preview.31 interpreter in update-cycle.py.
            extension_ids = {"dot_read": "f" * 32}
            (donor / "access-policy.modules.json").write_text(json.dumps(dict(
                version=3, base_revision=read_base(donor / name)[1], allowed=["dot_read"],
                inactive=[], bindings={"dot_read": CATALOG.bindings["dot_read"]}, grant_ids=extension_ids,
            )), encoding="utf-8")
            duplicate_profile(donor, installed)
            local = LocalAccess(installed)
            local.restore_policy()
            read_identity = local.grant_identity("read")
            local.set_policy("system_file_metadata", "session")
            duplicate_profile(installed, snapshot)
            restored = PolicyFiles(snapshot / name, CATALOG.bindings)
            self.assertEqual(restored.allowed, {"read", "dot_read"})
            self.assertEqual(restored.saved.grant_ids, extension_ids)
            self.assertEqual(PolicyFiles(donor / name, CATALOG.bindings).saved.grant_ids, extension_ids)
            reopened = LocalAccess(snapshot)
            reopened.restore_policy()
            self.assertEqual(reopened.grant_identity("read"), read_identity)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                reopened.require("system_file_metadata")


    def test_retired_auxiliary_marker_survives_update_with_committed_wal(self):
        from marvin.system.file_analytics_migration import INDEX_DATABASE
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir()
            stage = root / "stage"
            with closing(sql.connect(profile / "file-index.sqlite")) as db:
                db.execute("PRAGMA journal_mode=WAL")
                with db:
                    db.execute("CREATE TABLE retired_file_analytics(id INTEGER PRIMARY KEY,source_version INTEGER,aggregate_rows INTEGER,retired_at REAL)")
                    db.execute("INSERT INTO retired_file_analytics VALUES(1,2,0,1234.5)")
                    db.execute(f"PRAGMA application_id={INDEX_DATABASE[1]}")
                    db.execute(f"PRAGMA user_version={INDEX_DATABASE[2]}")
                duplicate_profile(profile,stage)
            migrate(stage)
            with closing(sql.connect(stage / "file-index.sqlite")) as db:
                self.assertEqual(db.execute("SELECT * FROM retired_file_analytics").fetchone(), (1,2,0,1234.5))
            with closing(sql.connect(profile / "file-index.sqlite")) as db:
                db.execute("PRAGMA application_id=23")
            with self.assertRaisesRegex(ValueError,"Несовместимая"):
                duplicate_profile(profile,root/"foreign")

    def test_trial_cannot_recreate_a_missing_module_database(self):
        from marvin.updates import transaction as tx
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            with closing(Store(profile, "edgpt")):
                pass
            existing = tx.database_files(profile)
            path = profile / "edgpt.sqlite"
            path.rename(profile / "original")
            with self.assertRaisesRegex(ValueError, "edgpt.sqlite"):
                tx.require_databases(profile, existing)
            with closing(Store(profile, "edgpt")):
                pass
            with self.assertRaisesRegex(ValueError, "заменена"):
                tx.require_databases(profile, existing)

    def test_forward_gaming_install_and_unknown_store_rejection(self):
        from marvin.updates import transaction as tx
        with tempfile.TemporaryDirectory() as temporary:
            profile, stage = Path(temporary) / "legacy", Path(temporary) / "stage"
            profile.mkdir()
            legacy = {key: value for key, value in SCHEMAS.items() if key != "gaming"}
            with patch.object(tx, "SCHEMAS", legacy):
                migrate(profile)
            duplicate_profile(profile, stage)
            before = tx.database_files(stage)
            migrate(stage)
            tx.require_databases(stage, before)
            self.assertTrue((stage / "gaming.sqlite").exists())
            self.assertFalse((profile / "gaming.sqlite").exists())
            with patch.object(tx, "SCHEMAS", legacy), self.assertRaisesRegex(tx.UpdateError, "gaming.sqlite"):
                migrate(stage)
            self.assertTrue((stage / "gaming.sqlite").exists())

    def test_oldest_and_previous_owner_schemas_migrate_on_copies(self):
        for previous in (False, True):
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                profile, stage = root / "user", root / "stage"
                profile.mkdir()
                for name, (identity, migrations) in SCHEMAS.items():
                    version = max(1, len(migrations) - 1) if previous else 1
                    with closing(sql.connect(profile / f"{name}.sqlite")) as db, db:
                        for statements in migrations[:version]:
                            for statement in statements:
                                db.execute(statement)
                        db.execute(f"PRAGMA application_id={identity}")
                        db.execute(f"PRAGMA user_version={version}")
                duplicate_profile(profile, stage)
                migrate(stage)
                for name, (_, migrations) in SCHEMAS.items():
                    with closing(sql.connect(stage / f"{name}.sqlite")) as db:
                        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(migrations))
                        self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                    with closing(sql.connect(profile / f"{name}.sqlite")) as db:
                        old_version = max(1, len(migrations) - 1) if previous else 1
                        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], old_version)

    def test_wal_unknown_files_policy_identity_and_failed_last_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile, stage = root / "user", root / "stage"
            profile.mkdir()
            (profile / "backups/manual").mkdir(parents=True)
            (profile / "backups/manual/game").write_bytes(b"archive")
            (profile / "access-policy.json").write_text('{"version":1,"allowed":["read"]}')
            (profile / "history.dat").write_bytes(os.urandom(256))
            with closing(Store(profile, "core")) as core:
                core.run(lambda db: db.execute("INSERT INTO audit VALUES (1,1,'example','one')"))
                with closing(sql.connect(profile / "system.sqlite")) as incompatible:
                    incompatible.execute("PRAGMA user_version=2147483647")
                duplicate_profile(profile, stage)
                with self.assertRaises(ValueError):
                    migrate(stage)
                self.assertEqual(core.run(lambda db: db.execute("SELECT event FROM audit").fetchone()[0]), "example")
            self.assertTrue((profile / "backups/manual/game").is_file())
            self.assertFalse((stage / "backups").exists())
            self.assertTrue((profile / "access-policy.json").samefile(stage / "access-policy.json"))
            self.assertEqual((profile / "history.dat").read_bytes(), (stage / "history.dat").read_bytes())
            with closing(sql.connect(stage / "core.sqlite")) as db:
                self.assertEqual(db.execute("SELECT event FROM audit").fetchone()[0], "example")


class CommitBoundary(unittest.TestCase):
    def test_committed_or_corrupt_profile_is_never_replaced(self):
        from marvin.updates import transaction as tx
        with tempfile.TemporaryDirectory() as directory:
            txn = Path(directory)
            live = txn / "live"
            live.mkdir()
            (live / "latest").write_text("new telemetry")
            original = txn / "profile"
            original.mkdir()
            (original / "old").write_text("prior history")
            tx.write(txn / "profile-inventory.json", tx.inventory(original))
            package = txn / "previous.nupkg"
            package.write_bytes(b"previous package")
            state = dict(old=dict(sha256=feed.digest(package)))
            with patch.object(tx, "JOURNAL", txn / "journal"), patch.object(tx, "PROFILE", live):
                tx.write(tx.JOURNAL, dict(phase="commit"))
                with self.assertRaisesRegex(ValueError, "принимает данные"):
                    tx.rollback(txn, state)
                tx.write(tx.JOURNAL, dict(phase="probe"))
                (original / "old").write_text("damaged")
                with self.assertRaisesRegex(ValueError, "целостность"):
                    tx.rollback(txn, state)
            self.assertEqual((live / "latest").read_text(), "new telemetry")
            self.assertTrue(original.is_dir())


class BackupRetention(unittest.TestCase):
    def test_locked_previous_backup_is_retried_before_next_update(self):
        from marvin.updates import transaction as tx
        from uuid import uuid4
        with tempfile.TemporaryDirectory() as directory, patch.object(tx, "WORK", Path(directory)):
            old, new = (tx.WORK / uuid4().hex for _ in range(2))
            for backup in (old, new):
                backup.mkdir()
                (backup / "profile").mkdir()
            manual = tx.WORK / "manual"
            manual.mkdir()
            tx.rotate(old)
            with patch.object(tx.shutil, "rmtree", side_effect=PermissionError("in use")):
                tx.rotate(new)
                with self.assertRaises(PermissionError):
                    tx.cleanup_retired()
            self.assertTrue(old.exists())
            tx.cleanup_retired()
            self.assertFalse(old.exists())
            self.assertTrue(new.is_dir() and manual.is_dir())
            self.assertEqual(tx.read(tx.WORK / "last.json"), {"id": new.name})


class InterruptedProfileSwitch(unittest.TestCase):
    def test_replay_after_each_directory_move(self):
        from contextlib import nullcontext
        from zipfile import ZipFile
        from marvin.updates import transaction as tx

        for boundary in ("before_switch", "saved_original", "candidate_live", "backups_moved", "rejected", "restored"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                current, live, txn = base / "current", base / "user", base / "transaction"
                for path in (current, live, txn, base / "packages"):
                    path.mkdir()
                (current / "VERSION.txt").write_text("v2.0.0")
                (current / "sq.version").write_text("candidate")
                (live / "history").write_text("previous records")
                (live / "backups").mkdir()
                (live / "backups/manual").write_text("large archive")
                tx.write(txn / "profile-inventory.json", tx.inventory(live))
                package = txn / "previous.nupkg"
                with ZipFile(package, "w") as archive:
                    archive.writestr("lib/app/Squirrel.exe", b"old updater")
                    archive.writestr("MarvinApp.nuspec", b"<package/>")
                old = dict(version="v1.0.0", filename="previous.nupkg", sha256=feed.digest(package))
                state = dict(old=old, new={"sha256": "failed hash"}, phase="switch")
                journal = base / "journal.json"
                tx.write(journal, state)
                if boundary != "before_switch":
                    live.rename(txn / "profile")
                if boundary in {"candidate_live", "backups_moved", "rejected", "restored"}:
                    live.mkdir()
                    (live / "history").write_text("candidate records")
                if boundary == "backups_moved":
                    (txn / "profile/backups").rename(live / "backups")
                if boundary in {"rejected", "restored"}:
                    live.rename(txn / "rejected-profile")
                if boundary == "restored":
                    (txn / "profile").rename(live)
                def apply(engine, previous):
                    self.assertEqual(engine.read_bytes(), b"old updater")
                    self.assertEqual(feed.digest(previous), old["sha256"])
                    (current / "VERSION.txt").write_text(old["version"])
                with (patch.multiple(tx, JOURNAL=journal, PROFILE=live, WORK=base, ROOT=base, CURRENT=current),
                      patch.object(tx, "locked_package", return_value=nullcontext()), patch.object(tx, "apply", apply)):
                    tx.rollback(txn, state)
                self.assertEqual((live / "history").read_text(), "previous records")
                self.assertEqual((live / "backups/manual").read_text(), "large archive")
                self.assertEqual((base / "Update.exe").read_bytes(), b"old updater")
                self.assertFalse(journal.exists())


class RunnerCleanup(unittest.TestCase):
    def test_locked_rolled_back_runner_survives_until_next_preparation(self):
        with tempfile.TemporaryDirectory() as root:
            txn = Path(root) / ("a" * 32)
            dll = txn / "runner/python/DLLs/_bz2.pyd"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(b"mapped")
            marker = txn / "rolled-back"
            marker.touch()
            with dll.open("rb"):
                if os.name == "nt":
                    tx.remove_preparation(txn)
                else:
                    error = PermissionError(13, "in use", str(dll))
                    error.winerror = 5
                    with patch.object(tx.shutil, "rmtree", side_effect=error):
                        tx.remove_preparation(txn)
                self.assertTrue(marker.exists() and dll.exists())
            tx.remove_preparation(txn)
            self.assertFalse(txn.exists())

    def test_cleanup_keeps_profile_and_propagates_other_errors(self):
        with tempfile.TemporaryDirectory() as root:
            txn = Path(root) / ("b" * 32)
            (txn / "profile").mkdir(parents=True)
            (txn / "rolled-back").touch()
            tx.remove_preparation(txn)
            (txn / "profile").rmdir()
            error = PermissionError(13, "denied", str(txn / "previous.nupkg"))
            error.winerror = 5
            with patch.object(tx.shutil, "rmtree", side_effect=error), self.assertRaises(PermissionError):
                tx.remove_preparation(txn)


class RestartAdmission(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(tx, WORK=self.root, JOURNAL=self.root/"transaction.json"))
        self.enterContext(patch.multiple(session, ROOT=self.root, ACTIVE=self.root/"active.json"))
        self.spawn = self.enterContext(patch.object(tx, "spawn_worker"))
        self.state = dict(owner=os.getpid(), started=tx.psutil.Process().create_time())

    def test_return_never_waits_behind_the_updater(self):
        with session.window_admission():
            with self.assertRaises(tx.AcceptanceBusy):
                tx.begin(self.root, self.state)
            with tx.exclusive(self.root / "entry.lock"):
                self.assertFalse(tx.JOURNAL.exists())
        session.ACTIVE.touch()
        with self.assertRaises(tx.AcceptanceBusy):
            tx.begin(self.root, self.state)
        self.spawn.assert_not_called()
        session.ACTIVE.unlink()
        tx.begin(self.root, self.state)
        self.spawn.assert_called_once()
        with self.assertRaises(tx.UpdateError), session.window_admission():
            self.fail("admitted after journal")
        with patch.object(tx, "installed", return_value=True), patch.object(session.subprocess, "Popen") as start:
            with self.assertRaisesRegex(ValueError, "обновления"):
                session.open_window("marvin", "0"*64)
            start.assert_not_called()

    def test_simultaneous_entry_has_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor

        barrier = threading.Barrier(2)
        done = threading.Event()

        def window():
            barrier.wait(5)
            try:
                with session.window_admission():
                    self.assertTrue(done.wait(5))
                    return True
            except tx.UpdateError:
                return False

        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(window)
            barrier.wait(5)
            try:
                tx.begin(self.root, self.state)
            except tx.AcceptanceBusy:
                pass
            finally:
                done.set()
            self.assertNotEqual(result.result(6), tx.JOURNAL.exists())
            self.assertEqual(self.spawn.called, tx.JOURNAL.exists())

    def test_reused_pid_and_different_owner_are_not_participants(self):
        proc = Mock(pid=47)
        proc.create_time.return_value = 10
        proc.exe.return_value = str(tx.CURRENT / "python/python.exe")
        with patch.object(tx.psutil, "Process", return_value=proc), patch.object(session, "_launch_identity") as identity:
            self.assertIsNone(tx.verified("runtime", [47, 9]))
            identity.assert_not_called()
            identity.side_effect = ["other", "owner"]
            self.assertIsNone(tx.verified("runtime", [47, 10]))
            identity.side_effect = ["owner", "owner"]
            self.assertIs(tx.verified("runtime", [47, 10]), proc)
            self.assertIsNone(tx.verified("panel", [47, 10]))

    def test_final_guard_is_bounded_and_excludes_runner(self):
        from marvin.updates.result import diagnostic
        from types import SimpleNamespace
        images = [self.root / "runner/python/python.exe", tx.CURRENT / "python/python.exe",
                  *[tx.CURRENT / "private-token.exe"]*10]
        processes = [SimpleNamespace(pid=i, info=dict(exe=str(path), create_time=i+1)) for i, path in enumerate(images, 1)]
        with patch.object(tx.psutil, "process_iter", return_value=processes):
            with self.assertRaises(tx.ProcessBlocker) as raised:
                tx.wait_for_exit({})
        op_id = "a"*32
        tx.record_error(raised.exception, "copy", op_id)
        saved = tx.read(self.root / "error.json")
        self.assertEqual(saved["operation"], op_id)
        self.assertEqual(len(saved["blockers"]), 8)
        self.assertEqual(saved["blockers"][0]["pid"], 2)
        state = dict(old=dict(version="v0.1.1"), new=dict(version="v0.1.2"), blockers=saved["blockers"])
        op = tx.operation(self.root / op_id, state, "copy", "deferred")
        op["blockers"][1].update(role="private", exe="C:/private", expired=True)
        report = diagnostic(op, "Повторите")
        self.assertIn("срок истёк", report)
        self.assertEqual(report.count("current_busy"), 8)
        self.assertNotIn("private", report + str(saved))
        self.assertNotIn(str(self.root), report + str(saved))
