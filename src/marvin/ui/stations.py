"""Trusted panel controller. Results never outlive the selected pilot or query."""

from marvin.ui.language import qt_tr
from uuid import uuid4

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication


class StationPanel(QObject):
    changed = Signal()
    atlasChanged = Signal()
    libraryChanged = Signal()
    saved = Signal(bool)
    surfaceMarked = Signal(bool)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.intent = ""
        self.identity = None
        self.trip_intent = ""
        self.expedition = {}
        self.delivered = None
        self.guide_error = ""
        self.anchor = None
        self.library_intent = ""
        self.library = {}
        self.verifying = False
        self.filters = {}
        self.page = {}
        self.phase = "idle"
        self.access = "off"
        self.external = self.continuation = False
        self.expiry = QTimer(self, singleShot=True, interval=300_000)
        self.expiry.timeout.connect(self.expire)
        self.reading_atlas = False
        self.chart = {}
        self.atlas_phase = "idle"
        self.atlas_expiry = QTimer(self, singleShot=True, interval=300_000)
        self.atlas_expiry.timeout.connect(lambda: self.clear_atlas("expired"))
        self.elapsed = 0
        self.refresh = QTimer(self, singleShot=True, interval=160)
        self.refresh.timeout.connect(self.poll)
        panel.flightChanged.connect(self.context_changed)

    state = Property("QVariantMap", lambda s: dict(page=s.page, phase=s.phase,
                     access=s.access, filters=s.filters, external=s.external,
                     continuation=s.continuation, guideError=s.guide_error, verifying=s.verifying), notify=changed)

    @Slot(result="QVariantList")
    def equipment(self):
        # The optional game package is only needed when opening its module picker.
        from marvin.edgpt.module_search import suggestions
        return suggestions()

    atlasState = Property("QVariantMap", lambda s: dict(page=s.chart, phase=s.atlas_phase), notify=atlasChanged)

    @Slot(str, result="QVariantList")
    def ships(self, term):
        from marvin.edgpt.shipyard import SHIPS, key
        token = key(term)
        return sorted((dict(name=name, code=code) for code, (name, _) in SHIPS.items()
                       if token in key(name) or token in code), key=lambda row: row["name"])

    def clear_atlas(self, phase="idle"):
        self.atlas_expiry.stop()
        self.chart, self.atlas_phase = {}, phase
        self.atlasChanged.emit()

    libraryState = Property("QVariantMap", lambda s: s.library, notify=libraryChanged)

    @Slot(str, int, str)
    def browse(self, shelf, offset, remove):
        self.context_changed()
        intent = self.library_intent = uuid4().hex
        self.library = dict(phase="loading")
        self.libraryChanged.emit()

        def receive(reply):
            if self.library_intent != intent:
                return
            if "items" in reply:
                if offset and not reply["items"]:
                    self.browse(shelf, 0, "")
                    return
                self.library = dict(reply, phase="done")
            else:
                self.library = dict(phase="error")
            self.libraryChanged.emit()

        self.panel.request("edgpt_station_search", dict(action="forget" if remove else "library",
                           pilot=self.identity or None, entry=remove or None, intent=intent,
                           shelf=shelf, offset=offset), receive, key="station-" + intent, trusted=True)

    @Slot("QVariantMap", bool)
    @Slot("QVariantMap", bool, bool)
    def lookup(self, filters, external, remember=False):
        self.context_changed()
        self.cancel()
        self.reading_atlas = True
        self.lookup_args = dict(system=filters, external=external, pilot=self.identity or None, remember=remember)
        self.elapsed, self.intent = 0, uuid4().hex
        self.clear_atlas("loading")
        self.send("start", **self.lookup_args)

    @Slot("QVariantMap")
    def refine(self, system):
        if self.identity and self.atlas_phase == "done":
            token = uuid4().hex
            self.panel.request("edgpt_station_search", dict(action="refine", system=system,
                               pilot=self.identity, intent=token), key="station-" + token, trusted=True)

    def expire(self):
        if self.phase == "done":
            self.page, self.phase = {}, "expired"
            self.changed.emit()

    def context_changed(self):
        flight = self.panel.flightView
        identity = flight.get("context")
        anchor = (flight.get("system_address"), flight.get("system"),
                  (flight.get("hud") or {}).get("ship"), flight.get("active"))
        if self.identity != identity:
            self.filters = {}
            self.guide_error = ""
            self.library_intent = ""
            self.library = {}
        elif self.anchor == anchor:
            return
        changed = self.identity != identity
        self.identity, self.anchor = identity, anchor
        if changed:
            self.trip_intent = ""
            self.expedition = {}
            self.expeditionChanged.emit()
            self.libraryChanged.emit()
        self.verifying = False
        self.cancel()
        self.page, self.phase = {}, "idle"
        self.clear_atlas()
        self.changed.emit()

    def send(self, action, **fields):
        token = self.intent
        def receive(reply):
            if token != self.intent:
                return
            state = reply.get("status")
            self.access = reply.get("access", self.access)
            if state == "loading":
                # Probe once for a fast local/cache hit. A frozen atlas continuation
                # only checks its binding. Slow requests retain the 160 ms cadence.
                first = 16 if self.reading_atlas and fields.get("cursor") else 48
                self.refresh.start(first if action in ("start", "verify") else 160)
                return
            if self.reading_atlas:
                self.intent = ""
                if state != "done":
                    self.clear_atlas("cancelled" if state == "cancelled" else "unavailable")
                    return
                page = reply["page"]
                if self.chart:
                    self.chart["items"].extend(page["items"])
                    self.chart["next_cursor"] = page.get("next_cursor")
                else:
                    self.chart = page
                if cursor := page.get("next_cursor"):
                    # Only continue the frozen local view. Never request another provider page.
                    self.intent = uuid4().hex
                    self.send("start", **self.lookup_args, cursor=cursor)
                    return
                self.atlas_phase = "done"
                self.atlas_expiry.start()
                self.atlasChanged.emit()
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
            if self.elapsed > (180 if self.reading_atlas else 65):
                self.cancel()
                if self.reading_atlas:
                    self.clear_atlas("unavailable")
                    return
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
            if self.reading_atlas:
                self.clear_atlas("cancelled")
            else:
                self.phase = "cancelled"
                self.changed.emit()

    @Slot(str)
    def configure(self, access):
        self.cancel()
        self.reading_atlas = False
        self.clear_atlas()
        self.page, self.phase, self.intent = {}, "loading", uuid4().hex
        self.changed.emit()
        self.send("access", access=access)

    @Slot("QVariantMap", bool, str)
    @Slot("QVariantMap", bool, str, bool)
    def search(self, filters, external, cursor, remember=True, entry=None):
        self.context_changed()
        self.cancel()
        self.reading_atlas = False
        self.external, self.continuation = external, bool(cursor)
        self.guide_error = ""
        # Qt may represent a JS integer inside a QVariantMap as a double.
        equipment = filters.get("module")
        if equipment:
            size = equipment.get("class")
            if type(size) is float and size.is_integer():
                equipment["class"] = int(size)
        self.filters = filters
        self.verifying = bool(entry)
        self.page, self.phase, self.intent = {}, "loading", uuid4().hex
        self.elapsed = 0
        self.changed.emit()
        if entry:
            self.send("verify", pilot=self.identity, entry=entry)
        else:
            self.send("start", **filters, external=external, cursor=cursor or None,
                      pilot=self.identity or None, remember=remember)

    @Slot("QVariantMap", str)
    def reopen(self, filters, entry):
        self.search(filters, False, "", False, entry)

    expeditionChanged = Signal()
    expeditionState = Property("QVariantMap", lambda s: s.expedition, notify=expeditionChanged)

    @Slot(str, "QVariantMap")
    def journal(self, action, fields):
        self.context_changed()
        if action not in ("expedition", "begin_expedition", "end_expedition"):
            return
        pilot = self.identity
        self.trip_intent = token = uuid4().hex
        if not pilot:
            self.expedition = dict(phase="unavailable")
            self.expeditionChanged.emit()
            return
        # JS Number crosses QVariantMap as double for goals above int32.
        goal = fields.get("goal_cr")
        if type(goal) is float and goal.is_integer():
            fields = dict(fields, goal_cr=int(goal))
        self.expedition = dict(self.expedition, phase="loading")
        self.expeditionChanged.emit()

        def receive(reply):
            if token != self.trip_intent or pilot != self.identity:
                return
            if reply.get("status") == "saved":
                self.journal("expedition", {})
                return
            if "summary" in reply:
                self.expedition = dict(reply, phase="done")
            else:
                self.expedition = dict(phase="error")
            self.expeditionChanged.emit()

        self.panel.request("edgpt_station_search", dict(fields, action=action, intent=token, pilot=pilot),
                           receive, key="station-" + token, trusted=True)

    @Slot(str, str, str, bool)
    def markSurface(self, address, body, genus, skipped):
        self.context_changed()
        token, pilot = uuid4().hex, self.identity

        def receive(reply):
            if self.identity == pilot:
                self.surfaceMarked.emit(reply.get("status") == "saved")
        self.panel.request("edgpt_station_search", dict(action="mark", intent=token, pilot=pilot,
                           system_address=address, body_id=body, genus=genus, skipped=skipped),
                           receive, key="station-" + token, trusted=True)

    @Slot(str, str, str, result="QVariantList")
    def organismPhotos(self, genus, species_id, variant):
        from marvin.edgpt.edexo import photographs
        return photographs(genus, species_id, variant)

    @Slot(int)
    def favorite(self, index):
        items = self.page.get("items", [])
        if not 0 <= index < len(items):
            return
        port = items[index]
        intent, pilot = uuid4().hex, self.identity

        def receive(reply):
            if self.identity == pilot:
                self.saved.emit(reply.get("status") == "saved")
        self.panel.request("edgpt_station_search", dict(action="favorite", intent=intent, pilot=pilot,
                           search_revision=self.page["revision"], market_id=port["market_id"],
                           system_address=port["system_address"]), receive, key="station-" + intent, trusted=True)

    @Slot(int, str)
    def act(self, index, action):
        items = self.page.get("items", [])
        if not 0 <= index < len(items):
            return
        port = items[index]
        if action in ("name", "system"):
            QGuiApplication.clipboard().setText(port[action])
        elif action == "guide" and port["eligibility"] == "eligible" and self.panel.flightView.get("active"):
            self.change_goal("guide", search_revision=self.page["revision"],
                             market_id=port["market_id"], system_address=port["system_address"])

    @Slot()
    def release(self):
        self.change_goal("release")

    def change_goal(self, action, **fields):
        flight = self.panel.flight
        context = flight.snapshot.get("context")
        current = (flight.snapshot.get("guidance") or {}).get("target") or {}
        intent = uuid4().hex
        self.guide_error = ""

        def receive(reply):
            if context != flight.snapshot.get("context"):
                return
            if "guidance" not in reply:
                self.guide_error = qt_tr("ui.stations", "Target or data changed. Check selection and retry.")
                self.changed.emit()
                return
            if reply["guidance_version"] < flight.snapshot.get("guidance_version", 0):
                return
            self.deliver(reply)
            flight.update_guidance(reply, self.panel.prefs.gameplaySeconds)
            if action == "guide":
                self.panel.selectFlightSection("navigation")
            else:
                self.panel.flight_host.publish()

        self.panel.request("edgpt_station_search", dict(action=action, intent=intent,
            target_id=current.get("target_id"), **fields), receive, key="station-" + intent, trusted=True)

    def deliver(self, packet):
        """Only the trusted Qt panel can write the clipboard. Never replay a delivered target."""
        target = (packet.get("guidance") or {}).get("target")
        if not target or target["clipboard"] != "pending" or not packet.get("active", self.panel.flight.connected):
            return
        key = target["target_id"]
        if self.delivered and self.delivered[0] == key:
            target["clipboard"] = self.delivered[1]
            return
        copied = False
        try:
            if target["selected_by"] == "mcp":
                ticket = int(packet["clipboard_ticket"])
                self.panel.access.require("edgpt_game", ticket)
                self.panel.access.require("edgpt_guidance", ticket)
            clipboard = QGuiApplication.clipboard()
            clipboard.setText(target["system"])
            copied = clipboard.text() == target["system"]
        except (KeyError, ValueError, RuntimeError):
            pass
        target["clipboard"] = "copied" if copied else "failed"
        self.delivered = key, target["clipboard"]
        self.panel.request("edgpt_station_search", dict(action="clipboard", intent=uuid4().hex,
                           target_id=key, copied=copied), key="station-ack-" + key, trusted=True)
