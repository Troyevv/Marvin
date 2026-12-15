from datetime import UTC, datetime
from pathlib import Path
import tempfile
import unittest

from marvin.core.storage import Store
from marvin.dot.discoveries import Evidence, Finding
from marvin.dot.events import Requests
from marvin.dot.service import Service


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = Store(self.dir, "core")
        self.addCleanup(self.core.close)
        self.store = Store(self.dir, "dot")
        self.addCleanup(lambda: self.store.close())
        self.engine = self.create()
        self.repo = "test/Example"
        self.engine.configure(
            dict(
                discovery=True,
                level="companion",
                categories=["development"],
                repositories=[self.repo],
                quiet_start=0,
                quiet_end=0,
            )
        )
        self.queue = self.engine.discoveries

    def create(self):
        return Requests(
            Service(self.store, self.core),
            lambda *args: 1,
            authority=lambda _: "test-only", generation=lambda _: 1,
        ).proactive

    def finding(self):
        sha = "a" * 40
        return Finding(
            issue_key="missing-argument-validation",
            repository=self.repo,
            sha=sha,
            branch="main",
            observed_at=datetime.now(UTC),
            hypothesis="Пустой аргумент вызывает ошибку сохранения.",
            risk="low",
            confidence=0.7,
            evidence=[
                Evidence(
                    path="src/save.py",
                    line=7,
                    end_line=8,
                    link=f"https://github.com/{self.repo}/blob/{sha}/src/save.py#L7-L8",
                    observation="В вызове сохранения отсутствует обязательный аргумент.",
                )
            ],
            plan=["Проверить вызов на указанной ревизии."],
            open_issues="unknown",
            open_prs="unknown",
            active_tasks="unknown",
            message="Посмотрел сохранение проекта. Похоже, один вызов пропускает аргумент. Отправить Codex на проверку?",
        )

    def test_github_queue_upgrade_retains_rowids_and_backup(self):
        from contextlib import closing
        from marvin.dot.schema import SCHEMA
        import pysqlite3

        root = self.dir / "upgrade"
        root.mkdir()
        identity, steps = SCHEMA
        old = {"dot":(identity,steps[:-1])}
        data = self.finding().model_dump_json()
        with closing(Store(root, "dot", schemas=old)) as store:
            store.run(lambda db: db.execute("""INSERT INTO discovery_queue
                (rowid,id,fingerprint,repo,category,body,state,created,updated,notify,grant_id,evidence_key)
                VALUES (42,'first','pin','test/Example','development',?,'deferred',1,2,0,'legacy','proof')""",(data,)))
        with closing(Store(root, "dot")) as store:
            row = store.db.execute("SELECT rowid,* FROM discovery_queue").fetchone()
            self.assertEqual((row["rowid"],row["body"],row["fingerprint"],row["evidence_key"],row["source"]),
                             (42,data,"pin","proof","github"))
        backup = root / "backups" / ("before-v"+str(len(steps)-1)) / "dot.sqlite"
        with closing(pysqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT body FROM discovery_queue WHERE rowid=42").fetchone()[0],data)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],len(steps)-1)

    def test_silent_and_budget(self):
        self.assertRaises(
            ValueError, self.queue.begin, "key", "other/nonapproved", "development"
        )
        lease = self.queue.begin("key", self.repo, "development")
        self.assertEqual(lease, self.queue.begin("key", self.repo, "development"))
        self.assertRaises(
            ValueError, self.queue.begin, "second", self.repo, "development"
        )
        self.assertEqual(
            self.queue.complete(lease.research_id, None).status, "no_finding"
        )
        self.queue.notify()
        self.assertFalse(self.queue.page()["items"])
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["stats"], {"messages": 0, "research": 1, "delegations": 0, "new_findings": 0, "deferred_findings": 0})
        self.assertEqual(snapshot["research"][0]["state"], "no_finding")
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM messages").fetchone()[0]
            ),
            0,
        )

    def test_defer_restart_inspect_manual_handoff_and_tombstone(self):
        item = self.finding()
        lease = self.queue.begin("key", self.repo, "development")
        receipt = self.queue.complete(lease.research_id, item)
        self.assertEqual(receipt, self.queue.complete(lease.research_id, item))
        did = receipt.discovery_id
        self.queue.notify()
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM messages").fetchone()[0]
            ),
            1,
        )
        self.assertEqual(self.engine.snapshot()["stats"]["new_findings"], 1)
        self.queue.decide(did, "defer")
        stats = self.engine.snapshot()["stats"]
        self.assertEqual((stats["new_findings"], stats["deferred_findings"]), (0, 1))
        self.store.close()
        self.store = Store(self.dir, "dot")
        queue = self.create().discoveries
        self.assertEqual(queue.page()["items"][0]["state"], "deferred")
        queue.decide(did, "send")
        row = queue.details(did)
        self.assertIn(item.sha, row["handoff"])
        self.assertEqual(row["finding"]["active_tasks"], "unknown")
        self.assertIsNone(row["task_id"])
        self.assertFalse(queue.repository_route().create_pr)
        queue.decide(did, "delete")
        self.assertFalse(queue.page()["items"])
        self.store.run(lambda db: db.execute("UPDATE discovery_research SET created=0"))
        another = queue.begin("new-key", self.repo, "development")
        replay = queue.complete(
            another.research_id,
            item.model_copy(update={"issue_key": "same-lines-new-wording"}),
        )
        self.assertEqual((replay.status, replay.discovery_id), ("duplicate", did))
        self.assertFalse(queue.visible())
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            ),
            0,
        )

    def test_changed_scope_and_pinned_evidence(self):
        item = self.finding()
        invalid = item.model_dump()
        invalid["evidence"][0]["link"] = invalid["evidence"][0]["link"].replace(
            item.sha, "main"
        )
        self.assertRaises(ValueError, Finding.model_validate, invalid)
        lease = self.queue.begin("key", self.repo, "development")
        self.engine.configure({"repositories": []})
        self.engine.configure({"repositories": [self.repo]})
        self.assertRaises(ValueError, self.queue.complete, lease.research_id, item)
