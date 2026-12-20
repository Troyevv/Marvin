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


class CatalogSources(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prs = []
        self.runs = {}
        self.jobs = {}
        self.assets = {}
        self.api = self.enterContext(patch.object(artifacts, "github", side_effect=self.response))

    def add(self, number, status="completed", conclusion="success", package="success", archive=True):
        head, merge = f"{number:040x}", f"{number+50:040x}"
        repo = dict(full_name=artifacts.REPO)
        pr = dict(number=number, title=f"PR {number}", head=dict(sha=head, repo=repo, ref="feature"),
                  base=dict(ref="main", sha="d"*40, repo=repo), changed_files=1,
                  merge_commit_sha=merge, state="open", draft=number == 1)
        self.prs.append(pr)
        run = dict(id=number, run_number=number, run_attempt=1, event="pull_request", name="PR CI",
                   path=artifacts.GATE, head_repository=repo, head_sha=head, status=status,
                   conclusion=conclusion, pull_requests=[dict(number=number, head=dict(sha=head))],
                   referenced_workflows=[dict(path=f"{artifacts.REPO}/{artifacts.PACKAGE}@{merge}",
                                              ref=f"refs/pull/{number}/merge", sha=merge)])
        run.update(repository=repo, head_branch="feature", workflow_id=438103892)
        run["referenced_workflows"].append(dict(path=f"{artifacts.REPO}/{artifacts.ACCEPTANCE}@{merge}",
                                                ref=f"refs/pull/{number}/merge", sha=merge))
        self.runs[head] = [run]
        self.jobs[number] = [dict(name="package / package", run_attempt=1, conclusion=package,
                                  status="completed" if package else "queued")]
        self.assets[number] = [dict(id=number+100, name=f"Marvin-v0.1.0-acceptance.{number}-Windows-x64-attempt-1",
                                    digest="sha256:"+"a"*64, size_in_bytes=10, expired=False,
                                    created_at="2026-12-13T10:01:00Z")] if archive else []
        self.jobs[number][0].update(run_id=number, head_sha=head, started_at="2026-12-13T10:00:00Z",
                                    completed_at="2026-12-13T10:01:30Z")
        if archive:
            portable, = self.assets[number]
            portable.update(expires_at="2099-12-14T00:00:00Z", workflow_run=dict(id=number, head_sha=head))
            self.assets[number].append(dict(portable, id=number+200,
                name=f"candidate-v0.1.0-acceptance.{number}-attempt-1"))
            self.jobs[number].append(dict(id=900+number, run_id=number, head_sha=head, name=artifacts.QUALIFIER,
                status="completed", conclusion="success", started_at="2026-12-13T10:02:00Z",
                completed_at="2026-12-13T10:03:00Z", steps=[
                    dict(name=f"PR {number} {head} {merge} portable {number+100} {'a'*64}", conclusion="success"),
                    dict(name=f"Candidate {number+200} {'a'*64} manifest {'b'*64} tree {'c'*40} run {number}/1", conclusion="success")]))
        return pr, run

    def response(self, path):
        if path.startswith("pulls?"):
            return self.prs
        if path.startswith("pulls/"):
            return getattr(self, "closed", None) or next(pr for pr in self.prs if pr["number"] == int(path.split("/")[1]))
        if path.startswith("git/commits/"):
            sha = path.split("/")[-1]
            return dict(sha=sha, parents=[dict(sha="d"*40), dict(sha=f"{int(sha,16)-50:040x}")],
                        tree=dict(sha="c"*40))
        if path.startswith("compare/"):
            return dict(files=getattr(self, "files", [
                dict(filename=getattr(self, "changed", "src/marvin/ui/qml/MediaPage.qml"),
                     status="modified", sha="e"*40)]))
        if path.startswith("actions/runs?"):
            return dict(workflow_runs=self.runs[path.split("head_sha=")[1].split("&")[0]])
        n = int(path.split("/")[2])
        if "/jobs?" in path:
            return dict(jobs=self.jobs[n])
        self.assertIn("/artifacts?", path)
        return dict(artifacts=self.assets[n])

    def cache(self, build):
        obj = artifacts.Build.model_validate(build)
        path = self.root / "cache" / obj.revision / (obj.checksum[7:]+".zip")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"0123456789")
        path.with_suffix(".json").write_text(obj.model_dump_json(), encoding="utf-8")
        return path

    def test_checklist_uses_only_the_current_pr_section_without_importing_github_votes(self):
        pr, _ = self.add(1)
        pr["body"] = """## Изменения и проверка
- [x] Служебная проверка

<!--
## Пользовательская приёмка
- [ ] Пример из шаблона
-->
## Пользовательская приёмка
- [x] Первое условие
- [ ] Второе условие
  и продолжение
- [X] Первое условие
- [ ]
> - [ ] Цитата

```md
- [ ] Пример кода
```
## Другой раздел
- [ ] Не относится к приёмке"""
        row, = artifacts.catalog(self.root)
        self.assertEqual(row["checklist"], ["Первое условие", "Второе условие\nи продолжение", "Первое условие"])
        self.assertEqual(row["acceptance"], "unreviewed")
        self.assertNotIn("checklist", row["build"])
        self.assertFalse(list(self.root.iterdir()))
        self.cache(row["build"])
        pr["head"]["sha"] = "b" * 40
        self.runs[pr["head"]["sha"]] = []
        pr["body"] = "## Пользовательская приёмка\n- [ ] Для нового Head"
        current, previous = artifacts.catalog(self.root)
        self.assertEqual(current["checklist"], ["Для нового Head"])
        self.assertNotIn("checklist", previous)
        self.api.side_effect = ConnectionError("offline")
        offline, = artifacts.catalog(self.root)
        self.assertNotIn("checklist", offline)

    def test_empty_or_missing_checklist_does_not_create_checks(self):
        pr, _ = self.add(1)
        for body in (None, "", "- [x] За пределами раздела",
                     "## Пользовательская приёмка\r\n<!-- - [ ] Пример -->",
                     "## Пользовательская приёмка\n- [ ]\n- Обычный список"):
            with self.subTest(body=body):
                pr["body"] = body
                row, = artifacts.catalog(self.root)
                self.assertEqual(row["checklist"], [])
                self.assertTrue(row["canLaunch"])

    def test_independent_states_and_no_automatic_download(self):
        self.add(1)
        self.add(2, "queued", None, None, False)
        self.add(3, conclusion="failure")
        self.add(4, conclusion="failure", package="failure", archive=False)
        self.add(5, package="skipped", archive=False)
        self.add(6, "in_progress", None)
        self.add(7, "future", None)
        self.add(8)
        self.assets[8][0]["expired"] = True
        rows = artifacts.catalog(self.root)
        self.assertEqual([(r["ci"], r["package"]) for r in rows], [
            ("success","ready"), ("queued","waiting"), ("failure","ready"), ("failure","failed"),
            ("success","missing"), ("in_progress","ready"), ("unknown","ready"), ("success","expired")])
        self.assertEqual([r["pr"] for r in rows if r["canLaunch"]], [1, 3, 6])
        self.assertEqual(rows[0]["prState"], "draft")
        self.assertEqual(rows[0]["freshness"], "current")
        self.assertTrue(all(r["acceptance"] == "unreviewed" for r in rows))
        self.assertFalse(list(self.root.iterdir()))

    def test_head_source_attempt_identity_and_digest(self):
        pr, run = self.add(1)
        build = artifacts.catalog(self.root)[0]["build"]
        self.cache(build)
        self.assets[1][0]["id"] += 1
        row, = artifacts.catalog(self.root)
        self.assertTrue(row["cached"] and not row["ready"])
        self.assertEqual(row["build"]["artifact"], 102)
        pr["head"]["sha"] = "b"*40
        self.runs["b"*40] = [run]
        row, old = artifacts.catalog(self.root)
        self.assertFalse(row["canLaunch"])
        self.assertEqual(old["freshness"], "previous")
        self.assertFalse(old["ready"])
        pr["head"]["sha"] = run["head_sha"]
        for invalid in [dict(digest="sha256:invalid"),dict(expired=True),dict(workflow_run=dict(id=9)),
                        dict(name=build["name"].replace("attempt-1","attempt-2"))]:
            with self.subTest(invalid=invalid), patch.dict(self.assets[1][0], invalid):
                self.assertFalse(artifacts.catalog(self.root)[0]["ready"])
        for invalid in [dict(head_repository=dict(full_name="another/repo")),dict(event="push"),
                        dict(pull_requests=[]),dict(referenced_workflows=[dict(path="wrong")])]:
            with self.subTest(invalid=invalid), patch.dict(run,invalid):
                self.assertFalse(artifacts.catalog(self.root)[0]["ready"])

    def test_separate_head_workflow_and_recheck(self):
        pr, gate = self.add(1)
        build = artifacts.Build.model_validate(artifacts.selection(pr)["build"])
        gate.pop("referenced_workflows")
        self.runs[gate["head_sha"]].append(dict(gate, id=2, path=artifacts.PACKAGE))
        self.assets[2] = self.assets[1]
        row, = artifacts.catalog(self.root)
        self.assertFalse(row["ready"])
        self.assertIsNone(row["merge"])
        with self.assertRaises(artifacts.SelectionChanged):
            artifacts.recheck(build)

    def test_green_admission_with_failed_or_pending_merge_requires_current_trusted_proof(self):
        for number, result in ((284, "failure"), (288, None)):
            pr, run = self.add(number, status="completed" if result else "in_progress", conclusion=result)
            row = artifacts.selection(pr)
            self.assertTrue(row["ready"], row)
            build = artifacts.Build.model_validate(row["build"])
            artifacts.recheck(build)
            check = self.jobs[number][1]
            with patch.dict(check, name="portable / package"):
                self.assertFalse(artifacts.selection(pr)["ready"])
            for obj, change in [(check, dict(conclusion="failure")), (check, dict(steps=[])),
                                (pr, dict(merge_commit_sha="b"*40)), (run, dict(event="workflow_dispatch")),
                                (self.assets[number][0], dict(expires_at="2020-01-01T00:00:00Z")),
                                (self.assets[number][0], dict(digest="sha256:" + "f"*64)),
                                (self.assets[number][1], dict(digest="sha256:" + "f"*64)),
                                (self.assets[number][1], dict(id=777))]:
                with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(artifacts.SelectionChanged):
                    artifacts.recheck(build)
            for path in (artifacts.GATE, "ci/installed_candidate.py", "src/marvin/pr_testing/isolation.py",
                         "src/marvin/ui/qml/PrTesting.qml"):
                with patch.object(self, "changed", path, create=True), self.assertRaises(artifacts.SelectionChanged):
                    artifacts.recheck(build)

    def test_owner_review_requires_the_exact_gate_and_entire_protected_diff(self):
        pr, run = self.add(300)
        self.files = [dict(filename="packaging/server/pyproject.toml", status="modified", sha="e"*40),
                      dict(filename="elsewhere", previous_filename="packaging/old", status="renamed", sha="f"*40)]
        pr["changed_files"] = len(self.files)
        row = artifacts.selection(pr)
        self.assertFalse(row["ready"] or row["canLaunch"])
        review = row["ownerReview"]
        self.assertIn("packaging/old", review["paths"])
        self.assertIn("packaging/server", review["paths"])
        build = artifacts.Build.model_validate(row["build"])
        approval = review["fingerprint"]
        with self.assertRaises(artifacts.SelectionChanged):
            artifacts.recheck(build)
        with patch.object(tx, "installed", return_value=False), self.assertRaises(session.StorageError):
            artifacts.recheck(build, approval)
        self.enterContext(patch.object(session, "require_owner_panel"))
        artifacts.recheck(build, approval)
        for obj, change in [(self.files[0], dict(sha="1"*40)), (self.files[1], dict(status="modified")),
                            (self.files[1], dict(previous_filename="packaging/new")),
                            (self.files[0], dict(filename="README.md")), (pr, dict(changed_files=3)),
                            (pr, dict(merge_commit_sha="3"*40)), (pr, dict(state="closed")),
                            (run, dict(event="workflow_dispatch")), (self.jobs[300][1], dict(conclusion="failure")),
                            (self.assets[300][0], dict(expired=True)), (self.assets[300][1], dict(id=19))]:
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(artifacts.SelectionChanged):
                artifacts.recheck(build, approval)
        steps = self.jobs[300][1]["steps"]
        with patch.dict(steps[1], name=steps[1]["name"].replace("c"*40, "a"*40)):
            self.assertNotIn("ownerReview", artifacts.selection(pr))
        for change in (dict(id=111), dict(digest="sha256:"+"9"*64)):
            asset = self.assets[300][0]
            with patch.dict(asset, change):
                name = steps[0]["name"].split(" portable ")[0] + f' portable {asset["id"]} {asset["digest"][7:]}'
                with patch.dict(steps[0], name=name):
                    new = artifacts.selection(pr)
                    self.assertNotEqual(new["ownerReview"]["fingerprint"], approval)
                    with self.assertRaises(artifacts.SelectionChanged):
                        artifacts.recheck(artifacts.Build.model_validate(new["build"]), approval)
        other, _ = self.add(301)
        other["changed_files"] = 2
        with self.assertRaises(artifacts.SelectionChanged):
            artifacts.recheck(artifacts.Build.model_validate(artifacts.selection(other)["build"]), approval)

    def test_one_unavailable_run_and_corrupt_local_zip(self):
        self.add(1)
        self.add(2)
        del self.assets[1]
        blocked, ok = artifacts.catalog(self.root)
        self.assertFalse(blocked["canLaunch"])
        self.assertTrue(ok["ready"])
        self.cache(ok["build"])
        self.api.reset_mock()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            artifacts.prepare(artifacts.Build.model_validate(ok["build"]), self.root,
                              self.root / "target", self.fail, cached_only=True)
        self.api.assert_not_called()
        self.assertFalse((self.root / "target").exists())

    def test_cache_survives_closed_missing_and_offline(self):
        pr, run = self.add(1)
        archive = self.cache(artifacts.catalog(self.root)[0]["build"])
        self.prs.clear()
        for state, merged, expected in (("open",False,"open"), ("closed",False,"closed"), ("closed",True,"merged")):
            self.closed = dict(pr, state=state, draft=False, merged=merged)
            row, = artifacts.catalog(self.root)
            self.assertEqual(row["prState"], expected)
            self.assertTrue(row["cached"] and not row["canLaunch"])
            self.assertFalse(row["ready"])
        self.api.side_effect = lambda path: [] if path.startswith("pulls?") else self.offline()
        row, = artifacts.catalog(self.root)
        self.assertEqual(row["prState"], "unknown")
        self.api.side_effect = ConnectionError("offline")
        row, = artifacts.catalog(self.root)
        self.assertEqual((row["prState"],row["ci"],row["freshness"]), ("unknown","unknown","unknown"))
        self.assertFalse(row["canLaunch"] or row["ready"])
        self.assertTrue(archive.exists())

    def offline(self):
        raise ConnectionError("offline")

    def test_partial_rerun_cannot_substitute_an_old_package_after_failed_or_new_packaging(self):
        pr, run = self.add(1)
        run["run_attempt"] = 2
        job = self.jobs[1][0]
        job.update(run_attempt=2, started_at="2026-12-13T10:02:00Z")
        self.assertFalse(artifacts.catalog(self.root)[0]["canLaunch"])
        job.update(started_at="2026-12-13T10:00:00Z", completed_at="2026-12-13T10:01:30Z")
        row, = artifacts.catalog(self.root)
        self.assertTrue(row["ready"])
        self.assertEqual((row["attempt"],row["artifactAttempt"]),(2,1))
        job.update(conclusion="failure")
        self.assertFalse(artifacts.catalog(self.root)[0]["canLaunch"])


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
        pr = dict(number=85, title='QA', state='open', head={'sha': head, 'repo': {'full_name': artifacts.REPO}}, merge_commit_sha=newer)
        gate = dict(path=artifacts.GATE, id=10, event='pull_request', name='PR CI', status='completed', conclusion='success',
                    run_attempt=2, run_number=7, head_sha=head, head_repository={'full_name': artifacts.REPO},
                    pull_requests=[dict(number=85, head={'sha': head})],
                    referenced_workflows=[dict(path=f'{artifacts.REPO}/{artifacts.PACKAGE}@{built}',
                                               ref='refs/pull/85/merge', sha=built)])
        item = dict(id=100, name='Marvin-v0.1.0-acceptance.7-Windows-x64-attempt-1', expired=False,
                    digest='sha256:' + 'd'*64, size_in_bytes=42, created_at='2026-12-04')
        job = dict(name="package / package", status="completed", conclusion="success",
                   started_at="2026-12-03", completed_at="2026-12-05")
        with patch.object(artifacts, 'pages', side_effect=[[gate], [item], [job]]):
            row = artifacts.selection(pr)
        self.assertFalse(row["canLaunch"])
        self.assertEqual(row["freshness"], "previous")
        selected = artifacts.Build.model_validate(row["build"])
        self.assertEqual((selected.head, selected.merge, selected.revision, selected.artifact), (head, built, built, 100))

    def test_offline_cache_and_revision(self):
        build, package = self.package()
        def download(path, out):
            self.assertEqual(path, 'actions/artifacts/4/zip')
            out.write(package.read_bytes())
        with patch.object(artifacts, 'github', side_effect=download) as api:
            artifacts.prepare(build, self.root, self.root/'a', lambda _: None)
            before = artifacts.payload_digest(self.root / "a")
            (self.root/'a/Marvin.exe').write_text('changed by candidate')
            self.assertNotEqual(before, artifacts.payload_digest(self.root / "a"))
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
        from marvin.core.jobs import Jobs
        jobs = Jobs(stores, source)
        verification = jobs.submit('verify_storage', 'interrupted-before-copy')
        stores['core'].run(lambda db: db.execute(
            "UPDATE jobs SET state='interrupted',error='runtime_stopped',checkpoint=1 WHERE id=?",
            (verification,)))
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
        from marvin.core.config import Route, Settings, load, save
        original = Settings(client_path="client23.exe", route=Route(mode="socks5"))
        save(source, original)
        before = tx.inventory(source)
        session.copy_profile(source, target)
        self.assertEqual(load(target), original)
        selected = Settings(client_path="client13.exe", route=Route(mode="http"))
        save(target, selected)
        self.assertEqual(load(target), selected)
        self.assertEqual(load(source), original)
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
        with closing(Store(target, 'core')) as core:
            copied_jobs = Jobs({'core': core}, target)
            copied_jobs.recover_queue()
            row = core.db.execute("SELECT state,error,checkpoint FROM jobs WHERE id=?", (verification,)).fetchone()
            self.assertEqual(tuple(row), ('interrupted', 'restored_needs_review', 1))
        self.assertEqual(jobs.get(verification)['error'], 'runtime_stopped')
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
              patch.object(tx, "WORK", self.root),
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

    def test_minimized_supervisor_releases_lock_after_return(self):
        self.run_window("success")

    def test_launch_error_survives_parent_loss_until_closed(self):
        self.run_window("failure")
        self.assertEqual(tx.read(self.root / "Marvin/probe.json")["note"], "retry")

    def run_window(self, result_mode):
        import subprocess
        import sys

        root = self.root / "Marvin/pr-testing"
        root.mkdir(parents=True)
        (root.parent / "updates").mkdir()
        script = Path(__file__).with_name("pr_session_cycle.py")
        result = subprocess.run([sys.executable, str(script), "marvin"], input=b"0"*64,
                                env=dict(os.environ, LOCALAPPDATA=str(self.root), TEST_PR_RETURN=result_mode,
                                         QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"),
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b"ready")
        self.assertFalse((root / "session.lock").exists())

    def test_real_pr_window_survives_stale_session_and_reopens(self):
        import subprocess
        import sys

        root = self.root / "Marvin/pr-testing"
        root.mkdir(parents=True)
        (root.parent / "updates").mkdir()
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
        self.enterContext(patch.object(tx, "WORK", self.root))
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
            build = Mock(pr=137, head="a"*40, revision="b"*40, artifact=1, version="acceptance.1")
            with self.assertRaisesRegex(session.StorageError, "Core"):
                session.run_session((build, bundle), queue.Queue(), "a"*64, lambda _: None)
            launch.assert_not_called()
            self.assertFalse(session.ACTIVE.exists())
            # Isolate the older tunnel contract from storage compatibility.
            from marvin.core import schema
            (bundle / "python/Lib/site-packages/marvin/core/schema.py").write_bytes(Path(schema.__file__).read_bytes())
            session.run_session((build, bundle), queue.Queue(), "a"*64, lambda _: None)
            launch.assert_called_once_with(12345, None)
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
            launch.assert_called_once_with(12345, None)
            self.assertFalse(session.ACTIVE.exists())
            self.assertEqual(tx.read(session.REPORT)['result'], 'ValueError')
            self.assertNotIn('snapshot failed', session.REPORT.read_text(encoding='utf-8'))

    def test_profile_handoff_across_runtime_processes(self):
        import subprocess
        import sys
        script = Path(__file__).with_name('pr_session_cycle.py')
        for scenario in ([], ['--crash']):
            with self.subTest(scenario=scenario):
                subprocess.run([sys.executable, str(script), *scenario], check=True, timeout=180)


class ReturnCompletion(unittest.TestCase):
    def test_failed_receipt_retries_the_current_result(self):
        from marvin.pr_testing.window import Acceptance
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(session, "REPORT", root / "acceptance.json"))
        tx.write(session.REPORT, dict(builds=[{"pr": 1}]))
        panel = Acceptance("token", "marvin", root)
        self.addCleanup(panel.review.close)
        close = Mock()
        panel.closeRequested.connect(close)
        panel.finish((session.ReceiptError(dict(builds=[{"pr": 281}], product_ready=True)), False, True))
        close.assert_not_called()
        with patch.object(session, "confirm_product"), patch.object(panel, "background", side_effect=lambda fn: fn()):
            panel.retryReturn()
        self.assertEqual(tx.read(session.REPORT)["builds"], [{"pr": 281}])
        close.assert_called_once()

    def test_wait_for_last_review_save_and_retry(self):
        from marvin.pr_testing.window import Acceptance
        app = QCoreApplication.instance() or QCoreApplication([])
        self.assertIsNotNone(app)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        panel = Acceptance("token", "marvin", root)
        self.addCleanup(panel.review.close)
        close = Mock()
        panel.closeRequested.connect(close)
        panel.running = True
        panel.review.pending[281] = 2
        panel.review.writing.update({1, 2})
        panel.review.saved(281, 1, True)
        panel.finish(("Возврат", False, True))
        panel.review.saved(281, 2, False)
        close.assert_not_called()
        panel.review.writing.add(2)
        with patch.object(session, "confirm_product"), patch.object(session, "REPORT", root/"acceptance.json"), \
                patch.object(panel, "background", side_effect=lambda fn: fn()):
            tx.write(session.REPORT, dict(product_ready=False, builds=[]))
            panel.retryReturn()
            self.assertTrue(tx.read(session.REPORT)["product_ready"])
        close.assert_not_called()
        panel.review.saved(281, 2, True)
        close.assert_called_once()

    def test_only_success_closes_after_delayed_save(self):
        from marvin.pr_testing.window import Acceptance
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for restored, error in ((True, False), (True, True), (False, True)):
            with self.subTest(restored=restored, error=error):
                panel = Acceptance("token", "marvin", root)
                close = Mock()
                panel.closeRequested.connect(close)
                panel.review.pending[281] = 1
                panel.review.writing.add(1)
                panel.finish(("Результат", restored, error))
                close.assert_not_called()
                panel.review.saved(281, 1, True)
                self.assertEqual(close.call_count, int(restored and not error))
                self.assertEqual(panel.launchFailed, restored and error)
                self.assertEqual(panel.complete, not panel.launchFailed)
                self.assertEqual(panel.unconfirmed, not restored)
                panel.review.close()
