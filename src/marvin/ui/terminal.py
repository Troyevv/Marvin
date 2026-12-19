"""Command selection and the passive field instrument share this panel object."""

from collections import deque
from datetime import datetime
import math
import threading
import time

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot

from marvin.core import ipc
from marvin.core.config import atomic_write
from .preferences import Preferences


CORNERS = ("Слева сверху", "Справа сверху", "Слева снизу", "Справа снизу")
TYPES = {"Icy body":"Ледяное тело", "Rocky body":"Каменистое тело",
         "High metal content body":"Богатое металлами тело", "Rocky ice body":"Каменисто-ледяное тело"}


def prepare(rows):
    # Local, reviewed resources only. Catalogue loading belongs on the worker.
    from marvin.edgpt.edexo import photographs, article
    for i, group in enumerate(rows, 1):
        for c in group["choices"]:
            genus = c["genus"]
            c.update(key=group["group_id"]+"/"+(c.get("id") or c.get("species") or ""), group=i,
                     possible=not group["observed"], unidentified=not c.get("id") and not c.get("species"),
                     slots=group.get("slots"), name=c.get("name") or "Неопознанный сигнал", count=c.get("progress", 0),
                     analysed=c.get("state") == "complete", confirmed=bool(c.get("progress")),
                     article=article(genus), can_mark=group["observed"],
                     photos=photographs(genus, c.get("id"), c.get("variant")))


def request_page(panel, fields):
    rows = []
    while True:
        reply = ipc.request(panel.profile, "edgpt_cockpit", panel_token=panel.token, **fields)
        if reply.get("error") or reply.get("scope_key") != fields["context"]:
            return {"error":reply.get("error", "scope_changed")}
        rows.extend(reply["rows"])
        if fields["view"] not in ("planets", "signals") or reply["cursor"] is None:
            break
        fields = dict(fields, offset=reply["cursor"], page_revision=reply["revision"])
    if fields["view"] == "signals":
        prepare(rows)
    return dict(reply, rows=rows)


class Terminal(QObject):
    changed = Signal()
    planetsChanged = Signal()
    readingChanged = Signal()
    hudSettingsChanged = Signal()
    noticeChanged = Signal()
    wake = Signal()
    saved = Signal(object)
    reveal = Signal()

    def __init__(self, panel, feed=None):
        super().__init__(panel)
        self.panel = panel
        self.feed = feed
        self.packet = {}
        self.delivery = {}
        self.serial = 0
        self.available = False
        # Bounded timings, never include the reading, source path or scope.
        self.latencies = deque(maxlen=2048)
        self.skipped = self.unchanged = self.hidden = 0
        self.awaiting_frame = self.prepared = None
        self.deadline = float("inf")
        self.expiry = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self.expiry.timeout.connect(self.expire)
        self.played = None
        self.last_good = None
        self.pending = deque(maxlen=1)
        self.wake.connect(self.consume, Qt.ConnectionType.QueuedConnection)
        self.saved.connect(self.finish_save, Qt.ConnectionType.QueuedConnection)
        self.settings_pending = None
        self.message = ""
        self.resume_token = None
        self.context = self.address = self.key = self.bid = ""
        self.stage, self.sort, self.results = "plan", "distance", "sets"
        self.all = False
        self.loaded = False
        self.version = self.revision = self.options_scope = None
        self.generation = 0
        self.system, self.rows, self.options = {}, [], []
        self.ledger, self.history = {}, []
        self.cursor = None
        self.model, self.tiles = dict(mode="loading"), []
        self.requesting = self.again = False
        self.last_context = None
        self.stop = threading.Event()
        self.thread = None
        panel.flightChanged.connect(self.update)
        panel.preferencesChanged.connect(self.hudSettingsChanged)
        panel.stations.surfaceMarked.connect(self.marked)

    def start(self):
        if self.feed:
            self.thread = threading.Thread(target=self.listen, name="field-display", daemon=True)
            self.thread.start()

    def listen(self):
        initial = True
        while not self.stop.is_set():
            msg = self.feed.receive(initial)
            initial = False
            if msg and not self.stop.is_set():
                self.pending.append(msg)
                self.wake.emit()

    @Slot()
    def consume(self):
        if self.pending:
            msg = self.pending.pop()
            if int(msg["serial"]) > self.serial:
                self.skipped += int(msg["serial"]) - self.serial - 1
                self.serial = int(msg["serial"])
                self.delivery = msg
                old = self.packet
                self.apply_reading(msg["packet"])
                if not self.packet or not self.panel.flight_host.field.isVisible():
                    self.awaiting_frame = None
                    self.hidden += 1
                elif self.visual(old) == self.visual(self.packet):
                    self.unchanged += 1
                else:
                    if self.awaiting_frame:
                        self.skipped += 1
                    self.awaiting_frame = (int(msg["received_ns"]), int(msg["enqueue_ns"]),
                                           int(msg["dequeue_ns"]), time.monotonic_ns())

    @staticmethod
    def visual(packet):
        return tuple(packet.get(k) for k in ("cycle_id", "count", "quality", "name", "nearest",
                                             "threshold", "ready", "remaining", "fraction", "transport"))

    @Slot()
    def prepare_frame(self):
        window = self.sender()
        self.prepared = self.awaiting_frame if window.isVisible() and window.property("reveal") > 0 else None

    @Slot()
    def frame(self):
        if self.prepared is None or self.prepared is not self.awaiting_frame:
            return
        start, enqueue, dequeue, apply = self.prepared
        self.awaiting_frame = None
        if start and self.sender().isExposed():
            finish = time.monotonic_ns()
            self.latencies.append(((enqueue-start)/1e6, (dequeue-enqueue)/1e6, (apply-dequeue)/1e6,
                                   (finish-apply)/1e6, (finish-start)/1e6))

    def update(self):
        flight = self.panel.flightView
        self.available = flight.get("active") or flight.get("reason") == "source_unavailable"
        scope = flight.get("context", ""), flight.get("system_address", "")
        if self.last_context != scope:
            self.last_context = scope
            self.context, self.address = scope
            self.version = self.revision = self.options_scope = None
            self.generation += 1
            self.bid = self.key = ""
            self.stage = "plan"
            self.rows, self.options, self.system, self.ledger, self.history = [], [], {}, {}, []
            self.model, self.tiles = dict(mode="loading" if self.context else "error"), []
            self.changed.emit()
            self.planetsChanged.emit()
        if self.feed:
            packet = self.delivery.get("packet")
        else:
            packet = flight.get("exobiology")
        self.apply_reading(packet)
        version = scope, flight.get("journal_key")
        if self.loaded and self.version != version:
            self.version = version
            self.refresh()

    def apply_reading(self, packet):
        if not packet or not self.available or (
                packet["context"], packet["address"]) != (self.context, self.address):
            packet = {}
        old = self.packet
        if packet:
            # The worker may renew source liveness without changing the fix.
            # Do not expose heartbeat churn to bindings or restart animations.
            checked = int(packet.get("checked_ns", 0))
            if checked:
                packet = dict(packet)
                del packet["checked_ns"]
            identity = packet["scope_key"], packet["cycle_id"]
            first = identity != (old.get("scope_key"), old.get("cycle_id"))
            if first:
                self.last_good = None
            q = packet["quality"]
            if q in ("fresh", "held", "unknown_threshold"):
                stamp = datetime.fromisoformat(packet["source_time"]).timestamp()
                cutoff = time.monotonic() + min(5, stamp + 5 - time.time())
                received = int(self.delivery.get("received_ns", 0))
                if received:
                    cutoff = min(cutoff, received / 1e9 + 5)
                if checked:
                    # A repeated packet carries its original deadline. An
                    # expired source cannot be revived by reapplying a snapshot.
                    cutoff = checked / 1e9 + 5
                    if q == "fresh" and (stamp + 5 <= time.time() or
                            received and received / 1e9 + 5 <= time.monotonic()):
                        q = "held"
                elif old.get("observation_seq") == packet["observation_seq"] and not first:
                    cutoff = min(cutoff, self.deadline)
                self.deadline = cutoff
                if cutoff <= time.monotonic():
                    q = "stale"
                else:
                    self.last_good = dict(value=packet["nearest_m"], utc=packet["source_time"])
            live = q in ("fresh", "held", "unknown_threshold")
            packet = dict(packet, quality=q, threshold=packet["threshold_m"],
                          nearest=packet["nearest_m"] if live else None,
                          last=packet.get("last_known") or self.last_good,
                          distances=[p["metres"] for p in packet["distances_m"]] if live else [],
                          closest=next((i for i,p in enumerate(packet["distances_m"])
                                        if live and p["probe_id"] == packet["nearest_probe_id"]), -1),
                          remaining=packet["remaining_m"] if live else None,
                          ready=packet["ready"] if live else None, fraction=packet["fraction"] if live else 0)
            self.expiry.stop()
            if live:
                self.expiry.start(max(1, math.ceil((self.deadline-time.monotonic())*1000)))
            if packet == old:
                return
            cue = (*identity, packet["count"])
            if (not first and old["count"] == packet["count"] and old["quality"] in ("fresh", "held") and q == "fresh"
                    and old["ready"] is False and packet["ready"] and self.played != cue):
                self.played = cue
                if getattr(self.panel.prefs, "exoSound", False) and self.panel.flight_host.field.isVisible():
                    self.panel.app.beep()
        elif not old:
            return
        else:
            self.expiry.stop()
            self.last_good = None
        self.packet = packet
        self.readingChanged.emit()
        if bool(packet) != bool(old) or (packet and first):
            if self.loaded:
                self.present()
            host = getattr(self.panel, "flight_host", None)
            if host:
                host.sync()

    @Slot()
    def expire(self):
        if self.packet:
            self.apply_reading(dict(self.packet, quality="stale", reason="stale_status"))

    telemetry = Property("QVariantMap", lambda s:s.packet, notify=readingChanged)
    hudTaxon = Property(str, lambda s:s.packet.get("name", ""), notify=readingChanged)
    snapshot = Property("QVariantMap", lambda s:s.model, notify=changed)
    planets = Property("QVariantList", lambda s:s.tiles, notify=planetsChanged)
    notice = Property(str, lambda s:s.message, notify=noticeChanged)

    @Property("QVariantMap", notify=hudSettingsChanged)
    def hudSettings(self):
        p = self.panel.prefs
        return dict(enabled=p.exoEnabled, scale=p.exoScale, opacity=p.exoOpacity,
                    corner=CORNERS[p.exoCorner], sound=p.exoSound)

    @Slot(bool, int, int, str, bool)
    def applyHud(self, enabled, scale, opacity, corner, sound):
        if self.settings_pending or corner not in CORNERS:
            return
        p = self.panel
        changes = dict(exoEnabled=enabled, exoScale=scale, exoOpacity=opacity,
                       exoCorner=CORNERS.index(corner), exoSound=sound)
        prefs = Preferences.model_validate(p.prefs.model_dump() | changes)
        self.settings_pending = changes
        self.notify("")
        job = p.preference_worker.submit(atomic_write, p.prefs_path, prefs.model_dump_json(indent=2).encode())
        job.add_done_callback(self.saved.emit)

    @Slot(object)
    def finish_save(self, future):
        changes, self.settings_pending = self.settings_pending, None
        if self.panel.closed:
            return
        if future.exception():
            self.notify("Настройки HUD не сохранены. Повторите попытку.")
        else:
            self.panel.apply_preferences(self.panel.prefs.model_copy(update=changes))

    def notify(self, message):
        self.message = message
        self.noticeChanged.emit()

    @Slot(str)
    def activate(self, body):
        self.loaded = True
        if body:
            self.bid, self.key, self.stage = body, "", "plan"
        self.version = None
        self.update()

    @Slot()
    def deactivate(self):
        self.loaded = False

    def request(self, view, offset=0):
        generation = self.generation
        fields = dict(view=view, context=self.context, offset=offset, body=self.bid,
                      page_revision=self.revision or "")
        if self.requesting:
            self.again = True
            return
        self.requesting = True

        def accept(reply):
            self.requesting = False
            if self.again or generation != self.generation:
                self.again = False
                if self.loaded:
                    self.refresh()
                return
            if reply.get("error"):
                if reply["error"] == "stale_page":
                    self.refresh()
                    return
                self.model = dict(self.model, mode="error")
                self.changed.emit()
                return
            self.revision = reply["revision"]
            if view == "planets":
                self.system, self.rows = reply["system"], reply["rows"]
                if self.bid not in {b["id"] for b in self.rows}:
                    self.bid = self.packet.get("body_id") or next((b["id"] for b in self.rows if b["signal_evidence"]), "")
                    self.bid = self.bid or (self.rows[0]["id"] if self.rows else "")
                if self.stage in ("results", "history"):
                    self.request("journal" if self.stage == "history" else self.results)
                elif self.bid:
                    self.request("signals")
                else:
                    self.present()
            elif view == "signals":
                self.options = reply["rows"]
                self.options_scope = self.bid, self.revision
                if self.resume_token:
                    self.key = next((c["key"] for g in self.options for c in g["choices"]
                                     if c.get("species")==self.resume_token), "")
                    self.resume_token = None
                self.present()
            else:
                self.ledger = dict(reply["expedition_summary"], trace=reply["recent"])
                self.history = (self.history if offset else []) + reply["rows"]
                self.cursor = reply["cursor"]
                self.present()
        self.fetch(fields, accept)

    def fetch(self, fields, accept):
        self.panel.schedule("terminal-page", lambda:request_page(self.panel, fields), accept,
                            operation="edgpt_cockpit")

    @Slot()
    def refresh(self):
        self.generation += 1
        self.revision = None
        if self.context:
            self.request("planets")
        else:
            self.model = dict(mode="error")
            self.changed.emit()

    @Slot()
    def more(self):
        if self.cursor is not None and not self.requesting:
            self.request("journal" if self.stage == "history" else self.results, self.cursor)

    def present(self):
        rows = [dict(b, tracked=b["id"] == self.panel.flightUi.get("science_body"),
                     kind=TYPES.get(b["kind"], b["kind"] or "Тип неизвестен")) for b in self.rows]
        distance = lambda b:(b["distance"] is None, b["distance"], int(b["id"]))
        def price(b):
            value = b["forecast"]["upper"]
            return value is None, -(value or 0), distance(b)
        def progress(b):
            known = b["bio"] and b["bio"] >= b["analysed"]
            return not known, -b["analysed"]/b["bio"] if known else 0, distance(b)
        rows.sort(key={"price":price, "distance":distance, "progress":progress}[self.sort])
        visible = [b for b in rows if self.all or b["signal_evidence"] and not b["skipped"]]
        visible = visible or rows
        body = next((b for b in rows if b["id"] == self.bid), {})
        # Skipping changes the action list, never the system-wide scale.
        candidates = [b for b in rows if b["forecast"]["upper"]]
        leader = min(candidates, key=price, default={})
        if visible != self.tiles:
            self.tiles = visible
            self.planetsChanged.emit()
        signals = []
        for g in self.options if self.options_scope == (self.bid, self.revision) else ():
            chosen = next((c for c in g["choices"] if c["key"] == self.key), g["choices"][0])
            signals.append(dict(chosen, skipped=g["group_id"] in body.get("skipped_genera", []),
                                alternates=[c for c in g["choices"] if c != chosen]))
        active = next((s for s in signals if s.get("attempt") == self.packet.get("cycle_id") and self.packet), {})
        current = next((s for s in signals if s["key"] == self.key), active or (signals[0] if signals else {}))
        if signals:
            self.key = current.get("key","")
        mode = "ready" if rows or self.stage in ("history","results") else "empty"
        history = self.stage == "history" or self.results == "journal"
        ledger = self.ledger if self.stage in ("results", "history") else {}
        self.model = dict(self.system, **ledger, stage=self.stage, mode=mode, all=self.all, sort=self.sort,
                          selected=body, current=current, leader=leader, signals=signals, results=self.results,
                          active=bool(self.packet), active_here=bool(active and current == active),
                          sets=[] if history else self.history, has_more=self.cursor is not None)
        if history and ledger:
            self.model["trace"] = self.history
        self.changed.emit()

    @Slot(str)
    def go(self, stage):
        self.stage = stage
        if stage == "expedition":
            self.present()
        elif stage in ("results", "history"):
            self.request("journal" if stage == "history" else self.results)
        else:
            if self.bid and self.options_scope != (self.bid, self.revision):
                self.request("signals")
            else:
                self.present()

    @Slot(str)
    def selectBody(self, bid):
        if any(b["id"] == bid for b in self.rows):
            self.bid, self.key = bid, ""
            self.generation += 1
            self.request("signals")

    @Slot(str)
    def selectSpecies(self, key):
        self.key = key
        self.present()

    @Slot(str)
    def order(self, key):
        self.sort = key
        self.present()
        self.reveal.emit()

    @Slot()
    def filter(self):
        self.all = not self.all
        if not self.all:
            targets = [b["id"] for b in self.tiles if b["signal_evidence"] and not b["skipped"]]
            if targets and self.bid not in targets:
                self.selectBody(targets[0])
                return
        self.present()
        self.reveal.emit()

    @Slot(str)
    def resultFilter(self, key):
        self.results = key
        self.go("results")

    @Slot()
    def track(self):
        self.panel.selectScienceBody(self.address, self.bid)
        self.go("search")

    @Slot()
    def skipBody(self):
        self.panel.stations.markSurface(self.address, self.bid, "", not self.model["selected"]["skipped"])

    @Slot()
    def skipGenus(self):
        signal = self.model["current"]
        self.panel.stations.markSurface(self.address, self.bid, signal["genus"], not signal["skipped"])

    @Slot(bool)
    def marked(self, ok):
        if ok:
            self.all = True
            self.refresh()
        self.notify("" if ok else "Не удалось изменить отметку. Повторите выбор.")

    @Slot(str,str)
    def openSample(self, body, token):
        if any(b["id"] == body for b in self.rows):
            self.bid, self.resume_token = body, token
            self.stage = "samples"
            self.request("signals")

    @Slot()
    def resume(self):
        if self.packet:
            self.bid, self.key = self.packet["body_id"], ""
            self.stage = "samples"
            self.request("signals")
