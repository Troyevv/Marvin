import hashlib
import io
import os
from pathlib import Path
import queue
import tempfile
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PySide6.QtCore import QCoreApplication

from marvin.core.catalog import CATALOG
from marvin.core.storage import SCHEMAS, Store
from marvin.mcp.policy import PolicyFiles
from marvin.pr_testing import artifacts, session
from marvin.updates import transaction as tx


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = QCoreApplication.instance() or QCoreApplication([])

    def package(self, extra=None, revision=None):
        head = 'a' * 40
        filename = 'Marvin-v0.1.0-acceptance.12-Windows-x64'
        archive = io.BytesIO()
        rev = ((revision or head) + '\r\n').encode()
        with ZipFile(archive, 'w') as bundle:
            bundle.writestr('Marvin.exe', b'fixture')
            bundle.writestr('REVISION.txt', rev)
            if extra:
                bundle.writestr(extra, b'fixture')
        package = self.root / 'artifact.zip'
        with ZipFile(package, 'w') as outer:
            raw = archive.getvalue()
            # zipfile normally canonicalizes backslashes in names on Windows.
            if extra == 'bad\\child':
                raw = raw.replace(b'bad/child', b'bad\\child')
            outer.writestr(filename + '.zip', raw)
            outer.writestr('REVISION.txt', rev)
            outer.writestr('SHA256SUMS.txt', f'{hashlib.sha256(raw).hexdigest()}  {filename}.zip\r\n'
                           f'{hashlib.sha256(rev).hexdigest()}  REVISION.txt\r\n')
        build = artifacts.Build(pr=2, title='Тест', head=head, merge=None, revision=head, run=3,
                                artifact=4, checksum='sha256:' + tx.digest(package), size=package.stat().st_size,
                                name=filename+'-attempt-1', date='2026-12-01')
        return build, package

    def test_partial_gate_rerun_uses_artifact_of_tested_merge(self):
        head, built, newer = 'a'*40, 'b'*40, 'c'*40
        pr = dict(number=85, title='QA', head={'sha': head}, merge_commit_sha=newer)
        gate = dict(path=artifacts.GATE, id=10, name='PR CI', status='completed', conclusion='success',
                    run_attempt=2, run_number=7, head_sha=head, head_repository={'full_name': artifacts.REPO},
                    pull_requests=[dict(number=85, head={'sha': head})],
                    referenced_workflows=[dict(path=f'{artifacts.REPO}/{artifacts.PACKAGE}@{built}',
                                               ref='refs/pull/85/merge', sha=built)])
        item = dict(id=100, name='Marvin-v0.1.0-acceptance.7-Windows-x64-attempt-1', expired=False,
                    digest='sha256:' + 'd'*64, size_in_bytes=42, created_at='2026-12-04')
        with patch.object(artifacts, 'pages', side_effect=[[gate], [item]]):
            selected, reason = artifacts.selection(pr)
        self.assertEqual(reason, '')
        self.assertEqual((selected.head, selected.merge, selected.revision, selected.artifact), (head, built, built, 100))

    def test_offline_cache_and_revision(self):
        build, package = self.package()
        def download(path, out):
            self.assertEqual(path, 'actions/artifacts/4/zip')
            out.write(package.read_bytes())
        with patch.object(artifacts, 'github', side_effect=download) as api:
            artifacts.prepare(build, self.root, self.root/'a', lambda _: None)
            (self.root/'a/Marvin.exe').write_text('changed by candidate')
            artifacts.prepare(build, self.root, self.root/'b', lambda _: None)
            api.assert_called_once()
        with patch.object(artifacts, 'github', side_effect=ConnectionError('offline')):
            saved, = artifacts.catalog(self.root)
            self.assertTrue(saved['cached'])
            self.assertEqual(saved['build'], build.model_dump())
        self.assertEqual((self.root/'b/Marvin.exe').read_bytes(), b'fixture')
        with self.assertRaisesRegex(ValueError, 'ревизия'):
            artifacts.unpack(build.model_copy(update={'revision': 'b'*40}), package, self.root/'bad')
        with package.open('ab') as stream:
            stream.write(b'!')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            artifacts.unpack(build, package, self.root/'bad')

    def test_unsafe_windows_member_rejected_before_extraction(self):
        for member in ['../escape', 'a:stream', 'nul.txt', 'q/../q', 'bad\\child', 'MARVIN.EXE']:
            with self.subTest(member=member):
                build, package = self.package(extra=member)
                with self.assertRaisesRegex(ValueError, 'путь'):
                    artifacts.unpack(build, package, self.root/'bad')
                self.assertFalse((self.root/'bad').exists())

    def test_snapshot_includes_wal_and_preserves_only_durable_authority(self):
        source, target = self.root/'product', self.root/'candidate'
        source.mkdir()
        stores = {}
        for name in SCHEMAS:
            stores[name] = Store(source, name)
            self.addCleanup(stores[name].close)
        stores['dot'].db.execute("INSERT INTO settings VALUES ('device','\"owner\"')")
        stores['dot'].db.execute("INSERT INTO briefing_requests(id,created,expires,state,day,trigger,max_attempts,retry_at,token_hash) "
                                 "VALUES('test',0,9999999999,'retry','day','startup',2,0,'old')")
        stores['dot'].db.commit()
        self.assertTrue((source/'dot.sqlite-wal').stat().st_size)
        path = source/'access-policy.json'
        rights = {'dot_events', 'codex', 'read'}
        PolicyFiles(path, CATALOG.bindings).save(rights)
        from marvin.mcp.access import LocalAccess
        local = LocalAccess(source)
        local.restore_policy()
        read_id = local.grant_identity("read")
        grant_ids = PolicyFiles(path, CATALOG.bindings).saved.grant_ids
        (source/'instance.json').write_text('fixture')
        (source/'key-tunnel_test.dpapi').write_bytes(b'sealed test bytes')
        before = tx.inventory(source)
        session.copy_profile(source, target)
        self.assertEqual(tx.inventory(source), before)
        self.assertFalse((target/'instance.json').exists())
        self.assertEqual((target/'key-tunnel_test.dpapi').read_bytes(), b'sealed test bytes')
        self.assertFalse(os.path.samefile(path, target/'access-policy.json'))
        copied = PolicyFiles(target/'access-policy.json', CATALOG.bindings)
        self.assertEqual(copied.allowed, rights)
        self.assertEqual(copied.saved.grant_ids, grant_ids)
        self.assertEqual(copied.grant_ids["read"], read_id)
        copied.save(set())
        self.assertEqual(PolicyFiles(path, CATALOG.bindings).allowed, rights)
        with closing(Store(target, 'dot')) as dot:
            self.assertIsNone(dot.db.execute("SELECT value FROM settings WHERE name='device'").fetchone())
            self.assertEqual(stores['dot'].db.execute("SELECT value FROM settings WHERE name='device'").fetchone()[0], '"owner"')
            self.assertEqual(tuple(dot.db.execute("SELECT state,token_hash FROM briefing_requests").fetchone()), ('cancelled', None))
        self.assertEqual(stores['dot'].db.execute("SELECT state FROM briefing_requests").fetchone()[0], 'retry')
        self.assertEqual(set(tx.database_files(source)), set(tx.database_files(target)))

    def test_shortcut_requests_return_or_recovers_abandoned_session(self):
        with patch.multiple(session, ROOT=self.root, ACTIVE=self.root/'active.json', RETURN=self.root/'return'):
            tx.write(session.ACTIVE, {'id': 'old'})
            with tx.exclusive(self.root/'session.lock'):
                self.assertTrue(session.installed_entry())
                self.assertTrue(session.RETURN.exists())
            self.assertFalse(session.installed_entry())
            self.assertFalse(session.ACTIVE.exists())

    def legacy_package(self):
        from pr_session_cycle import legacy_tunnel
        bundle = self.root / "bundle"
        package = bundle / "python/Lib/site-packages/marvin"
        (package / "core").mkdir(parents=True)
        legacy_tunnel(package / "core/tunnel.py")
        return bundle

    def test_leftover_bundle_cannot_block_next_window(self):
        from marvin.pr_testing import window
        import shutil

        old = self.root / "session-ya0qzn47"
        (old / "2/python").mkdir(parents=True)
        exe = old / "2/Marvin.exe"
        exe.write_bytes(b"fixture")
        (self.root / "cache").mkdir()
        tx.write(self.root / "acceptance.json", {"product_ready": True})
        remove = shutil.rmtree
        def busy(path, *args, **kwargs):
            if Path(path) == old:
                raise PermissionError(13, "sharing violation", str(exe))
            return remove(path, *args, **kwargs)

        with (patch.multiple(session, ROOT=self.root, RETURN=self.root/"return"),
              patch.object(tx, "installed", return_value=True),
              patch.object(window, "QApplication") as app,
              patch.object(window, "QTimer"), patch.object(window, "QQmlApplicationEngine") as engine,
              patch.object(window.sys, "stdin", buffer=io.BytesIO(b"0"*64)),
              patch.object(window.sys, "argv", ["window", "marvin"]),
              patch.object(window.sys, "stdout", buffer=io.BytesIO()),
              patch.object(shutil, "rmtree", side_effect=busy)):
            for _ in range(2):
                window.main()
                self.assertFalse((self.root / "session.lock").exists())
            self.assertEqual(engine.return_value.load.call_count, 2)
            self.assertEqual(app.return_value.exec.call_count, 2)
        self.assertTrue(exe.exists())
        self.assertTrue((self.root / "cache").is_dir())
        self.assertTrue(tx.read(self.root / "acceptance.json")["product_ready"])

    def test_stale_cleanup_reports_locked_file_then_retries_safely(self):
        from marvin.pr_testing.window import Acceptance
        import shutil

        old = self.root / "session-ya0qzn47"
        (old / "2/python").mkdir(parents=True)
        binary = old / "2/python/python.exe"
        binary.write_bytes(b"synthetic")
        current = self.root / "session-aabbccdd"
        current.mkdir()
        (current / "1").mkdir()
        panel = Acceptance("token", "marvin", current)
        with (patch.object(session, "ROOT", self.root),
              patch.object(artifacts, "catalog", return_value=[{}]),
              patch.object(panel, "background", side_effect=lambda fn: fn())):
            with closing(binary.open("rb")):
                if os.name == "nt":
                    # Windows denies deletion of the open image (no FILE_SHARE_DELETE).
                    panel.refresh()
                else:
                    with patch.object(shutil, "rmtree", side_effect=PermissionError(13, "private")):
                        panel.refresh()
                self.assertIn("cleanup/", panel.status)
                self.assertTrue(panel.builds)
                self.assertTrue(binary.is_file())
                code = tx.read(self.root / "diagnostic.json")["error"]
                print("PR_CLEANUP", code, flush=True)
                self.assertNotIn(str(old), code)
                if os.name == "nt":
                    self.assertIn(int(code.split("/")[-1]), (5, 32))
            panel.refresh()
            self.assertFalse(old.exists())
            self.assertTrue((current / "1").is_dir())
            self.assertNotIn("cleanup/", panel.status)

    def test_cleanup_respects_live_runtime_and_unrelated_paths(self):
        root = self.root / "session-aabbccdd"
        profile = root / "profile"
        profile.mkdir(parents=True)
        for name in ("cache", "retained-aabbccdd", "session-backups"):
            path = self.root / name
            path.mkdir()
            (path / "1").mkdir()
        with patch.object(session, "ROOT", self.root):
            with tx.exclusive(profile / "runtime.lock"):
                self.assertTrue(session.cleanup(root))
                self.assertTrue(profile.exists())
            session.cleanup(root)
            self.assertFalse(root.exists())
            for path in list(self.root.iterdir()):
                if path.is_dir():
                    session.cleanup(path)
                    self.assertTrue((path / "1").exists())

    def test_real_pr_window_survives_stale_session_and_reopens(self):
        import subprocess
        import sys

        root = self.root / "Marvin/pr-testing"
        root.mkdir(parents=True)
        old = root / "session-ya0qzn47"
        (old / "2/python").mkdir(parents=True)
        binary = old / "2/Marvin.exe"
        binary.write_bytes(b"synthetic")
        env = dict(os.environ, LOCALAPPDATA=str(self.root), QT_QPA_PLATFORM="offscreen",
                   QT_QUICK_BACKEND="software")
        script = Path(__file__).with_name("pr_session_cycle.py")
        def run():
            proc = subprocess.Popen([sys.executable, str(script), "marvin"], env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                with proc.stdin:
                    proc.stdin.write(b"0"*64)
                with proc.stdout:
                    session._startup(proc)
                self.assertEqual(proc.wait(timeout=20), 0)
                self.assertFalse((root / "session.lock").exists())
                return tx.read(self.root / "Marvin/probe.json")["note"]
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        with binary.open("rb"):
            status = run()
            if os.name == "nt":
                self.assertIn("cleanup/", status)
        self.assertNotIn("cleanup/", run())
        self.assertFalse(old.exists())

    def test_ready_pipe_does_not_wait_for_supervisor_exit(self):
        import subprocess
        import sys
        child = subprocess.Popen([sys.executable, "-I", "-c",
            "import sys; print('ready',flush=True); sys.stdin.read()"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            session._startup(child)
            self.assertIsNone(child.poll())
        finally:
            child.communicate(timeout=10)

    def test_child_exit_before_window_is_visible_to_panel(self):
        with (patch.object(tx, "installed", return_value=True),
              patch.object(session, "ROOT", self.root),
              patch.object(session.subprocess, "Popen") as start):
            child = start.return_value
            child.stdin = io.BytesIO()
            child.stdout = io.BytesIO()
            child.poll.return_value = 67
            with self.assertRaisesRegex(ValueError, "67"):
                session.open_window("marvin", "a"*64)
            self.assertNotIn("a"*64, str(start.call_args))

    def test_legacy_warning_can_cancel_before_switching_or_queueing(self):
        from marvin.pr_testing.window import Acceptance, QMessageBox
        window = Acceptance("token", "marvin", self.root)
        bundle = self.legacy_package()
        self.assertTrue(session.local_only(bundle))
        build = Mock(pr=137, revision="a"*40)
        for active in (False, True):
            window.running = active
            with (patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No) as warning,
                  patch.object(window, "background") as start):
                window.switch((build, bundle, True))
                warning.assert_called_once()
                start.assert_not_called()
                self.assertTrue(window.incoming.empty())
                self.assertEqual(window.running, active)

    def test_unknown_package_is_refused_before_handoff(self):
        with (patch.object(session.ipc, "request", side_effect=AssertionError("premature handoff")) as ipc,
              patch.multiple(session, ROOT=self.root, ACTIVE=self.root/"active", RETURN=self.root/"return", REPORT=self.root/"report"),
              patch.multiple(tx, WORK=self.root, JOURNAL=self.root/"journal"),
              patch.object(session, "restore_product")):
            with self.assertRaisesRegex(ValueError, "изоляц"):
                session.run_session((Mock(), self.root), queue.Queue(), "a"*64, lambda _: None)
            ipc.assert_not_called()
            self.assertFalse(session.ACTIVE.exists())

    def test_legacy_copy_excludes_tunnel_and_pending_reconnect(self):
        from marvin.core.config import load
        source = self.root / "source"
        source.mkdir()
        self.enterContext(closing(Store(source, "core")))
        for name in ("settings.json", "settings.previous.json", "connection-commit.json"):
            tx.write(source/name, {"tunnel_id":"tunnel_fixture", "connect_at_start":True})
        (source/"key-tunnel_fixture.dpapi").write_bytes(b"fixture")
        (source/"tunnel-profiles").mkdir()
        (source/"tunnel-profiles/marvin.yaml").write_bytes(b"old")
        before = tx.inventory(source)
        bundle = self.legacy_package()
        seen = []
        def handoff(profile, op, **fields):
            (self.root/(fields["session"]+".stopped")).touch()
            return {"port":12345,"stores":["core"]}
        def monitor(build, bundle, profile, *args):
            self.assertFalse(load(profile).connect_at_start)
            self.assertFalse(load(profile).tunnel_id)
            self.assertFalse(list(profile.glob("key-*.dpapi")))
            self.assertFalse((profile/"connection-commit.json").exists())
            self.assertFalse((profile/"settings.previous.json").exists())
            from marvin.core import tunnel
            client = tunnel.Tunnel(profile, 12345, "fixture")
            with (patch.object(tunnel, "resolve", return_value=(Mock(path="test-client"), [])),
                  patch.object(tunnel, "cli") as init, patch.object(tunnel, "spawn") as spawn):
                client.start(load(source))
                self.assertIn("FileExistsError", client.error)
                init.assert_not_called()
                spawn.assert_not_called()
            seen.append(True)
        with (patch.multiple(session, ROOT=self.root, ACTIVE=self.root/"active", RETURN=self.root/"return",
                             REPORT=self.root/"result.json"),
              patch.multiple(tx, PROFILE=source, WORK=self.root, JOURNAL=self.root/"journal"),
              patch.object(session.ipc, "request", side_effect=handoff),
              patch.object(session, "monitor", side_effect=monitor),
              patch.object(session, "restore_product") as launch):
            build = Mock(pr=137, head="a"*40, revision="b"*40, artifact=1)
            session.run_session((build,bundle), queue.Queue(), "a"*64, lambda _: None)
            launch.assert_called_once_with(12345)
        self.assertEqual(seen, [True])
        self.assertEqual(before, tx.inventory(source))

    def test_failure_after_shutdown_reopens_only_the_original(self):
        self.root.joinpath('profile').mkdir()
        self.root.joinpath('updates').mkdir()
        def handoff(profile, op, **fields):
            self.assertEqual((profile, op), (tx.PROFILE, 'pr_handoff'))
            (self.root/(fields['session']+'.stopped')).touch()
            return {'stores': ['core'], 'port': 12345}
        with (patch.multiple(session, ROOT=self.root, ACTIVE=self.root/'active.json', RETURN=self.root/'return',
                             REPORT=self.root/'result.json'),
              patch.multiple(tx, PROFILE=self.root/'profile', WORK=self.root/'updates', JOURNAL=self.root/'updates/journal'),
              patch.object(session.ipc, 'request', side_effect=handoff),
              patch.object(session, 'copy_profile', side_effect=ValueError('snapshot failed')),
              patch.object(session, 'restore_product') as launch):
            with self.assertRaisesRegex(ValueError, 'snapshot failed'):
                session.run_session((Mock(), self.legacy_package()), queue.Queue(), 'a'*64, lambda _: None)
            launch.assert_called_once_with(12345)
            self.assertFalse(session.ACTIVE.exists())
            self.assertEqual(tx.read(session.REPORT)['result'], 'snapshot failed')

    def test_profile_handoff_across_runtime_processes(self):
        import subprocess
        import sys
        script = Path(__file__).with_name('pr_session_cycle.py')
        for scenario in ([], ['--crash']):
            with self.subTest(scenario=scenario):
                subprocess.run([sys.executable, str(script), *scenario], check=True, timeout=180)
