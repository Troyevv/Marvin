"""PR switch safety. Every profile belongs to the test."""
from contextlib import closing
from pathlib import Path
import queue
import hashlib
import tempfile
import unittest
from unittest.mock import patch, Mock

import pysqlite3 as sql
from marvin.core.storage import SCHEMAS, Store
from marvin.pr_testing import artifacts, session, compatibility
from marvin.updates import transaction as tx


class Preflight(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "user"
        self.profile.mkdir()
        self.enterContext(patch.multiple(tx, PROFILE=self.profile, WORK=self.root, JOURNAL=self.root/"journal"))
        self.enterContext(patch.multiple(session, ROOT=self.root, REPORT=self.root/"report.json",
                                         ACTIVE=self.root/"active", RETURN=self.root/"return"))
        self.bundle = self.root/"portable"
        self.package = self.bundle/"python/Lib/site-packages/marvin"
        (self.package/"pr_testing").mkdir(parents=True)
        (self.package/"pr_testing/isolation.py").write_text("DOT_EVENTS_ISOLATION = 1")
        self.build = artifacts.Build(pr=197, title="Private", head="b"*40, revision="a"*40, merge="a"*40,
            run=2, artifact=3, checksum="sha256:"+"c"*64, size=1, date="2026-12-13",
            name="Marvin-v0.1.0-acceptance.677-Windows-x64-attempt-1")
        self.build = self.build.model_copy(update={"checksum": "sha256:" + hashlib.sha256(b"a").hexdigest()})
        cached = self.root / "cache" / self.build.revision / (self.build.checksum[7:] + ".zip")
        cached.parent.mkdir(parents=True)
        cached.write_bytes(b"a")
        (self.bundle / "REVISION.txt").write_text(self.build.revision,encoding="ascii")
        self.db = self.enterContext(closing(sql.connect(self.profile/"edgpt.sqlite")))
        self.db.execute("pragma application_id=0x4D5602")
        self.db.execute("pragma user_version=6")
        self.db.execute("pragma journal_mode=WAL")
        self.db.execute("pragma user_version=7")

    def declare(self, count):
        module = self.package/"edgpt"
        module.mkdir(exist_ok=True)
        (module/"descriptor.py").write_text("raise RuntimeError('must never execute')\nSCHEMA = (0x4D5602, ("
                                            + "MIGRATION,"*count + "))\nDESCRIPTOR = Manifest('edgpt', 1, schema=SCHEMA)")

    def test_wal_rejected_before_handoff_and_reported(self):
        self.declare(6)
        before = tx.inventory(self.profile)
        with patch.object(session.ipc, "request") as ipc, patch.object(session, "restore_product") as restart:
            with self.assertRaisesRegex(ValueError, "acceptance.677.*EDGPT.*6.*7"):
                session.run_session((self.build,self.bundle),queue.Queue(),"x"*64,lambda _: None)
            ipc.assert_not_called()
            restart.assert_not_called()
        self.assertFalse(session.ACTIVE.exists())
        self.assertEqual(tx.inventory(self.profile),before)
        report = session.REPORT.read_text(encoding="utf-8")
        self.assertIn("EDGPT",report)
        self.assertNotIn(str(self.root), report)
        self.assertNotIn("Private", report)

    def test_known_unknown_and_copy_only_migration(self):
        self.assertIn("EDGPT", session.preflight(self.build,self.bundle))
        self.declare(7)
        self.assertEqual(session.preflight(self.build,self.bundle),"")
        self.declare(8)
        self.assertEqual(session.preflight(self.build,self.bundle),"")
        self.assertEqual(self.db.execute("pragma user_version").fetchone()[0],7)
        with closing(Store(self.profile,"core")):
            pass
        copy = self.root/"copy"
        session.copy_profile(self.profile,copy)
        schema = {"edgpt": (0x4D5602, ((),)*7+(("create table migrated(n)",),))}
        with closing(Store(copy,"edgpt",schemas=schema)) as store:
            self.assertEqual(store.db.execute("pragma user_version").fetchone()[0],8)
        self.assertEqual(self.db.execute("pragma user_version").fetchone()[0],7)

    def test_open_failure_names_only_missing_stores(self):
        child = Mock()
        child.poll.return_value = None
        with patch.object(session,"launch_test",return_value=child), patch.object(session,"stop_test") as stop, \
                patch.object(session.ipc,"request",return_value={"storage":[{"name":"core"}]}):
            with self.assertRaisesRegex(ValueError,"EDGPT"):
                session.monitor(self.build,self.bundle,self.profile,8765,{"core","edgpt"},queue.Queue(),lambda _: None)
            stop.assert_called_once()

    def test_local_declarations_match_core_catalog(self):
        root = Path(session.__file__).resolve().parents[1]
        for name,(identity,migrations) in SCHEMAS.items():
            self.assertEqual(compatibility.schema_limit(root,name), (identity,len(migrations)), name)

    def test_recheck_blocks_switch_and_keeps_test_a(self):
        from marvin.pr_testing.window import Acceptance
        self.declare(7)
        panel = Acceptance("token","marvin",self.root)
        panel.running = True
        panel.active_build = "Тестовый режим · PR #1 · acceptance.1"
        panel.build = self.build
        panel.pending = self.build, self.bundle, False, False, ""
        self.db.execute("pragma user_version=8")
        with patch.object(session,"run_session") as run, patch.object(panel,"background",side_effect=lambda fn: fn()):
            with self.assertRaises(session.StorageError) as raised:
                panel.confirm()
            panel.failure(raised.exception)
            self.assertIn("EDGPT", panel.diagnostic)
            self.assertTrue(panel.active)
            self.assertTrue(panel.incoming.empty())
            run.assert_not_called()
            self.assertFalse(session.RETURN.exists())

    def test_prepare_b_needs_explicit_confirmation(self):
        from marvin.pr_testing.window import Acceptance
        self.declare(7)
        panel = Acceptance("token","marvin",self.root)
        panel.running = True
        panel.active_build = "Тестовый режим · PR #1 · acceptance.1"
        panel.set_rows([dict(build=self.build.model_dump(),canLaunch=True,ready=True)])
        def prepare(build,root,target,notify,**kwargs):
            import shutil
            shutil.copytree(self.bundle,target)
        with patch.object(artifacts,"prepare",side_effect=prepare), patch.object(artifacts,"recheck") as check, \
                patch.object(panel,"background",side_effect=lambda fn: fn()):
            panel.accept(0)
            self.assertTrue(panel.ready)
            self.assertTrue(panel.incoming.empty())
            self.assertTrue(panel.active)
            panel.confirm()
            panel.confirm()
            self.assertEqual(check.call_count,2)
            self.assertEqual(panel.incoming.get_nowait()[0],self.build)
            self.assertTrue(panel.incoming.empty())

    def test_protected_review_is_local_single_use_and_rechecked_before_switch(self):
        import shutil
        from marvin.pr_testing.window import Acceptance
        self.declare(7)
        panel = Acceptance("token", "marvin", self.root)
        self.addCleanup(panel.review.close)
        panel.set_rows([dict(build=self.build.model_dump(), canLaunch=False, ready=False,
                             ownerReview=dict(fingerprint="a"*64))])
        def prepare(build, root, target, notify, **kwargs):
            shutil.copytree(self.bundle, target)
        with (patch.object(artifacts, "prepare", side_effect=prepare),
              patch.object(artifacts, "recheck") as check, patch.object(session, "run_session") as run,
              patch.object(panel, "background", side_effect=lambda fn: fn())):
            panel.accept(0)
            panel.confirmReview(0, "b"*64)
            panel.running = True
            panel.confirmReview(0, "a"*64)
            panel.running = False
            check.assert_not_called()
            panel.confirmReview(0, "a"*64)
            self.assertTrue(panel.ready)
            panel.cancel()
            panel.accept(0)
            self.assertFalse(panel.ready)
            panel.confirmReview(0, "a"*64)
            check.side_effect = artifacts.SelectionChanged("Архив изменился")
            with self.assertRaises(artifacts.SelectionChanged) as error:
                panel.confirm()
            panel.failure(error.exception)
            self.assertFalse(panel.ready)
            run.assert_not_called()
            self.assertEqual(len(check.call_args_list), 3)
            for call in check.call_args_list:
                self.assertEqual(call.args, (self.build, "a"*64))
            check.side_effect = None
            panel.confirmReview(0, "a"*64)
            run.assert_not_called()
            panel.confirm()
            run.assert_called_once()
            self.assertIsNone(panel.pending)

    def test_cancel_during_download_preserves_existing_cache(self):
        old = self.root/"cache"/"previous.zip"
        old.parent.mkdir(exist_ok=True)
        old.write_bytes(b"saved")
        build = self.build.model_copy(update={"size":8,"checksum":"sha256:"+"f"*64})
        progress = []
        transfer = artifacts.Transfer(8,lambda n,total:progress.append((n,total)))
        def download(path,out):
            out.write(b"123")
            out.cancel()
            out.write(b"45678")
        with patch.object(artifacts,"github",side_effect=download), self.assertRaises(artifacts.Cancelled):
            artifacts.prepare(build,self.root,self.root/"target",lambda _:None,transfer=transfer)
        self.assertEqual(progress,[(3,8)])
        self.assertFalse((self.root/"target").exists())
        self.assertEqual(old.read_bytes(),b"saved")
        self.assertEqual(len(list((old.parent/build.revision).iterdir())),1)

    def test_launch_failure_keeps_catalog_and_retry_uses_fresh_queue(self):
        import shutil
        from marvin.pr_testing.window import Acceptance
        self.declare(7)
        panel = Acceptance("token", "marvin", self.root)
        self.addCleanup(panel.review.close)
        panel.set_rows([dict(build=self.build.model_dump(), canLaunch=True, ready=True)])
        panel.build = self.build.model_copy(update={"pr": 198})
        panel.incoming.put(None)
        close = Mock()
        panel.closeRequested.connect(close)
        with session.window_admission():
            panel.finish(("Ошибка запуска", True, True))
            self.assertIn("Ошибка запуска", panel.status)
            self.assertIn("Выберите другую", panel.diagnostic)
            self.assertTrue(panel.launchFailed)
            self.assertFalse(panel.running or panel.busy or panel.complete)
            close.assert_not_called()
            with self.assertRaises(tx.AcceptanceBusy), tx.exclude_acceptance():
                self.fail("update admitted with launch error open")

            def prepare(build, root, target, notify, **kwargs):
                shutil.copytree(self.bundle, target)
            with (patch.object(artifacts, "prepare", side_effect=prepare), patch.object(artifacts, "recheck"),
                  patch.object(panel, "background", side_effect=lambda fn: fn()), patch.object(session, "run_session") as run):
                panel.validated.emit((panel.build, self.bundle, False, None))
                run.assert_not_called()
                panel.accept(0)
                self.assertTrue(panel.ready)
                run.assert_not_called()
                panel.confirm()
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0][0], self.build)
                self.assertTrue(run.call_args.args[1].empty())
                close.assert_called_once()
        self.assertFalse((session.ROOT / "session.lock").exists())

    def test_failed_return_and_manual_verification(self):
        from marvin.pr_testing.window import Acceptance
        panel = Acceptance("token","marvin",self.root)
        panel.build = self.build
        panel.finish(("Не подтверждено",False,True))
        self.assertTrue(panel.unconfirmed)
        self.assertIn("ярлык", panel.diagnostic)
        self.assertNotIn("Private",panel.diagnostic)
        tx.write(session.REPORT,dict(product_ready=False,builds=[]))
        with patch.object(session.ipc,"request",side_effect=[{"ui_pid":11,"mcp":"listening",
                "updates":{"enabled":True}},{}]) as request, patch.object(panel,"background",side_effect=lambda fn: fn()):
            panel.retryReturn()
            self.assertFalse(panel.unconfirmed)
            self.assertTrue(tx.read(session.REPORT)["product_ready"])
            self.assertEqual([x.args[1] for x in request.call_args_list],["status","open_ui"])

    def test_closed_database_with_wal_without_shm(self):
        import shutil
        copy = self.root/"standalone.sqlite"
        shutil.copyfile(self.profile/"edgpt.sqlite",copy)
        shutil.copyfile(self.profile/"edgpt.sqlite-wal",str(copy)+"-wal")
        before = tx.inventory(self.root)
        self.assertEqual(compatibility.read_version(copy),(0x4D5602,7))
        self.assertFalse(Path(str(copy)+"-shm").exists())
        self.assertEqual(tx.inventory(self.root),before)


class GithubRoute(unittest.TestCase):
    def setUp(self):
        import os
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(tx, "PROFILE", self.profile))
        self.enterContext(patch.dict(os.environ, {"https_proxy": "http://inherited.invalid", "NO_PROXY": "*",
                                                  "All_Proxy": "old", "HTTP_PROXY": "old"}))
        self.enterContext(patch.object(artifacts.shutil, "which", return_value="gh"))

    def configure(self, mode):
        from marvin.core.config import save, Settings, Route
        save(self.profile, Settings(route=Route(mode=mode, host="::1", port=7777)))

    def test_gh_metadata_and_stream_use_explicit_route_in_both_processes(self):
        import io
        import os
        import subprocess
        from marvin.core import ordinary
        for mode in ("direct", "http", "socks5"):
            self.configure(mode)
            for admin in (False, True):
                result = subprocess.CompletedProcess([], 0, b"{}", b"")
                with (patch.object(ordinary, "elevated", return_value=admin),
                      patch.object(subprocess, "Popen") as start,
                      patch.object(subprocess, "run", return_value=result) as run):
                    if admin:
                        with self.assertRaises(PermissionError):
                            artifacts.github("pulls")
                        start.assert_not_called()
                        run.assert_not_called()
                        continue
                    child = start.return_value.__enter__.return_value
                    child.stdout = io.BytesIO(b"ok")
                    child.wait.return_value = 0
                    artifacts.github("pulls")
                    transfer = artifacts.Transfer(2, lambda *_: None)
                    transfer.file = io.BytesIO()
                    artifacts.github("actions/artifacts/3/zip", transfer)
                    envs = [run.call_args.kwargs.get("env"), start.call_args.kwargs.get("env")]
                    self.assertEqual(len(envs), 2)
                    for env in envs:
                        self.assertIsNotNone(env)
                        expected = {"NO_PROXY": "*"} if mode == "direct" else {
                            key: mode + "://[::1]:7777" for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
                        keys = {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"}
                        self.assertEqual({k: v for k, v in env.items() if k.upper() in keys}, expected)
                    self.assertEqual(os.environ["NO_PROXY"], "*")

    def test_update_http_and_invalid_settings_never_fall_back(self):
        from marvin.updates import feed
        for mode in ("direct", "http", "socks5"):
            self.configure(mode)
            with patch.object(feed.httpx, "Client") as http:
                feed.client()
                options = http.call_args.kwargs
                self.assertIs(options.get("trust_env"), False)
                self.assertEqual(options["proxy"], None if mode == "direct" else mode + "://[::1]:7777")
                self.assertTrue(options["follow_redirects"])
                self.assertIn(feed.github_url, options["event_hooks"]["request"])
        (self.profile/"settings.json").write_text('{"route":{"mode":"invalid"}}')
        with patch.object(artifacts.subprocess, "run") as run, patch.object(feed.httpx, "Client") as http:
            for request in (feed.client, lambda: artifacts.github("pulls")):
                with self.assertRaisesRegex(feed.UpdateError, "маршрут"):
                    request()
            http.assert_not_called()
            run.assert_not_called()

    def test_proxy_failure_does_not_retry_or_expose_redirect(self):
        from marvin.core import ordinary
        from marvin.pr_testing.window import Acceptance
        self.configure("socks5")
        failure = Mock(returncode=1, stderr=b'HTTP 502 https://example.invalid/?sig=private')
        with (patch.object(ordinary, "elevated", return_value=False),
              patch.object(artifacts.subprocess, "run", return_value=failure) as run):
            with self.assertRaises(artifacts.GithubError) as error:
                artifacts.github("pulls")
            run.assert_called_once()
        panel = Acceptance("token", "marvin", self.profile)
        panel.failure(error.exception)
        self.assertIn("HTTP 502", panel.diagnostic)
        self.assertIn("прокси", panel.diagnostic)
        self.assertNotIn("private", panel.diagnostic)

    def test_slow_stream_only_times_out_when_bytes_stop(self):
        import io
        import threading
        import time

        transfer = artifacts.Transfer(8, lambda *_: None)
        transfer.file = io.BytesIO()
        child = Mock()
        child.wait.return_value = 0
        parts = iter([b"x"] * 8 + [b""])
        def slow_read(_):
            time.sleep(.08)
            return next(parts)
        child.stdout.read1.side_effect = slow_read
        with patch.object(artifacts, "ZIP_IDLE_SECONDS", .45):
            result = artifacts.receive_zip(child, transfer)
        child.kill.assert_not_called()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(transfer.file.getvalue(), b"xxxxxxxx")
        self.assertIsNone(transfer.process)

        transfer = artifacts.Transfer(8, lambda *_: None)
        transfer.file = io.BytesIO()
        killed = threading.Event()
        child.kill.side_effect = killed.set
        def stalled_read(_):
            self.assertTrue(killed.wait(5))
            return b""
        child.stdout.read1.side_effect = stalled_read
        with patch.object(artifacts, "ZIP_IDLE_SECONDS", .05), self.assertRaisesRegex(artifacts.GithubError, "не поступали"):
            artifacts.receive_zip(child, transfer)
        child.kill.assert_called_once()
        self.assertIsNone(transfer.process)
