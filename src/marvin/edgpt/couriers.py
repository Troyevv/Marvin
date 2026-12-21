"""Courier criteria and stop ordering over committed EDGPT projections."""
import json
from datetime import datetime
from functools import cached_property

from .live_cards import label
from .planning import Outcome, Step, steps_of
from .player_labels import mission_name
from .stations import PORTS


def instant(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def courier(data):
    tokens = str(data.get("Name") or "").strip("$;").casefold().split("_")
    return "courier" in tokens and not data.get("PassengerMission") and not data.get("Commodity")


def destination(data):
    if data.get("NewDestinationSystem") or data.get("NewDestinationStation"):
        return label(data.get("NewDestinationSystem")), label(data.get("NewDestinationStation"))
    return label(data.get("DestinationSystem")), label(data.get("DestinationStation"))


def review_target(data):
    system, station = destination(data)
    reward = data.get("Reward")
    return dict(system=system, station=station,
                reward=reward if type(reward) is int and 0 <= reward <= 2**53 - 1 else None,
                name=mission_name(data) or "Доставка данных",
                expiry=data.get("Expiry") if instant(data.get("Expiry")) is not None else "")


class CourierReview:
    def __init__(self, db, control, flight, plan, now):
        self.db = db
        self.base = control["active"], flight["scope"]
        self.flight = flight
        self.plan = plan
        self.now = now.timestamp()
        self.rules = {"courier": self.check}
        self.missions = {}
        self.fresh = set()
        self.ports = {}
        self.redirects = {}
        self.outcomes = {}

    def mission(self, key):
        if key not in self.missions:
            row = self.db.execute("""SELECT data,json_extract(field_sources,'$.status')>=s.first_seq
                    FROM entities e JOIN sessions s ON s.edition=e.edition AND s.scope=e.scope AND s.id=?
                    WHERE e.edition=? AND e.scope=? AND section='missions' AND owner='' AND object=?""",
                    (self.flight["session"], *self.base, key)).fetchone()
            if row and row[1]:
                self.fresh.add(key)
            data = json.loads(row[0]) if row else {}
            # A partial redirect must not inherit the station of a previous leg.
            if "NewDestinationSystem" in data or "NewDestinationStation" in data:
                latest = self.db.execute("""SELECT details,seq FROM game_history
                    WHERE edition=? AND scope=? AND section='missions' AND object=?
                    AND action='MissionRedirected' ORDER BY ordering DESC LIMIT 1""",
                    (*self.base, key)).fetchone()
                if latest:
                    change = json.loads(latest[0])
                    self.redirects[key] = latest[1]
                    for field in ("NewDestinationSystem", "NewDestinationStation",
                                  "OldDestinationSystem", "OldDestinationStation"):
                        data[field] = change.get(field)
                    if not any(data[k] for k in ("NewDestinationSystem", "NewDestinationStation")):
                        data["DestinationStation"] = ""
            self.missions[key] = data
        return self.missions[key]

    def options(self):
        rows = self.db.execute("""SELECT object FROM entities WHERE edition=? AND scope=?
                AND section='missions' AND owner='' AND json_extract(data,'$.status') IN ('active','complete')
                ORDER BY object LIMIT 64""", self.base)
        result = []
        for key, in rows:
            data = self.mission(key)
            if key in self.fresh and courier(data) and len(key) <= 64:
                target = review_target(data)
                result.append(dict(key=key, stop=self.stop(target),
                                   verified=self.check(Step(key, "courier", target)).status == "pending",
                                   **target))
        return result

    def port(self, target):
        identity = target["system"], target["station"]
        if identity not in self.ports:
            rows = self.db.execute("""SELECT data FROM entities WHERE edition=? AND scope=?
                AND section='stations' AND lower(json_extract(data,'$.StarSystem'))=lower(?)
                AND lower(json_extract(data,'$.StationName'))=lower(?) LIMIT 2""", (*self.base, *identity)).fetchall()
            station = json.loads(rows[0][0]) if len(rows) == 1 else {}
            if len(rows) > 1 or (station and station.get("StationType") not in PORTS):
                result = None
            else:
                result = (str(station.get("SystemAddress") or ""), str(station.get("MarketID") or ""))
            self.ports[identity] = result
        return self.ports[identity]

    def stop(self, target):
        identity = self.port(target) if target["system"] and target["station"] else None
        return "/".join(identity) if identity and all(identity) else ""

    @cached_property
    def own_location(self):
        row = self.db.execute("""SELECT o.raw FROM entities e JOIN observations o ON e.seq=o.seq
            WHERE e.edition=? AND e.scope=? AND e.section='navigation' AND e.owner=?
            AND e.object='location'""", (*self.base, self.flight["session"])).fetchone()
        data = json.loads(row[0]) if row else {}
        return bool(self.flight["system_address"] and not any(data.get(k) for k in ("Taxi", "Multicrew", "OnFoot")))

    def here(self, target):
        port = self.port(target)
        return bool(self.own_location and port and all(port) and port == (self.flight["system_address"], self.flight["docked_market"]))

    def check(self, step):
        identity = step.key, step.target["system"], step.target["station"]
        if identity not in self.outcomes:
            self.outcomes[identity] = self.assess(step)
        return self.outcomes[identity]

    def assess(self, step):
        data = self.mission(step.key)
        if self.plan.get("started") and any(s["key"] == step.key for s in self.plan["steps"]):
            existing = next(s["target"] for s in self.plan["steps"] if s["key"] == step.key)
            floor = existing.get("floor", self.plan["floor"])
            started = existing.get("started", self.plan["started"])
            done = self.db.execute("""SELECT o.source_time FROM game_history h JOIN observations o ON o.seq=h.seq
                WHERE h.edition=? AND h.scope=? AND h.section='missions' AND h.object=?
                AND h.action='MissionCompleted' AND h.seq>? ORDER BY h.ordering DESC LIMIT 1""",
                (*self.base, step.key, floor)).fetchone()
            # Journal times have second precision. The ingest fence also excludes pre-activation records.
            if done and (instant(done[0]) or 0) >= int(instant(started)):
                return Outcome("done", "Сдано", done[0])
        if data.get("status") in ("failed", "abandoned"):
            return Outcome("blocked", "Провалена" if data["status"] == "failed" else "Отменена в игре")
        if step.key not in self.fresh:
            return Outcome("check", "Дождитесь списка миссий текущей сессии")
        if self.flight["vehicle"] != "Ship" or not self.flight["hud"]["ship"]:
            return Outcome("check", "Дождитесь подтверждения своего корабля")
        if not self.own_location:
            return Outcome("check", "Уточните местоположение корабля")
        if data.get("status") not in ("active", "complete") or not courier(data):
            return Outcome("check", "Проверьте статус в транзакциях")
        target = review_target(data)
        if not target["system"] or not target["station"] or self.port(target) is None:
            return Outcome("check", "Уточните назначение в игре", deadline=target["expiry"])
        end = instant(target["expiry"])
        if end is not None and end <= self.now:
            return Outcome("check", "Срок истёк · исход неизвестен", deadline=target["expiry"])
        if tuple(s.casefold() for s in destination(data)) != (
                step.target["system"].casefold(), step.target["station"].casefold()):
            return Outcome("blocked", "Новое назначение · " + target["system"] + " / " + target["station"],
                           alert="redirect" if step.target["system"] and step.target["station"] else "",
                           deadline=target["expiry"])
        port = self.port(target)
        if step.target.get("stop") and step.target["stop"] != "/".join(port):
            return Outcome("check", "Идентификатор порта изменился · сверьте назначение")
        if not all(port):
            return Outcome("check", "Порт не подтверждён · сверьте в игре", deadline=target["expiry"])
        fields = dict(deadline=target["expiry"], group="/".join(port))
        if self.here(target):
            urgent = end is not None and end - self.now <= 900
            return Outcome("pending", "Проверьте сдачу перед вылетом", alert="deadline" if urgent and data["status"] == "active" else "", **fields)
        if self.flight["system_address"] == port[0]:
            return Outcome("pending", "В системе · проверьте порт", **fields)
        if port[0] in self.route:
            return Outcome("pending", "По маршруту", **fields)
        return Outcome("pending", "Сверьте маршрут" if not self.route else "Вне текущего маршрута", **fields)

    @cached_property
    def route(self):
        route = self.flight.get("route") or {}
        if route.get("status") not in ("plotted", "en_route"):
            return {}
        row = self.db.execute("""SELECT data FROM entities WHERE edition=? AND scope=?
                AND section='navigation' AND owner=? AND object='route'""",
                (*self.base, self.flight["session"])).fetchone()
        path = json.loads(row[0]) if row else {}
        if not path.get("ship_id") or path["ship_id"] != self.flight["hud"]["ship"]:
            return {}
        stops = path.get("stops", [])
        positions = {}
        for index, stop in enumerate(stops[route.get("jump_index") or 0:]):
            positions.setdefault(str(stop.get("SystemAddress") or ""), index)
        return positions

    def earliest_here(self):
        if not self.flight["docked_market"]:
            return None
        due = []
        for step in steps_of(self.plan):
            if step.kind == "courier" and self.here(step.target):
                result = self.check(step)
                if result.status == "pending" and result.deadline:
                    due.append((instant(result.deadline), step.key, result))
        if due:
            end, key, result = min(due)
            return dict(key=key, kind="courier", deadline=result.deadline, alert=result.alert)

    def propose(self, operation, keys, pinned):
        previous = steps_of(self.plan)
        if operation not in ("start", "revise"):
            return previous
        done = []
        if operation == "revise":
            done = [step for step in previous if self.check(step).status == "done"]
        if set(keys).intersection(s.key for s in done):
            raise ValueError("conflict")
        if not keys or len(set(keys)) != len(keys) or len(keys) + len(done) > 24:
            raise ValueError("invalid_argument")
        groups = {}
        order = {step.key: i for i, step in enumerate(previous)} if operation == "revise" else {}
        for key in sorted(keys, key=lambda k: (order.get(k, 24), k)):
            data = self.mission(key)
            if key not in self.fresh or not courier(data) or data.get("status") not in ("active", "complete"):
                raise ValueError("conflict")
            target = review_target(data)
            target["stop"] = self.stop(target)
            step = Step(key, "courier", target)
            group = target["stop"] or ("unknown", key)
            groups.setdefault(group, []).append(step)

        ranked = []
        for group in groups.values():
            group.sort(key=lambda s: (self.check(s).status != "pending",
                                      instant(s.target["expiry"]) or float("inf")))
            viable = [s for s in group if self.check(s).status == "pending"]
            target = group[0].target
            expiry = instant(target["expiry"]) or float("inf")
            address = target["stop"].partition("/")[0]
            fixed = any(s.key == pinned for s in viable)
            urgent = bool(viable) and expiry <= self.now + 900
            here = bool(viable) and self.here(target)
            local = bool(address) and address == self.flight["system_address"]
            route = self.route.get(address)
            # A nearby deadline beats batching. Among urgent stops keep an
            # immediately actionable handover first, then the earliest deadline.
            rank = (not viable, not fixed, not urgent, not here, expiry if urgent else 0,
                    not local, route if route is not None else float("inf"), -len(viable), expiry)
            reasons = []
            if not viable:
                reasons.append("Требует проверки")
            else:
                if fixed:
                    reasons.append("Закреплено")
                if urgent:
                    reasons.append("До срока ≤ 15 мин")
                if here:
                    reasons.append("Текущий порт")
                elif local:
                    reasons.append("В этой системе")
                elif route is not None:
                    reasons.append("По порядку в маршруте")
                if len(viable) > 1:
                    reasons.append(f"За один визит ×{len(viable)}")
                if not reasons:
                    reasons.append("По сроку" if expiry != float("inf") else "Без приоритета")
            for step in group:
                step.target["basis"] = "  ·  ".join(reasons)
            ranked.append((rank, group))
        return [step for _, group in sorted(ranked, key=lambda pair: pair[0]) for step in group] + done
