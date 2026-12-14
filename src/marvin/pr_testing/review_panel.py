"""Local review state for the existing acceptance window. No GitHub writes."""

from marvin.ui.language import qt_tr
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from .artifacts import Build, REPO
from .reviews import outcome_label, Archive, Book, FRESH, manual, marks, OUTCOMES, key, stamp


def invalid():
    return qt_tr("pr_testing.review_panel", "Test file damaged or format unknown. File left unchanged.")


class Reviews(QObject):
    changed = Signal()
    edited = Signal()
    saving = Signal()
    written = Signal(int, int, bool)

    def __init__(self, root):
        super().__init__()
        self.archive = Archive(root)
        self.books = {}
        self.loaded = False
        self.current = self.live = self.payload = self.plan = None
        self.fresh = "unknown"
        self.online = {}
        self.rows = []
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pr-review")
        self.pending = {}
        self.writing = set()
        self.errors = set()
        self.sequence = 0
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.flush)
        self.written.connect(self.saved)

    def update_rows(self, rows, loaded):
        if not self.loaded:
            self.books = loaded
            self.loaded = True
        self.rows = rows
        self.online = {r["pr"]: r for r in rows if "checklist" in r}
        seen = {r.get("pr") for r in rows}
        for number, book in self.books.items():
            if number not in seen and (book is None or book.attempts):
                title = book.attempts[-1].build.title if book else qt_tr("pr_testing.review_panel", "File unavailable")
                rows.append(dict(pr=number, title=title, historyOnly=True, canLaunch=False,
                                 reason=qt_tr("pr_testing.review_panel", "History on this PC · build unavailable")))
        for row in rows:
            number = row.get("pr")
            book = self.books.get(number)
            if not book or not row.get("build"):
                continue
            b = Build.model_validate(row["build"])
            last = book.latest(b)
            if not last:
                continue
            if "checklist" not in row:
                if not last.manual:
                    row["checklist"] = [i.text for i in last.items]
            elif row["freshness"] == "current" and self.live != b:
                self.bind(b, last.payload, row["checklist"], "current")
        if self.live:
            fresh = self.freshness(self.live, self.payload)
            row = self.online.get(self.live.pr)
            if fresh == "current":
                self.plan = row["checklist"]
            self.activate(self.live, self.payload, self.plan, fresh)
        else:
            self.changed.emit()
        return rows

    def freshness(self, build, payload):
        row = self.online.get(build.pr)
        if not row:
            return "unknown"
        if (row["head"] != build.head or build.merge and row.get("currentMerge")
                and row["currentMerge"] != build.merge):
            return "previous"
        if row.get("freshness") != "current" or not row.get("build"):
            return "unknown"
        candidate = Build.model_validate(row["build"])
        if candidate.checksum == build.checksum:
            actual = payload
        else:
            book = self.books.get(build.pr)
            actual = book.verified.get(candidate.checksum) if book else None
        if not actual:
            return "unknown"
        return "current" if key(candidate, actual) == key(build, payload) else "previous"

    def bind(self, build, payload, plan, fresh, repeat=False):
        book = self.books.setdefault(build.pr, Book(version=1, repo=REPO, pr=build.pr, attempts=[], verified={}))
        if not book or book.verified.get(build.checksum, payload) != payload:
            return None
        previous = book.latest(build)
        draft = book.begin(build, payload, plan, fresh, repeat=repeat)
        if draft is not previous or not draft.outcome:
            self.queue(book.pr)
        return draft

    def activate(self, build, payload, plan, fresh, repeat=False):
        self.live, self.payload, self.plan, self.fresh = build, payload, plan, fresh
        self.current = self.bind(build, payload, plan, fresh, repeat)
        self.changed.emit()
        self.edited.emit()

    def stop(self):
        self.flush()
        self.live = self.current = self.plan = self.payload = None
        self.changed.emit()
        self.edited.emit()

    def queue(self, number):
        self.sequence += 1
        self.pending[number] = self.sequence
        self.timer.start()
        self.saving.emit()

    @Slot()
    def flush(self):
        self.timer.stop()
        for number, serial in list(self.pending.items()):
            if serial in self.writing:
                continue
            self.writing.add(serial)
            snapshot = self.books[number].model_copy(deep=True)
            self.writer.submit(self.write, snapshot, serial)

    def write(self, snapshot, serial):
        try:
            self.archive.save(snapshot)
        except Exception:
            self.written.emit(snapshot.pr, serial, False)
        else:
            self.written.emit(snapshot.pr, serial, True)

    @Slot(int, int, bool)
    def saved(self, number, serial, ok):
        self.writing.discard(serial)
        if self.pending.get(number) != serial:
            return
        if ok:
            del self.pending[number]
            self.errors.discard(number)
        else:
            self.errors.add(number)
        self.saving.emit()

    def close(self):
        self.flush()
        self.writer.shutdown(wait=True)

    @Property(str, notify=saving)
    def notice(self):
        if self.errors:
            return qt_tr("pr_testing.review_panel", "Could not save PR changes ") + ", ".join(map(str, sorted(self.errors)))
        return qt_tr("pr_testing.review_panel", "Saving…") if self.pending else qt_tr("pr_testing.review_panel", "Changes saved on this PC")

    failed = Property(bool, lambda s: bool(s.errors), notify=saving)
    pendingSave = Property(bool, lambda s: bool(s.pending), notify=saving)

    @Property("QVariantMap", notify=changed)
    def form(self):
        a = self.current
        if not a:
            return {"error": invalid()} if self.live else {}
        return dict(number=a.build.pr, manual=a.manual, notes=a.notes, outcome=outcome_label(a.outcome) or "",
                    changed=a.changed, freshness=self.fresh, marks=list(marks()),
                    items=[dict(text=i.text or manual(), mark=i.mark, note=i.note) for i in a.items])

    acceptable = Property(bool, lambda s: bool(s.current and s.current.allowed(OUTCOMES[0])), notify=edited)
    rejectable = Property(bool, lambda s: bool(s.current and s.current.allowed(OUTCOMES[1])), notify=edited)

    @Slot(int, int, str)
    def edit(self, index, mark, note):
        a = self.current
        if not a or a.outcome:
            return
        if index == -1:
            a.notes = note
        elif 0 <= index < len(a.items) and mark in range(len(marks())):
            a.items[index].mark, a.items[index].note = mark, note
        else:
            return
        a.updated = stamp()
        self.queue(a.build.pr)
        self.edited.emit()

    @Slot(int)
    def decide(self, index):
        a = self.current
        if not a or a.outcome or index not in range(len(OUTCOMES)) or not a.allowed(OUTCOMES[index]):
            return
        self.books[a.build.pr].decide(a, OUTCOMES[index], self.fresh)
        self.queue(a.build.pr)
        self.flush()
        self.changed.emit()

    @Slot()
    def repeat(self):
        if self.current and self.current.outcome and not self.pending:
            self.activate(self.live, self.payload, self.plan, self.fresh, True)

    @Slot(int, result=str)
    def summary(self, index):
        if not 0 <= index < len(self.rows):
            return ""
        row = self.rows[index]
        book = self.books.get(row.get("pr"))
        if not book or not book.attempts or not row.get("build"):
            return ""
        attempt = book.latest(Build.model_validate(row["build"]))
        if not attempt or attempt.changed and not attempt.outcome:
            return qt_tr("pr_testing.review_panel", "Retest required")
        return outcome_label(attempt.outcome) or qt_tr("pr_testing.review_panel", "Draft")

    @Slot(int, result="QVariantMap")
    def history(self, number):
        if number not in self.books:
            return {}
        book = self.books[number]
        if not book:
            return {"error": invalid()}
        entries = []
        for index, a in reversed(list(enumerate(book.attempts))):
            fresh = self.freshness(a.build, a.payload)
            entries.append(dict(index=index, outcome=outcome_label(a.outcome) or qt_tr("pr_testing.review_panel", "Draft"), version=a.build.release,
                                revision=a.build.revision[:12], date=a.updated, freshness=FRESH[fresh]))
        return dict(entries=entries, removable=any(a.outcome for a in book.attempts))

    @Slot(int, int, result=str)
    def report(self, number, index):
        book = self.books.get(number)
        if book and 0 <= index < len(book.attempts):
            return book.attempts[index].report()
        return ""

    @Slot(result=str)
    def latestReport(self):
        return self.current.report() if self.current else ""

    @Slot(int)
    def removeCompleted(self, number):
        book = self.books.get(number)
        if not book or self.pending:
            return
        book.attempts = [a for a in book.attempts if not a.outcome]
        if self.current and self.current.build.pr == number and self.current.outcome:
            self.activate(self.live, self.payload, self.plan, self.fresh)
        self.queue(number)
        self.flush()
        self.changed.emit()
