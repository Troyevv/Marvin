"""PRO-05. Durable decisions are not session diagnostics or portable cache state."""
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PySide6.QtCore import QCoreApplication

from marvin.pr_testing import artifacts, session
from marvin.pr_testing.reviews import Archive, Book, OUTCOMES, decode
from marvin.pr_testing.window import Acceptance


class ReviewsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(session, "ROOT", self.root))
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.book = Book(version=1, repo=artifacts.REPO, pr=17, attempts=[], verified={})
        self.build = artifacts.Build(pr=17, title="Заголовок", head="a"*40, merge="b"*40,
                                     revision="b"*40, run=2, artifact=3, checksum="sha256:"+"1"*64,
                                     size=10, name="Marvin-v0.1.0-acceptance.2-Windows-x64-attempt-1", date="2026")
        self.payload = "c"*64

    def begin(self, plan):
        return self.book.begin(self.build, self.payload, plan, "current")

    def test_reorder_change_remove_add_duplicate_and_restart(self):
        draft = self.begin(["Один", "Два", "Три", "Удалён", "Повтор", "Повтор", "Был один"])
        for index, item in enumerate(draft.items):
            item.mark, item.note = 1, str(index)
        draft.notes = "Общее"
        self.book.decide(draft, "Принято", "current")
        report = draft.report()
        self.assertIs(draft, self.begin([i.text for i in reversed(draft.items)]))
        self.assertEqual(draft.report(), report)
        with self.assertRaises(ValueError):
            self.book.decide(draft, OUTCOMES[2], "previous")
        archive = Archive(self.root)
        archive.save(self.book)
        self.book = Archive(self.root).load()[17]
        changed = self.begin([" Три ", "Два!", "Новый", "Один", "Повтор", "Был один", "Был один"])
        self.assertTrue(changed.changed)
        self.assertIsNone(changed.outcome)
        self.assertEqual([(i.mark,i.note) for i in changed.items],
                         [(1,"2"), (0,""), (0,""), (1,"0"), (0,""), (0,""), (0,"")])
        self.assertFalse(changed.allowed("Принято"))
        changed.items[0].note = "Другое"
        archive = Archive(self.root)
        archive.load()
        archive.save(self.book)
        again = Archive(self.root).load()[17]
        self.assertEqual(again.attempts[0].report(), report)
        self.assertIn("Удалён", report)
        self.assertEqual(again.attempts[1].items[0].note, "Другое")

    def test_manual_offline_and_repeat(self):
        draft = self.begin(None)
        self.assertTrue(draft.manual)
        self.assertFalse(draft.allowed("Нужны исправления"))
        draft.items[0].mark = 1
        self.assertFalse(draft.allowed("Принято"))
        draft.notes = "  "
        self.assertFalse(draft.allowed("Принято"))
        draft.notes = "Запуск и возврат"
        self.book.decide(draft, "Принято", "unknown")
        self.assertIs(draft, self.begin([]))
        repeated = self.book.begin(self.build,self.payload,None,"unknown",repeat=True)
        self.assertEqual(repeated.notes, "")
        self.assertFalse(repeated.allowed("Принято"))
        self.book.decide(repeated, "Без решения", "unknown")
        self.assertEqual(len(self.book.attempts), 2)
        self.assertIn("не подтверждена", repeated.report())
        self.assertIn("Итог: Принято",draft.report())
        actual = self.begin(["Сценарии, проверенные вручную"])
        self.assertFalse(actual.manual)
        self.assertEqual(actual.items[0].mark, 0)

    def test_offline_resume_and_distinct_provenance(self):
        draft = self.begin(["A","B"])
        draft.items[0].note = "Первый"
        self.assertIs(self.begin(None), draft)
        self.assertTrue(draft.allowed("Нужны исправления"))
        self.book.decide(draft,"Нужны исправления","current")
        before = draft.report()
        other = self.build.model_copy(update=dict(artifact=5,run=9,checksum="sha256:"+"2"*64,
                                                   name=self.build.name[:-1]+"2"))
        self.assertIsNone(self.book.latest(other))
        self.assertIs(self.book.begin(other,self.payload,["B","A"],"current"),draft)
        self.assertEqual(draft.report(),before)
        self.assertEqual(draft.build.artifact,3)
        for updates in [dict(head="e"*40),dict(revision="e"*40,merge="e"*40),
                        dict(name=other.name.replace("acceptance.2","acceptance.42")),
                        dict(checksum="sha256:"+"3"*64)]:
            with self.subTest(updates=updates):
                b = other.model_copy(update=updates)
                attempt = self.book.begin(b,"f"*64 if "checksum" in updates else self.payload,["A","B"],"current")
                self.assertIsNone(attempt.outcome)
                self.assertFalse(any(i.note or i.mark for i in attempt.items))
                self.assertEqual(self.book.attempts[0].report(),before)

    def test_payload_stream_ignores_metadata_but_not_file_names_or_contents(self):
        def make(index, files, compression):
            revision = self.build.revision.encode()
            nested = io.BytesIO()
            with ZipFile(nested,"w",compression=compression) as inner:
                inner.writestr("Marvin.exe",b"test")
                inner.writestr("REVISION.txt",revision)
                inner.writestr("empty/",b"")
                for name, data in files:
                    inner.writestr(name,data)
            filename = self.build.name.split("-attempt")[0]+".zip"
            package = self.root/f"{index}.zip"
            raw = nested.getvalue()
            with ZipFile(package,"w") as outer:
                outer.writestr(filename,raw)
                outer.writestr("REVISION.txt",revision)
                outer.writestr("SHA256SUMS.txt",
                               f"{hashlib.sha256(raw).hexdigest()}  {filename}\n"
                               f"{hashlib.sha256(revision).hexdigest()}  REVISION.txt\n")
            build = self.build.model_copy(update=dict(size=package.stat().st_size,checksum="sha256:"+artifacts.digest(package)))
            return artifacts.unpack(build,package,self.root/str(index))
        entries = [("folder/ab",b"c"),("путь",b"q"*1100000)]
        payload = make(1,entries,ZIP_STORED)
        self.assertEqual(payload,make(2,reversed(entries),ZIP_DEFLATED))
        self.assertNotEqual(payload,make(3,[("folder/a",b"bc"),entries[1]],ZIP_STORED))
        self.assertNotEqual(payload,make(4,[entries[0],("путь",b"q"*1099999+b"p")],ZIP_STORED))
        self.assertNotEqual(payload,make(5,[*entries,("blank",b"")],ZIP_STORED))

    def test_corrupt_unknown_or_changed_file_never_replaced(self):
        self.begin(["А"])
        store = Archive(self.root)
        store.save(self.book)
        path = self.root/"reviews/17.json"
        original = path.read_bytes()
        for invalid in (b"{",b"{}",b"null",original.replace(b'"version":1',b'"version":2'),
                        original.replace(b'"version":1',b'"version":2,"version":1'),
                        original.replace(b'"pr":17',b'"pr":33'),original.replace(b'"mark":0',b'"mark":9')):
            path.write_bytes(invalid)
            self.assertIsNone(Archive(self.root).load()[17])
            with self.assertRaises(ValueError):
                store.save(self.book)
            self.assertEqual(path.read_bytes(),invalid)
        path.write_bytes(original)
        self.assertEqual(decode(original,17),self.book)
        with patch("marvin.core.config.os.replace",side_effect=OSError), self.assertRaises(OSError):
            store.save(self.book)
        self.assertEqual(path.read_bytes(),original)

    def test_history_after_cache_loss_and_delete_only_completed(self):
        a = self.begin(["A"])
        a.items[0].mark = 2
        self.book.decide(a,"Нужны исправления","current")
        b = self.begin(["B"])
        b.notes = "Черновик"
        Archive(self.root).save(self.book)
        other = self.root/"reviews/18.json"
        other.write_bytes(b'{"version":51}')
        tech = self.root/"acceptance.json"
        tech.write_bytes(b"technical")
        panel = Acceptance("local","marvin",self.root)
        with patch.object(panel,"background",side_effect=lambda fn: fn()),patch.object(artifacts,"github",side_effect=ConnectionError):
            panel.refresh()
        self.assertEqual({r["pr"] for r in panel.rows}, {17,18})
        self.assertTrue(all(not r["canLaunch"] for r in panel.rows))
        self.assertIn("Нужны исправления",panel.review.report(17,0))
        self.assertTrue(panel.review.history(18)["error"])
        cache = self.root/"cache"
        cache.mkdir()
        zipfile = cache/"saved.zip"
        zipfile.write_bytes(b"zip")
        panel.review.removeCompleted(17)
        panel.review.close()
        self.assertEqual(Archive(self.root).load()[17].attempts,[b])
        self.assertEqual((other.read_bytes(),tech.read_bytes(),zipfile.read_bytes()),(b'{"version":51}',b"technical",b"zip"))

    def test_active_refresh_preserves_live_build_and_never_requests_return(self):
        panel = Acceptance("local","marvin",self.root)
        self.addCleanup(panel.review.close)
        row = dict(pr=17,build=self.build.model_dump(),head=self.build.head,currentMerge=self.build.merge,
                   freshness="current",checklist=["A","B"])
        panel.set_rows(([row],{}))
        panel.build, panel.payload, panel.plan = self.build, self.payload, row["checklist"]
        panel.running = True
        panel.display("Тестовый режим · PR #17")
        panel.review.edit(0,1,"OK")
        panel.review.edit(1,1,"OK")
        panel.review.decide(0)
        report = panel.review.latestReport()
        panel.set_rows(([dict(row,checklist=["A","C","D"])],None))
        self.assertEqual([i.mark for i in panel.review.current.items],[1,0,0])
        for change in (dict(head="d"*40),dict(currentMerge="c"*40)):
            panel.set_rows(([dict(row,**change)],None))
            self.assertEqual(panel.review.fresh,"previous")
        panel.set_rows(([],None))
        self.assertEqual(panel.review.fresh,"unknown")
        self.assertEqual(panel.review.report(17,0),report)
        self.assertTrue(panel.active)
        self.assertTrue(panel.incoming.empty())
        self.assertIs(panel.live,self.build)

    def test_report_groups_and_safe_plain_text(self):
        a = self.begin(["Проверка https://example.org/?sig=secret"])
        a.notes = r"Путь C:\Users\local\private"
        a.items[0].mark = 2
        a.items[0].note = "Нужен повтор · token=private"
        self.book.decide(a,"Нужны исправления","previous")
        report = a.report()
        for value in ("#17 · Заголовок",self.build.head,self.build.revision,self.payload,"0.1.0-acceptance.2",
                      "Прежняя ревизия","Не пройдено","Нужен повтор","Общие замечания","Итог: Нужны исправления"):
            self.assertIn(value,report)
        for value in ("https","secret","private","Users"):
            self.assertNotIn(value,report)
