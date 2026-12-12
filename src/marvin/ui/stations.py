"""Trusted panel controller. Results never outlive the selected pilot or query."""
from uuid import uuid4

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication


class StationPanel(QObject):
    changed = Signal()

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.intent = ""
        self.identity = None
        self.anchor = None
        self.filters = {}
        self.page = {}
        self.phase = "idle"
        self.access = "off"
        self.external = self.continuation = False
        self.expiry = QTimer(self, singleShot=True, interval=300_000)
        self.expiry.timeout.connect(self.expire)
        self.elapsed = 0
        self.refresh = QTimer(self, singleShot=True, interval=160)
        self.refresh.timeout.connect(self.poll)
        panel.flightChanged.connect(self.context_changed)

    state = Property("QVariantMap", lambda s: dict(page=s.page, phase=s.phase,
                     access=s.access, filters=s.filters, external=s.external,
                     continuation=s.continuation), notify=changed)

    def expire(self):
        if self.phase == "done":
            self.page, self.phase = {}, "expired"
            self.changed.emit()

    def context_changed(self):
        flight = self.panel.flightView
        identity = flight.get("context")
        anchor = (flight.get("system_address"), flight.get("system"),
                  (flight.get("hud") or {}).get("ship"), flight.get("active"))
        if flight.get("reason") in ("module_stopped", "session_closed", "game_stopped"):
            self.panel.flight.ui.pop("station_target", None)
        if self.identity != identity:
            self.filters = {}
            self.panel.flight.ui.pop("station_target", None)
        elif self.anchor == anchor:
            return
        self.identity, self.anchor = identity, anchor
        self.cancel()
        self.page, self.phase = {}, "idle"
        self.changed.emit()

    def send(self, action, **fields):
        token = self.intent
        def receive(reply):
            if token != self.intent:
                return
            state = reply.get("status")
            self.access = reply.get("access", self.access)
            if state == "loading":
                self.refresh.start()
                return
            self.intent = ""
            if state == "done":
                self.page = reply["page"]
                self.phase = "done"
                self.expiry.start()
            elif state == "idle":
                self.phase = "idle"
            elif state == "cancelled":
                self.phase = "cancelled"
            else:
                self.phase = "unavailable"
            self.changed.emit()
        self.panel.request("edgpt_station_search", dict(action=action, intent=token, **fields),
                           receive, key="station-" + token + action, trusted=True)

    @Slot()
    def poll(self):
        if self.intent:
            self.elapsed += 1
            if self.elapsed > 65:
                self.cancel()
                self.phase = "unavailable"
                self.changed.emit()
            else:
                self.send("read")

    @Slot()
    def cancel(self):
        self.refresh.stop()
        if self.intent:
            old, self.intent = self.intent, ""
            self.panel.request("edgpt_station_search", dict(action="cancel", intent=old),
                               key="station-" + old + "cancel", trusted=True)
            self.phase = "cancelled"
            self.changed.emit()

    @Slot(str)
    def configure(self, access):
        self.cancel()
        self.page, self.phase, self.intent = {}, "loading", uuid4().hex
        self.changed.emit()
        self.send("access", access=access)

    @Slot("QVariantMap", bool, str)
    def search(self, filters, external, cursor):
        self.context_changed()
        self.cancel()
        self.external, self.continuation = external, bool(cursor)
        self.filters = filters
        self.page, self.phase, self.intent = {}, "loading", uuid4().hex
        self.elapsed = 0
        self.changed.emit()
        self.send("start", **filters, external=external, cursor=cursor or None)

    @Slot(int, str)
    def act(self, index, action):
        items = self.page.get("items", [])
        if not 0 <= index < len(items):
            return
        port = items[index]
        if action in ("name", "system"):
            QGuiApplication.clipboard().setText(port[action])
        elif action == "guide" and port["eligibility"] == "eligible" and self.panel.flightView.get("active"):
            self.panel.flight.ui["station_target"] = {k: port[k] for k in
                ("market_id", "system_address", "system", "name", "source", "source_time")}
            self.panel.selectFlightSection("navigation")

    @Slot()
    def release(self):
        self.panel.flight.ui.pop("station_target", None)
        self.panel.flight_host.publish()
