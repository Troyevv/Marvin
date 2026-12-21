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


OBSTACLES = {"docking": "Не могу пристыковаться", "service": "Услуга недоступна",
             "materials": "Не хватает ресурсов", "board": "Нет подходящих заданий",
             "other": "Не могу выполнить этап"}


def title(plan):
    return plan.get("title") or "Сдать курьерские задания"


def instruction(row, flight, review):
    if row["status"] in ("check", "blocked"):
        return "Проверьте назначение" if row["alert"] == "redirect" else "Нужна сверка"
    if row["kind"] == "acquire_materials":
        return "Соберите материалы"
    if row["kind"] == "engineer_module":
        return "Примените улучшение"
    if row["kind"] != "courier":
        return ""
    address, _, market = row["group"].partition("/")
    if address == flight["system_address"]:
        if market == flight["docked_market"]:
            return "Сдайте задание"
        return "Пристыкуйтесь в целевом порту"
    if address in review.route:
        return "Следуйте по маршруту"
    return "Постройте маршрут"


def describe(plan, review, flight):
    state = progress(plan, review.rules)
    row = state["current"]
    obstacle = plan.get("obstacle") or {}
    if row:
        row["instruction"] = instruction(row, flight, review)
        if obstacle.get("step") == row["key"]:
            row["obstacle"] = OBSTACLES[obstacle["reason"]]
            row["instruction"] = "Проверьте препятствие"
    return dict(state, title=title(plan), plan_id=plan["plan_id"],
                materials=getattr(review, "materials", []))


def progress(plan, rules):
    rows = evaluate(steps_of(plan), rules)
    current = next((row for row in rows if row["status"] != "done"), None)
    status = plan["status"]
    if status == "active" and not current:
        status = "completed"
    return dict(status=status, rows=rows, current=current, revision=plan["revision"])


def commit(db, scope, plan, action, steps, token, key, now, floor, pinned, obstacle=None):
    """Append one edition in the same writer transaction as the validation."""
    status = plan["status"]
    if action == "start" and status in ("empty", "completed", "cancelled", "paused"):
        record = dict(plan_id=uuid4().hex, version=1, status="active",
                      started=now.isoformat(), floor=floor)
    elif action in ("revise", "block", "unblock") and status == "active":
        record = dict(plan, obstacle=obstacle)
    elif (status, action) in (("active", "pause"), ("paused", "resume"),
                              ("paused", "cancel"), ("active", "cancel")):
        record = dict(plan, status={"pause": "paused", "resume": "active", "cancel": "cancelled"}[action])
        steps = steps_of(plan)
    else:
        raise ValueError("conflict")
    if not 1 <= len(steps) <= 24 or len(set(s.key for s in steps)) != len(steps):
        raise ValueError("invalid_argument")
    if action in ("start", "revise"):
        if steps[0].kind == "acquire_materials":
            record["title"] = steps[0].target["title"]
        previous = {s.key: s for s in steps_of(plan)} if action == "revise" else {}
        for step in steps:
            if step.kind == "courier":
                prior = previous.get(step.key)
                if prior and all(prior.target[k] == step.target[k] for k in ("system", "station")):
                    step.target.update(started=prior.target.get("started", plan["started"]),
                                       floor=prior.target.get("floor", plan["floor"]))
                else:
                    step.target.update(started=now.isoformat(), floor=floor)
        record["constraints"] = {"order": "confirmed", "pinned": pinned}
    record.update(source="command", steps=[asdict(step) for step in steps], revision=plan["revision"] + 1,
                  action=action, changed=now.isoformat())
    if action in ("resume", "start") and status != "empty":
        db.execute("UPDATE activity_plans SET head=0 WHERE scope=? AND head=1 AND json_extract(content,'$.status')='active'", (scope,))
    db.execute("UPDATE activity_plans SET head=0 WHERE scope=? AND head=1 AND json_extract(content,'$.plan_id')=?",
               (scope, record["plan_id"]))
    db.execute("INSERT INTO activity_plans(scope,revision,request,digest,content,head) VALUES(?,?,?,?,?,1)",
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
    from .plan_engineering import EngineeringReview
    from .shipyard import fleet_identity, observed_hulls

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
        engineering = EngineeringReview(db, control, flight)

        def reviewer(record):
            if record["steps"] and record["steps"][0]["kind"] == "acquire_materials":
                return engineering
            return (provider or CourierReview)(db, control, flight, record, now)

        review = reviewer(plan)
        current = describe(plan, review, flight)
        plan["status"] = current["status"]
        if cmd.action == "overview":
            history = db.execute("""SELECT revision,json_extract(content,'$.action'),
                                json_extract(content,'$.changed'),json_extract(content,'$.title'),
                                json_extract(content,'$.obstacle.reason') FROM activity_plans
                                WHERE scope=? ORDER BY revision DESC LIMIT 32""", (scope,))
            paused = db.execute("""SELECT content FROM activity_plans WHERE scope=? AND head=1
                                AND json_extract(content,'$.status')='paused' ORDER BY revision DESC""", (scope,))
            ship = session["ship"]
            hull = observed_hulls(db, (control["active"], scope)).get(ship, {})
            info = fleet_identity(ship, hull, {})
            options = CourierReview(db, control, flight, plan, now) if review is engineering else review
            return dict(current, options=options.options(), engineering=engineering.options(),
                        ship=" · ".join(dict.fromkeys([info["model"], info["name"]])),
                        paused=[dict(id=p["plan_id"], title=title(p), changed=p["changed"],
                                     target=p["steps"][0]["target"].get("station"))
                                for p in (json.loads(r[0]) for r in paused)],
                        history=[[n, a, stamp, t or "Курьерские задания", OBSTACLES.get(reason, "")]
                                 for n, a, stamp, t, reason in history],
                        pinned=plan.get("constraints", {}).get("pinned", ""),
                        context=flight["context"])
        if cmd.context != flight["context"]:
            raise ValueError("conflict")
        # Keep v10 receipts replayable for an unchanged courier command.
        payload = [cmd.context, cmd.revision, cmd.operation, cmd.selection, cmd.pinned, cmd.digest]
        if cmd.plan_id or cmd.engineering_id or cmd.obstacle:
            payload.extend([cmd.plan_id, cmd.engineering_id, cmd.obstacle])
        request = signature(payload)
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
        op = cmd.operation
        if cmd.plan_id and cmd.plan_id != plan["plan_id"]:
            if op != "resume" or plan["status"] == "active":
                raise ValueError("conflict")
            saved = db.execute("""SELECT content FROM activity_plans WHERE scope=? AND head=1
                AND json_extract(content,'$.plan_id')=? AND json_extract(content,'$.status')='paused'""",
                (scope, cmd.plan_id)).fetchone()
            if not saved:
                raise ValueError("conflict")
            plan = dict(json.loads(saved[0]), revision=cmd.revision)
            review = reviewer(plan)
            current = describe(plan, review, flight)
        if ((op == "start" and plan["status"] == "active")
                or (op in ("revise", "pause", "block", "unblock") and plan["status"] != "active")
                or (op == "resume" and plan["status"] != "paused")
                or (op == "cancel" and plan["status"] not in ("active", "paused"))):
            raise ValueError("conflict")
        if ((cmd.engineering_id and op != "start") or (cmd.obstacle and op != "block")
                or (cmd.selection and op not in ("start", "revise"))):
            raise ValueError("invalid_argument")
        if cmd.pinned and cmd.pinned not in cmd.selection:
            raise ValueError("invalid_argument")
        obstacle = None
        if op == "block":
            if not cmd.obstacle or not current["current"]:
                raise ValueError("invalid_argument")
            obstacle = dict(step=current["current"]["key"], reason=cmd.obstacle)
        if op == "start" and cmd.engineering_id:
            if cmd.selection:
                raise ValueError("invalid_argument")
            review = engineering
            steps = review.propose(cmd.engineering_id)
        elif op in ("start", "revise"):
            if op == "start" and not provider:
                # A new goal must not inherit evidence from an earlier plan.
                review = CourierReview(db, control, flight, dict(steps=[]), now)
            if review is engineering:
                raise ValueError("invalid_argument")
            steps = review.propose(op, cmd.selection, cmd.pinned)
        else:
            steps = steps_of(plan)
        rows = evaluate(steps, review.rules)
        materials = getattr(review, "materials", [])
        focus = engineering.ledger.focus if op == "start" and engineering.ledger else None
        digest = signature([flight["context"], flight["system_address"], flight["docked_market"],
                            session["ship"], flight["vehicle"], current, op, cmd.pinned, rows,
                            materials, obstacle, focus])
        if cmd.action == "preview":
            return dict(rows=rows, digest=digest, key=uuid4().hex, materials=materials,
                        focus=engineering.ledger.plans[focus]["title"] if focus and focus != cmd.engineering_id else "")
        if digest != cmd.digest:
            raise ValueError("conflict")
        authorize()
        record = commit(db, scope, plan, cmd.operation, steps, request, cmd.key, now, control["revision"],
                        cmd.pinned, obstacle)
        return dict(revision=record["revision"])

    if cmd.action == "apply":
        return module.store.run(execute)
    with module.game.read() as (db, _):
        return execute(db)
