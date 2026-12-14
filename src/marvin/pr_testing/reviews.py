"""User decisions owned solely by the installed supervisor under session.lock."""

from marvin.core.language import messages, tr
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import Field, PositiveInt, model_validator

from marvin.core.config import Model, atomic_write
from .artifacts import Build, REPO


def marks():
    return (tr("pr_testing.reviews", "Not tested"), tr("pr_testing.reviews", "Passed"), tr("pr_testing.reviews", "Failed"))


OUTCOMES = ("Принято", "Нужны исправления", "Без решения")


def manual():
    return tr("pr_testing.reviews", "Manually tested scenarios")


@messages
def FRESH():
    return {"current": tr("pr_testing.reviews", "Current revision"), "previous": tr("pr_testing.reviews", "Earlier revision"),
             "unknown": tr("pr_testing.reviews", "Freshness unverified")}


Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def outcome_label(value):
    return dict(zip(OUTCOMES, (tr("pr_testing.reviews", "Accepted"), tr("pr_testing.reviews", "Changes required"),
                               tr("pr_testing.reviews", "No verdict")), strict=True)).get(value, value)


class Item(Model):
    # None distinguishes manual confirmation from a PR using the same label.
    text: str | None
    mark: int = Field(ge=0, le=2)
    note: str


def key(build, payload):
    return (REPO, build.pr, build.head, build.merge, build.revision, build.release, payload)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(value):
    # Only export visible review fields. Never copy the technical session log.
    return re.sub(
        r"(?i)https?://\S+|(?:[a-z]:[\\/]|\\\\|/(?:home|Users)/)[^\r\n]*|"
        r"(?:gh[pousr]_|github_pat_|sk-)[\w-]+|"
        r"\b(?:bearer\s+|(?:token|password|secret|api[_-]?key)\s*[:=]\s*)\S+",
        tr("pr_testing.reviews", "[hidden]"), value)


class Attempt(Model):
    build: Build
    payload: Digest
    items: list[Item] = Field(min_length=1)
    notes: str
    updated: str
    outcome: Literal["Принято", "Нужны исправления", "Без решения"] | None
    freshness: Literal["current", "previous", "unknown"]
    changed: bool

    @property
    def identity(self):
        return key(self.build, self.payload)

    @property
    def manual(self):
        return self.items[0].text is None

    def allowed(self, outcome):
        if outcome == OUTCOMES[0]:
            return all(i.mark == 1 for i in self.items) and (not self.manual or bool(self.notes.strip()))
        if outcome == OUTCOMES[1]:
            return bool(self.notes.strip()) or any(i.mark == 2 or i.note.strip() for i in self.items)
        return outcome == OUTCOMES[2]

    @model_validator(mode="after")
    def valid(self):
        if (self.manual and len(self.items) != 1 or
                not self.manual and any(not i.text or i.text.strip() != i.text for i in self.items)
                or self.outcome and not self.allowed(self.outcome)):
            raise ValueError("Invalid attempt")
        datetime.fromisoformat(self.updated)
        return self

    def report(self):
        b = self.build
        return "\n".join([
            tr("pr_testing.reviews", "PR #{0} testing · {1}").format(b.pr, clean(b.title)),
            tr("pr_testing.reviews", "Tested revision: {0}").format(b.revision), f"Head: {b.head}",
            tr("pr_testing.reviews", "Build version: {0} · Actions {1}, attempt {2}, artifact {3}").format(b.release, b.run, b.attempt, b.artifact),
            f"SHA-256 Portable: {self.payload}",
            tr("pr_testing.reviews", "Revision status at recording: {0} · {1}").format(FRESH[self.freshness], self.updated),
            "", tr("pr_testing.reviews", "Test results"),
            *(f"- {clean(i.text or manual())} — {marks()[i.mark]}" + (" · " + clean(i.note) if i.note else "")
              for i in self.items),
            "", tr("pr_testing.reviews", "General comments: ") + (clean(self.notes) or tr("pr_testing.reviews", "none")),
            tr("pr_testing.reviews", "Verdict: ") + (outcome_label(self.outcome) or tr("pr_testing.reviews", "Draft")),
        ])


class Book(Model):
    version: Literal[1]
    repo: Literal["Troyevv/Marvin"]
    pr: PositiveInt
    attempts: list[Attempt]
    # Maps only verified outer archives to their inner payload. Not launch authority.
    verified: dict[Annotated[str, Field(pattern=r"^sha256:[a-f0-9]{64}$")], Digest]

    @model_validator(mode="after")
    def valid(self):
        drafts = set()
        for a in self.attempts:
            if (a.build.pr != self.pr or self.verified.get(a.build.checksum) != a.payload
                    or a.identity in drafts):
                raise ValueError("Invalid review identity")
            if not a.outcome:
                drafts.add(a.identity)
        return self

    def latest(self, build):
        identity = key(build, self.verified.get(build.checksum))
        return next((a for a in reversed(self.attempts) if a.identity == identity), None)

    def begin(self, build, payload, plan, freshness, *, repeat=False):
        """None means offline, [] is an explicitly empty section."""
        if build.pr != self.pr or self.verified.get(build.checksum, payload) != payload:
            raise ValueError("Invalid payload binding")
        self.verified[build.checksum] = payload
        previous = self.latest(build)
        if plan is None and previous:
            plan = [i.text for i in previous.items]
        labels = [text.strip() if text else None for text in plan or [None]]
        old = [i.text for i in previous.items] if previous else []
        same = Counter(old) == Counter(labels)
        if previous and same and not repeat:
            if not previous.outcome:
                previous.build = build
                previous.freshness = freshness
                if old != labels and len(set(labels)) == len(labels):
                    by_text = {i.text: i for i in previous.items}
                    previous.items = [by_text[t] for t in labels]
            return previous
        old_counts, counts = Counter(old), Counter(labels)
        keep = {i.text: i for i in previous.items
                if not repeat and old_counts[i.text] == counts[i.text] == 1} if previous else {}
        draft = Attempt(build=build, payload=payload, updated=stamp(), freshness=freshness,
                        items=[keep[t].model_copy() if t in keep else Item(text=t, mark=0, note="")
                               for t in labels], outcome=None, changed=bool(previous and not same),
                        notes=previous.notes if previous and not repeat else "")
        if previous and not previous.outcome:
            self.attempts.remove(previous)
        self.attempts.append(draft)
        return draft

    def decide(self, draft, outcome, freshness):
        if (draft.outcome or not draft.allowed(outcome)
                or self.latest(draft.build) is not draft):
            raise ValueError("Decision unavailable")
        draft.outcome, draft.updated, draft.freshness = outcome, stamp(), freshness


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def decode(data, number):
    raw = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    # First version. Add explicit migrations here, never infer a schema from
    # acceptance.json or replace a file with defaults on a validation error.
    if (not isinstance(raw, dict) or type(raw.get("version")) is not int
            or raw["version"] != 1 or raw.get("pr") != number):
        raise ValueError("Unsupported review file")
    book = Book.model_validate(raw)
    if book.model_dump() != raw:
        raise ValueError("Lossy review conversion")
    return book


class Archive:
    def __init__(self, root: Path):
        self.directory = root / "reviews"
        self.digests = {}

    def load(self):
        books = {}
        for path in self.directory.glob("*.json"):
            if not re.fullmatch(r"[1-9][0-9]*", path.stem):
                continue
            number = int(path.stem)
            try:
                data = path.read_bytes()
                books[number] = decode(data, number)
                self.digests[number] = sha256(data).digest()
            except (ValueError, OSError, RecursionError):
                books[number] = None
        return books

    def save(self, book):
        data = book.model_dump_json().encode()
        if decode(data, book.pr).model_dump() != book.model_dump():
            raise ValueError("Review validation failed")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{book.pr}.json"
        try:
            current = sha256(path.read_bytes()).digest()
        except FileNotFoundError:
            current = None
        if self.digests.get(book.pr) != current:
            raise ValueError("Review file changed")
        atomic_write(path, data)
        self.digests[book.pr] = sha256(data).digest()
