"""Panel-side bounded queue for the local EDGPT channel."""

from marvin.core.language import formatted_number
from marvin.ui.language import qt_tr

import time
from datetime import datetime

from .flight_state import FlightState


class Gameplay:
    def __init__(self, panel):
        self.panel = panel
        self.revision = -1
        self.checked_ms = 0
        self.context = ""
        self.dashboard = {}
        self.open = False
        self.offsets = [0, 0]
        self.previous_history = []
        self.last = self.last_dashboard = 0
        self.pending = []
        self.generation = 0

    def clear(self):
        self.generation += 1
        self.pending.clear()
        if isinstance(getattr(self.panel, "flight", None), FlightState):
            self.panel.flight.disconnect()
        if self.panel.notification.property("isGame"):
            self.panel.notification.hide()

    def poll(self, t):
        p = self.panel
        running = any(
            m.get("name") == "edgpt" and m.get("collecting")
            for m in p.snapshot.get("modules", ())
        )
        if not p.snapshot:
            # During startup the first status reply can trail panel IPC readiness.
            running = True
        if not running:
            self.clear()
            self.revision = -1
        if not (running or self.open) or t - self.last < (0.8 if running else 5):
            return
        self.last = t
        dashboard = self.open and p.window.isVisible() and t - self.last_dashboard >= 2
        fields = {
            "after": self.revision,
            "context": self.context,
            "checked_ms": self.checked_ms,
            "dashboard": dashboard,
            "mission_offset": self.offsets[0],
            "history_offset": self.offsets[1],
            "fuel": p.prefs.gameplayFuel,
            "hull": p.prefs.gameplayHull,
        }
        generation, offsets = self.generation, self.offsets[:]

        def accept(result):
            if generation != self.generation:
                return  # A retired request cannot replace a newer context.
            if result["reset"]:
                self.clear()
                if self.context != result["context"]:
                    self.offsets = [0, 0]
                    self.previous_history.clear()
                    self.dashboard = {}
                    p.gameplayChanged.emit()
            self.revision, self.context = result["revision"], result["context"]
            self.checked_ms = result.get("checked_ms", 0)
            if isinstance(getattr(p, "flight", None), FlightState):
                flight = result.get("flight")
                if flight and flight.get("guidance_version", 0) >= p.flight.snapshot.get("guidance_version", 0):
                    if flight.get("guidance", {}).get("target"):
                        p.station_panel.deliver(flight)
                p.flight.accept(flight, duration=p.prefs.gameplaySeconds,
                                reset=result["reset"] or not p.prefs.gameplayEnabled
                                or p.prefs.gameplayQuiet or p.prefs.dnd)
            if dashboard and self.offsets == offsets:
                self.last_dashboard = t
                value = result.get("dashboard", {})
                if value != self.dashboard:
                    self.dashboard = value
                    p.gameplayChanged.emit()
            if generation == self.generation or (
                result["reset"] and generation + 1 == self.generation
            ):
                self.enqueue(result["cards"])
            self.show_next()

        p.request("edgpt_cockpit", fields, accept, key="gameplay", trusted=True)
        self.show_next()

    def eligible(self, card):
        prefs = self.panel.prefs
        if (
            not prefs.gameplayEnabled
            or prefs.gameplayQuiet
            or prefs.dnd
            or card["category"] not in prefs.gameplayCategories
        ):
            return False
        try:
            age = (
                time.time()
                - datetime.fromisoformat(
                    card.get("effective_at") or card["source"]["source_time"]
                ).timestamp()
            )
            return -2 <= age <= 30
        except (ValueError, KeyError, TypeError, OverflowError):
            return False

    def enqueue(self, cards):
        if isinstance(getattr(self.panel, "flight", None), FlightState):
            prefs = self.panel.prefs
            enabled = prefs.gameplayEnabled and not prefs.gameplayQuiet and not prefs.dnd
            categories = prefs.gameplayCategories if enabled else ()
            self.panel.flight.restrict(categories)
            self.panel.flight.admit(cards, duration=prefs.gameplaySeconds)
            return
        for card in sorted(cards, key=lambda x: x["revision"]):
            if not self.eligible(card) or any(
                row["id"] == card["id"] for row in self.pending
            ):
                continue
            if card["category"] in {"inventory", "combat"}:
                for i, old in enumerate(self.pending):
                    if (old["category"], old["title"], old["session"]) == (
                        card["category"],
                        card["title"],
                        card["session"],
                    ):
                        hud = card.get("instrument") or {}
                        prior = old.get("instrument") or {}
                        if card["category"] == "combat" and hud.get(
                            "readings"
                        ) != prior.get("readings"):
                            continue
                        hud = dict(hud)
                        if (
                            hud.get("quantity") is not None
                            and prior.get("quantity") is not None
                        ):
                            total = hud["quantity"] + prior["quantity"]
                            hud.update(
                                quantity=total,
                                caption=qt_tr("ui.gameplay", "TOTAL"),
                                value=f"{total:+,}"
                                if card["category"] == "inventory"
                                else f"{total:,}",
                            )
                            hud["value"] = formatted_number(hud["value"])
                        card = dict(
                            card, instrument=hud, grouped=old.get("grouped", 1) + 1
                        )
                        self.pending.pop(i)
                        break
            self.pending.append(card)
        self.pending.sort(key=lambda x: -x["priority"])
        del self.pending[12:]

    def show_next(self):
        p = self.panel
        if isinstance(getattr(p, "flight", None), FlightState):
            if p.flight_host:
                p.flight_host.update()
            return
        if p.notification.isVisible():
            return
        while self.pending:
            card = self.pending.pop(0)
            if self.eligible(card):
                p.notice_display = p.foreground_display()
                p.notification.presentGame(card, p.prefs.gameplaySeconds * 1000)
                p.place_overlay()
                return
