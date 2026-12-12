import hashlib
import io
import os
from pathlib import Path
import queue
import shutil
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
        from marvin.core import tunnel
        bundle = self.root / "bundle"
        package = bundle / "python/Lib/site-packages/marvin"
        (package / "core").mkdir(parents=True)
        shutil.copyfile(tunnel.__file__, package / "core/tunnel.py")
        return bundle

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
