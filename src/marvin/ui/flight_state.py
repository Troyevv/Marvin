"""One bounded presentation state for the two native EDGPT surfaces.

EDGPT supplies facts, source times, semantic identities and priorities. This
module owns only the reading position and short-lived display admission;
it never writes a game projection or calculates a game result.
"""

from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime
import logging
import math
import time


log = logging.getLogger(__name__)

SECTIONS = ("navigation", "missions", "research", "port", "ship", "combat", "advice", "encyclopedia")
CATEGORY_SECTION = {
    "navigation": "navigation", "warnings": "navigation", "missions": "missions",
    "exploration": "research", "station": "port", "inventory": "ship",
    "assistant": "advice", "combat": "combat", "commander": "advice",
}


@dataclass(frozen=True)
class Candidate:
    key: str
    level: int
    card: dict
    until: float | None = None
    selected: bool = False
    deadline: float | None = None
    duration: float = 0
    source: float = 0
    admitted: float = 0
    shown: float | None = None


def choose(candidates, now, current=""):
    """Stable P0–P4 arbitration, independent of receipt order or localized text."""
    valid = [c for c in candidates if 0 <= c.level <= 4 and (c.until is None or c.until > now)]
    return min(valid, key=lambda c: (
        c.level, c.deadline if c.deadline is not None else math.inf,
        not c.selected, c.key != current, c.key,
    ), default=None)


def combine(old, card):
    """Sum like-for-like observed changes only. Keep the newest stock reading."""
    a, b = old.get("instrument") or {}, card.get("instrument") or {}
    if not card.get("subject") or old.get("subject") != card["subject"]:
        return None
    if b.get("kind") not in {"stock", "bounty"} or a.get("kind") != b["kind"]:
        return None
    if a.get("quantity") is None or b.get("quantity") is None or a.get("tone") != b.get("tone"):
        return None
    total = a["quantity"] + b["quantity"]
    count = old.get("grouped", 1) + 1
    value = f"{total:+,}" if b["kind"] == "stock" else f"{total:,}"
    return dict(card, grouped=count, instrument=dict(b, quantity=total, value=value.replace(",", " "),
                                                     caption=f"СУММА · {count}"))


GUIDE_NOTES = {
    "awaiting_route": "Проложите маршрут к системе в игре",
    "other_route": "Игровой маршрут ведёт в другую систему",
    "en_route": "Система совпадает с игровым маршрутом",
    "in_system": "Вы в системе · выберите станцию в игре",
    "docked": "Стыковка подтверждена журналом",
    "unavailable": "Нет подтверждения игровой сессии",
}


def station_card(guide):
    target, status = guide["target"], guide["status"]
    arrived = status == "docked"
    hero = {"docked": "Стыковка", "in_system": "В системе", "other_route": "Другой путь",
            "en_route": "В пути"}.get(status, "Цель выбрана")
    note = GUIDE_NOTES.get(status, "")
    if target["clipboard"] == "failed":
        note = "Система не скопирована · " + note
    elif target["clipboard"] == "copied" and status == "awaiting_route":
        note = "Система скопирована · проложите маршрут в игре"
    return dict(semantic_key="guide/" + target["target_id"] + "/" + status, category="navigation",
                category_name="Цель", level=2, current=True, title=target["name"],
                instrument=dict(kind="dock", glyph="flag", caption="СОПРОВОЖДЕНИЕ", value=hero,
                                tone="success" if arrived else "normal", state=note,
                                readings=[dict(label="Система", value=target["system"])]))


class FlightState:
    def __init__(self):
        self.snapshot = {}
        self.ui = dict(mode="hud", section="navigation", selected_node="", zoom=1.0, route_scroll=0.0)
        self.transients = {}
        self.seen = OrderedDict()
        self.last_revision = -1
        self.winner = ""
        self.last_received = 0.0
        self.connected = False
        self.navigation_enabled = True
        self.allowed = None
        self.resumed = {}
        self.navigation_until = 0.0
        self.route_event = None
        self.guide_until = 0
        self.confirm_on_close = False
        self.science_pending = False
        self.science_target = None

    @property
    def scope(self):
        return self.snapshot.get("scope"), self.snapshot.get("session")

    def _navigation(self, snapshot, duration, now, reset):
        route = snapshot.get("route") or {}
        status = route.get("status")
        if not route:
            self.route_event = None
        if status not in {"plotted", "unverified_origin", "en_route", "arrived"}:
            self.navigation_until = 0
            return
        # A new observation ID alone does not mean the path changed. A reduced
        # IPC overview may change density, so use the full geometry ID there.
        nodes = route.get("nodes", ())
        geometry = route.get("geometry_revision")
        path = None if route.get("truncated") else tuple(
            (n.get("name"), n.get("x"), n.get("y"), n.get("leg_ly")) for n in nodes
        )
        progress = (route.get("destination"), route.get("total_jumps"), route.get("jump_index"),
                    route.get("remaining_jumps"), status == "arrived")
        event = (geometry, path, progress)
        if reset or not snapshot.get("active") or not self.navigation_enabled:
            self.navigation_until = 0
            self.route_event = event
            return
        previous, self.route_event = self.route_event, event
        if previous and progress == previous[2]:
            if (geometry and geometry == previous[0]) or (path is not None and path == previous[1]):
                return
        self.navigation_until = 0
        if not nodes and route.get("remaining_jumps") is None:
            return
        try:
            stamp = datetime.fromisoformat(route.get("progress_time") or route.get("source_time"))
            if stamp.tzinfo is None or not -2 <= now - stamp.timestamp() <= 30:
                return
        except (ValueError, TypeError, OverflowError, OSError):
            return
        if not self._after_resume("navigation", route.get("progress_observed_at") or route.get("observed_at")):
            return
        if any(c.level >= 2 for c in self.transients.values()):
            self.suppress("route changed")
        budget = duration if status in {"en_route", "arrived"} else duration * 7 / 5
        self.navigation_until = min(now + budget, stamp.timestamp() + 30)

    def _guidance(self, snapshot, duration, now, reset):
        previous = self.snapshot.get("guidance") or {}
        current = snapshot.get("guidance") or {}
        target = current.get("target")
        if not target or not snapshot.get("active") or reset or not self.navigation_enabled:
            self.guide_until = 0
            self.confirm_on_close = False
            return
        if target["target_id"] != (previous.get("target") or {}).get("target_id"):
            self.confirm_on_close = self.ui["mode"] == "command"
            self.guide_until = 0 if self.confirm_on_close else now + duration
        elif current["status"] != previous.get("status"):
            self.guide_until = 0
            if current["status"] in ("in_system", "docked") and previous.get("status") != "docked":
                try:
                    stamp = datetime.fromisoformat(current["observed_at"])
                    if stamp.tzinfo and -2 <= now - stamp.timestamp() < 30:
                        self.guide_until = min(now + duration, stamp.timestamp() + 30)
                except (ValueError, TypeError, OverflowError, OSError):
                    pass

    def update_guidance(self, packet, duration):
        updated = dict(self.snapshot, **packet)
        self._guidance(updated, duration, time.time(), False)
        self.snapshot = updated

    def select_body(self, address, bid, plan=None):
        science = self.snapshot.get("science") or {}
        if not self.connected or not self.snapshot.get("active") or address != science.get("system_address"):
            return
        row = next((b for b in science["bodies"] if b["body_id"] == bid), None)
        # The ordinary cockpit is byte-limited. Accept a row from the private
        # paged plan only when it belongs to this same snapshot.
        if not row and plan and plan["id"] == bid:
            row = dict(body_id=bid, landable=plan["landable"], arrival_ls=plan["distance"],
                       name=plan["full_name"], reason=plan["reason"])
        if bid and (not row or row["landable"] is not True):
            return
        self.science_target = row
        self.ui["science_body"] = bid
        self.science_pending = bool(bid)
        if any(c.card.get("science") for c in self.transients.values()):
            self.suppress("body selection")

    def return_to_game(self, duration):
        if self.science_pending and self.connected and self.snapshot.get("active"):
            research = self.snapshot.get("science") or {}
            b = next((b for b in research.get("bodies", ()) if b["body_id"] == self.ui.get("science_body")),
                     self.science_target)
            if b and (self.allowed is None or "exploration" in self.allowed):
                now = time.time()
                stamp = datetime.fromtimestamp(now).astimezone().isoformat()
                key = "selected/" + research["system_address"] + "/" + b["body_id"] + "/" + stamp
                distance = b["arrival_ls"]
                self.admit([dict(semantic_key=key, category="exploration", category_name="Цель исследования",
                                 live=True, scope=self.scope[0], session=self.scope[1], effective_at=stamp,
                                 science=research["system_address"], selected_body=b["body_id"], level=3,
                                 title=b["name"] or "Тело " + b["body_id"],
                                 instrument=dict(kind="discovery", glyph="planet", caption="ОТ ПРИБЫТИЯ",
                                                 value="—" if distance is None else f"{distance:,.0f}".replace(",", " "),
                                                 unit="св. с.", state="Выберите тело в игре · " + b["reason"]))],
                           duration=duration, now=now)
        self.science_pending = False
        if self.confirm_on_close and self.navigation_enabled and self.connected:
            self.guide_until = time.time() + duration
        self.confirm_on_close = False

    @staticmethod
    def _surface(snapshot):
        research = snapshot.get("science") or {}
        if research.get("surface_body"):
            for b in research["bodies"]:
                if b["body_id"] == research["surface_body"]:
                    current = next((c for c in b["cycles"] if c["current"]), {})
                    if not b["skipped"] and current.get("genus") not in b["skipped_genera"]:
                        return b.get("separation", {}), current
        return {}, {}

    def _surface_hint(self, previous, duration, now, reset):
        pos, cycle = self._surface(self.snapshot)
        before, old = self._surface(previous)
        metres, norm = pos.get("nearest_m"), cycle.get("distance_m")
        prior = before.get("nearest_m")
        for key, item in list(self.transients.items()):
            if item.card.get("sample") and (item.card["sample"] != cycle.get("revision") or
                    (item.card.get("spacing") and metres is None)):
                del self.transients[key]
        if (reset or not norm or prior is None or metres is None
                or old.get("revision") != cycle["revision"] or self.scope != (previous.get("scope"), previous.get("session"))):
            return
        # One edge per zone per sample. Movement never resets a running timer.
        ready = prior < norm <= metres
        if not ready and not prior < .8 * norm <= metres < norm:
            return
        key = f'science/spacing/{cycle["revision"]}/{ready}'
        card = dict(semantic_key=key, science=self.snapshot["system_address"], spacing=True,
                    category="exploration", category_name="Разнесение проб", level=2, live=True,
                    sample=cycle["revision"], scope=self.scope[0], session=self.scope[1],
                    effective_at=pos["position_time"], title=cycle.get("name") or "Разнесение проб")
        self.admit([card], duration=duration, now=now)

    def accept(self, snapshot, *, monotonic=None, duration=5, now=None, reset=False):
        if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
            self.disconnect()
            return
        previous_scope = self.scope
        incoming_scope = snapshot.get("scope"), snapshot.get("session")
        if incoming_scope == previous_scope and snapshot.get("data_revision", 0) < self.snapshot.get("data_revision", 0):
            return
        if (incoming_scope == previous_scope and snapshot.get("active")
                and "plan_revision" in snapshot
                and snapshot["plan_revision"] < self.snapshot.get("plan_revision", 0)):
            return
        if (reset or not snapshot.get("active") or snapshot.get("system") != self.snapshot.get("system")
                or snapshot.get("context") != self.snapshot.get("context")
                or (snapshot.get("hud") or {}).get("ship") != (self.snapshot.get("hud") or {}).get("ship")):
            self.suppress("context")
        elif ((snapshot.get("hud") or {}).get("boundary") != (self.snapshot.get("hud") or {}).get("boundary")
              and any(c.level >= 2 for c in self.transients.values())):
            self.suppress("context")
        if any(c.card.get("plan_key") and c.card["plan_key"] != snapshot.get("plan_key")
               for c in self.transients.values()):
            self.suppress("plan changed")
        science = snapshot.get("science") or {}
        tracked = next((b for b in science.get("bodies", ()) if b["body_id"] == self.ui.get("science_body")), None)
        if self.ui.get("science_body") and ((tracked and tracked["landable"] is not True)
                or (not tracked and not science.get("truncated")
                    and snapshot.get("journal_key") != self.snapshot.get("journal_key"))):
            self.ui.pop("science_body", None)
            self.science_pending = False
            if any(c.card.get("selected_body") for c in self.transients.values()):
                self.suppress("body unavailable")
        if (incoming_scope != previous_scope or snapshot.get("system_address") != self.snapshot.get("system_address")
                or snapshot.get("context") != self.snapshot.get("context") or not snapshot.get("active")):
            self.ui.pop("science_body", None)
            self.science_pending = False
            if snapshot.get("system_address") != self.snapshot.get("system_address"):
                self.suppress("system")
                for key in list(self.seen):
                    if key.startswith("science/"):
                        del self.seen[key]
        if incoming_scope != previous_scope:
            self.last_revision = -1
            self.transients.clear()
            self.seen.clear()
            self.route_event = None
            self.winner = ""
            self.ui.update(mode="hud", section="navigation", selected_node="", zoom=1.0, route_scroll=0.0)
        if (snapshot.get("route") or {}).get("geometry_revision") != (self.snapshot.get("route") or {}).get("geometry_revision"):
            self.ui["route_scroll"] = 0.0
        now = time.time() if now is None else now
        if (incoming_scope == previous_scope and snapshot.get("context") == self.snapshot.get("context")
                and snapshot.get("guidance_version", 0) < self.snapshot.get("guidance_version", 0)):
            snapshot = dict(snapshot, guidance=self.snapshot["guidance"],
                            guidance_version=self.snapshot["guidance_version"])
        self._navigation(snapshot, duration, now, reset)
        self._guidance(snapshot, duration, now, reset)
        previous = self.snapshot
        self.snapshot = snapshot
        self.connected = True
        self._surface_hint(previous, duration, now, reset)
        self.last_received = time.monotonic() if monotonic is None else monotonic
        nodes = (snapshot.get("route") or {}).get("nodes", ())
        if self.ui["selected_node"] and not any(n["key"] == self.ui["selected_node"] for n in nodes):
            self.ui["selected_node"] = ""
        if not snapshot.get("active"):
            self.transients.clear()

    def disconnect(self):
        self.science_pending = False
        self.connected = False
        self.guide_until = 0
        self.confirm_on_close = False
        self.navigation_until = 0
        self.transients.clear()

    def stale(self, monotonic):
        if self.connected and monotonic - self.last_received > 5.0:
            self.disconnect()

    def suppress(self, reason):
        for c in self.transients.values():
            log.debug("HUD suppressed %s P%d %s", reason, c.level, c.card.get("category"))
        self.transients.clear()

    def _after_resume(self, category, observed):
        if not observed or category not in self.resumed:
            return True
        try:
            return datetime.fromisoformat(observed).timestamp() >= self.resumed[category]
        except (TypeError, ValueError, OverflowError, OSError):
            return False

    def restrict(self, categories):
        categories = frozenset(categories)
        if self.allowed == categories:
            return
        if self.allowed is not None:
            # A reply may have been in flight while the window was hidden.
            for category in categories - self.allowed:
                self.resumed[category] = time.time()
        self.allowed = categories
        if "exploration" not in categories:
            self.science_pending = False
        self.navigation_enabled = "navigation" in categories
        if not self.navigation_enabled:
            self.navigation_until = self.guide_until = 0
            self.confirm_on_close = False
        if any(c.card["category"] not in categories for c in self.transients.values()):
            self.suppress("visibility")

    def _expire(self, now):
        for c in self.transients.values():
            if c.until <= now:
                log.debug("HUD %s P%d %s", "expired" if now >= c.source + 30 else "finished",
                          c.level, c.card.get("category"))
                self.transients.clear()
                return

    def presented(self, key, *, now=None):
        """Only FlightHost can confirm a visible, exposed Qt frame."""
        now = time.time() if now is None else now
        c = self.transients.get(key)
        if c and key == self.winner and c.shown is None and now < c.until:
            self.transients[key] = replace(c, shown=now, until=min(c.until, now + c.duration))
            log.debug("HUD first frame P%d %s %.0f ms", c.level, c.card.get("category"),
                      (now - c.admitted) * 1000)

    def admit(self, cards, *, duration, now=None):
        """At most one contextual episode, never a backlog behind a warning."""
        now = time.time() if now is None else now
        if not self.connected or not self.snapshot.get("active"):
            return
        self._expire(now)
        context = self.snapshot.get("hud") or {}
        floor = self.last_revision
        for card in sorted(cards, key=lambda item: item.get("revision", 0)):
            category = card.get("category")
            if card.get("science") and (card["science"] != self.snapshot.get("system_address")
                    or (card.get("selected_body") and card["selected_body"] != self.ui.get("science_body"))):
                continue
            if card.get("plan_key") and card["plan_key"] != self.snapshot.get("plan_key"):
                continue
            if category == "navigation" or not card.get("live"):
                continue
            if (card.get("scope"), card.get("session")) != self.scope:
                continue
            key = card.get("semantic_key") or card.get("id")
            if not key or key in self.seen:
                continue
            try:
                stamp = datetime.fromisoformat(card.get("effective_at") or card["source"]["source_time"])
                if stamp.tzinfo is None:
                    continue
                source = stamp.timestamp()
                level = int(str(card["level"]).removeprefix("P"))
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                continue
            if not -2 <= now - source < 30 or not 0 <= level <= 4:
                continue
            self.seen[key] = None
            while len(self.seen) > 256:
                self.seen.popitem(last=False)
            revision = card.get("revision")
            if revision is not None and not card.get("effective_at"):
                if revision <= floor or (level >= 2 and revision < context.get("boundary", 0)):
                    continue
                self.last_revision = max(self.last_revision, revision)
            if ((self.allowed is not None and category not in self.allowed)
                    or not self._after_resume(category, card.get("effective_at") or card.get("observed_at"))):
                log.debug("HUD suppressed settings %s", category)
                continue
            if level >= 2 and now < context.get("busy_until", 0):
                log.debug("HUD suppressed manoeuvre %s", category)
                continue
            previous = next(iter(self.transients.values()), None)
            if previous and (previous.level < level or
                             (previous.level == level and previous.card.get("plan_key") and not card.get("plan_key"))):
                log.debug("HUD suppressed priority %s", category)
                continue
            if (category == "station" and level >= 2 and now < self.guide_until
                    and (self.snapshot.get("guidance") or {}).get("status") == "docked"
                    and (card.get("source") or {}).get("source_time") == self.snapshot.get("location_time")):
                # The station arrival is already the selected navigation event.
                continue
            if context.get("local") and category in {"inventory", "missions", "station", "exploration"}:
                self.navigation_until = 0
            # Risks remain time-bounded even without a frame. Ordinary facts
            # can wait for the short route window, but never beyond freshness.
            until = min(now + duration, source + 30) if level < 2 else source + 30
            candidate = Candidate(key, level, card, until, duration=duration, source=source, admitted=now)
            if previous and 0 <= source - previous.source <= 3:
                same_map = card.get("dss_body") and card.get("dss_body") == previous.card.get("dss_body")
                if (card.get("science") and previous.card.get("science") == card["science"]
                        and (same_map or ("/bio/" in key and "/bio/" in previous.key))
                        and source - previous.source <= 2):
                    candidate = replace(previous, key=key, card=card)
                merged = combine(previous.card, card)
                if merged:
                    log.debug("HUD grouped %s", category)
                    candidate = replace(previous, key=key, card=merged)
            self.transients = {key: candidate}
            log.debug("HUD admitted P%d %s", level, category)

    def view(self, now=None):
        now = time.time() if now is None else now
        value = dict(self.snapshot)
        value["active"] = self.connected and bool(value.get("active"))
        if not self.connected and self.snapshot:
            value.update(status="unavailable", reason="ipc_unavailable",
                         reason_text="Нет связи с EDGPT. Показаны последние наблюдения.")
        self._expire(now)
        # Let late SAASignalsFound refine the same map before its first visible frame.
        candidates = [c for c in self.transients.values()
                      if not c.card.get("await_genera") or now >= c.admitted + 2] if value["active"] else []
        primary = value.get("primary")
        guide = value.get("guidance") or {}
        target, status = guide.get("target"), guide.get("status")
        if target:
            value["guide_note"] = GUIDE_NOTES.get(status, "")
            value["guide_confirmation"] = self.confirm_on_close
        if value["active"] and self.navigation_enabled:
            route = value.get("route") or {}
            matched = target and (status == "en_route" or (
                status == "in_system" and route.get("status") == "arrived"
                and route.get("destination_address") == target["system_address"]))
            if primary and matched and (now < self.navigation_until or now < self.guide_until):
                primary = dict(primary, station_name=target["name"])
                candidates.append(Candidate(primary.get("semantic_key", "navigation"), 2, primary,
                                            until=max(self.navigation_until, self.guide_until), selected=True))
            elif target and now < self.guide_until:
                card = station_card(guide)
                candidates.append(Candidate(card["semantic_key"], 2, card, until=self.guide_until, selected=True))
            elif primary and now < self.navigation_until:
                candidates.append(Candidate(primary.get("semantic_key", "navigation"), 2, primary,
                                            until=self.navigation_until, selected=True))
            assistant = value.get("assistant")
            if assistant and now >= (value.get("hud") or {}).get("busy_until", 0):
                # Live navigation, station guidance, field measurements and
                # safety alerts take precedence. No queue or replay on resume.
                if not candidates:
                    candidates.append(Candidate(assistant["semantic_key"], 3, assistant))
        winner = choose(candidates, now, self.winner)
        self.winner = winner.key if winner else ""
        value["primary"] = winner.card if winner else None
        if winner and (end := winner.card.get("plan_expiry")):
            from marvin.edgpt.live_cards import remaining
            # Use the normal presentation clock only while this card is visible.
            dial = dict(winner.card["instrument"], value=remaining(end, now))
            value["primary"] = dict(winner.card, instrument=dial) if now < end else None
        if winner and winner.card.get("spacing"):
            pos, cycle = self._surface(value)
            metres, norm = pos.get("nearest_m"), cycle.get("distance_m")
            stamp = datetime.fromisoformat(pos["position_time"]).timestamp() if metres is not None else 0
            if not norm or not -1 <= now - stamp <= 5:
                value["primary"] = None
            else:
                state = f"Ещё отойти на {norm - metres} м" if metres < norm else "Порог достигнут · сверьте сканер"
                value["primary"] = dict(winner.card, instrument=dict(kind="scan", glyph="pulse",
                    caption="ОТ ПРОБЫ", value=str(metres), unit="м", state=state + f" · норма {norm} м"))
        return value

    def target(self):
        view = self.view()
        card = view.get("primary") or {}
        return (
            self.scope, view.get("revision"), card.get("semantic_key") or card.get("id"),
            CATEGORY_SECTION.get(card.get("category"), "navigation"),
        )

    def select_section(self, key):
        if key in SECTIONS:
            self.ui["section"] = key

    def select_node(self, key):
        if any(n["key"] == key for n in (self.snapshot.get("route") or {}).get("nodes", ())):
            self.ui["selected_node"] = key

    def zoom(self, value):
        if isinstance(value, (int, float)) and math.isfinite(value):
            self.ui["zoom"] = min(3.0, max(0.6, float(value)))

    def scroll(self, value):
        if isinstance(value, (int, float)) and math.isfinite(value):
            self.ui["route_scroll"] = min(100000.0, max(0.0, float(value)))
