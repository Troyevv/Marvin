"""Engineering goals in the existing commander Store, outside replaceable projections."""

import json
import time
from collections import Counter
from uuid import uuid4

from marvin.core.models import now
from ..game import GameData
from ..shipyard import fleet_identity, observed_hulls
from ..paging import continuation, position, signature
from ..queries import latest_scope
from ..values import dump
from .budget import candidates, catalog, comparison, assess, family_for, localized_module, trader_reference


def page(items, binding, cursor, limit):
    key = signature([binding, items])
    offset, part = position(cursor, key)
    if part or offset > len(items):
        raise ValueError("invalid_argument")
    end = offset + limit
    return items[offset:end], continuation(key, end) if end < len(items) else None


def header(plan, focus):
    fields = ("plan_id", "title", "ship_id", "priority", "revision", "status", "catalog_version", "reserve_held")
    return {**{k: plan[k] for k in fields}, "selected": plan["plan_id"] == focus}


class Snapshot:
    def __init__(self, db, control, scope=None):
        self.db = db
        self.scope = scope or latest_scope(db, control)
        if not self.scope or json.loads(self.scope)[0] != "live":
            raise ValueError("engineering_live_required")
        self.base = (control["active"], self.scope)
        from ..projections import VERSION
        self.rebuilding = control["building"] is not None or control["version"] != VERSION
        self.context = GameData.scope_context(db, control, self.scope)
        # Keep decisions in their original namespace. A late reset can split
        # the chain on replay, so destructive re-keying would lose provenance.
        world, fid, epoch = json.loads(self.scope)
        sessions = db.execute("""SELECT id FROM sessions s JOIN journal_order j ON j.seq=s.first_seq
            WHERE s.edition=? AND scope=? ORDER BY j.ordering""", self.base)
        origins = [dump([world, fid, "unconfirmed/" + row[0]]) for row in sessions]
        self.origin = origins[-1] if epoch.startswith("unconfirmed/") else self.scope
        self.focus_origin = origins[-1]
        self.origins = dict.fromkeys([self.scope, *origins])
        self.plans, self.owners = {}, {}
        self.focus, self.focus_revision = None, 0
        for origin in self.origins:
            for key, content in db.execute("SELECT id,content FROM engineering_plans WHERE scope=?", (origin,)):
                if key in self.plans:
                    raise ValueError("conflict")
                self.plans[key], self.owners[key] = json.loads(content), origin
            focus = db.execute("SELECT plan,revision FROM engineering_focus WHERE scope=?", (origin,)).fetchone()
            if focus and focus[1]:
                self.focus = focus[0]
                self.focus_revision += focus[1]
        if self.plans.get(self.focus, {}).get("status") != "active":
            self.focus = None
        self.engineers = {}
        for _, record, *_ in self.entities("engineers"):
            name = catalog()["engineer_ids"].get(str(record.get("EngineerID"))) or record.get("Engineer")
            if name:
                self.engineers[name.replace("'", '"')] = record
        self.stock = dict(db.execute("SELECT item,count FROM stock WHERE edition=? AND scope=? AND container='materials'", self.base))
        self.stock_known = any(k == "materials" for k, *_ in self.entities("stock_snapshot"))
        self.owned = {self.context["ship"], *(k for k, *_ in self.entities("fleet"))}

    def entities(self, section, owner=""):
        rows = self.db.execute("""SELECT object,data,seq,quality FROM entities
            WHERE edition=? AND scope=? AND section=? AND owner=?""", (*self.base, section, owner))
        return [(key, json.loads(data), seq, quality) for key, data, seq, quality in rows]

    def slots(self, ship):
        if ship not in self.owned:
            return {}
        return {key: (data, str(seq), quality) for key, data, seq, quality in self.entities("modules", ship)}

    def same_installation(self, ship, target, seq):
        baseline = target.get("snapshot_id")
        if not baseline:
            return False
        if baseline == seq:
            return True
        if not baseline.isascii() or not baseline.isdecimal() or len(baseline) > 18 or not seq:
            return False
        # The projection can replay late observations. Order by Journal order, not ingest seq.
        args = (*self.base, ship)
        base = self.db.execute("""SELECT ordering FROM game_history WHERE edition=? AND scope=?
            AND object=? AND section='configuration' AND seq=?""", (*args, int(baseline))).fetchone()
        if not base:
            return False
        changes = self.db.execute("""SELECT action,details FROM game_history WHERE edition=? AND scope=?
            AND object=? AND section='configuration' AND ordering>=? ORDER BY ordering""", (*args,base[0]))
        slot_id, symbol = target["slot_id"], target["expected_module_symbol"].lower()
        for index,(action, payload) in enumerate(changes):
            observation = json.loads(payload)
            if action == "Loadout":
                slots = {m.get("Slot"):m.get("Item") for m in observation.get("modules",[])}
                if str(slots.get(slot_id)).lower() != symbol:
                    return False
            elif action in {"EngineerCraft","EngineerLegacyConvert"}:
                if observation.get("Slot") == slot_id and str(observation.get("Module")).lower() != symbol:
                    return False
            elif index == 0 or slot_id in (observation.get("FromSlot"),observation.get("ToSlot"),observation.get("Slot")):
                return False
            elif any(m.get("Slot")==slot_id for m in observation.get("Items",[])):
                return False
        return True

    def find(self, plan_id):
        if plan_id not in self.plans:
            raise ValueError("not_found")
        return self.plans[plan_id]

    def requirements(self, plan):
        slots = self.slots(plan["ship_id"])
        need, progress = Counter(), []
        for target in plan["targets"]:
            slot, seq, quality = slots.get(target["slot_id"], ({}, None, None))
            cost, evidence = assess(target, slot, self.engineers)
            if quality != "known" or not self.same_installation(plan["ship_id"], target, seq):
                evidence["reasons"].append("Снимок слота требует повторной сверки")
                evidence.update(plannable=False, complete=False, grade_complete=False, effect_complete=None)
                cost.clear()
            if plan["catalog_version"] != catalog()["version"]:
                evidence["reasons"].append("Версия каталога изменилась")
                evidence.update(plannable=False, complete=False)
                cost.clear()
            compare = comparison(target, slot) if not evidence["reasons"] else []
            progress.append(dict(ingredients=dict(cost), comparison=compare, slot_id=target["slot_id"], **evidence))
            need.update(cost)
        return need, progress

    def effective_reserve(self, plan, requirements=None):
        held = plan["reserve"]
        if not held or plan["status"] != "active" or self.rebuilding:
            return held
        need, progress = requirements or self.requirements(plan)
        need = need.copy()
        for target, row in zip(plan["targets"], progress):
            if not row["reasons"]:
                continue
            # A proven full grade can release its ingredients even if the
            # effect is unobserved. Keep the entire possible effect claim.
            if not row["grade_complete"] or row["effect_complete"] is not None:
                return held
            effect = target.get("experimental_effect_id")
            family, _ = family_for(self.slots(plan["ship_id"])[target["slot_id"]][0])
            if not effect or effect not in family.get("effects", {}):
                return held
            need.update(family["effects"][effect]["ingredients"])
        # A deposit changes stock, never the existing claim. Only a verified target
        # can lower the outstanding amount recorded at the last allocation.
        return {mat: min(qty, need[mat]) for mat, qty in held.items() if qty and need[mat]}

    def protected(self, exclude):
        reserved = Counter()
        for other in self.plans.values():
            if other["plan_id"] != exclude and other["reserve_held"]:
                reserved.update(self.effective_reserve(other))
        return reserved

    def budget(self, plan):
        need, progress = self.requirements(plan)
        others = self.protected(plan["plan_id"])
        rows = []
        for mat, qty in sorted(need.items()):
            stock = self.stock.get(mat, 0 if self.stock_known else None)
            available = None if stock is None else max(0, stock - others[mat])
            material = catalog()["materials"][mat]
            rows.append(dict(grade=material["grade"], inventory_limit=material["limit"],
                             gathering=material["gathering"], exchange=trader_reference(mat), material_id=mat, name=material["name"],
                             category=material["category"], needed=qty, stock=stock,
                             other_reserve=others[mat], available=available,
                             deficit=None if available is None else max(0, qty-available)))
        reasons = [reason for p in progress for reason in p["reasons"]]
        deficit = None if reasons or any(r["deficit"] is None for r in rows) else sum(r["deficit"] for r in rows)
        action = ("План отменён. Для новых улучшений создайте план" if plan["status"] == "cancelled" else
                  reasons[0] if reasons else "Дождаться снимка материалов" if deficit is None
                  else "Пополнить материалы" if deficit else "Посетить выбранного инженера" if need
                  else "Целевое оснащение подтверждено")
        return dict(materials=rows, progress=progress, exact=not reasons,
                    needed=sum(need.values()) if need or not reasons else None,
                    deficit=deficit, next_action=action)


def reconcile_reserves(db, scopes):
    """Checkpoint proven decreases in the transaction publishing the projection.

    Decision history retains the original commitment. A later unknown slot or
    stock refill must never resurrect units already freed for another plan.
    """
    # Historical Stores can replay their observations before the plans migration.
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='engineering_plans'").fetchone():
        return
    control = db.execute("SELECT * FROM projection_control").fetchone()
    origins = {row[0] for row in db.execute("SELECT DISTINCT scope FROM engineering_plans")}
    if not origins:
        return
    candidates = set()
    for scope, session in db.execute("SELECT scope,id FROM sessions WHERE edition=?", (control["active"],)):
        if scopes is not None and scope not in scopes:
            continue
        world, fid, _ = json.loads(scope)
        if scope in origins or dump([world, fid, "unconfirmed/" + session]) in origins:
            candidates.add(scope)
    for scope in candidates:
        snapshot = Snapshot(db, control, scope)
        for plan in snapshot.plans.values():
            if plan["status"] != "active":
                continue
            need, progress = snapshot.requirements(plan)
            owner = snapshot.owners[plan["plan_id"]]
            if progress and all(row["complete"] for row in progress):
                # Observed completion is not an edit to the user's goal.
                completed = dict(plan, status="completed", reserve_held=False, reserve={})
                db.execute("UPDATE engineering_plans SET content=? WHERE scope=? AND id=?",
                           (dump(completed), owner, plan["plan_id"]))
                if snapshot.focus == plan["plan_id"]:
                    db.execute("""INSERT INTO engineering_focus VALUES(?,NULL,1) ON CONFLICT(scope)
                        DO UPDATE SET plan=NULL,revision=revision+1""", (snapshot.focus_origin,))
                continue
            remaining = snapshot.effective_reserve(plan, (need, progress))
            if remaining != plan["reserve"]:
                db.execute("UPDATE engineering_plans SET content=? WHERE scope=? AND id=?",
                           (dump({**plan, "reserve": remaining}), owner, plan["plan_id"]))


class EngineeringPlans:
    def __init__(self, game):
        self.game = game

    def read(self, fn):
        with self.game.read() as (db, c):
            return fn(Snapshot(db, c))

    @staticmethod
    def ship_rows(s, ships):
        fleet = dict((k, v) for k, v, *_ in s.entities("fleet"))
        from ..outfitting import engineering_slot_label
        rows = []
        for key in sorted(s.owned - {None}):
            ship, stored = ships.get(key, {}), fleet.get(key, {})
            rows.append(dict(ship_id=key, **fleet_identity(key, ship, stored),
                             current=key == s.context["ship"], slots=[dict(localized_module(slot), slot_label=engineering_slot_label(slot["Slot"]))
                                 for slot, _, _ in s.slots(key).values()]))
        return rows

    def ships(self):
        return self.read(lambda s: self.ship_rows(s, observed_hulls(s.db, s.base)))

    def overview(self):
        def read(s):
            hulls = observed_hulls(s.db, s.base)
            plans = self.headers(s)
            for plan in plans:
                key = plan["ship_id"]
                if key not in s.owned:
                    plan["former_ship"] = dict(ship_id=key, **fleet_identity(key, hulls.get(key, {}), {}))
            return dict(ships=self.ship_rows(s, hulls), plans=plans, focus_revision=s.focus_revision,
                        focused_plan_id=s.focus, pilot=signature(s.scope),
                        fleet_known=any(q == "known" for _, _, _, q in s.entities("fleet_snapshot")))
        return self.read(read)

    def options(self, ship_id, slot_id, cursor=None, limit=50):
        def read(s):
            slot, seq, quality = s.slots(ship_id).get(slot_id, ({}, None, None))
            item = slot.get("Item")
            choices = []
            family, reason = family_for(slot)
            effects = sorted(family.get("effects", {}))
            for key, bp in sorted(family.get("blueprints", {}).items()):
                choices.append(dict(blueprint_id=key, name=catalog()["blueprints"][key]["name"],
                                    grades=[n for n, recipe in enumerate(bp["grades"], 1) if recipe],
                                    effects=effects, effect_labels={e:catalog()["effects"][e]["display_name"] for e in effects},
                                    engineers=candidates(bp, s.engineers)))
            rows, following = page(choices, [s.scope, ship_id, slot_id, seq, catalog()["version"]], cursor, limit)
            stamp = self.game.provenance(s.db, int(seq)) if seq else {}
            return dict(ship_id=ship_id, slot_id=slot_id, module_symbol=item, snapshot_id=seq,
                        source_time=stamp.get("source_time"), catalog_version=catalog()["version"], options=rows,
                        reason=("Слот не наблюдался" if not item else "Оснащение подтверждено частично" if quality != "known"
                                else reason), next_cursor=following)
        return self.read(read)

    @staticmethod
    def headers(s, ship_id=None, statuses=None):
        return [header(p, s.focus) for p in sorted(s.plans.values(), key=lambda p: (-p["priority"], p["plan_id"]))
                if (not ship_id or p["ship_id"] == ship_id) and (not statuses or p["status"] in statuses)]

    def listing(self, ship_id=None, statuses=None, cursor=None, limit=50):
        def read(s):
            items = self.headers(s, ship_id, statuses)
            rows, following = page(items, [s.scope, ship_id, statuses, s.focus_revision], cursor, limit)
            return dict(plans=rows, focused_plan_id=s.focus, focus_revision=s.focus_revision, next_cursor=following)
        return self.read(read)

    def detail(self, plan_id, section="configuration", cursor=None, limit=50):
        def read(s):
            plan = s.find(plan_id)
            budget = s.budget(plan)
            materials, progress = budget.pop("materials"), budget.pop("progress")
            if section == "history":
                items = [json.loads(row[0]) for row in s.db.execute(
                    "SELECT content FROM engineering_history WHERE scope=? AND plan=? ORDER BY revision DESC", (s.owners[plan_id], plan_id))]
            else:
                items = {"configuration": plan["targets"], "materials": materials, "progress": progress}[section]
            rows, following = page(items, [s.scope, plan_id, plan["revision"], section], cursor, limit)
            return dict(plan=header(plan, s.focus), section=section, **budget,
                        **{("targets" if section == "configuration" else section): rows},
                        source_time=s.context["source_time"], next_cursor=following)
        return self.read(read)

    def intent(self, s, cmd, plan_id):
        if s.rebuilding:
            raise ValueError("engineering_rebuilding")
        op = cmd.op
        if op == "create":
            if plan_id in s.plans:
                raise ValueError("conflict")
            if cmd.ship_id not in s.owned:
                raise ValueError("not_found")
            previous = None
            plan = dict(plan_id=plan_id, revision=0, title=cmd.title, ship_id=cmd.ship_id,
                        priority=cmd.priority, status="draft", reserve_held=False, reserve={})
        else:
            previous = s.find(cmd.plan_id)
            if previous["revision"] != cmd.expected_revision:
                raise ValueError("conflict")
            plan = {**previous, "reserve": s.effective_reserve(previous)}
        if op in ("create", "edit_targets"):
            if cmd.catalog_version != catalog()["version"]:
                raise ValueError("conflict")
            slots = s.slots(plan["ship_id"])
            targets = [t.model_dump(exclude_unset=True) for t in cmd.targets]
            for target in targets:
                slot = slots.get(target["slot_id"])
                if slot and not target.get("snapshot_id"):
                    target["snapshot_id"] = slot[1]
            plan.update(catalog_version=cmd.catalog_version, targets=targets)
        allowed = {"activate": {"draft"}, "resume": {"paused","blocked"}, "pause": {"active","blocked"},
                   "select": {"active"}, "release_reserve": {"paused"}, "edit_targets": {"draft","paused","active","blocked"},
                   "cancel": {"draft","active","paused","blocked"}}
        if op in allowed and plan["status"] not in allowed[op]:
            raise ValueError("conflict")
        activate = op in ("resume", "activate") or (op == "create" and cmd.activate)
        if activate:
            plan.update(status="active", reserve_held=True)
        if op == "pause":
            plan["status"] = "paused"
        if op == "cancel":
            plan["status"] = "cancelled"
        if op in ("release_reserve","cancel"):
            plan.update(reserve_held=False, reserve={})
        budget = s.budget(plan)
        if plan["status"] == "active" and all(row["complete"] for row in budget["progress"]):
            plan.update(reserve={}, reserve_held=False)
            if op != "resume":
                plan["status"] = "completed"
        if plan["status"] == "active":
            claimed = {t["slot_id"] for t in plan["targets"]}
            if any(other["plan_id"] != plan_id and other["status"] == "active"
                   and other["ship_id"] == plan["ship_id"]
                   and any(t["slot_id"] in claimed for t in other["targets"]) for other in s.plans.values()):
                raise ValueError("conflict")
            if any(not row["plannable"] for row in budget["progress"]):
                raise ValueError("engineering_unverified")
            if op != "select":
                if any(r["available"] is None for r in budget["materials"]):
                    raise ValueError("engineering_inventory_unknown")
                plan["reserve"] = {r["material_id"]: min(r["needed"], r["available"]) for r in budget["materials"]}
        if (op == "edit_targets" and plan["reserve_held"] and plan["status"] == "paused"
                and budget["exact"] and not s.rebuilding):
            plan["reserve"] = {r["material_id"]: min(r["needed"], plan["reserve"].get(r["material_id"], 0))
                               for r in budget["materials"]}
        focus = s.focus
        if op == "select" or getattr(cmd, "select_for_guidance", False):
            if cmd.expected_focus_revision != s.focus_revision or s.context["ship"] != plan["ship_id"]:
                raise ValueError("conflict")
            if plan["status"] == "active":
                focus = plan_id
        elif focus == plan_id and plan["status"] != "active":
            focus = None
        plan["revision"] += 1
        slots = s.slots(plan["ship_id"])
        return dict(scope=s.scope, session=s.context["id"], op=op, before=previous, after=plan, old_focus=s.focus, focus=focus,
                    focus_revision=s.focus_revision, budget=budget, slots=[
                        slots.get(t["slot_id"]) for t in plan["targets"]])

    def change(self, key, cmd, authorize, consent, *, proposed_id=None):
        normalized = cmd.model_dump()
        if hasattr(cmd, "targets"):
            for row, target in zip(normalized["targets"], cmd.targets):
                if "experimental_effect_id" not in target.model_fields_set:
                    row.pop("experimental_effect_id")
        digest = signature(normalized)
        plan_id = cmd.plan_id if cmd.op != "create" else (proposed_id or uuid4().hex)

        def prior(s):
            receipts = [row for origin in s.origins for row in s.db.execute(
                "SELECT digest,response FROM engineering_receipts WHERE scope=? AND key=?", (origin, key))]
            if len(receipts) > 1 or (receipts and receipts[0][0] != digest):
                raise ValueError("conflict")
            return json.loads(receipts[0][1]) if receipts else None

        def prepare(s):
            authorize()
            receipt = prior(s)
            return receipt, None if receipt else self.intent(s, cmd, plan_id)

        receipt, intent = self.read(prepare)
        if receipt:
            return receipt
        deadline = time.monotonic() + 30
        consent(intent)

        def commit(db):
            db.execute("BEGIN IMMEDIATE")
            authorize()
            if time.monotonic() >= deadline:
                raise ValueError("timeout")
            s = Snapshot(db, db.execute("SELECT * FROM projection_control").fetchone())
            if s.scope != intent["scope"]:
                raise ValueError("conflict")
            if receipt := prior(s):
                return receipt
            try:
                fresh = self.intent(s, cmd, plan_id)
            except ValueError as exc:
                # The exact approved intent was possible at preview time.
                raise ValueError("conflict") from exc
            if fresh != intent:
                raise ValueError("conflict")
            p, focus, b = fresh["after"], fresh["focus"], fresh["budget"]
            focus_revision = s.focus_revision + int(focus != s.focus)
            owner = s.owners.get(plan_id, s.origin)
            db.execute("""INSERT INTO engineering_plans VALUES(?,?,?,?) ON CONFLICT(scope,id)
                DO UPDATE SET revision=excluded.revision,content=excluded.content""",
                       (owner, plan_id, p["revision"], dump(p)))
            if focus != s.focus:
                db.execute("""INSERT INTO engineering_focus VALUES(?,?,1) ON CONFLICT(scope)
                    DO UPDATE SET plan=excluded.plan,revision=revision+1""", (s.focus_origin, focus))
            log = dict(op=cmd.op, revision=p["revision"], time=now(), catalog_version=p["catalog_version"],
                       targets=p["targets"], status=p["status"], reserve=p["reserve"], focus=focus)
            db.execute("INSERT INTO engineering_history VALUES(?,?,?,?)", (owner, plan_id, p["revision"], dump(log)))
            receipt = dict(receipt_id=uuid4().hex, plan_id=plan_id, revision=p["revision"], status=p["status"],
                           focused_plan_id=focus, focus_revision=focus_revision, reserve_held=p["reserve_held"],
                           needed=b["needed"], deficit=b["deficit"], exact=b["exact"], next_action=b["next_action"])
            db.execute("INSERT INTO engineering_receipts VALUES(?,?,?,?)", (owner, key, digest, dump(receipt)))
            authorize()
            if time.monotonic() >= deadline:
                raise ValueError("timeout")
            return receipt
        return self.game.store.run(commit)
