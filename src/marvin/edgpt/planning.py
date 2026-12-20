"""Local intents. Only player decisions are stored here. Evidence stays in the archive."""
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from .paging import signature
from .values import dump


@dataclass(frozen=True)
class Step:
    key: str
    kind: str
    target: dict


@dataclass(frozen=True)
class Outcome:
    status: Literal["pending", "blocked", "check", "done"]
    reason: str
    evidence: str = ""
    alert: str = ""
    deadline: str = ""
    group: str = ""


def evaluate(steps, rules):
    """Evaluate every independent criterion, even when completed out of order."""
    rows = []
    for step in steps:
        rule = rules.get(step.kind)
        outcome = rule(step) if rule else Outcome("check", "Тип действия недоступен")
        rows.append(dict(asdict(step), **asdict(outcome)))
    return rows


def latest(db, scope):
    row = db.execute("""SELECT revision,content FROM activity_plans WHERE scope=?
                        ORDER BY revision DESC LIMIT 1""", (scope,)).fetchone()
    if row:
        return dict(json.loads(row["content"]), revision=row["revision"])
    return dict(revision=0, status="empty", steps=[], plan_id="")


def steps_of(plan):
    return [Step(**item) for item in plan["steps"]]


def focused(plan, rules):
    for step in steps_of(plan):
        row, = evaluate([step], rules)
        if row["status"] != "done":
            return row


def progress(plan, rules):
    rows = evaluate(steps_of(plan), rules)
    current = next((row for row in rows if row["status"] != "done"), None)
    status = plan["status"]
    if status == "active" and not current:
        status = "completed"
    return dict(status=status, rows=rows, current=current, revision=plan["revision"])


def commit(db, scope, plan, action, steps, token, key, now, floor, pinned):
    """Append one edition in the same writer transaction as the validation."""
    status = plan["status"]
    if action == "start" and status in ("empty", "completed", "cancelled"):
        record = dict(plan_id=uuid4().hex, version=1, status="active",
                      started=now.isoformat(), floor=floor)
    elif action == "revise" and status == "active":
        record = dict(plan)
    elif (status, action) in (("active", "pause"), ("paused", "resume"),
                              ("paused", "cancel"), ("active", "cancel")):
        record = dict(plan, status={"pause": "paused", "resume": "active", "cancel": "cancelled"}[action])
        steps = steps_of(plan)
    else:
        raise ValueError("conflict")
    if not 1 <= len(steps) <= 24 or len(set(s.key for s in steps)) != len(steps):
        raise ValueError("invalid_argument")
    if action in ("start", "revise"):
        record["constraints"] = {"order": "confirmed", "pinned": pinned}
    record.update(source="command", steps=[asdict(step) for step in steps], revision=plan["revision"] + 1,
                  action=action, changed=now.isoformat())
    db.execute("INSERT INTO activity_plans(scope,revision,request,digest,content) VALUES(?,?,?,?,?)",
               (scope, record["revision"], key, token, dump(record)))
    return record


def alert_key(scope, plan, row, episode):
    if plan["status"] == "active" and row and row["alert"]:
        return signature([scope, plan["plan_id"], row["kind"], row["key"], row["alert"], episode])
    return ""


def command(module, cmd, authorize, clock=None, provider=None):
    from .couriers import CourierReview
    from .flight_state import snapshot
    from .live import current_session

    def execute(db):
        authorize()
        if cmd.action == "apply":
            db.execute("BEGIN IMMEDIATE")
        control = db.execute("SELECT * FROM projection_control").fetchone()
        directory, session = current_session(module, db, control)
        flight = snapshot(module, db, control, session, directory)
        if not flight["active"] or control["building"] is not None:
            raise ValueError("source_unavailable")
        scope = session["scope"]
        now = clock or datetime.now(UTC)
        plan = latest(db, scope)
        review = (provider or CourierReview)(db, control, flight, plan, now)
        current = progress(plan, review.rules)
        plan["status"] = current["status"]
        if cmd.action == "overview":
            history = db.execute("""SELECT revision,json_extract(content,'$.action'),
                                json_extract(content,'$.changed') FROM activity_plans
                                WHERE scope=? ORDER BY revision DESC LIMIT 10""", (scope,))
            return dict(current, options=review.options(), history=[list(r) for r in history],
                        pinned=plan.get("constraints", {}).get("pinned", ""),
                        context=flight["context"])
        if cmd.context != flight["context"]:
            raise ValueError("conflict")
        request = signature([cmd.context, cmd.revision, cmd.operation, cmd.selection, cmd.pinned, cmd.digest])
        if cmd.action == "apply":
            if not (cmd.key and cmd.digest):
                raise ValueError("invalid_argument")
            old = db.execute("SELECT digest,revision FROM activity_plans WHERE scope=? AND request=?",
                             (scope, cmd.key)).fetchone()
            if old:
                if old["digest"] != request:
                    raise ValueError("conflict")
                return dict(revision=old["revision"])
        if plan["revision"] != cmd.revision:
            raise ValueError("conflict")
        if cmd.operation == "start" and plan["status"] not in ("empty", "completed", "cancelled"):
            raise ValueError("conflict")
        if cmd.pinned and cmd.pinned not in cmd.selection:
            raise ValueError("invalid_argument")
        steps = review.propose(cmd.operation, cmd.selection, cmd.pinned)
        rows = evaluate(steps, review.rules)
        digest = signature([flight["context"], flight["system_address"], flight["docked_market"],
                            session["ship"], flight["vehicle"], current, cmd.operation, cmd.pinned, rows])
        if cmd.action == "preview":
            return dict(rows=rows, digest=digest, key=uuid4().hex)
        if digest != cmd.digest:
            raise ValueError("conflict")
        authorize()
        record = commit(db, scope, plan, cmd.operation, steps, request, cmd.key, now, control["revision"],
                        cmd.pinned)
        return dict(revision=record["revision"])

    if cmd.action == "apply":
        return module.store.run(execute)
    with module.game.read() as (db, _):
        return execute(db)
