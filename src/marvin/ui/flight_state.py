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

SECTIONS = ("navigation", "missions", "research", "port", "ship", "combat", "advice")
CATEGORY_SECTION = {
    "navigation": "navigation", "warnings": "navigation", "missions": "missions",
    "exploration": "research", "station": "port", "inventory": "ship",
    "combat": "combat", "commander": "advice",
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

    def accept(self, snapshot, *, monotonic=None, duration=5, now=None, reset=False):
        if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
            self.disconnect()
            return
        previous_scope = self.scope
        incoming_scope = snapshot.get("scope"), snapshot.get("session")
        if incoming_scope == previous_scope and snapshot.get("data_revision", 0) < self.snapshot.get("data_revision", 0):
            return
        if (reset or not snapshot.get("active") or snapshot.get("system") != self.snapshot.get("system")
                or snapshot.get("context") != self.snapshot.get("context")
                or (snapshot.get("hud") or {}).get("ship") != (self.snapshot.get("hud") or {}).get("ship")):
            self.suppress("context")
        elif ((snapshot.get("hud") or {}).get("boundary") != (self.snapshot.get("hud") or {}).get("boundary")
              and any(c.level >= 2 for c in self.transients.values())):
            self.suppress("context")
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
        self._navigation(snapshot, duration, now, reset)
        self.snapshot = snapshot
        self.connected = True
        self.last_received = time.monotonic() if monotonic is None else monotonic
        nodes = (snapshot.get("route") or {}).get("nodes", ())
        if self.ui["selected_node"] and not any(n["key"] == self.ui["selected_node"] for n in nodes):
            self.ui["selected_node"] = ""
        if not snapshot.get("active"):
            self.transients.clear()

    def disconnect(self):
        self.connected = False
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
        self.navigation_enabled = "navigation" in categories
        if not self.navigation_enabled:
            self.navigation_until = 0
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

    def admit(self, cards, *, duration, now=None, categories=None):
        """At most one contextual episode, never a backlog behind a warning."""
        now = time.time() if now is None else now
        if not self.connected or not self.snapshot.get("active"):
            return
        self._expire(now)
        context = self.snapshot.get("hud") or {}
        floor = self.last_revision
        for card in sorted(cards, key=lambda item: item.get("revision", 0)):
            category = card.get("category")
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
                    or (categories is not None and category not in categories)
                    or not self._after_resume(category, card.get("effective_at") or card.get("observed_at"))):
                log.debug("HUD suppressed settings %s", category)
                continue
            if level >= 2 and now < context.get("busy_until", 0):
                log.debug("HUD suppressed manoeuvre %s", category)
                continue
            previous = next(iter(self.transients.values()), None)
            if previous and previous.level < level:
                log.debug("HUD suppressed priority %s", category)
                continue
            if context.get("local") and category in {"inventory", "missions", "station", "exploration"}:
                self.navigation_until = 0
            # Risks remain time-bounded even without a frame. Ordinary facts
            # can wait for the short route window, but never beyond freshness.
            until = min(now + duration, source + 30) if level < 2 else source + 30
            candidate = Candidate(key, level, card, until, duration=duration, source=source, admitted=now)
            if previous and 0 <= source - previous.source <= 3:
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
        candidates = list(self.transients.values()) if value["active"] else []
        primary = value.get("primary")
        if primary and value["active"] and self.navigation_enabled and now < self.navigation_until:
            candidates.append(Candidate(primary.get("semantic_key", "navigation"), 2, primary, until=self.navigation_until, selected=True))
        winner = choose(candidates, now, self.winner)
        self.winner = winner.key if winner else ""
        value["primary"] = winner.card if winner else None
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
