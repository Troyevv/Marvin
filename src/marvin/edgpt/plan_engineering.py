"""A reference to a confirmed engineering goal. The engineering ledger owns all quantities."""
import json
from functools import cached_property

from .engineering.plans import Snapshot
from .outfitting import engineering_slot_label
from .paging import signature
from .planning import Outcome, Step


class EngineeringReview:
    def __init__(self, db, control, flight):
        self.db, self.control, self.flight = db, control, flight
        self.rules = {"acquire_materials": self.check, "engineer_module": self.check}
        self.materials = []
        self.budgets = {}

    @cached_property
    def ledger(self):
        scope = self.flight["scope"]
        if json.loads(scope)[0] == "live":
            return Snapshot(self.db, self.control, scope)

    def options(self):
        if not self.ledger:
            return []
        return [dict(id=key, title=p["title"], focused=key == self.ledger.focus)
                for key, p in self.ledger.plans.items()
                if p["status"] == "active" and p["ship_id"] == self.ledger.context["ship"]]

    @staticmethod
    def identity(p):
        return signature([p["ship_id"], p["targets"], p["catalog_version"]])

    def propose(self, key):
        if self.flight["vehicle"] != "Ship" or not any(row["id"] == key for row in self.options()):
            raise ValueError("conflict")
        goal = self.ledger.find(key)
        ref = dict(id=key, title=goal["title"], criteria=self.identity(goal))
        steps = [Step("materials", "acquire_materials", dict(ref, name="Собрать материалы"))]
        for target in goal["targets"]:
            slot = target["slot_id"]
            name = engineering_slot_label(slot) + " · G" + str(target["grade"])
            steps.append(Step(slot, "engineer_module", dict(ref, name=name)))
        if len(steps) > 24:
            steps = [steps[0], Step("modules", "engineer_module",
                                    dict(ref, name="Улучшить все выбранные модули", aggregate=True))]
        return steps

    @cached_property
    def current_stock(self):
        return self.db.execute("""SELECT 1 FROM entities e JOIN sessions s
            ON s.edition=e.edition AND s.scope=e.scope AND s.id=?
            WHERE e.edition=? AND e.scope=? AND e.section='stock_snapshot' AND e.owner=''
            AND e.object='materials' AND e.seq>=s.first_seq""",
            (self.flight["session"], *self.ledger.base)).fetchone()

    def check(self, step):
        ref = step.target
        p = self.ledger and self.ledger.plans.get(ref["id"])
        if not p or self.identity(p) != ref["criteria"]:
            return Outcome("blocked", "Изменилась цель · сверьте ведомость в «Корабле»")
        if p["status"] == "completed":
            return Outcome("done", "Улучшение подтверждено ведомостью")
        if p["status"] != "active":
            return Outcome("blocked", "Инженерный план не активен")
        if self.flight["vehicle"] != "Ship" or self.ledger.context["ship"] != p["ship_id"]:
            return Outcome("check", "Вернитесь на выбранный корабль")
        if ref["id"] not in self.budgets:
            self.budgets[ref["id"]] = self.ledger.budget(p)
        budget = self.budgets[ref["id"]]
        if step.kind == "acquire_materials":
            if not self.current_stock:
                return Outcome("check", "Дождитесь снимка материалов текущей сессии")
            self.materials = [{k: row[k] for k in ("name", "needed", "stock", "other_reserve", "deficit")}
                              for row in budget["materials"]]
            if budget["deficit"] is None:
                return Outcome("check", budget["next_action"])
            if budget["deficit"]:
                return Outcome("pending", "Нужен запас сверх резервов других планов")
            return Outcome("done", "Запаса достаточно с учётом резервов")
        if ref.get("aggregate"):
            row = next((item for item in budget["progress"] if not item["complete"]), budget["progress"][0])
        else:
            row = next(item for item in budget["progress"] if item["slot_id"] == step.key)
        if row["complete"]:
            return Outcome("done", "Модификация слота подтверждена")
        if row["reasons"]:
            return Outcome("check", row["reasons"][0])
        engineer = row.get("engineer") or {}
        return Outcome("pending", engineer.get("name") or "Сверьте инженера в ведомости")
