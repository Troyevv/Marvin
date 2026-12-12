"""One bounded presentation state for the two native EDGPT surfaces.

EDGPT supplies facts, source times, semantic identities and priorities. This
module owns only the reading position and short-lived display admission;
it never writes a game projection or calculates a game result.
"""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
import math
import time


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


def choose(candidates, now, current=""):
    """Stable P0–P4 arbitration, independent of receipt order or localized text."""
    valid = [c for c in candidates if 0 <= c.level <= 4 and (c.until is None or c.until > now)]
    return min(valid, key=lambda c: (
        c.level, c.deadline if c.deadline is not None else math.inf,
        not c.selected, c.key != current, c.key,
    ), default=None)


class FlightState:
    def __init__(self):
        self.snapshot = {}
        self.ui = dict(mode="hud", section="navigation", selected_node="", zoom=1.0, route_scroll=0.0)
        self.transients = {}
        self.seen = OrderedDict()
        self.winner = ""
        self.last_received = 0.0
        self.connected = False
        self.navigation_enabled = True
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
        self.navigation_until = now + (duration if status in {"en_route", "arrived"} else duration * 7 / 5)

    def accept(self, snapshot, *, monotonic=None, duration=5, now=None, reset=False):
        if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
            self.disconnect()
            return
        previous_scope = self.scope
        incoming_scope = snapshot.get("scope"), snapshot.get("session")
        if incoming_scope == previous_scope and snapshot.get("data_revision", 0) < self.snapshot.get("data_revision", 0):
            return
        if incoming_scope != previous_scope:
            self.transients.clear()
            self.seen.clear()
            self.route_event = None
            self.winner = ""
            self.ui.update(mode="hud", section="navigation", selected_node="", zoom=1.0, route_scroll=0.0)
        if (snapshot.get("route") or {}).get("geometry_revision") != (self.snapshot.get("route") or {}).get("geometry_revision"):
            self.ui["route_scroll"] = 0.0
        self._navigation(snapshot, duration, time.time() if now is None else now, reset)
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

    def admit(self, cards, *, duration, now=None):
        """A replayed ID cannot restart its display deadline or reanimate a card."""
        now = time.time() if now is None else now
        if not self.connected or not self.snapshot.get("active"):
            return
        for card in cards:
            if card.get("category") == "navigation":
                continue  # Contextual route comes from the snapshot, never a toast.
            if (card.get("scope"), card.get("session")) != self.scope:
                continue
            key = card.get("semantic_key") or card.get("id")
            if not key or key in self.seen or not card.get("live"):
                continue
            try:
                stamp = datetime.fromisoformat(card.get("effective_at") or card["source"]["source_time"])
                if stamp.tzinfo is None:
                    continue
                source = stamp.timestamp()
                level = int(str(card["level"]).removeprefix("P"))
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if not -2 <= now - source <= 30 or not 0 <= level <= 4:
                continue
            self.seen[key] = None
            while len(self.seen) > 256:
                self.seen.popitem(last=False)
            self.transients[key] = Candidate(key, level, card, min(now + duration, source + 30))
        # Trim after priority selection. Old informational bursts cannot evict risk.
        ordered = sorted(self.transients.values(), key=lambda c: (c.level, c.until or 0, c.key))
        self.transients = {c.key: c for c in ordered[:12]}

    def view(self, now=None):
        now = time.time() if now is None else now
        value = dict(self.snapshot)
        value["active"] = self.connected and bool(value.get("active"))
        if not self.connected and self.snapshot:
            value.update(status="unavailable", reason="ipc_unavailable",
                         reason_text="Нет связи с EDGPT. Показаны последние наблюдения.")
        candidates = list(self.transients.values()) if value["active"] else []
        self.transients = {c.key: c for c in candidates if c.until is None or c.until > now}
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
