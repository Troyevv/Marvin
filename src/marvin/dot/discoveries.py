"""Dot-owned discovery queue. Future local GitHub views use this owner service."""

import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import AwareDatetime, Field, model_validator

from marvin.core.discoveries import RepositoryRoute
from marvin.core.observations import Id
from marvin.core.rich_response import RichResponse
from marvin.core.storage import Outbox
from .contracts import Contract
from .proactive import Category, permitted, policy

Repository = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")
]
Sha = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
Check = Literal["unknown", "clear", "match"]
Disposition = Literal[
    "new",
    "deferred",
    "awaiting_consent",
    "analyzing",
    "fixing",
    "pr_created",
    "not_confirmed",
    "failed",
    "rejected",
]


class DiscoveryScope(Contract):
    categories: list[Category]
    repositories: list[Repository]
    remaining_today: int
    min_interval_seconds: int
    repository_route: RepositoryRoute


class ResearchLease(Contract):
    research_id: Id
    repository: Repository
    category: Category
    expires_at: AwareDatetime


class Evidence(Contract):
    path: Annotated[str, Field(min_length=1, max_length=320)]
    line: Annotated[int, Field(ge=1, le=10_000_000)]
    end_line: Annotated[int, Field(ge=1, le=10_000_000)]
    link: Annotated[str, Field(min_length=1, max_length=650)]
    observation: Annotated[str, Field(min_length=8, max_length=600)]

    @model_validator(mode="after")
    def bounded_range(self):
        if (
            self.end_line < self.line
            or self.path.startswith("/")
            or any(part in {"", ".", ".."} for part in self.path.split("/"))
            or any(ord(c) < 32 or c in "\\?#%" for c in self.path)
        ):
            raise ValueError("invalid_argument")
        return self


class Finding(Contract):
    """Evidence is supplied by the external researcher and remains untrusted."""

    issue_key: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,79}$")]
    repository: Repository
    sha: Sha
    branch: Annotated[str, Field(min_length=1, max_length=180)]
    observed_at: AwareDatetime
    hypothesis: Annotated[str, Field(min_length=12, max_length=600)]
    risk: Literal["low", "medium", "high"]
    confidence: Annotated[float, Field(ge=0, le=1)]
    evidence: list[Evidence] = Field(min_length=1, max_length=6)
    plan: list[Annotated[str, Field(min_length=4, max_length=240)]] = Field(
        min_length=1, max_length=6
    )
    open_issues: Check
    open_prs: Check
    active_tasks: Check
    message: Annotated[str, Field(min_length=12, max_length=360)]

    @model_validator(mode="after")
    def pinned_evidence(self):
        from urllib.parse import unquote

        for item in self.evidence:
            link = urlsplit(item.link)
            expected = f"/{self.repository}/blob/{self.sha}/{item.path}"
            lines = (
                f"L{item.line}"
                if item.line == item.end_line
                else f"L{item.line}-L{item.end_line}"
            )
            if (
                link.scheme != "https"
                or link.netloc != "github.com"
                or link.query
                or unquote(link.path) != expected
                or link.fragment != lines
            ):
                raise ValueError("invalid_evidence")
        return self


def evidence_key(finding):
    locations = sorted(
        {(item.path, item.line, item.end_line) for item in finding.evidence}
    )
    pinned = json.dumps(
        [finding.repository.lower(), finding.sha, locations], ensure_ascii=False
    )
    return hashlib.sha256(pinned.encode()).hexdigest()


class DiscoveryReceipt(Contract):
    discovery_id: Id | None
    status: Literal["no_finding", "saved", "duplicate", "known"]


class Discoveries:
    def __init__(self, engine):
        self.engine = engine
        self.store = engine.service.store
        self.outbox = Outbox(engine.service.core)

    def repository_route(self):
        codex = self.engine.codex
        if codex is None or not hasattr(codex, "repository_route"):
            return RepositoryRoute(
                provider="marvin",
                analysis=False,
                code_write=False,
                create_pr=False,
                reason="provider_unavailable",
            )
        return RepositoryRoute.model_validate(codex.repository_route())

    def scope(self):
        self.engine.check("dot_discovery")

        def read(db):
            cfg = policy(db)
            now = time.time()
            if (
                not cfg.discovery
                or cfg.level not in {"active", "companion"}
                or cfg.paused_until > now
            ):
                raise ValueError("permission_denied")
            count = db.execute(
                "SELECT count(*) FROM discovery_research WHERE created>?",
                (now - 86400,),
            ).fetchone()[0]
            return DiscoveryScope(
                categories=cfg.categories,
                repositories=cfg.repositories,
                remaining_today=max(0, cfg.research_per_day - count),
                min_interval_seconds=cfg.research_interval,
                repository_route=self.repository_route(),
            )

        return self.store.run(read)

    @staticmethod
    def available(db, cfg, now):
        count, last = db.execute(
            "SELECT count(*),max(created) FROM discovery_research WHERE created>?", (now - 86400,)
        ).fetchone()
        return (count < cfg.research_per_day and (not last or now - last >= cfg.research_interval)
                and not db.execute(
                    "SELECT 1 FROM discovery_research WHERE state='open' AND expires>? LIMIT 1", (now,)
                ).fetchone())

    def request_steam(self):
        """Ask the subscribed Dot to choose the subject. Only claim consumes a shared slot."""
        source = self.engine.service.steam_source
        steam = source() if source else None
        if not steam or steam.state != "running" or not self.engine.sub:
            return
        now = time.time()

        def ready(db):
            cfg = policy(db)
            return (cfg.discovery and "steam" in cfg.sources and cfg.level in {"active", "companion"}
                    and permitted(cfg, "games", int("games" in cfg.priority_categories), now)
                    and self.available(db, cfg, now)
                    and db.execute(
                        "SELECT count(*) FROM discovery_research WHERE repo='Steam' AND created>?",
                        (now - 86400,),
                    ).fetchone()[0] < (max(1, cfg.research_per_day // 2) if cfg.repositories else cfg.research_per_day)
                    and not db.execute(
                        """SELECT 1 FROM significant_events WHERE kind='steam.research_requested'
                           AND ((state='waiting' AND deliver_by>?) OR first_sent>?)""",
                        (now, now - max(cfg.research_interval, 86400 / cfg.research_per_day)),
                    ).fetchone())

        if self.store.run(ready):
            try:
                self.engine.authorize(self.engine.sub)
                for grant in ("dot_notify", "dot_read", "dot_discovery"):
                    self.engine.check(grant)
                steam.request_research(now)
            except ValueError:
                # The profile may still be syncing, paused or missing a grant.
                return

    def reserve_steam(self, db, row, cfg, now):
        if not self.available(db, cfg, now):
            return False
        # A non-repository key cannot be claimed or completed through GitHub tools.
        db.execute(
            "INSERT INTO discovery_research VALUES(?,?,'Steam','games',?,?,?,1,'open',NULL,NULL)",
            (row["id"], "steam." + row["id"], self.engine.authority("dot_discovery"), now,
             min(row["expires"], now + 600)),
        )
        db.execute("DELETE FROM discovery_research WHERE expires<?", (now - 30 * 86400,))
        return True

    def check_recommendation(self, db, row, app):
        steam = self.engine.service.steam_source()
        if not steam or steam.research_subject(app) != row["subject"]:
            raise ValueError("permission_denied")
        if db.execute(
            """SELECT 1 FROM discovery_queue WHERE source='steam' AND kind='store_recommendation'
               AND json_extract(body,'$.app_id')=? AND id!=?""", (app, row["id"])
        ).fetchone():
            raise ValueError("conflict")

    def begin(self, key, repo, category):
        grant = self.engine.authority("dot_discovery")
        scope = self.scope()

        def reserve(db):
            cfg = policy(db)
            now = time.time()
            if (
                not cfg.discovery
                or cfg.level not in {"active", "companion"}
                or cfg.paused_until > now
                or repo not in cfg.repositories
                or category not in cfg.categories
            ):
                raise ValueError("permission_denied")
            old = db.execute(
                "SELECT * FROM discovery_research WHERE request_key=?", (key,)
            ).fetchone()
            if old:
                if (old["repo"], old["category"], old["grant_id"]) != (
                    repo,
                    category,
                    grant,
                ):
                    raise ValueError("conflict")
                if old["expires"] <= now:
                    raise ValueError("expired")
                rid, expires = old["id"], old["expires"]
            else:
                if not scope.remaining_today or not self.available(db, cfg, now):
                    raise ValueError("busy")
                rid, expires = uuid4().hex, now + 900
                db.execute(
                    "INSERT INTO discovery_research VALUES(?,?,?,?,?,?,?,?,'open',NULL,NULL)",
                    (rid, key, repo, category, grant, now, expires, 1),
                )
            return ResearchLease(
                research_id=rid,
                repository=repo,
                category=category,
                expires_at=datetime.fromtimestamp(expires, UTC),
            )

        return self.store.run(reserve)

    def complete(self, rid, finding):
        grant = self.engine.authority("dot_discovery")
        now = time.time()
        body = finding.model_dump_json() if finding else ""
        digest = hashlib.sha256(body.encode()).hexdigest()

        def save(db):
            run = db.execute(
                "SELECT * FROM discovery_research WHERE id=?", (rid,)
            ).fetchone()
            cfg = policy(db)
            if (
                not run
                or run["grant_id"] != grant
                or not cfg.discovery
                or cfg.level not in {"active", "companion"}
                or run["repo"] not in cfg.repositories
                or run["category"] not in cfg.categories
                or cfg.paused_until > now
            ):
                raise ValueError("permission_denied")
            if run["expires"] <= now:
                raise ValueError("expired")
            if run["state"] != "open":
                if run["digest"] != digest:
                    raise ValueError("conflict")
                return DiscoveryReceipt(
                    discovery_id=run["discovery_id"], status=run["state"]
                )
            did, status = None, "no_finding"
            if finding:
                if (
                    finding.repository != run["repo"]
                    or not run["created"] - 60
                    <= finding.observed_at.timestamp()
                    <= now + 5
                ):
                    raise ValueError("stale_target")
                # Ignore line shifts and later SHAs for the same hypothesis within one project.
                identity = hashlib.sha256(
                    (finding.repository.lower() + "/" + finding.issue_key).encode()
                ).hexdigest()
                db.execute(
                    "DELETE FROM discovery_queue WHERE state='rejected' AND updated<=?",
                    (now - 30 * 86400,),
                )
                pinned = evidence_key(finding)
                # Backfill retained records from earlier R1.6.1 builds only for this project.
                for prior in db.execute(
                    "SELECT id,body FROM discovery_queue WHERE repo=? AND evidence_key IS NULL",
                    (finding.repository,),
                ).fetchall():
                    value = evidence_key(Finding.model_validate_json(prior["body"]))
                    db.execute(
                        "UPDATE discovery_queue SET evidence_key=? WHERE id=?",
                        (value, prior["id"]),
                    )
                old = db.execute(
                    "SELECT id FROM discovery_queue WHERE fingerprint=? OR evidence_key=? LIMIT 1",
                    (identity, pinned),
                ).fetchone()
                if old:
                    did, status = old["id"], "duplicate"
                else:
                    did = uuid4().hex
                    known = "match" in (
                        finding.open_issues,
                        finding.open_prs,
                        finding.active_tasks,
                    )
                    status = "known" if known else "saved"
                    state = "deferred" if known else "new"
                    db.execute(
                        """INSERT INTO discovery_queue(id,fingerprint,repo,category,body,state,created,updated,notify,grant_id,evidence_key)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            did,
                            identity,
                            run["repo"],
                            run["category"],
                            body,
                            state,
                            now,
                            now,
                            int(not known),
                            grant,
                            pinned,
                        ),
                    )
                    self.decision(db, did, state, now)
            db.execute(
                "UPDATE discovery_research SET state=?,digest=?,discovery_id=? WHERE id=?",
                (status, digest, did, rid),
            )
            db.execute(
                "DELETE FROM discovery_research WHERE expires<?", (now - 30 * 86400,)
            )
            return DiscoveryReceipt(discovery_id=did, status=status)

        result = self.store.run(save)
        self.engine.signal()
        return result

    @staticmethod
    def decision(db, did, state, now):
        db.execute(
            "INSERT INTO discovery_decisions(discovery_id,state,at) VALUES(?,?,?)",
            (did, state, now),
        )

    def notify(self):
        # Pending notifications survive a crash between the Dot and Core commits.
        rows = self.store.run(
            lambda db: db.execute(
                "SELECT * FROM discovery_queue WHERE notify=1 AND source='github' ORDER BY created LIMIT 20"
            ).fetchall()
        )
        for row in rows:
            did = row["id"]
            expires = row["created"] + 900

            def allowed():
                cfg = self.store.run(policy)
                current = self.store.run(
                    lambda db: db.execute(
                        "SELECT state,notify FROM discovery_queue WHERE id=?", (did,)
                    ).fetchone()
                )
                if (
                    not current
                    or current["state"] != "new"
                    or not current["notify"]
                    or not cfg.discovery
                    or row["grant_id"] != self.engine.authority("dot_discovery")
                    or row["repo"] not in cfg.repositories
                    or cfg.level not in {"active", "companion"}
                    or not permitted(cfg, row["category"], 0, time.time())
                    or expires <= time.time()
                ):
                    raise ValueError("permission_denied")
                self.engine.check("dot_notify")

            try:
                allowed()
                item = Finding.model_validate_json(row["body"])
                from marvin.core.rich_response import Markdown

                mid = (
                    "notify:"
                    + hashlib.sha256(("discovery." + did).encode()).hexdigest()
                )
                payload = dict(
                    origin="remote_notification",
                    category="discovery." + did,
                    source="Dot",
                    title=item.repository,
                    discovery_id=did,
                    persistent=False,
                    priority="info",
                    expires_at=expires,
                    content_markdown=item.message,
                    rich_response=RichResponse(
                        version=1, blocks=[Markdown(type="markdown", text=item.message)]
                    ).model_dump(),
                )

                def budget(db):
                    allowed()
                    self.engine.notification_budget(db)

                self.outbox.accept(
                    mid,
                    json.dumps(payload, sort_keys=True),
                    allowed,
                    before_insert=budget,
                )
            except ValueError:
                pass
            self.store.run(
                lambda db: db.execute(
                    "UPDATE discovery_queue SET notify=0 WHERE id=?", (did,)
                )
            )

    def visible(self):
        try:
            grant = self.engine.authority("dot_discovery")
        except ValueError:
            return []

        def read(db):
            cfg = policy(db)
            return [
                "discovery." + r["id"]
                for r in db.execute(
                    "SELECT * FROM discovery_queue WHERE source='github' AND state='new' AND grant_id=? AND created>?",
                    (grant, time.time() - 900),
                )
                if cfg.discovery
                and cfg.level in {"active", "companion"}
                and r["repo"] in cfg.repositories
                and permitted(cfg, r["category"], 0, time.time())
            ]

        return self.store.run(read)

    @staticmethod
    def from_report(db, event, mid, finding):
        # The committed Core message is the authority for this link, including on recovery.
        identity = "steam:" + event["source_id"] + ":" + finding["kind"]
        fingerprint = hashlib.sha256(identity.encode()).hexdigest()
        now = time.time()
        inserted = db.execute(
            """INSERT INTO discovery_queue(id,fingerprint,category,body,state,created,updated,
                   notify,grant_id,source,kind,subject_ref,report_message_id,observed_at)
               VALUES (?,?,'games',?,'new',?,?,0,'','steam',?,?,?,?)
               ON CONFLICT(fingerprint) DO NOTHING""",
            (event["id"], fingerprint, json.dumps(finding), now, now, finding["kind"],
             event["subject"], mid, event["observed"]))
        if inserted.rowcount:
            Discoveries.decision(db, event["id"], "new", now)

    def findings(self, source=None, before=0, limit=20):
        if source not in {None, "steam", "github"} or not 1 <= limit <= 40 or not 0 <= before < 2**63:
            raise ValueError("invalid_argument")
        rows = self.store.run(lambda db: db.execute(
            """SELECT rowid AS seq,id,source,kind,category,coalesce(subject_ref,repo) AS subject_ref,
                      state,created,updated,coalesce(observed_at,created) AS observed_at,report_message_id,
                      coalesce(json_extract(body,'$.app_id'),
                        (SELECT coalesce(json_extract(e.body,'$.facts.app_id'),json_extract(e.body,'$.facts.app_ids[0]'))
                         FROM significant_events e WHERE e.id=discovery_queue.id AND e.provider='steam')) AS app_id,
                      coalesce(json_extract(body,'$.title'),repo) AS title,
                      coalesce(json_extract(body,'$.summary'),json_extract(body,'$.hypothesis')) AS summary
               FROM discovery_queue WHERE source!='server' AND state!='rejected' AND (? IS NULL OR source=?)
                  AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?""",
            (source, source, before, before, limit + 1)).fetchall())
        return dict(items=[dict(r) for r in rows[:limit]],
                    next_cursor=rows[limit - 1]["seq"] if len(rows) > limit else None)

    def page(self, before=0, limit=20):
        if not 0 <= before < 2**63 or not 1 <= limit <= 40:
            raise ValueError("invalid_argument")
        rows = self.store.run(
            lambda db: db.execute(
                """SELECT rowid AS seq,id,coalesce(repo,'Сервер') AS repo,source,category,state,created,updated,
            coalesce(json_extract(body,'$.hypothesis'),json_extract(body,'$.title')) AS hypothesis,
            json_extract(body,'$.sha') AS sha,
            delegation_id,task_id,pr_url FROM discovery_queue WHERE source IN ('github','server') AND state!='rejected' AND (?=0 OR rowid<?)
            ORDER BY rowid DESC LIMIT ?""",
                (before, before, limit + 1),
            ).fetchall()
        )
        return dict(
            items=[dict(r) for r in rows[:limit]],
            next_cursor=rows[limit - 1]["seq"] if len(rows) > limit else None,
        )

    def details(self, did):
        def read(db):
            row = db.execute(
                "SELECT * FROM discovery_queue WHERE source IN ('github','server') AND id=? AND state!='rejected'", (did,)
            ).fetchone()
            if not row:
                raise ValueError("source_unavailable")
            info = dict(row)
            for key in ("source", "kind", "subject_ref", "report_message_id", "observed_at"):
                info.pop(key)
            if row["source"] == "server":
                info["source"] = "server"
            info.pop("grant_id")
            info.pop("evidence_key")
            info["finding"] = json.loads(info.pop("body"))
            info["decisions"] = [
                dict(item)
                for item in db.execute(
                    "SELECT state,at FROM discovery_decisions WHERE discovery_id=? ORDER BY rowid",
                    (did,),
                )
            ]
            return info

        return self.store.run(read)

    def decide(self, did, action, *, steam=False):
        def apply(db):
            row = db.execute(
                "SELECT * FROM discovery_queue WHERE id=?", (did,)
            ).fetchone()
            if not row or row["state"] == "rejected":
                raise ValueError("source_unavailable")
            if (steam or action == "archive") and row["source"] != "steam":
                raise ValueError("permission_denied")
            if row["state"] in {"analyzing", "fixing", "pr_created"}:
                raise ValueError("conflict")
            state = {
                "archive": "archived",
                "defer": "deferred",
                "delete": "rejected",
                "send": "awaiting_consent",
            }[action]
            if row["state"] == state:
                return
            handoff = None
            if action == "send":
                if row["source"] != "github":
                    raise ValueError("permission_denied")
                cfg = policy(db)
                if (
                    not cfg.discovery
                    or row["repo"] not in cfg.repositories
                    or row["category"] not in cfg.categories
                ):
                    raise ValueError("permission_denied")
                finding = Finding.model_validate_json(row["body"])
                if "match" in (
                    finding.open_issues,
                    finding.open_prs,
                    finding.active_tasks,
                ):
                    raise ValueError("conflict")
                links = "\n".join(
                    f"- {e.link} — {e.observation}" for e in finding.evidence
                )
                handoff = (
                    f"Исследовать {finding.repository} на {finding.sha} ({finding.branch}).\n"
                    f"Гипотеза: {finding.hypothesis}\nДоказательства:\n{links}\n"
                    + "\n".join(f"- {step}" for step in finding.plan)
                    + "\nСверить текущий SHA, открытые issues/PR и активные задачи. Вернуть подтверждение или опровержение. "
                    "Для исправления и отдельного PR требуется новое разрешение. Автослияние запрещено."
                )
            now = time.time()
            if action == "delete":
                db.execute(
                    "DELETE FROM discovery_decisions WHERE discovery_id=?", (did,)
                )
                db.execute(
                    """UPDATE discovery_queue SET repo=CASE WHEN source='github' THEN '' END,category='',body='{}',grant_id='',handoff=NULL,
                           delegation_id=NULL,task_id=NULL,pr_url=NULL WHERE id=?""",
                    (did,),
                )
            db.execute(
                "UPDATE discovery_queue SET state=?,updated=?,notify=0,handoff=? WHERE id=?",
                (state, now, handoff, did),
            )
            self.decision(db, did, state, now)

        self.store.run(apply)
