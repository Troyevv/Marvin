"""Native Qt Quick client. Runtime-owned data only crosses authenticated local IPC."""

from . import startup_trace

startup_trace.mark("panel.import.begin")

import base64
import json
import multiprocessing
import os
import tempfile
import secrets
import socket
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

# Load the settings schema before Qt installs its import introspection in a spawned UI.
from marvin.core.connection_timing import clock_ms
from marvin.core.config import Route, Settings, atomic_write, protect_key, remember_key

from PySide6.QtCore import (
    QObject,
    Property,
    Signal,
    Slot,
    Qt,
    QTimer,
    QUrl,
    QStandardPaths,
    QBuffer,
    QPoint,
    QRect,
    QSize,
    QByteArray,
    QIODevice,
    QEvent,
    QTextBoundaryFinder,
    QThreadPool,
)
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QTextDocument
from shiboken6 import delete
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from marvin.core import ipc, responsiveness as ui_trace
from marvin.core.models import now
from marvin.mcp.window import PanelRequest, PanelReply, MAX_PNG
from marvin.version import application_version

from .formatting import display_number, dot_response_blocks, response_blocks, response_text, GRANT_LABELS, markdown_blocks, history_rows, module_rows
from .identity import ASSETS, contours
from .hotkey import EmergencyKey
from .placement import defer_update_panel, anchor_point, display_keys, foreground_screen, game_client_area, notification_point
from .preferences import Preferences
from .pets.controller import PetController
from .gameplay import Gameplay
from .media import MediaHost
from .steam import ERRORS as STEAM_ERRORS, SteamPanel
from .flight_state import FlightState
from .flight import FlightHost
from .flight_hotkey import normalize_hotkey
from .vision_probe import render_challenge

startup_trace.mark("panel.import.end")
QML = Path(__file__).with_name("qml")


def file_decision_view(value):
    """Keep exact large integers displayable across the Qt QVariant/JavaScript boundary."""
    if isinstance(value, dict):
        return {key: file_decision_view(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [file_decision_view(item) for item in value]
    if type(value) is int and abs(value) >= 2**53:
        return str(value)
    return value


@dataclass
class PendingReceipt:
    state: str = "displayed"
    target: str = "displayed"
    retry_at: float = 0
    delay: int = 1


class RuntimePanel(QObject):
    dotChanged = Signal()
    dotHistoryLoaded = Signal(str, "QVariantMap")
    githubProjectsLoaded = Signal(str, "QVariantMap")
    dotLoaded = Signal(str)
    initiativeSaveFailed = Signal()
    briefingFrameFailed = Signal(str)
    changed = Signal()
    metricsChanged = Signal()
    desktopChanged = Signal()
    steam = Property(QObject, lambda s: s.steam_host, constant=True)
    media = Property(QObject, lambda s: s.media_host, constant=True)
    gameplayChanged = Signal()
    flightChanged = Signal()
    flightUiChanged = Signal()
    flightHotkeyErrorChanged = Signal()
    flightHotkeyActiveChanged = Signal()
    flightHotkeyCapturingChanged = Signal()
    flightHotkeyCaptured = Signal(str)
    preferencesChanged = Signal()
    overlayGeometryChanged = Signal()
    accessChanged = Signal()
    errorChanged = Signal()
    busyChanged = Signal()
    dialogChanged = Signal()
    consentPainted = Signal()
    serverFilesChanged = Signal()
    commandSessionChanged = Signal()
    messageChanged = Signal()
    inspectionReady = Signal(str, "QVariantMap")
    inspectionPulse = Signal()
    systemTargetsReady = Signal(str, "QVariantMap")
    notebookPage = Signal(str, "QVariantMap")
    taskPage = Signal("QVariantMap")
    historyReady = Signal("QVariantMap")
    answerWillUpdate = Signal(str)
    recentChanged = Signal()
    navigate = Signal(str)
    completed = Signal(str, object, object)
    accessDone = Signal(str, object, object)
    selectedFile = Signal(str)
    connectionChecking = Signal()
    connectionSaved = Signal()
    gamingResult = Signal(str, "QVariantMap")
    planResult = Signal(str, "QVariantMap")
    engineeringResult = Signal(str, "QVariantMap")
    serverResult = Signal(str, str, "QVariantMap")
    setupMoved = Signal("QVariantMap")
    info = Signal(str)

    def __init__(self, channel, access, profile, focus, shutdown, panel_token, opened=None, media_dirty=None, flight_feed=None):
        super().__init__()
        self.channel, self.access, self.profile = channel, access, profile
        self.heartbeat = ui_trace.block()
        self.section = "overview"
        self.waiting_frame = False
        if self.heartbeat:
            self.heartbeat.publish("building", self.section, 0)
        self.focus_event, self.shutdown_event, self.token = focus, shutdown, panel_token
        self.app = QApplication.instance()
        self.app.setQuitOnLastWindowClosed(False)
        # QLocalSocket needs a Qt-owned worker thread, including on UI relaunch.
        self.ipc_pool = QThreadPool(self)
        self.ipc_pool.setMaxThreadCount(3)
        self.ipc_pool.setExpiryTimeout(-1)
        self.export_worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="panel-export"
        )
        self.server_files = {}
        self.command_session = {}
        self.desktop_info = {"phase": "idle", "history": []}
        self.desktop_targets = []
        self.desktop_inventory_state = "unloaded"
        self.desktop_observed_at = ""
        self.desktop_filter = ""
        self.access_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="panel-access")
        self.access_pending = set()
        self.accessDone.connect(self.access_finished, Qt.ConnectionType.QueuedConnection)
        self.hide_pending = False
        self.pending = {}
        self.calls, self.queue, self.running = {}, [], {}
        self.completed.connect(self.finish, Qt.ConnectionType.QueuedConnection)
        self.dot_data = {}
        self.dot_proposals = {}
        self.dot_read_failed = False
        self.deferred_dot_read = None
        self.dot_saving = False
        self.dot_sending = False
        self.last_briefing_notice = ""
        self.submitted_briefing_frames = set()
        self.flight = FlightState()
        from .stations import StationPanel
        self.station_panel = StationPanel(self)
        self.flight_host = None
        self.flight_hotkey_capturing = False
        self.assistant_key_capture = False
        self.flight_hotkey_capture_error = ""
        self.gameplay = Gameplay(self)
        self.gameplay_detail_section = 0
        self.snapshot, self.metrics, self.recent = {}, {}, []
        self.connection_click = None
        self.connection_trace = {}
        self.dialog, self.message, self.capture_request = {}, {}, None
        self.resume_stream = True
        self.review_id = None
        self.current_plan, self.submitted, self.follow_id = None, None, None
        self.paint_candidate = self.presented = ""
        self.module_transition = {}
        self.busy, self.problem, self.history_filter = "", access.policy_problem, {}
        self.period, self.monitoring, self.closed = 60, True, False
        self.last_status = self.last_events = self.last_metrics = self.last_recent = 0
        self.prefs_path = profile / "appearance.json"
        self.prefs = Preferences()
        if self.prefs_path.exists():
            try:
                self.prefs = Preferences.model_validate_json(
                    self.prefs_path.read_bytes()
                )
            except (OSError, ValueError):
                self.problem = "Параметры оформления повреждены. Использованы значения по умолчанию."
        # Disk writes must not queue behind IPC, exports, or tunnel diagnostics.
        self.preference_worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="appearance"
        )
        self.preference_write = None
        self.preference_dirty = False
        self.after_write = {}
        self.preference_timer = QTimer(self)
        self.preference_timer.setSingleShot(True)
        self.preference_timer.setInterval(160)
        self.preference_timer.timeout.connect(self.persist_preferences)
        self.hotkey = EmergencyKey(self.stopAccess)
        self.key_error = self.hotkey.install(self.prefs.hotkey)
        self.app.installNativeEventFilter(self.hotkey)
        self.flags = self.read_grants() or []
        self.placement = {}
        self.display_keys = {}
        startup_trace.mark("qml.engine.begin")
        self.media_dirty = media_dirty
        self.media_host = MediaHost(self)
        self.steam_host = SteamPanel(self)
        self.engine = QQmlApplicationEngine()
        from .assistant import AssistantHost
        self.game_assistant = AssistantHost(self)
        self.engine.rootContext().setContextProperty("gameAssistant", self.game_assistant)
        self.engine.addImageProvider("steam", self.steam_host.covers)
        self.engine.addImageProvider("media", self.media_host.covers)
        from .terminal import Terminal
        self.terminal = Terminal(self, flight_feed)
        self.engine.rootContext().setContextProperty("exo", self.terminal)
        self.pets = PetController(self)
        self.engine.rootContext().setContextProperty("pets", self.pets)
        self.engine.rootContext().setContextProperty("panel", self)
        self.engine.rootContext().setContextProperty("marvinVersion", application_version())
        startup_trace.mark("qml.load.begin")
        self.engine.load(QUrl.fromLocalFile(str(QML / "Main.qml")))
        startup_trace.mark("qml.load.end")
        if not self.engine.rootObjects():
            raise RuntimeError("Не удалось загрузить центр управления QML")
        self.window = self.engine.rootObjects()[0]
        self.pets.attach(self.window)
        startup_trace.observe_window(self.window)
        self.native_frame = None
        if os.name == "nt" and self.app.platformName() == "windows":
            from .windows_frame import WindowsFrame
            startup_trace.mark("native_frame.begin")
            self.native_frame = WindowsFrame(self.app, self.window, self.pets)
            startup_trace.mark("native_frame.end")
        if self.heartbeat:
            self.hwnd = int(self.window.winId())
            self.pulse = QTimer(self)
            self.pulse.setTimerType(Qt.TimerType.PreciseTimer)
            self.pulse.timeout.connect(self.publish_heartbeat)
            self.pulse.start(100)
        self.opened = opened
        if opened is not None and opened.is_set():
            self.window.setProperty("firstExposure", False)
        self.overlay = self.window.findChild(QQuickWindow, "answerWindow")
        self.notification = self.window.findChild(QQuickWindow, "notificationWindow")
        self.fixture = self.window.findChild(QQuickWindow, "probeFixture")
        self._consent = None
        self.fixture.setProperty("code", secrets.token_hex(3).upper())
        self.fixture_id = uuid4().hex
        self.challenge = None
        self.overlay.frameSwapped.connect(
            self.painted, Qt.ConnectionType.QueuedConnection
        )
        self.acked = None
        self.receipts = {}
        self.screens_connected = set()
        self.popup_area = None
        self.active_display = ""
        self.notice_display = ""
        self.notice_area = None
        self.overlay.presentedWidthChanged.connect(self.position_popups)
        self.overlay.presentedHeightChanged.connect(self.position_popups)
        self.notification.widthChanged.connect(self.position_popups)
        self.notification.heightChanged.connect(self.position_popups)
        self.overlay.visibleChanged.connect(self.position_popups)
        self.info.connect(self.present_notification)
        self.flight_host = FlightHost(self)
        self.terminal.start()
        self.media_host.bind()
        self.flightHotkeyActiveChanged.emit()
        self.flightHotkeyErrorChanged.emit()
        self.app.primaryScreenChanged.connect(self.screen_changed)
        self.app.screenAdded.connect(self.screen_changed)
        self.app.screenRemoved.connect(self.screen_changed)
        startup_trace.mark("screens.begin")
        self.screen_changed()
        self.tray = None
        startup_trace.mark("tray.check")
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self)
            self.menu = QMenu()
            self.menu.addAction("Открыть центр управления", self.reveal)
            self.tray_updates = self.menu.addAction("Обновления Marvin", self.openUpdates)
            self.tray_updates.setVisible(False)
            self.menu.addAction("Скрыть в трей", self.hideCenter)
            self.menu.addSeparator()
            self.menu.addAction("Приостановить ввод · нет сеанса").setEnabled(False)
            self.menu.addAction("Отключить удалённый доступ", self.stopAccess)
            self.menu.addAction("Завершить приложение", self.quitRuntime)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self.tray_activated)
            self.tray.messageClicked.connect(self.open_tray_message)
        startup_trace.mark("identity.begin")
        self.apply_identity()
        if self.tray:
            startup_trace.mark("tray.show.begin")
            self.tray.show()
            startup_trace.mark("tray.show.end")
        updating = bool(os.environ.get("MARVIN_UPDATE_PROBE"))
        self.return_after_update = updating or os.environ.get("MARVIN_UPDATE_RETURN") in {"recovered", "committed"}
        self.return_state = None
        if self.return_after_update:
            self.window.setProperty("_q_showWithoutActivating", True)
        if not self.return_after_update and not (self.tray and self.prefs.startHidden):
            startup_trace.mark("window.show.begin")
            self.window.show()
            startup_trace.mark("window.show.end")
            if opened is not None and opened.is_set():
                QTimer.singleShot(0,self.window.afterStartup)
        else:
            startup_trace.mark("window.show.deferred")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(140)
        if not updating:
            self.timer.start()
            self.tick()

    assetRoot = Property(str, lambda self: ASSETS.as_uri() + "/", constant=True)

    @Slot(str, result=str)
    def identityPaths(self, profile):
        return contours(profile)

    dot = Property("QVariantMap", lambda self: self.dot_data, notify=dotChanged)

    dotReadFailed = Property(bool, lambda self: self.dot_read_failed, notify=dotChanged)

    dotSaving = Property(bool, lambda self: self.dot_saving, notify=dotChanged)

    dotSending = Property(bool, lambda self: self.dot_sending, notify=dotChanged)

    @Slot(str, str, str, str)
    def githubProjects(self, ticket, revision, query, cursor):
        self.request(
            "dot_panel",
            {"action": "github_projects", "changes": {"revision": revision, "query": query, "cursor": cursor}},
            lambda data: self.githubProjectsLoaded.emit(ticket, data),
            key="github-projects-" + ticket, trusted=True,
        )

    @Slot(str)
    def dotHistory(self, before):
        self.request(
            "dot_panel",
            {"action": "request_history", "key": before},
            lambda data: self.dotHistoryLoaded.emit(before, data),
            key="dot-history-" + before,
            trusted=True,
        )

    @Slot(str, result=bool)
    def confirmBriefingFrame(self, edition):
        report = self.dot_data.get("report") or {}
        if (not self.window.isExposed() or self.window.windowState() & Qt.WindowMinimized
                or self.window.property("page") != "briefing" or report.get("briefing_id") != edition):
            return False
        key = "briefing-paint-" + edition
        if report.get("displayed_at") is not None or edition in self.submitted_briefing_frames or key in self.pending:
            return True
        # A page Loader can be destroyed while the write or an older read is in
        # flight. Keep its submission in the panel across navigation. The runtime
        # retains at most 60 editions, including the current one, in local history.
        if len(self.submitted_briefing_frames) >= 60:
            self.submitted_briefing_frames.intersection_update(row["id"] for row in self.dot_data["history"])
        self.submitted_briefing_frames.add(edition)
        self.request("dot_panel", {"action": "briefing_displayed", "key": edition},
                     key=key, trusted=True)
        return True

    @Slot(str, str, "QVariantMap")
    def dotAction(self, action, key, changes):
        # The panel may be spawned before instance.json is published. Coalesce
        # only reads until the existing status channel confirms readiness.
        if action == "read" and self.snapshot.get("modules") is None:
            self.deferred_dot_read = (key, changes)
            return
        if action in {"read", "initiative_page"} and getattr(self, "window", None) and self.window.property("initiativePendingOnly"):
            changes = {**changes, "pending_only": True}
        if action in {"request","connect_initiative"}:
            if self.dot_sending:
                return
            self.dot_sending = True
            self.dotChanged.emit()
        if action == "settings":
            self.dot_saving = True
            self.dotChanged.emit()

        def display(data):
            self.dot_read_failed = False
            initiative = data.get("initiative", {})
            for field in ("operations", "pending_operations"):
                if field in initiative:
                    initiative[field] = file_decision_view(initiative[field])
            self.dot_data = data
            self.dotChanged.emit()
            self.dotLoaded.emit(action)

        self.request(
            "dot_panel",
            {"action": action, "key": key, "changes": changes},
            display,
            key="dot-" + action,
            trusted=True,
        )

    def apply_identity(self):
        name = self.prefs.assistant
        icon = QIcon(str(QML.parent / "art" / (name + ".ico")))
        self.app.setWindowIcon(icon)
        self.app.setApplicationDisplayName(name.upper())
        for window in (self.window, self.overlay, self.notification):
            window.setIcon(icon)
        if self._consent is not None:
            self._consent.setIcon(icon)
        if self.tray:
            self.tray.setIcon(icon)
            self.tray.setToolTip(name.upper() + " · " + self.window.property("connectionLabel"))

    state = Property("QVariantMap", lambda s: s.snapshot, notify=changed)
    systemNavigationLocation = Property(
        QUrl, lambda s: QUrl.fromLocalFile(str(s.profile / "system-navigation.ini")), constant=True
    )
    hardware = Property("QVariantMap", lambda s: s.metrics, notify=metricsChanged)
    preferences = Property(
        "QVariantMap", lambda s: s.prefs.model_dump(), notify=preferencesChanged
    )
    screens = Property(
        "QStringList",
        lambda s: list(s.display_keys.values()),
        notify=preferencesChanged,
    )
    overlayGeometry = Property(
        "QVariantMap", lambda s: s.placement, notify=overlayGeometryChanged
    )
    keyError = Property(str, lambda s: s.key_error, notify=preferencesChanged)
    grants = Property("QVariantList", lambda s: s.flags, notify=accessChanged)
    errorText = Property(str, lambda s: s.problem, notify=errorChanged)
    transition = Property(
        "QVariantMap", lambda s: s.module_transition, notify=busyChanged
    )
    action = Property(str, lambda s: s.busy, notify=busyChanged)
    decision = Property("QVariantMap", lambda s: s.dialog, notify=dialogChanged)
    serverFiles = Property("QVariantMap", lambda s: s.server_files, notify=serverFilesChanged)
    commandSession = Property("QVariantMap", lambda s: s.command_session, notify=commandSessionChanged)
    presentedDecision = Property(str, lambda s: s.presented, notify=consentPainted)
    answer = Property("QVariantMap", lambda s: s.message, notify=messageChanged)
    latest = Property("QVariantList", lambda s: s.recent, notify=recentChanged)

    def error(self, text):
        self.problem = text
        self.errorChanged.emit()

    @Property(str, constant=True)
    def prTestLabel(self):
        from marvin.pr_testing.isolation import MARKER, is_test_profile
        if not is_test_profile(self.profile):
            return ""
        try:
            import re
            data = json.loads((self.profile / MARKER).read_bytes())
            if (isinstance(data, dict) and type(data.get("pr")) is int
                    and re.fullmatch(r"acceptance\.[0-9]+", str(data.get("version")))):
                return f"Тестовый режим · PR #{data['pr']} · {data['version']}"
        except (OSError, ValueError):
            pass
        return "Тестовый режим"

    @Slot()
    def openPrTesting(self):
        if self.prTestLabel:
            from marvin.pr_testing.session import reopen
            if not reopen():
                self.error("Откройте приёмку на панели задач. Для аварийного возврата используйте обычный ярлык Marvin.")
            return
        if not self.snapshot.get("updates", {}).get("enabled"):
            self.error("Приёмка PR доступна в установленном Marvin.")
            return
        if "pr-window" in self.pending:
            self.error("Окно приёмки PR уже запускается.")
            return
        if not self.flush_preferences(self.openPrTesting):
            return
        theme, token = self.prefs.assistant, self.token

        def launch():
            try:
                from marvin.pr_testing.session import open_window
                open_window(theme, token)
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError(f"Не удалось запустить приёмку PR ({type(exc).__name__}).") from None
        self.schedule("pr-window", launch)

    @Slot(str, result=bool)
    def copyUpdateDiagnostic(self, report):
        clipboard = self.app.clipboard()
        clipboard.setText(report)
        return clipboard.text() == report

    @Slot()
    def refreshUpdateResult(self):
        def refreshed(data):
            self.display(data)
            self.info.emit("Состояние компонентов обновлено")
        if "status" in self.pending:
            self.pending["status"] = refreshed
        else:
            self.request("status", callback=refreshed)

    @Slot(float, result=int)
    def updateElapsed(self, since):
        return max(0, round(time.monotonic() - since)) if since else 0

    @Slot()
    def openUpdates(self):
        self.reveal()
        self.window.go("settings", "", 4)

    @Slot(str, str)
    def updateAction(self, action, value):
        self.request("update_action", dict(action=action, value=value), key="update-" + action, trusted=True)

    @Slot()
    def clearError(self):
        self.error("")

    def schedule(self, key, fn, callback=None, *, priority=0, operation=None, action=None, primary=False):
        if key in self.pending or self.closed:
            return
        self.pending[key] = callback
        # Reserve space for termination even under a storm of unique page tickets.
        if len(self.pending) > 64 and key not in {"shutdown", "disconnect"}:
            result = Future()
            result.set_exception(ValueError("Очередь запросов заполнена. Повторите действие."))
            self.finish(key, result, None)
            return
        token = ipc.Cancellation()
        token.context = (token.context[0], ui_trace.code(ui_trace.OPERATIONS, operation))
        ui_trace.mark("queue", depth=len(self.pending), context=token.context)
        token.page_read = (key.startswith(("notebook-", "tasks-")) or key == "history-page"
                           or (key.startswith("inspect-") and operation in {"game_projection", "system_monitor"}))
        self.calls[key] = token
        if operation == "game_assistant":
            # A pending stream read cannot serialize cancellation or panel writes.
            self.ipc_pool.start(lambda: self.run_ipc(key, fn, token), 1)
        elif key == "export" or key.startswith("steam-cover-"):
            self.export_worker.submit(self.run_ipc, key, fn, token)
        elif primary:
            self.steam_host.primary_pool.start(lambda: self.run_ipc(key, fn, token))
        else:
            lane = operation if ipc.read_only(operation, action) else None
            if lane == "media" and action == "cover":
                lane = "media-cover"
            self.queue.append((key, fn, lane, priority, token))
            self.dispatch_queue()

    def dispatch_queue(self):
        # Only a contiguous read prefix may overlap. Never start a later read
        # across a queued mutation, even when a status slot is free.
        while self.queue and not self.closed:
            if None in self.running.values() or len(self.running) >= 3:
                break
            for index, (key, fn, op, priority, token) in enumerate(self.queue):
                if op is None:
                    if self.running:
                        return
                    break
                # Leave room for the latest track even with several queued covers.
                if op == "media-cover" and op in self.running.values():
                    continue
                if op == "status" or sum(x != "status" for x in self.running.values()) < 2:
                    break
            else:
                return
            del self.queue[index]
            self.running[token] = op
            self.ipc_pool.start(lambda k=key, f=fn, t=token: self.run_ipc(k, f, t), priority)

    def run_ipc(self, key, fn, token):
        result = Future()
        recorded = ui_trace.trace.set(token.context)
        ui_trace.mark("worker", token.queued)
        context = ipc.panel_call.set(token)
        try:
            if token.cancelled:
                result.cancel()
            else:
                result.set_result(fn())
        except Exception as exc:
            result.set_exception(exc)
        finally:
            ipc.panel_call.reset(context)
            ui_trace.trace.reset(recorded)
        self.completed.emit(key, result, token)

    def publish_heartbeat(self):
        state = ("hidden" if not self.window.isVisible() else
                 "minimized" if self.window.visibility() == QQuickWindow.Visibility.Minimized else "visible")
        self.heartbeat.publish(state, self.section, self.hwnd)

    @Slot()
    def loaderReady(self):
        if self.heartbeat:
            ui_trace.mark("loader")
            if not self.waiting_frame:
                self.waiting_frame = True
                self.window.frameSwapped.connect(self.ready_frame, Qt.ConnectionType.QueuedConnection)

    @Slot()
    def ready_frame(self):
        if self.waiting_frame:
            self.waiting_frame = False
            self.window.frameSwapped.disconnect(self.ready_frame)
            ui_trace.mark("frame")

    @Slot(str)
    def pageChanged(self, page):
        self.section = page if page in ui_trace.PAGES else "unknown"
        for key in list(self.calls):
            if self.calls[key].page_read:
                self.calls.pop(key).cancel()
                self.pending.pop(key, None)
        self.queue = [row for row in self.queue if not row[-1].cancelled]
        self.dispatch_queue()

    @Slot(str, result=QUrl)
    def gamingFolderUrl(self, folder):
        return QUrl.fromLocalFile(folder)

    @Slot(str, "QVariantMap", result=str)
    def gamingRequest(self, action, fields):
        ticket = uuid4().hex
        if fields.get("folder", "").startswith("file:"):
            fields["folder"] = QUrl(fields["folder"]).toLocalFile()
        self.gaming_ticket = ticket
        result = {}

        def receive(data):
            if self.gaming_ticket != ticket:
                return
            if data.get("error"):
                self.gamingResult.emit(ticket, data)
                return
            if result:
                if data["catalog_revision"] != result["catalog_revision"]:
                    # Never display a mix of two scans. The normal read timer
                    # will reconcile the new catalogue.
                    self.gamingResult.emit(ticket, {"error": "Список игр изменился. Обновляем…"})
                    return
                result["items"].extend(data["items"])
            else:
                result.update(data)
            if "items" in result and len(result["items"]) < result["total"]:
                self.request("gaming", dict(action="read", catalog_offset=len(result["items"])),
                             receive, key="gaming-" + ticket, trusted=True)
                return
            self.gamingResult.emit(ticket, result)

        self.request("gaming", dict(fields, action=action), receive, key="gaming-" + ticket, trusted=True)
        return ticket

    @Slot(result=str)
    def chooseFile(self):
        self.selected_file, _ = QFileDialog.getOpenFileName(None, "Отправить файл")
        return Path(self.selected_file).name

    @Slot(str, str)
    def transferFile(self, action, target):
        path = ""
        if action == "send":
            path, self.selected_file = getattr(self, "selected_file", ""), ""
            if not path:
                return
        if action == "accept":
            path = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        self.request("server_transfer", dict(action=action, target=target, path=path),
                     lambda result: None if result.get("ok") else self.error("Запрос уже недоступен"),
                     trusted=True)

    @Slot(str, str, "QVariantMap")
    def serverRequest(self, ticket, operation, fields):
        if operation not in {"server_pair_begin", "server_pair_quick", "server_pair_inspect", "server_pair_confirm",
                             "server_catalogue", "server_refresh", "server_portal", "server_forget", "server_phone",
                             "server_mode", "server_revoke", "server_rename"}:
            return
        self.request(operation, fields, lambda data: self.serverResult.emit(ticket, operation, data),
                     key="server-" + ticket, trusted=True)

    @Slot(str, "QVariantMap", result=str)
    def planRequest(self, action, fields):
        ticket = uuid4().hex
        self.request("edgpt_plan", dict(fields, action=action),
                     lambda data: self.planResult.emit(ticket, data),
                     key="plan-" + ticket, trusted=True)
        return ticket

    @Slot(str, "QVariantMap", result=str)
    def engineeringRequest(self, action, fields):
        ticket = uuid4().hex
        self.request("edgpt_engineering", dict(fields, action=action),
                     lambda data: self.engineeringResult.emit(ticket, data),
                     key="engineering-" + ticket, trusted=True)
        return ticket

    def request(self, op, fields=None, callback=None, key=None, trusted=False):
        args = dict(fields or {})
        if trusted:
            args["panel_token"] = self.token
        self.schedule(
            key or op, lambda: ipc.request(self.profile, op, **args), callback, operation=op, action=args.get("action")
        )

    @Slot(str, object, object)
    def finish(self, key, future, token):
        if self.closed:
            return
        if token is not None:
            ui_trace.mark("cancel" if token.cancelled else "error" if future.exception() else "finish",
                          token.queued, context=token.context)
            self.running.pop(token, None)
            self.dispatch_queue()
            if token is not self.calls.get(key):
                return
            self.calls.pop(key)
        if key == "appearance":
            if future is not self.preference_write:
                return
            if self.preference_dirty or self.preference_timer.isActive():
                self.preference_timer.stop()
                self.persist_preferences()
                return
            callbacks, self.after_write = self.after_write, {}
            if not future.exception():
                for continue_after_write in callbacks:
                    continue_after_write()
        callback = self.pending.pop(key, None)
        if key in {"dot-request","dot-connect_initiative"}:
            self.dot_sending = False
            self.dotChanged.emit()
        if key == "dot-settings":
            self.dot_saving = False
            self.dotChanged.emit()
        if self.closed:
            return
        if key.startswith("receipt-"):
            self.finish_receipt(key.removeprefix("receipt-"), future)
            return
        if key == "module":
            self.module_transition = {}
        if key == self.busy:
            self.busy = ""
            self.busyChanged.emit()
        try:
            value = future.result()
        except Exception as exc:
            if key.startswith("assistant-"):
                if callback:
                    from marvin.desktop.assistant import error_message
                    phase = "response" if key.startswith("assistant-watch") else (
                        "capture" if key.startswith("assistant-open") else "send")
                    callback({"error": error_message(str(exc), phase)[2]})
                return
            if key == "terminal-page":
                callback({"error":"unavailable"})
                return
            if key.startswith("gaming-"):
                messages = {"permission_denied": "Проверьте разрешение и выбранный каталог.",
                            "snapshot_unavailable": "Снимок устарел. Откройте свежие данные.",
                            "resource_limit": "Недостаточно ресурсов для операции."}
                callback({"error": messages.get(str(exc), "Проверьте доступность Gaming и параметры операции.")})
                return
            if key.startswith("plan-"):
                callback({"error": "Данные изменились. Обновите план и проверьте выбор."
                          if str(exc) == "conflict" else "Проверьте доступность EDGPT и игровой сессии."})
                return
            if key.startswith("engineering-"):
                from marvin.edgpt.engineering import ERRORS
                messages = {**ERRORS, "source_unavailable": "Включите EDGPT и проверьте состояние сборщика.",
                            "permission_denied": "Разрешение отозвано. Проверьте права EDGPT.",
                            "stale_cursor": "Сведения изменились. Обновите план.",
                            "conflict": "Данные изменились. Обновите план и повторите действие.",
                            "timeout": "Срок подтверждения истёк.", "not_found": "План или корабль не найден."}
                callback({"error": messages.get(str(exc), "Проверьте доступность EDGPT и данные инженерной цели.")})
                return
            if key.startswith("steam-"):
                # Validation errors may contain input. Only expose translated, known codes.
                callback({"error": STEAM_ERRORS.get(str(exc), "Проверьте параметры и доступность Marvin.")})
                return
            if key.startswith("media-"):
                callback({"error": "Нет ответа от музыкального плеера."})
                return
            if key.startswith("server-"):
                callback({"error": str(exc) if isinstance(exc, ValueError) and str(exc).startswith(
                    ("Начните", "Проверьте", "Не удалось")) else "Нет ответа от Marvin. Повторите действие."})
                return
            if key.startswith("briefing-paint-"):
                edition = key.removeprefix("briefing-paint-")
                self.submitted_briefing_frames.discard(edition)
                self.briefingFrameFailed.emit(edition)
                return
            if key.startswith("station-"):
                if callback:
                    callback({"status": "unavailable"})
                return
            if key.startswith("notebook-"):
                self.notebookPage.emit(key.removeprefix("notebook-"), {"error":str(exc)})
                return
            if key.startswith("inspect-"):
                self.inspectionReady.emit(key, {"error": str(exc)})
                return
            if key.startswith("system-targets-"):
                self.systemTargetsReady.emit(key, {"error": str(exc)})
                return
            if key.startswith("github-projects-"):
                self.githubProjectsLoaded.emit(key.removeprefix("github-projects-"), {"state":"unavailable"})
                return
            if key == "codex_refresh":
                self.codexCheckReady.emit({})
            # During installation the runtime still serves status, but closes
            # admission to background commands. An in-flight events reply may
            # arrive before or after the first install snapshot.
            if (key in {"events", "gameplay", "recent", "metrics", "status"}
                    and str(exc) == "runtime_stopping"
                    and self.snapshot.get("updates", {}).get("phase") in {"ready", "install"}):
                return
            if key in {"status", "events", "gameplay"} and str(exc) == "runtime_busy":
                return
            if key in {"status", "events"}:
                self.pets.disconnect_events()
                if self.snapshot:
                    self.snapshot = {}
                    self.changed.emit()
                if self.dialog.get("kind") == "plan":
                    self.set_dialog({})
                self.error("Нет связи с локальным runtime · " + str(exc))
            elif key == "gameplay":
                self.gameplay.clear()
                self.gameplay.revision = -1
                self.gameplay.dashboard = {}
                self.gameplayChanged.emit()
            elif key == "dot-initiative_settings":
                self.initiativeSaveFailed.emit()
                self.error("Настройки инициативы не сохранены. Повторите попытку.")
            elif key == "dot-read":
                self.dot_read_failed = True
                self.dotChanged.emit()
            elif key == "desktop_targets":
                self.desktop_targets = []
                self.desktop_inventory_state = "unavailable"
                self.desktopChanged.emit()
            elif key == "command-extend":
                self.error("Продление не подтверждено. Проверьте оставшееся время и доступ к командам.")
            elif key == "appearance":
                self.error("Не удалось сохранить appearance.json в профиле Marvin.")
            else:
                self.error(str(exc))
            if key == "decision":
                self.submitted = None
        else:
            if callback:
                started = ui_trace.ms()
                callback(value)
                if token:
                    ui_trace.mark("data", started, context=token.context)
        if key in {
            "decision",
            "update-restart", "update-install", "update-cancel", "update-later", "update-check", "update-channel",
            "module",
            "connect",
            "disconnect",
            "job",
            "rollback",
            "component_retry",
        }:
            self.last_status = self.last_events = self.last_recent = 0

    def tick(self):
        if self.shutdown_event.is_set() or (
            multiprocessing.parent_process()
            and not multiprocessing.parent_process().is_alive()
        ):
            self.app.quit()
            return
        if self.focus_event.is_set():
            self.focus_event.clear()
            self.reveal()
        if (
            self.window.isExposed()
            and self.window.visibility() != QQuickWindow.Visibility.Minimized
            and self.window.property("firstExposure")
        ):
            if self.opened is not None:
                self.opened.set()
            self.window.firstOpen()
        t = time.monotonic()
        phase = self.snapshot.get("updates", {}).get("phase")
        checking = self.snapshot.get("connection_check", {}).get("state") == "checking"
        if checking and self.window.isVisible() and "status" not in self.pending:
            self.request("connection_status", key="status", callback=self.display_connection, trusted=True)
        elif (not checking or not self.window.isVisible()) and t - self.last_status >= (
            .65 if self.window.isVisible() and phase in {"preflight", "download", "verify", "prepare", "install"} else
            3 if self.window.isVisible() or self.follow_id else 12
        ):
            self.last_status = t
            self.request("status", callback=self.display)
        if phase == "install":
            return
        self.check_pending_consent()
        self.dispatch_capture()
        if (
            self.current_plan
            and self.current_plan["plan"]["expires"] <= time.time()
            and self.dialog.get("kind") == "plan"
        ):
            previous = self.dialog["plan"]
            self.set_dialog({})
            if previous.get("game") == "x4" and previous.get("action") == "gaming_action":
                self.operationDetails(previous["operation_id"])
        if self.media_dirty is not None and "media-view" not in self.pending and self.media_dirty.is_set():
            self.media_host.sync(None)
        self.flight_host.update()
        self.gameplay.poll(t)
        stream = self.message.get("stream", {})
        if t - self.last_events >= (0.22 if stream.get("state") == "open" else 0.8):
            self.last_events = t
            self.retry_receipts(t)
            watch = self.message.get("id", "")
            self.request(
                "panel_events",
                dict(
                    **self.pets.fields(),
                    pending_receipts=list(self.receipts),
                    media_mixer=self.media_host.player.isVisible() or
                        (self.window.isExposed() and self.window.property("page") == "media"),
                    watch_id=watch,
                    review_id=self.review_id,
                    revision=stream.get("revision", 0),
                    state=stream.get("state", ""),
                    resume=self.resume_stream and not self.prefs.dnd,
                ),
                callback=self.events, key="events", trusted=True,
            )
        if self.window.isVisible() and t - self.last_recent >= 6:
            self.last_recent = t
            self.request(
                "history", callback=self.update_recent, key="recent", trusted=True
            )
        if (
            self.monitoring
            and self.window.isVisible()
            and not (self.window.visibility() == QQuickWindow.Visibility.Minimized)
            and self.system_on()
            and t - self.last_metrics >= 2
        ):
            self.last_metrics = t
            self.request("system_monitor", dict(period=self.period), self.update_metrics, key="metrics", trusted=True)
        # A durable policy edit can outlast a frame. Refresh on the next tick if busy.
        self.sync_grants(blocking=False)

    def system_on(self):
        return any(
            m["name"] == "system" and m["state"] == "running"
            for m in self.snapshot.get("modules", [])
        )

    @Slot()
    def confirm_return(self):
        self.report_return("visible")

    def report_return(self, state):
        from marvin.updates import transaction as tx
        self.return_state = state
        startup_trace.mark("panel.return", state=state, visible=self.window.isVisible(),
                           exposed=self.window.isExposed(), version=application_version())
        if tx.installed() and self.profile == tx.PROFILE:
            from marvin.updates.panel_receipt import publish
            publication = self.export_worker.submit(publish, tx.WORK / "panel-return.json", dict(
                pid=os.getpid(), version=application_version(), observed=time.time(), state=state))
            def published(done):
                error = "cancelled" if done.cancelled() else done.exception()
                startup_trace.mark("panel.receipt", state=state, saved=not error,
                                   error=type(error).__name__ if error else None,
                                   winerror=getattr(error, "winerror", None))
            publication.add_done_callback(published)

    @Property("QVariantMap", notify=changed)
    def connectionTiming(self):
        return self.connection_trace

    def display_connection(self, view):
        if not self.snapshot:
            self.last_status = 0
            return
        if view["connection_check"]["state"] != "checking":
            self.last_status = 0
        if any(self.snapshot.get(k) != v for k, v in view.items()):
            self.snapshot = {**self.snapshot, **view}
            self.changed.emit()
            self.record_connection()

    def record_connection(self):
        trace = self.snapshot.get("connection_timing", {})
        click = self.connection_click
        if click is None or "finished" not in trace or trace["runtime"] < click:
            return
        self.connection_click = None
        if self.snapshot.get("connection_check", {}).get("state") == "succeeded":
            self.connectionSaved.emit()
        # changed.emit() has synchronously updated QML bindings. Frame presentation
        # and time spent with a hidden window are not network measurements.
        self.connection_trace = {**trace, "click": click, "ui": clock_ms()}
        if self.prTestLabel:
            self.export_worker.submit(atomic_write, self.profile / "connection-timing.json",
                                      json.dumps(self.connection_trace).encode())
        self.changed.emit()

    def display(self, data):
        # Until the candidate runtime completes startup, IPC status is only the
        # coordinator's nonce. Keep the panel waiting for a full snapshot.
        if "nonce" in data and "modules" not in data:
            return
        update = data.get("updates", {})
        if update.get("phase") == "install" and self.snapshot.get("updates", {}).get("phase") != "install":
            startup_trace.mark("panel.handoff")
        if getattr(self, "return_after_update", False) and self.window and "modules" in data:
            playing = any(m.get("game_running") for m in data["modules"] if m.get("name") == "edgpt")
            blocked = self.prefs.dnd or playing or defer_update_panel()
            if self.window.isVisible() or not blocked:
                from .placement import present_without_focus
                if not self.window.isVisible():
                    self.window.frameSwapped.connect(self.confirm_return, Qt.ConnectionType.SingleShotConnection)
                else:
                    self.confirm_return()
                self.window.show()
                present_without_focus(self.window)
                self.return_after_update = not self.window.isVisible()
                self.window.setProperty("returnedFromUpdate", not self.return_after_update)
            elif self.return_state != "deferred":
                self.report_return("deferred")
        if update.get("enabled"):
            self.notify_update(update)
        for field in ("action_center", "pending_operation"):
            if data.get(field):
                data[field] = file_decision_view(data[field])
        data["modules"] = module_rows(data["modules"])
        recent_progress = self.snapshot.get("onboarding", {})
        if "onboarding" in data and data["onboarding"].get("revision", 0) < recent_progress.get("revision", 0):
            data["onboarding"] = recent_progress
        if data != self.snapshot:
            deferred = getattr(self, "deferred_dot_read", None) if self.snapshot.get("modules") is None else None
            self.deferred_dot_read = None
            self.snapshot = data
            self.changed.emit()
            if deferred and self.window.isVisible() and self.window.visibility() != QQuickWindow.Visibility.Minimized:
                self.dotAction("read", *deferred)
            if data.get("connection_timing"):
                self.record_connection()
            if self.tray:
                self.tray.setToolTip(
                    self.prefs.assistant.upper()
                    + " · "
                    + self.window.property("connectionLabel")
                )
        if not self.system_on() and self.metrics:
            self.update_metrics({})
        if self.problem.startswith("Нет связи с локальным runtime"):
            self.error("")

    def notify_update(self, update):
        target = update.get("target") or update.get("knownTarget")
        if self.tray and hasattr(self, "tray_updates"):
            self.tray_updates.setVisible(bool(update.get("enabled")))
            self.tray_updates.setText("Обновления Marvin" + (" · " + target if target else ""))
        shown = self.notification.property("offerVersion")
        if shown and (shown != target or update.get("phase") not in {"available", "checking"}):
            self.notification.hide()
        if (not update.get("enabled") or self.prefs.dnd or self.notification.isVisible()
                or update.get("phase") != "available" or not target
                or target in {update.get("notified"), getattr(self, "notified_version", "")}):
            return
        self.notice_display = self.foreground_display()
        self.place_overlay()
        self.notification.presentOffer(update["current"], target, update["channel"])
        self.position_popups()
        self.notified_version = target
        self.updateAction("notified", target)

    def open_tray_message(self):
        self.reveal()

    def update_metrics(self, data):
        self.metrics = data if self.system_on() else {}
        self.metricsChanged.emit()
        self.inspectionPulse.emit()

    @Slot(bool, int)
    def monitor(self, enabled, period):
        self.monitoring = enabled
        if period in {60, 300, 3600} and self.period != period:
            self.period = period
            self.last_metrics = 0

    def update_recent(self, page):
        rows = history_rows(page)["items"][:3]
        if self.recent != rows:
            self.recent = rows
            self.recentChanged.emit()

    def read_grants(self, *, blocking=False):
        lock = self.access.lock
        if not lock.acquire(blocking):
            return None
        try:
            return [
                dict(
                    name=g,
                    title=self.access.catalog.permissions[g].title,
                    enabled=bool(self.access.live[g].value),
                    available=self.access.enabled(self.access.catalog.owners[g]),
                    owner=self.access.catalog.owners[g],
                    scope="always"
                    if self.access.permanent[g].value
                    else "session"
                    if self.access.live[g].value
                    else "denied",
                )
                for g in self.access.live
            ]
        finally:
            lock.release()

    def sync_grants(self, *, blocking=False):
        flags = self.read_grants(blocking=blocking)
        # Qt signals are synchronous. Never hold shared authority while updating bindings.
        if flags is not None and self.flags != flags:
            self.flags = flags
            self.accessChanged.emit()
            self.check_pending_consent()

    def access_work(self, key, work, finished):
        if self.closed or key in self.access_pending:
            return
        self.access_pending.add(key)
        future = self.access_worker.submit(work)
        future.add_done_callback(lambda done: self.accessDone.emit(key, done, finished))

    @Slot(str, object, object)
    def access_finished(self, key, future, finished):
        self.access_pending.discard(key)
        if not self.closed:
            finished(future.exception())
            self.sync_grants()
            self.check_pending_consent()
            self.last_events = self.last_recent = 0

    @Slot(str, bool)
    def grant(self, name, value):
        if name not in self.access.live or self.closed or self.access.stopping.value or self.access.panel_closing.value:
            return
        # Session-only toggle has no I/O. Use the fast path only if uncontended
        # and no previous edit for this grant could still be applied.
        if not self.access_pending and self.access.lock.acquire(False):
            try:
                self.access.set_grant(name, value)
            finally:
                self.access.lock.release()
            self.sync_grants()
            self.last_events = self.last_recent = 0
            return
        self.edit_grant(name, value, lambda: self.access.set_grant(name, value))

    @Slot(str, str)
    def grantPolicy(self, name, scope):
        if name not in self.access.live or scope not in {"session", "always", "denied"}:
            self.error("Неизвестное правило доступа.")
            return
        self.edit_grant(name, scope != "denied", lambda: self.access.set_policy(name, scope))

    def edit_grant(self, name, enabling, work):
        if self.closed or self.access.stopping.value or self.access.panel_closing.value:
            return
        deny = self.access.revoking[name]
        if enabling and (deny.value or name in self.access_pending):
            self.error("Дождитесь сохранения текущего правила доступа.")
            return
        if not enabling:
            deny.value = True
            self.check_pending_consent()

        def finished(error):
            if not enabling and (not error or isinstance(error, (OSError, ValueError))):
                # LocalAccess disarms in memory before persisting a denial.
                deny.value = False
            if error:
                self.error("Не удалось сохранить правило доступа. Проверьте доступ к профилю и повторите действие.")
            if name in {"dot_events", "dot_proactive"}:
                self.request("dot_panel", {"action": "permission_changed", "key": name},
                             key="dot-policy-" + uuid4().hex, trusted=True)
            self.accessChanged.emit()

        self.access_work(name if enabling else "deny-" + name, work, finished)

    @Slot()
    def stopAccess(self):
        if self.closed or "stop" in self.access_pending:
            return
        # The shared deny bit takes effect even while a live peer holds the lock.
        self.access.stopping.value = True
        self.current_plan = None
        if self.capture_request:
            self.resolveCapture(False)
        self.set_dialog({})

        def stopped(error):
            if error:
                self.error("Доступ остановлен в этом сеансе. Не удалось записать отзыв в профиль.")
            else:
                self.info.emit("Удалённый доступ отключён")
            if not error or isinstance(error, (OSError, ValueError)):
                self.access.stopping.value = False
            self.request("disconnect", key="disconnect")

        self.access_work("stop", self.access.revoke_policy, stopped)

    def start_action(self, key):
        if self.busy:
            return False
        self.busy = key
        self.busyChanged.emit()
        self.clearError()
        return True

    @Slot(str, bool)
    def module(self, name, running):
        if self.start_action("module"):
            self.module_transition = {
                name: "Включается…" if running else "Отключается…"
            }
            self.busyChanged.emit()
            self.request("module", dict(name=name, running=running, wait=False), key="module", trusted=True)

    @Slot(str, bool)
    def pauseModule(self, name, running):
        if self.start_action("module"):
            self.request("module_pause", dict(name=name, running=running, wait=False), key="module", trusted=True)

    @Slot("QVariantMap", str)
    @Slot("QVariantMap", str, str)
    def connectTunnel(self, fields, secret, previous_id=None):
        click = clock_ms()
        # A JS object in QVariantMap carries Number as double even for 9090.
        # Convert only the UI representation. Keep the runtime IPC schema strict.
        fields = dict(fields)
        route = fields.get("route")
        port = route.get("port") if isinstance(route, dict) else None
        if (
            isinstance(port, str)
            and port.isascii()
            and port.isdecimal()
            and len(port) <= 5
        ):
            route["port"] = int(port)
        elif isinstance(port, float) and port.is_integer() and 1 <= port <= 65535:
            route["port"] = int(port)
        try:
            settings = Settings.model_validate(fields)
        except ValidationError as exc:
            labels = {
                "tunnel_id": "Tunnel ID",
                "client_path": "Путь к клиенту",
                "route.port": "Порт прокси",
                "route.host": "Адрес прокси",
                "route.mode": "Маршрут",
            }
            reasons = {
                "tunnel_id": "ожидается идентификатор вида tunnel_…",
                "client_path": "нужна строка от 1 до 1024 символов",
                "route.port": "введите целое число от 1 до 65535",
                "route.host": "введите IP-адрес или имя узла без схемы и пути",
                "route.mode": "выберите прямое подключение, HTTP или SOCKS5",
            }
            fields_in_error = [
                ".".join(map(str, e["loc"])) for e in exc.errors(include_input=False)
            ]
            self.error(
                "\n".join(
                    f"{labels.get(k, 'Параметры подключения')} — {reasons.get(k, 'неподдерживаемое поле или значение')}."
                    for k in fields_in_error
                )
            )
            return
        if not settings.tunnel_id:
            self.error(
                "Tunnel ID — в сохранённом профиле нет идентификатора. Введите Tunnel ID."
            )
            return
        if self.access.stopping.value or self.access.panel_closing.value:
            self.error("Дождитесь отключения доступа.")
            return
        if self.start_action("connect"):
            if previous_id is None and settings.model_dump() == self.snapshot.get("settings"):
                previous_id = settings.tunnel_id
            if previous_id is None:
                self.access.stopping.value = True

            def connect():
                if previous_id is not None:
                    sealed = base64.b64encode(protect_key(secret)).decode() if secret else ""
                    return ipc.request(self.profile, "check_connection", settings=settings.model_dump(),
                                       previous_id=previous_id, sealed_key=sealed, panel_token=self.token)
                remember_key(self.profile, settings.tunnel_id, secret)
                return ipc.request(
                    self.profile, "configure", settings=settings.model_dump()
                )

            def accepted(result):
                # A status request already in flight can still describe the old child.
                if self.pending.get("status") == self.display:
                    self.pending["status"] = None
                if previous_id is not None:
                    self.connection_click = click
                    self.connection_trace = {}
                    tunnel = {**self.snapshot.get("tunnel", {}), "channel": "connecting",
                              "phase": "connecting", "stage": "Проверяем подключение…",
                              "error": None, "retry_seconds": None}
                    tunnel.update(client_version=None, pid=None, process="stopped", proxy="unknown",
                                  control_plane="unknown", client_readiness="unknown", last_transport_poll=None)
                    check = {**result, "route": settings.route.model_dump()}
                    self.snapshot = {**self.snapshot, "connection_check": check, "tunnel": tunnel}
                    self.changed.emit()
                    self.connectionChecking.emit()
                else:
                    self.connectionSaved.emit()

            if previous_id is None:
                def cleared(error):
                    if "stop" not in self.access_pending:
                        self.access.stopping.value = False
                    if error or "stop" in self.access_pending:
                        self.busy = ""
                        self.busyChanged.emit()
                        self.error("Не удалось переключить подключение.")
                    else:
                        self.schedule("connect", connect, accepted)
                self.access_work("configure", lambda: self.access.configure(set()), cleared)
            else:
                self.schedule("connect", connect, accepted)

    @Slot(str, str)
    def setupStep(self, step, action):
        if self.start_action("onboarding"):
            def received(value):
                self.last_status = 0
                self.snapshot = {**self.snapshot, "onboarding": value}
                self.changed.emit()
                self.setupMoved.emit(value)
            self.request("onboarding", dict(step=step, action=action), received, trusted=True)

    @Slot()
    def browseClient(self):
        path, _ = QFileDialog.getOpenFileName(
            None, "Выберите официальный tunnel-client"
        )
        if path:
            self.selectedFile.emit(path)

    @Slot(str, str, int)
    def testRoute(self, mode, host, port):
        try:
            route = Route(mode=mode, host=host, port=port)
        except ValueError:
            self.error("Проверьте адрес и порт прокси.")
            return

        def check():
            if route.mode == "direct":
                status = ipc.request(self.profile, "status")
                return "Локальный MCP: " + status["mcp"] + ". Маршрут без прокси."
            with socket.create_connection((route.host, route.port), timeout=2):
                return "TCP-порт прокси доступен. Авторизацию проверяет tunnel-client при подключении."

        self.schedule("test-route", check, self.info.emit)

    @Slot(str, "QVariantMap", result=str)
    def inspectPage(self, command, fields):
        if command not in {"file_analysis", "system_sensor_component", "system_monitor", "system_monitor_setting", "system_inspection", "game_projection", "local_file_action"}:
            raise ValueError("invalid_argument")
        ticket = "inspect-" + uuid4().hex
        if command in {"file_analysis", "system_inspection", "local_file_action"}:
            fields = dict(fields, key=ticket[8:])
        if command == "file_analysis":
            # QML's double revision crosses QVariantMap as float. Convert only
            # exactly representable nonnegative integers at this local bridge;
            # the strict IPC and MCP contracts continue to reject other values.
            for name in ("revision", "offset"):
                value = fields.get(name)
                if type(value) is float and 0 <= value <= 2**53 - 1 and value.is_integer():
                    fields[name] = int(value)
        def display(value):
            if value.get("operation"):
                self.reviewPlan(value["operation"])
            if command == "local_file_action" and "data" in value:
                import base64
                value = dict(value, preview=base64.b64decode(value["data"]).decode("utf-8", "replace"))
                del value["data"]
            self.inspectionReady.emit(ticket, file_decision_view(value))
        self.request(command, fields, display, key=ticket, trusted=True)
        return ticket

    @Slot(str, str, int, str, result=str)
    @Slot(str, str, int, str, str, result=str)
    def systemTargets(self, kind, query, offset, snapshot, order=""):
        key = "system-targets-" + uuid4().hex
        fields = dict(kind=kind, query=query, offset=offset, snapshot=snapshot or None, live=bool(order), order=order or "name")
        self.request("system_control_targets", fields,
                     lambda page: self.systemTargetsReady.emit(key, page), key=key, trusted=True)
        return key

    @Slot(str, str)
    def systemPlan(self, target, method):
        if "system-plan" not in self.pending:
            self.request("system_lifecycle_plan", dict(target_id=target, method=method, key=uuid4().hex),
                         lambda result: self.reviewPlan(result["id"]), key="system-plan", trusted=True)

    @Slot(int)
    def cleanupPage(self, offset):
        plan=self.dialog.get("plan",{})
        digest=self.dialog.get("digest")
        if not digest or plan.get("action")!="file_changes":
            return
        def display(page):
            if self.dialog.get("digest")==digest:
                self.set_dialog(dict(self.dialog, cleanup_targets=page, cleanup_offset=offset))
        self.request("cleanup_targets",{"id":plan["operation_id"],"digest":digest,"offset":offset},
                     display,key="cleanup-page",trusted=True)

    @Slot()
    def chooseFiles(self):
        path = QFileDialog.getExistingDirectory(None, "Папка или диск для файловых операций")
        if path:
            self.request("file_folder", {"path": path}, lambda r: self.info.emit("Область файлов: " + r["folder"]),
                         key="files-folder", trusted=True)

    @Slot(str)
    def revokeFileScope(self, identifier):
        self.request("file_scope_revoke", {"id":identifier}, key="revoke-file-scope",trusted=True)

    @Slot()
    def allowFixedDisks(self):
        def confirm(result):
            paths = result["paths"]
            if paths and QMessageBox.question(None, "Доступ к локальным дискам",
                    "Разрешить работу в следующих областях?\n" + "\n".join(paths)
                    + "\nРазрешения на содержимое и изменения проверяются отдельно.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.request("file_fixed_confirm",{"paths":paths},key="confirm-fixed",trusted=True)
        self.request("file_fixed_list",{},confirm,key="list-fixed",trusted=True)

    @Slot()
    def revokeFiles(self):
        self.request("file_folder", {"path": ""}, lambda _: self.info.emit("Область файлов отозвана"),
                     key="files-folder", trusted=True)

    @Slot()
    def chooseJournal(self):
        path = QFileDialog.getExistingDirectory(None, "Папка журналов Elite Dangerous")
        if path:
            self.request(
                "journal_folder",
                {"path": path},
                key="journal-" + uuid4().hex,
                trusted=True,
            )

    @Slot(str, int)
    def keepDays(self, category, days):
        self.request(
            "retention",
            {"category": category, "days": days},
            key="retention-" + uuid4().hex,
            trusted=True,
        )

    @Slot()
    def retryHelper(self):
        if self.start_action("component_retry"):
            self.request("component_retry", trusted=True)

    codexCheckReady = Signal("QVariantMap")
    codexPageReady = Signal("QVariantMap")
    codexTaskReady = Signal("QVariantMap")

    @Slot(str, str)
    def setupCodex(self, action, value):
        if action == "browse":
            value = QFileDialog.getExistingDirectory(None, "Выберите рабочий каталог")
            if not value:
                return
            action = "select"
        if action == "file":
            value, _ = QFileDialog.getOpenFileName(None, "Выберите фрагмент для предпросмотра", value)
            if not value:
                return
            action = "preview"
        if not self.start_action("codex_setup"):
            return
        def received(data):
            if data.get("url"):
                self.link(data["url"])
            if data.get("task_id"):
                self.codexSetupTask.emit(data["task_id"])
        self.request("codex_setup", dict(action=action, path=value if action in {"select", "remove", "preview"} else "",
                                        key=value if action in {"send", "repeat_test"} else uuid4().hex), received, trusted=True)

    codexSetupTask = Signal(str)

    @Slot(int, int)
    def codexPage(self, before, model_offset):
        self.request("codex_page", {"before": before, "model_offset": model_offset}, lambda value: self.codexPageReady.emit(
            dict(value, before=before)), key=f"codex-page-{before}-{model_offset}", trusted=True)

    @Slot()
    def refreshCodex(self):
        self.request("codex_refresh", callback=self.codexCheckReady.emit, trusted=True)

    @Slot(str, str, int)
    def saveCodexRoute(self, mode, host, port):
        self.request("codex_route", {"route": {"mode": mode, "host": host, "port": port}}, trusted=True)

    @Slot(str, str)
    def chooseCodex(self, model, effort):
        self.request("codex_selection", dict(model=model, effort=effort), trusted=True)

    @Slot(str)
    def codexTask(self, task):
        self.request("codex_task", dict(id=task), self.codexTaskReady.emit, trusted=True)

    @Slot(str)
    def startJob(self, kind):
        if self.start_action("job"):
            self.request("job_start", dict(kind=kind, key=uuid4().hex), key="job")

    @Slot(str)
    def cancelJob(self, job):
        if self.start_action("job"):
            self.request("job_cancel", {"id": job}, key="job")

    @Slot(str)
    def jobDetails(self, job):
        self.request(
            "job_get",
            {"id": job},
            lambda r: self.set_dialog(
                dict(r, view="job", kind="job", jobKind=r["kind"])
            ),
        )

    @Slot(str)
    def reviewPlan(self, oid):
        self.review_id = oid
        self.last_events = 0

    @Slot()
    def openInitiativeMessage(self):
        message = self.message.copy()
        self.closeAnswer("dismissed")
        self.reveal()
        if message.get("discovery_id"):
            self.openDiscovery(message["discovery_id"])
        elif message.get("operation_id"):
            self.operationDetails(message["operation_id"])
        elif message.get("id"):
            self.messageDetails(message["id"])

    @Slot(str)
    def openDiscovery(self, did):
        self.reveal()
        self.window.setProperty("initiativeSection", 0)
        self.window.setProperty("initiativePendingOnly", False)
        self.window.setProperty("dotTab",4)
        self.window.go("modules","dot",0)
        self.dotAction("discovery_details",did,{})

    @Slot(str, str)
    def discoveryDecision(self, action, did):
        if action not in {"send","defer","delete"}:
            return
        if self.message.get("discovery_id") == did:
            self.closeAnswer("dismissed")
        if action == "send":
            self.reveal()
            self.window.setProperty("initiativeSection", 0)
            self.window.setProperty("initiativePendingOnly", False)
            self.window.setProperty("dotTab",4)
            self.window.go("modules","dot",0)
        self.dotAction("discovery_"+action,did,{})

    @Slot(str)
    def operationDetails(self, oid):
        self.request("operation_get", {"id": oid}, self.show_result, trusted=True)

    @Slot(str)
    def rollback(self, oid):
        if self.start_action("rollback"):
            self.request(
                "operation_rollback",
                {"id": oid},
                lambda _: self.set_dialog({}),
                key="rollback",
                trusted=True,
            )

    @Slot(str, int, int)
    def extendCommandSession(self, oid, revision, minutes):
        if oid == self.command_session.get("id") and revision == self.command_session.get("revision"):
            self.request("command_session_extend", dict(id=oid, revision=revision, minutes=minutes),
                         key="command-extend", trusted=True)
            self.last_events = 0

    @Slot()
    def stopCommandSession(self):
        if self.command_session:
            self.request("command_session_stop", {"id": self.command_session["id"]},
                         key="command-stop", trusted=True)
            self.last_events = 0

    def events(self, data):
        self.pets.accept(data)
        if "media_revision" in data:
            self.media_host.sync(data["media_revision"])
        files = data.get("server_files", {})
        if self.server_files != files:
            incoming = files.get("incoming")
            if (incoming and incoming != self.server_files.get("incoming")
                    and self.tray and not self.prefs.dnd and not self.window.isActive()):
                self.tray.showMessage("Принять файл от " + incoming["label"] + "?", incoming["name"])
            self.server_files = files
            self.serverFilesChanged.emit()
        session = data.get("command_session", {})
        if self.command_session != session:
            self.command_session = session
            self.commandSessionChanged.emit()
        proposals = data.get("dot_proposals", {})
        if proposals != self.dot_proposals:
            added = any(self.dot_proposals.get(name) != until for name, until in proposals.items())
            self.dot_proposals = proposals
            self.dotAction("read", self.window.property("selectedBriefing") or "", {})
            if added and self.tray and not self.prefs.dnd and (
                not self.window.isVisible() or self.window.windowState() & Qt.WindowMinimized or not self.window.isActive()
            ):
                self.tray.showMessage("Marvin · Dot", "Откройте Marvin, чтобы проверить получателя событий Dot.")
        if "desktop" in data and self.desktop_info != data["desktop"]:
            self.desktop_info = data["desktop"]
            self.desktopChanged.emit()
        receipt = data.get("briefing_ready")
        if receipt and not self.prefs.dnd:
            if self.last_briefing_notice != receipt["id"]:
                self.last_briefing_notice = receipt["id"]
                self.pets.notice("briefing", receipt["id"])
                reading = (self.window.isVisible() and not self.window.windowState() & Qt.WindowMinimized
                           and self.window.property("page") == "briefing" and not self.window.property("selectedBriefing"))
                if not reading:
                    self.info.emit("Dot · Брифинг готов. Его можно открыть с обзора системы.")
            self.request("dot_panel", {"action":"briefing_noticed","key":receipt["id"]},
                         key="briefing-noticed", trusted=True)
        if self.follow_id and self.dialog.get("kind") == "result":
            oid = self.follow_id

            def refresh(result):
                if self.follow_id == oid and self.dialog.get("kind") == "result":
                    self.show_result(result)

            self.request(
                "operation_get",
                {"id": oid},
                refresh,
                key="follow-operation",
                trusted=True,
            )
        self.current_plan = op = data["pending"]
        if self.dialog.get("kind") == "plan" and (
            not op or self.dialog["digest"] != op["digest"]
        ):
            previous = self.dialog["plan"]
            self.set_dialog({})
            if not op and previous.get("game") == "x4" and previous.get("action") == "gaming_action":
                self.operationDetails(previous["operation_id"])
        if op and op["digest"] != self.submitted and not self.capture_request:
            try:
                self.try_require("operations")
            except ValueError:
                return
            if (
                self.dialog.get("digest") != op["digest"]
                or self.dialog.get("kind") != "plan"
            ):
                self.set_dialog(dict(op, kind="plan"))
                if self.dialog.get("digest") == op["digest"]:
                    self.pets.notice("confirm", (op["plan"]["operation_id"], op["digest"]))
        msg = data["message"]
        view = data.get("initiative_view") or {}
        if view and msg and view["id"] == msg["id"]:
            msg["initiative_view"] = view
        elif view and view["id"] == self.message.get("id") and view != self.message.get("initiative_view"):
            self.message = dict(self.message, initiative_view=view)
            self.messageChanged.emit()
        resumed = data.get("resumed", False)
        if resumed:
            self.resume_stream = False
        if msg and msg.get("stream") and msg["id"] == self.message.get("id"):
            self.answerWillUpdate.emit(msg["id"])
            self.message = msg
            self.messageChanged.emit()
            self.place_overlay()
            return
        if (
            msg
            and (
                msg["delivery"] == "queued"
                or resumed
                and msg.get("stream")
                and msg["delivery"] == "displayed"
            )
            and not self.message
            and (not msg.get("expires_at") or msg["expires_at"] > time.time())
            and (not self.prefs.dnd or msg.get("origin") == "local_rule")
            and msg["id"] != self.acked
            and msg["id"] not in self.receipts
            and len(self.receipts) < ipc.MAX_PENDING_RECEIPTS
        ):
            self.show_message(msg)
            if not resumed and not self.prefs.dnd:
                self.pets.notice("result", msg["id"])

    @property
    def consent(self):
        if self._consent is None:
            loader = self.window.findChild(QObject, "decisionLoader")
            loader.setProperty("active", True)
            window = loader.property("item")
            if not isinstance(window, QQuickWindow):
                loader.setProperty("active", False)
                self.error("Не удалось открыть окно локального решения.")
                raise ValueError("source_unavailable")
            window.setIcon(self.window.icon())
            window.screenChanged.connect(self.request_dialog_fit)
            window.afterAnimating.connect(self.before_consent_frame)
            window.frameSwapped.connect(self.after_consent_frame, Qt.ConnectionType.QueuedConnection)
            self._consent = window
        return self._consent

    def consent_id(self):
        return (
            self.dialog.get("digest", "")
            if self.dialog.get("kind") == "plan"
            else self.dialog.get("requestId", "")
        )

    @Slot()
    def before_consent_frame(self):
        self.paint_candidate = self.consent_id()

    @Slot()
    def after_consent_frame(self):
        key = self.consent_id()
        if (
            key
            and self.paint_candidate == key
            and key != self.presented
            and self.consent.isExposed()
        ):
            self.presented = key
            self.consentPainted.emit()

    def set_dialog(self, data):
        if data.get("plan", {}).get("action") == "file_changes":
            # Core retains the typed, hashed plan used by decide().
            data = file_decision_view(data)
        if self.consent_id() and data and data.get("kind") not in {"plan", "capture"}:
            return
        if data:
            try:
                window = self.consent
                # Loading a first decision can take time. Its original permit
                # and deadline must still be valid before its data is published.
                if self.capture_request:
                    self.check_consent(self.capture_request)
            except ValueError as exc:
                if self.capture_request:
                    req, self.capture_request = self.capture_request, None
                    self.reply_capture(req, error=str(exc))
                    self.clear_capture_view(req)
                return
        else:
            window = self._consent
        fresh = data.get("kind") in {"plan", "capture"} and data != self.dialog
        if fresh or not data:
            self.presented = self.paint_candidate = ""
            self.consentPainted.emit()
        self.dialog = data
        self.dialogChanged.emit()
        if data and (fresh or not window.isVisible()):
            window.show()
            window.raise_()
            window.requestActivate()
            window.alert(0)
        elif not data and window is not None:
            window.hide()

    @Slot(str, str, int)
    def startCommandSession(self, oid, digest, minutes):
        self.decide(oid, digest, True, start_session=True, minutes=minutes)

    @Slot(str, str, bool)
    def decide(self, oid, digest, allow, *, start_session=False, minutes=10):
        op = self.current_plan
        if (
            not op
            or self.dialog.get("kind") != "plan"
            or digest != op["digest"]
            or oid != op["plan"]["operation_id"]
            or self.submitted == digest
            or (allow and self.presented != digest)
        ):
            return
        self.review_id = None
        self.submitted = digest
        self.set_dialog({})
        self.request(
            "operation_decide",
            dict(id=oid, digest=digest, allow=allow, start_session=start_session, minutes=minutes),
            lambda _: self.operationDetails(oid),
            key="decision",
            trusted=True,
        )

    def show_result(self, data):
        if self.dialog.get("kind") in {"plan", "capture"}:
            return
        self.follow_id = (
            data["plan"]["operation_id"]
            if data["state"] in {"approved", "running"}
            else None
        )
        self.set_dialog(dict(data, kind="result"))
        if not self.follow_id:
            self.pets.notice("result", data["plan"]["operation_id"])

    @Slot()
    def closeDialog(self):
        if self.dialog.get("kind") == "plan":
            self.decide(
                self.dialog["plan"]["operation_id"], self.dialog["digest"], False
            )
        elif self.capture_request:
            self.resolveCapture(False)
        else:
            self.follow_id = None
            self.set_dialog({})

    def reply_capture(self, req, **fields):
        reply = PanelReply(version=1, id=req.id, **fields)
        self.channel.send_bytes(reply.model_dump_json().encode())

    def try_require(self, grant, epoch=None):
        if not self.access.lock.acquire(False):
            raise ValueError("permission_denied")
        try:
            self.access.require(grant, epoch)
        finally:
            self.access.lock.release()

    def check_consent(self, req):
        if not self.access.lock.acquire(False):
            raise ValueError("permission_denied")
        try:
            self.check_locked(req)
        finally:
            self.access.lock.release()

    def check_locked(self, req):
        if self.access.capture_blocked.value and req.grant in {"image", "desktop_capture", "dot_image"}:
            raise ValueError("permission_denied")
        self.access.require(req.grant, req.epoch)
        if (req.payload or {}).get("recipient") == "codex":
            self.access.require("codex", req.epoch)
        if req.grant == "edgpt_engineering_plan_write":
            self.access.require("edgpt_game", req.epoch)
        if req.grant == "dot_image":
            self.access.require_module("desktop", req.epoch)
        if req.deadline <= time.monotonic():
            raise ValueError("timeout")

    def check_pending_consent(self):
        req = self.capture_request
        if req:
            if self.access.blocked(req.grant) or req.deadline <= time.monotonic():
                self.resolveCapture(False)
            elif self.access.lock.acquire(False):
                try:
                    self.check_locked(req)
                except ValueError:
                    revoke = True
                else:
                    revoke = False
                finally:
                    self.access.lock.release()
                if revoke:
                    self.resolveCapture(False)

    def dispatch_capture(self):
        try:
            if not self.channel.poll():
                return
            req = PanelRequest.model_validate_json(self.channel.recv_bytes(16384))
            try:
                self.check_consent(req)
                if self.consent_id() or self.capture_request:
                    raise ValueError("busy")
                if req.grant == "edgpt_knowledge":
                    details = dict(archive=req.payload)
                elif req.grant == "edgpt_engineering_plan_write":
                    details = dict(engineering=req.payload)
                elif req.grant == "system_file_read":
                    details = req.payload or {}
                    if not details.get("file") or not details.get("byte_range"):
                        raise ValueError("invalid_argument")
                elif req.grant not in {"dot_image", "image", "desktop_capture"} or not self.access.enabled("desktop"):
                    raise ValueError("timeout")
                elif req.grant == "desktop_capture":
                    from marvin.desktop.windows import protect_consent

                    self.fixture.setProperty("code", secrets.token_hex(4).upper())
                    details = req.payload or {}
                    if self.desktop_filter and self.desktop_filter != details.get("source_id"):
                        raise ValueError("permission_denied")
                    if not protect_consent(int(self.consent.winId())):
                        raise ValueError("unsupported")
                    # Private runtime-to-panel payload, never an MCP argument.
                    if details.get("session_approved") is True:
                        self.check_consent(req)
                        self.reply_capture(req)
                        return
                else:
                    self.fixture.setProperty("desktopMode", False)
                    recipient = (req.payload or {}).get("recipient")
                    code = secrets.token_hex(3 if recipient == "codex" else 6).upper()
                    self.fixture.setProperty("code", code)
                    if req.grant == "dot_image":
                        pixels = render_challenge(code, self.prefs.assistant)
                        self.challenge = (req.id, now(), pixels)
                        self.fixture.setProperty(
                            "challengeImage", "data:image/png;base64," + pixels
                        )
                    self.fixture.show()
                    details = dict(recipient=recipient, dot=req.grant == "dot_image")
                self.capture_request = req
                self.set_dialog(dict(kind="capture", requestId=req.id, **details))
            except ValueError as exc:
                self.reply_capture(req, error=str(exc))
        except (OSError, ValueError, EOFError):
            self.app.quit()

    @Slot(bool)
    def resolveCapture(self, allow):
        req, self.capture_request = self.capture_request, None
        if not req:
            return
        try:
            self.check_consent(req)
            if not allow or self.presented != req.id:
                raise ValueError("permission_denied")
            if req.grant in {"edgpt_knowledge", "edgpt_engineering_plan_write", "system_file_read"}:
                self.reply_capture(req)
                return
            if req.grant == "desktop_capture":
                if self.desktop_filter and self.desktop_filter != req.payload["source_id"]:
                    raise ValueError("permission_denied")
                self.set_dialog({})
                self.desktop_info = dict(self.desktop_info, phase="capturing")
                self.desktopChanged.emit()
                self.reply_capture(req)
                return
            if not self.fixture.isExposed():
                raise ValueError("source_unavailable")
            if req.grant == "dot_image":
                if (
                    not self.challenge
                    or self.challenge[0] != req.id
                    or not self.fixture.property("challengeReady")
                ):
                    raise ValueError("source_unavailable")
                _, captured, pixels = self.challenge
                width, height, ratio, source = (
                    480,
                    260,
                    1.0,
                    "marvin_dot_synthetic_probe",
                )
            else:
                bitmap = self.fixture.grabWindow().scaledToWidth(
                    480, Qt.TransformationMode.SmoothTransformation
                )
                raw = QByteArray()
                buf = QBuffer(raw)
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                if (
                    bitmap.isNull()
                    or not bitmap.save(buf, "PNG")
                    or raw.size() > MAX_PNG
                ):
                    raise ValueError("source_unavailable")
                pixels = base64.b64encode(bytes(raw)).decode()
                width, height, ratio, source = (
                    bitmap.width(),
                    bitmap.height(),
                    self.fixture.devicePixelRatio(),
                    "marvin_probe_window",
                )
                captured = now()
            self.check_consent(req)
            self.reply_capture(
                req,
                png=pixels,
                metadata=dict(
                    window_id=self.fixture_id,
                    **({"probe_code": self.fixture.property("code")} if
                       (req.payload or {}).get("recipient") == "codex" else {}),
                    snapshot_id=req.id,
                    captured_at=captured,
                    width=width,
                    height=height,
                    device_pixel_ratio=ratio,
                    source=source,
                ),
            )
        except ValueError as exc:
            self.reply_capture(req, error=str(exc))
        finally:
            self.clear_capture_view(req)

    def clear_capture_view(self, req):
        if req.grant in {"image", "dot_image"}:
            self.fixture.hide()
            self.fixture.setProperty("challengeImage", "")
            self.challenge = None
        self.set_dialog({})

    @Slot(str, bool, str, str)
    def readNotebook(self, request_id, archived, text, cursor):
        self.request("edgpt_notebook", dict(archived=archived, text=text[:256], cursor=cursor or None),
                     lambda page: self.notebookPage.emit(request_id,page),
                     key="notebook-"+request_id,trusted=True)

    @Slot(int, str)
    def tasks(self, before, category):
        fields = dict(before=before, category=category)
        self.request(
            "task_list",
            fields,
            lambda page: self.taskPage.emit(dict(page, **fields)),
            key=f"tasks-{before}-{category}",
            trusted=True,
        )

    @Slot("QVariantMap")
    def history(self, filters):
        self.history_filter = dict(filters)
        requested = dict(filters)

        def show(data):
            if requested == self.history_filter:
                self.historyReady.emit(history_rows(data))
            else:
                self.history(self.history_filter)

        self.request("history", requested, show, key="history-page", trusted=True)

    @Slot(str)
    def messageDetails(self, mid):
        self.request(
            "message_get",
            {"id": mid},
            lambda r: self.set_dialog(dict(r, kind="message")),
            trusted=True,
        )

    @Slot(str)
    def exportDiagnostics(self, path):
        dest = QUrl(path).toLocalFile()
        if not dest:
            return
        data = self.snapshot
        tunnel = data.get("tunnel", {})
        report = {
            "version": 1,
            "observed": now(),
            "sqlite": data.get("sqlite"),
            "mcp": data.get("mcp"),
            "route": data.get("settings", {}).get("route", {}).get("mode"),
            "connection_timing": self.connection_trace,
            "tunnel": {
                k: tunnel.get(k)
                for k in (
                    "proxy",
                    "process",
                    "client_version",
                    "control_plane",
                    "mcp_probe",
                    "client_readiness",
                    "channel",
                    "channel_source",
                    "last_remote_call",
                    "last_remote_request",
                    "last_remote_outcome",
                    "control_http_status",
                )
            },
            "modules": [
                {k: m.get(k) for k in ("name", "state", "version", "error")}
                for m in data.get("modules", [])
            ],
        }
        self.schedule(
            "report",
            lambda: atomic_write(
                Path(dest), json.dumps(dict(report, responsiveness=ui_trace.export(self.profile)),
                                       ensure_ascii=False, indent=2).encode()
            ),
            lambda _: self.info.emit("Отчёт сохранён"),
        )

    @Slot(str)
    def exportHistory(self, path):
        dest = QUrl(path).toLocalFile()
        if not dest:
            return

        def export():
            target = Path(dest)
            cursor, first = 0, True
            fd, temporary = tempfile.mkstemp(
                dir=target.parent, prefix="." + target.name
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    file.write("[")
                    while not self.closed:
                        page = history_rows(
                            ipc.request(
                                self.profile,
                                "history",
                                before=cursor,
                                panel_token=self.token,
                            )
                        )
                        for row in page["items"]:
                            if row["kind"] == "message":
                                row["message"] = ipc.request(
                                    self.profile,
                                    "message_get",
                                    id=row["object_id"],
                                    panel_token=self.token,
                                )
                            if not first:
                                file.write(",")
                            json.dump(row, file, ensure_ascii=False, indent=2)
                            first = False
                        cursor = page["next"]
                        if not cursor:
                            break
                    if self.closed:
                        return
                    file.write("]\n")
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)

        self.schedule(
            "export", export, lambda _: self.info.emit("История экспортирована")
        )

    @Slot(str, int)
    def setNumber(self, key, value):
        if key in {
            "petSize",
            "width",
            "volume",
            "effectIntensity",
            "typingSpeed",
            "maxHeightPercent",
            "font",
            "offset",
            "duration",
            "opacity",
            "scale",
        }:
            self.preference(key, value)

    @Slot()
    def resetOverlay(self):
        defaults = Preferences().model_dump(
            include={
                "width",
                "maxHeightPercent",
                "heightMode",
                "widthMode",
                "font",
                "offset",
                "anchor",
                "duration",
                "typingSpeed",
                "typingEnabled",
                "opacity",
                "screen",
                "animations",
                "dnd",
            }
        )
        self.apply_preferences(
            Preferences.model_validate(self.prefs.model_dump() | defaults)
        )

    @Slot(str, "QVariant")
    def preference(self, key, value):
        if key == "gameplayHotkey":
            self.setFlightHotkey(value)
            return
        if key == "gameAssistantKey" and value == self.prefs.gameAssistantKey:
            self.game_assistant.install_shortcut(value)
            return
        try:
            changes = {key: value}
            if key == "gameplayCorner":
                changes = {"gameplayInherit": value == -1}
                if value != -1:
                    changes["gameplayAnchor"] = value
            updated = Preferences.model_validate(self.prefs.model_dump() | changes)
        except ValueError:
            self.error("Проверьте значение параметра оформления.")
            return
        self.apply_preferences(updated)

    gameplayView = Property("QVariantMap", lambda s: s.gameplay.dashboard, notify=gameplayChanged)
    gameplayDetailSection = Property(int, lambda s: s.gameplay_detail_section, notify=gameplayChanged)
    stations = Property(QObject, lambda s: s.station_panel, constant=True)
    flightView = Property("QVariantMap", lambda s: s.flight.view(), notify=flightChanged)
    flightUi = Property("QVariantMap", lambda s: s.flight.ui, notify=flightUiChanged)
    flightHotkeyActive = Property(str, lambda s: s.flight_host.active_hotkey if s.flight_host else "",
                                 notify=flightHotkeyActiveChanged)
    flightHotkeyError = Property(str, lambda s: s.flight_hotkey_capture_error or
                                (s.flight_host.hotkey_error if s.flight_host else ""),
                                notify=flightHotkeyErrorChanged)
    flightHotkeyCapturing = Property(bool, lambda s: s.flight_hotkey_capturing,
                                    notify=flightHotkeyCapturingChanged)

    def _flight_capture_error(self, message=""):
        if self.flight_hotkey_capture_error != message:
            self.flight_hotkey_capture_error = message
            self.flightHotkeyErrorChanged.emit()

    @Slot()
    @Slot(bool)
    def beginFlightHotkeyCapture(self, assistant=False):
        self.assistant_key_capture = assistant
        self._flight_capture_error()
        if not self.flight_hotkey_capturing:
            self.flight_hotkey_capturing = True
            self.window.installEventFilter(self)
            self.flightHotkeyCapturingChanged.emit()

    @Slot()
    def cancelFlightHotkeyCapture(self):
        if self.flight_hotkey_capturing:
            self.flight_hotkey_capturing = False
            self.assistant_key_capture = False
            self.window.removeEventFilter(self)
            self.flightHotkeyCapturingChanged.emit()

    def eventFilter(self, watched, event):
        # Only the focused local settings window is observed, during assignment.
        # Win32 VK retains the physical letter when Qt reports a Cyrillic key.
        if watched is self.window and self.flight_hotkey_capturing:
            if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyRelease):
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress:
                if not event.isAutoRepeat():
                    native, key = event.nativeVirtualKey(), event.key()
                    if 0x30 <= native <= 0x39 or 0x41 <= native <= 0x5A:
                        key = native
                    value = self.captureFlightHotkey(key, event.modifiers().value)
                    if value:
                        self.flightHotkeyCaptured.emit(value)
                event.accept()
                return True
        return super().eventFilter(watched, event)

    @Slot(int, int, result=str)
    def captureFlightHotkey(self, key, modifiers):
        if not self.flight_hotkey_capturing:
            return ""
        if key == Qt.Key.Key_Escape:
            self.cancelFlightHotkeyCapture()
            return ""
        if key in {Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift,
                   Qt.Key.Key_Meta, Qt.Key.Key_AltGr}:
            return ""
        try:
            chord = QKeySequence(key | modifiers).toString(QKeySequence.SequenceFormat.PortableText)
            value = normalize_hotkey(chord, allow_function=self.assistant_key_capture)
        except ValueError as exc:
            self._flight_capture_error(str(exc))
            return ""
        self.cancelFlightHotkeyCapture()
        self._flight_capture_error()
        return value

    @Slot(str)
    def captureRegisteredFlightHotkey(self, value):
        """WM_HOTKEY consumes the active chord before Qt can deliver KeyPress."""
        if self.flight_hotkey_capturing:
            self.cancelFlightHotkeyCapture()
            self._flight_capture_error()
            self.flightHotkeyCaptured.emit(value)

    def _try_flight_hotkey(self, value):
        self.cancelFlightHotkeyCapture()
        self._flight_capture_error()
        if self.flight_host is None:
            self._flight_capture_error("Игровое сочетание пока недоступно. Повторите назначение.")
            return False
        return self.flight_host.try_hotkey(value)

    @Slot(str, result=bool)
    def setFlightHotkey(self, candidate):
        try:
            value = normalize_hotkey(candidate)
        except (TypeError, ValueError) as exc:
            self._flight_capture_error(str(exc))
            return False
        if value == self.prefs.gameplayHotkey:
            return self._try_flight_hotkey(value)
        updated = Preferences.model_validate(self.prefs.model_dump() | {"gameplayHotkey": value})
        return self.apply_preferences(updated)

    @Slot()
    def openFlightCommand(self):
        self.flight_host.open()

    @Slot()
    def closeFlightCommand(self):
        self.flight_host.close_command()

    @Slot()
    def cancelFlightCommand(self):
        self.flight_host.close_command(keyboard=True)

    @Slot(str)
    def selectFlightSection(self, key):
        self.flight.select_section(key)
        self.flight_host.publish()

    @Slot(str, str)
    def selectScienceBody(self, address, body):
        terminal = self.terminal
        flight = self.flight.snapshot
        current = (flight.get("context"), flight.get("system_address")), flight.get("journal_key")
        row = None
        if terminal.loaded and terminal.version == current and terminal.address == address:
            row = next((b for b in terminal.rows if b["id"] == body), None)
        self.flight.select_body(address, body, row)
        self.flight_host.publish()

    @Slot(str)
    def selectFlightNode(self, key):
        self.flight.select_node(key)
        self.flight_host.publish()

    @Slot(float)
    def setFlightZoom(self, value):
        self.flight.zoom(value)
        self.flight_host.publish()

    @Slot(float)
    def setFlightRouteScroll(self, value):
        self.flight.scroll(value)
        self.flight_host.publish()

    @Slot(str)
    def openFlightSectionDetail(self, key):
        tab = {"navigation": 7, "missions": 3, "research": 7, "port": 7,
               "ship": 1, "combat": 7, "advice": 6}.get(key)
        if tab is None:
            return
        def handoff():
            self.gameplay_detail_section = 1 if key in {"research", "port", "combat"} else 0
            self.window.go("modules", "edgpt", tab)
            detail = self.window.findChild(QObject, "moduleDetail")
            if detail is not None:
                detail.setProperty("tab", tab)
            page = self.window.findChild(QObject, "gameplayPage")
            if page is not None:
                page.setProperty("section", self.gameplay_detail_section)
            self.reveal()

        self.flight_host.close_command(on_closed=handoff)

    @Slot(bool)
    def watchGameplay(self, active):
        self.gameplay.open = active
        self.gameplay.last = self.gameplay.last_dashboard = 0

    @Slot(str)
    def toggleGameplayCategory(self, name):
        categories = self.prefs.gameplayCategories
        self.preference("gameplayCategories", [c for c in categories if c != name]
                        if name in categories else [*categories, name])

    @Slot(int, int)
    def gameplayPage(self, missions, history):
        view = self.gameplay
        view.offsets[0] = max(0, view.offsets[0] + missions)
        if history > 0 and view.dashboard.get("more_history") and view.offsets[1] == view.dashboard.get("history_offset"):
            view.previous_history.append(view.offsets[1])
            view.offsets[1] = view.dashboard["next_history"]
        if history < 0 and view.previous_history:
            view.offsets[1] = view.previous_history.pop()
        view.last = view.last_dashboard = 0

    def apply_preferences(self, updated):
        old = self.prefs
        if old == updated:
            return True
        if old.gameplayHotkey != updated.gameplayHotkey and not self._try_flight_hotkey(updated.gameplayHotkey):
            return False
        if (old.gameAssistantKey != updated.gameAssistantKey
                and not self.game_assistant.install_shortcut(updated.gameAssistantKey)):
            return False
        self.prefs = updated
        if (updated.petPresentation != "pet" or not updated.animations
                or old.petCharacter != updated.petCharacter):
            self.pets.paused = None
        if updated.dnd or any(getattr(old, k) != getattr(updated, k)
                              for k in type(old).model_fields if k.startswith("gameplay") and k != "gameplayHotkey"):
            self.gameplay.clear()
        if old.assistant != updated.assistant:
            self.apply_identity()
        if old.hotkey != updated.hotkey:
            self.key_error = self.hotkey.install(updated.hotkey)
        if updated.dnd and not old.dnd and self.overlay.isVisible():
            self.closeAnswer("dismissed")
        if updated.dnd:
            self.notification.hide()
        if old.screen != updated.screen:
            self.active_display = self.foreground_display()
            self.notice_display = self.active_display
        self.preferencesChanged.emit()
        self.place_overlay()
        self.preference_timer.start()
        self.last_events = 0
        return True

    def persist_preferences(self, *, final=False):
        # Keep one pending snapshot, even if the filesystem stops responding.
        # At teardown no GUI callback will run to submit the final value.
        if not final and self.preference_write is not None and not self.preference_write.done():
            self.preference_dirty = True
            return
        self.preference_dirty = False
        snapshot = self.prefs.model_dump_json(indent=2).encode()
        self.preference_write = self.preference_worker.submit(
            atomic_write, self.prefs_path, snapshot
        )
        self.preference_write.add_done_callback(
            lambda future: self.completed.emit("appearance", future, None)
        )

    def flush_preferences(self, continuation=None, *, final=False):
        failed = (self.preference_write is not None and self.preference_write.done()
                  and self.preference_write.exception() is not None)
        if self.preference_timer.isActive() or self.preference_dirty or failed:
            self.preference_timer.stop()
            self.persist_preferences(final=final)
        if self.preference_write is not None and not self.preference_write.done():
            if continuation:
                self.after_write[continuation] = True
            return False
        self.after_write.pop(continuation, None)
        if self.preference_write is not None and self.preference_write.exception():
            self.error("Не удалось сохранить appearance.json в профиле Marvin.")
            return False
        return True

    @Slot(float, int, result=str)
    def formatNumber(self, value, precision):
        return display_number(value, precision)

    @Slot(str, result="QVariantList")
    def markdown(self, content):
        return markdown_blocks(content)

    @Slot("QVariantMap", str, result="QVariantList")
    def responseBlocks(self, rich, fallback):
        return response_blocks(rich, fallback)

    @Slot("QVariantMap", str, "QVariantMap", result="QVariantList")
    def dotResponseBlocks(self, rich, answer, request):
        return dot_response_blocks(rich, answer, request)

    @Slot(str, result="QVariantMap")
    def typingText(self, html):
        document = QTextDocument()
        document.setHtml(html)
        text = document.toPlainText()
        finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
        ends = []
        while (end := finder.toNextBoundary()) >= 0:
            ends.append(end)
        return {"text": text, "ends": ends}

    @Slot("QVariantMap")
    def copyResponse(self, message):
        self.copy(response_text(message))

    @Slot(str)
    def link(self, href):
        url = QUrl(href)
        if url.isValid() and url.scheme().lower() in {"http", "https"} and url.host() and not url.userInfo():
            QDesktopServices.openUrl(url)

    @Slot()
    def copyInitiativeSetup(self):
        from marvin.dot.proactive import CONNECTION_PROMPT
        self.copy(CONNECTION_PROMPT)

    @Slot(str)
    def copy(self, value):
        self.app.clipboard().setText(value)
        self.info.emit("Скопировано")

    def screen_changed(self, *_):
        if self.closed:
            return
        self.invalidate_capture()
        self.display_keys = display_keys(self.app)
        self.screens_connected.intersection_update(self.app.screens())
        for screen in self.app.screens():
            if screen not in self.screens_connected:
                self.screens_connected.add(screen)
                screen.availableGeometryChanged.connect(self.invalidateDesktopGeometry)
                screen.geometryChanged.connect(self.invalidateDesktopGeometry)
                screen.logicalDotsPerInchChanged.connect(self.invalidateDesktopGeometry)
                screen.availableGeometryChanged.connect(self.place_overlay)
                screen.availableGeometryChanged.connect(self.request_dialog_fit)
                screen.logicalDotsPerInchChanged.connect(self.place_overlay)
                screen.availableGeometryChanged.connect(self.media_host.layout)
                screen.logicalDotsPerInchChanged.connect(self.media_host.layout)
        self.preferencesChanged.emit()
        self.place_overlay()
        if self.flight_host:
            self.flight_host.sync()
        # Some platforms migrate native windows after emitting screenRemoved.
        QTimer.singleShot(0, self, self.place_overlay)

    def invalidateDesktopGeometry(self, *_):
        self.invalidate_capture()

    def request_dialog_fit(self, *_):
        if self._consent is not None and self._consent.isVisible():
            QTimer.singleShot(0, self._consent.fitContent)

    @Slot(int, int)
    def fitDecision(self, preferred_width, natural_height):
        window = self.consent
        screen = window.screen() or self.app.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        margins = window.frameMargins()
        width = min(max(window.minimumWidth(), preferred_width), area.width() - margins.left() - margins.right())
        height = min(max(window.minimumHeight(), natural_height), area.height() - margins.top() - margins.bottom())
        window.resize(max(1, width), max(1, height))
        frame = window.frameGeometry()
        location = QPoint(
            max(area.left(), min(frame.x(), area.right() - frame.width() + 1)),
            max(area.top(), min(frame.y(), area.bottom() - frame.height() + 1)),
        )
        if location != frame.topLeft():
            window.setFramePosition(location)

    @Slot("QVariantMap", str, int, int, int, result=int)
    def widthForAnswer(self, message, mode, base, font_size, available):
        target = base
        if mode == "adaptive":
            rich = message.get("rich_response", {})
            blocks = rich.get("blocks") if rich.get("version") == 1 else markdown_blocks(message.get("content_markdown", ""))
            for block in blocks:
                kind = block["type"]
                if kind == "chart":
                    target = max(target, font_size * (40 + 3 * min(4, len(block["series"]))))
                elif kind == "table":
                    columns = len(block.get("columns") or next(iter(block["rows"]), []))
                    target = max(target, font_size * min(58, 12 + 9 * columns))
                elif kind == "metrics":
                    target = max(target, min(3, len(block["items"])) * font_size * 12)
                elif kind == "code":
                    longest = max((len(line) for line in block["text"].splitlines()), default=0)
                    target = max(target, round(min(82, longest) * font_size * .61 + 64))
            if len(message.get("content_markdown", "")) > 600:
                target = max(target, 39 * font_size)
        return max(1, min(target, available))

    def foreground_display(self):
        screen = foreground_screen(self.app) if self.prefs.screen == "@active" else None
        return self.display_keys.get(screen, "")

    def popup_screen(self, active_display):
        name = active_display if self.prefs.screen == "@active" else self.prefs.screen
        return next((screen for screen, key in self.display_keys.items() if key == name or screen.name() == name), self.app.primaryScreen())

    def work_rect(self, screen):
        area = screen.availableGeometry()
        margin = min(self.prefs.offset, max(0, (area.width() - 200) // 2),
                     max(0, (area.height() - 120) // 2))
        return area.adjusted(margin, margin, -margin, -margin)

    def position_popups(self, *_):
        if self.closed or self.popup_area is None:
            return
        area = self.popup_area
        size = QSize(self.overlay.property("presentedWidth"), self.overlay.property("presentedHeight"))
        bounds = QRect(anchor_point(area, size, self.prefs.anchor), size)
        if self.overlay.geometry() != bounds:
            # Move and resize together, including every intermediate animation frame.
            self.overlay.setGeometry(bounds)
        if self.notice_area is None:
            return
        occupied = self.overlay.geometry() if self.overlay.isVisible() and self.overlay.screen() == self.notification.screen() else None
        anchor = self.prefs.gameplayAnchor if self.notification.property("isGame") and not self.prefs.gameplayInherit else self.prefs.anchor
        point = notification_point(self.notice_area, self.notification.size(), anchor, occupied)
        if self.notification.position() != point:
            self.notification.setPosition(point)

    @Slot()
    def previewNotification(self):
        self.present_notification("Предпросмотр уведомления")

    def present_notification(self, message):
        if self.closed or self.prefs.dnd or not message:
            return
        self.notice_display = self.foreground_display()
        self.place_overlay()
        self.notification.present(message)
        self.position_popups()
        if self.flight_host:
            self.flight_host.sync()

    def place_overlay(self, *_):
        if self.closed:
            return
        requested = "" if self.prefs.screen == "@active" else self.prefs.screen
        screen = self.popup_screen(self.active_display)
        if not screen:
            return
        area = screen.availableGeometry()
        self.popup_area = self.work_rect(screen)
        margin = self.popup_area.x() - area.x()
        cap = max(
            1,
            min(
                round(area.height() * self.prefs.maxHeightPercent / 100),
                area.height() - 2 * margin,
            ),
        )
        available_width = max(1, area.width() - 2 * margin)
        width = self.widthForAnswer(self.message, self.prefs.widthMode, self.prefs.width, self.prefs.font, available_width)
        notice_screen = self.popup_screen(self.notice_display)
        game_area = game_client_area(self.app) if self.notification.property("isGame") else None
        if game_area:
            notice_screen, bounds = game_area
            self.notice_area = bounds.intersected(self.work_rect(notice_screen))
            inset = min(self.prefs.offset, self.notice_area.width() // 8, self.notice_area.height() // 8)
            self.notice_area = bounds.adjusted(inset, inset, -inset, -inset).intersected(self.work_rect(notice_screen))
        else:
            self.notice_area = self.work_rect(notice_screen)
        self.notification.setProperty("availableWidth", self.notice_area.width())
        self.overlay.setProperty("availableHeight", cap)
        self.overlay.setProperty("targetWidth", width)
        placement = dict(
            width=width, availableWidth=available_width, maxHeight=cap, margin=margin,
            areaWidth=area.width(), areaHeight=area.height(), screen=screen.name(),
            selectedScreen=self.display_keys.get(screen, ""),
            missingScreen=bool(requested and requested not in self.display_keys.values() and all(s.name() != requested for s in self.display_keys)),
        )
        if placement != self.placement:
            self.placement = placement
            self.overlayGeometryChanged.emit()
        self.position_popups()
        for popup, target in ((self.overlay, screen), (self.notification, notice_screen)):
            if popup.screen() != target:
                popup.setScreen(target)
        self.position_popups()

    def show_message(self, message):
        if not self.overlay.isVisible() or message.get("id") != self.message.get("id"):
            self.active_display = self.foreground_display()
        self.message = message
        self.acked = None
        self.messageChanged.emit()
        self.place_overlay()
        self.overlay.show()
        self.overlay.update()

    @Slot()
    def painted(self):
        if not self.message or not self.overlay.isExposed():
            return
        if not self.overlay.property("presented"):
            self.overlay.setProperty("presented", True)
        mid = self.message.get("id")
        if mid and self.acked != mid and self.overlay.isExposed():
            self.acked = mid
            self.receipts[mid] = PendingReceipt()
            self.send_receipt(mid)

    def send_receipt(self, mid):
        self.request("message_state", dict(id=mid, state=self.receipts[mid].state),
                     key="receipt-" + mid, trusted=True)

    def finish_receipt(self, mid, future):
        # A lost reply can follow a successful commit. Replay only the idempotent
        # transition, never request another frame or reopen the window.
        receipt = self.receipts[mid]
        if future.exception() is not None:
            receipt.retry_at = time.monotonic() + receipt.delay
            receipt.delay = min(60, receipt.delay * 2)
            return
        if receipt.state == receipt.target:
            del self.receipts[mid]
        else:
            # Close arrived before the paint acknowledgement.
            self.receipts[mid] = PendingReceipt(receipt.target, receipt.target)
            self.send_receipt(mid)

    def retry_receipts(self, now):
        # Use the normal event poll. At most one delayed write per turn.
        for mid, receipt in self.receipts.items():
            if receipt.retry_at and now >= receipt.retry_at:
                receipt.retry_at = 0
                self.send_receipt(mid)
                break

    previewContent = Property(
        "QVariantMap",
        lambda s: dict(
            title="Предпросмотр ответа",
            content_markdown="**Короткий ответ** на выбранном мониторе.\n\nРазмер, положение и оформление меняются вместе с настройками.",
            persistent=False,
        ),
        constant=True,
    )

    desktopInfo = Property("QVariantMap", lambda s: s.desktop_info, notify=desktopChanged)
    desktopTargets = Property("QVariantList", lambda s: s.desktop_targets, notify=desktopChanged)
    desktopInventoryState = Property(str, lambda s: s.desktop_inventory_state, notify=desktopChanged)
    desktopObservedAt = Property(str, lambda s: s.desktop_observed_at, notify=desktopChanged)
    desktopFilter = Property(str, lambda s: s.desktop_filter, notify=desktopChanged)

    @Slot()
    def showCaptureFixture(self):
        self.fixture.setProperty("desktopMode", True)
        self.fixture.show()
        self.fixture.raise_()

    @Slot(str)
    def restrictDesktop(self, source_id):
        if source_id and not any(t["id"] == source_id for t in self.desktop_targets):
            return
        self.desktop_filter = source_id
        # Invalidates requests approved under the previous local restriction.
        self.invalidate_capture()
        self.desktopChanged.emit()

    @Slot()
    def refreshDesktop(self):
        from marvin.desktop.windows import inventory

        if "desktop_targets" in self.pending or self.closed:
            return
        fixture = int(self.fixture.winId())
        self.desktop_inventory_state = "loading"
        self.desktopChanged.emit()

        def load():
            from .app_icon import class_icon

            observed_at = now()
            state, _, handles = inventory()
            icons = {}
            rows = [
                dict(id=d.display_id, kind="display", label=d.name, bounds=d.bounds.model_dump(),
                     primary=d.primary, dpi=d.dpi, active=d.active_window_display)
                for d in state.displays
            ]
            for w in state.windows:
                hwnd = handles[w.window_id]
                name = "Тестовое окно Marvin" if hwnd == fixture else w.process
                try:
                    icon = class_icon(hwnd, icons)
                except OSError:
                    icon = ""
                rows.append(dict(id=w.window_id, kind="window", label=name, pid=w.pid,
                                 active=w.foreground, minimized=w.minimized, display_id=w.display_id,
                                 bounds=w.bounds.model_dump(), icon=icon))
            return rows, observed_at

        def loaded(result):
            self.desktop_targets, self.desktop_observed_at = result
            self.desktop_inventory_state = "ready"
            self.desktopChanged.emit()

        self.schedule("desktop_targets", load, loaded)

    @Property("QVariantMap", notify=preferencesChanged)
    def longPreviewContent(self):
        sample = dict(self.previewContent)
        sample["content_markdown"] = (
            "## Параметры окна\n\n| Параметр | Значение |\n| --- | --- |\n"
            f"| Ширина | {self.prefs.width} px |\n| Отступ | {self.prefs.offset} px |\n"
            f"| Размер текста | {self.prefs.font} px |\n| Непрозрачность | {self.prefs.opacity}% |\n\n"
            "1. **Закрепить** оставляет ответ на экране.\n2. **Скопировать** сохраняет исходный Markdown.\n\n"
            "> Предпросмотр использует текущие настройки профиля.\n\n"
            + "```json\n"
            + self.prefs.model_dump_json(indent=2)
            + "\n```"
        )
        return sample

    @Slot(bool)
    def updateOpenPreview(self, long_example):
        if self.overlay.isVisible() and self.message and not self.message.get("id"):
            self.show_message(
                self.longPreviewContent if long_example else self.previewContent
            )

    @Slot()
    def previewLongAnswer(self):
        if self.message.get("id"):
            self.overlay.show()
        else:
            self.show_message(self.longPreviewContent)

    @Slot()
    def previewAnswer(self):
        if self.message.get("id"):
            self.overlay.show()
        else:
            self.show_message(self.previewContent)

    @Slot(str)
    def closeAnswer(self, reason):
        mid = self.message.get("id")
        if mid and self.acked == mid:
            target = "expired" if reason == "expired" else "dismissed"
            if mid in self.receipts:
                self.receipts[mid].target = target
            else:
                self.receipts[mid] = PendingReceipt(target, target)
                self.send_receipt(mid)
        self.overlay.hide()
        self.message = {}
        self.messageChanged.emit()
        if reason == "history":
            self.reveal()
            self.navigate.emit("history")
            if mid:
                self.messageDetails(mid)

    @Slot()
    def reveal(self):
        self.hide_pending = False
        reopening = not self.window.isVisible() or self.window.visibility() == QQuickWindow.Visibility.Minimized
        if self.window.visibility() == QQuickWindow.Visibility.Minimized:
            if self.native_frame:
                import win32con
                import win32gui
                win32gui.ShowWindow(self.native_frame.hwnd, win32con.SW_RESTORE)
            else:
                self.window.showNormal()
        else:
            self.window.show()
        self.window.raise_()
        self.window.requestActivate()
        if reopening and not self.window.property("firstExposure"):
            self.window.afterStartup()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.reveal()

    def invalidate_capture(self, *, hide=False):
        if self.closed:
            return
        self.access.capture_blocked.value = True
        if self.capture_request and (hide or self.capture_request.grant == "desktop_capture"):
            self.resolveCapture(False)
        if "capture" in self.access_pending:
            return

        started = ui_trace.ms()
        def revoked(error):
            ui_trace.mark("revoke", started)
            hide, self.hide_pending = self.hide_pending, False
            if error:
                self.error("Не удалось подтвердить отзыв захвата. Захват заблокирован. Повторите закрытие.")
                return
            self.access.capture_blocked.value = False
            if hide:
                ui_trace.mark("hidden", started)
                if self.tray:
                    self.window.hide()
                else:
                    self.window.showMinimized()

        self.access_work("capture", self.access.invalidate_capture, revoked)

    @Slot()
    def hideCenter(self):
        if not self.hide_pending:
            self.hide_pending = True
            self.invalidate_capture(hide=True)

    @Slot()
    def quitRuntime(self):
        if self.flush_preferences(self.quitRuntime):
            self.access.panel_closing.value = True
            self.access_work("quit", lambda: self.access.configure(set()),
                             lambda error: self.error("Не удалось отключить доступ.") if error
                             else self.request("shutdown"))

    def close(self):
        if self.closed:
            return
        self.access.panel_closing.value = True
        if self.heartbeat:
            self.pulse.stop()
            self.heartbeat.publish("closing", self.section, self.hwnd)
        self.steam_host.leave()
        self.game_assistant.close()
        self.media_host.close()
        self.cancelFlightHotkeyCapture()
        if self.flight_host:
            self.flight_host.close()
        self.terminal.stop.set()
        self.pets.close()
        self.flush_preferences(final=True)
        self.preference_worker.shutdown(wait=False)
        self.closed = True
        self.timer.stop()
        for token in self.calls.values():
            token.cancel()
        self.calls.clear()
        self.pending.clear()
        self.queue.clear()
        self.access_worker.submit(self.access.configure, set())
        self.access_worker.shutdown(wait=False)
        self.app.removeNativeEventFilter(self.hotkey)
        self.hotkey.close()
        self.export_worker.shutdown(wait=False, cancel_futures=True)
        self.ipc_pool.clear()
        self.steam_host.close()
        self.channel.close()
        if self.native_frame:
            self.app.removeNativeEventFilter(self.native_frame)
        delete(self.engine)


def run_panel(channel, access, profile, focus, shutdown, panel_token, opened=None, media_dirty=None, flight_feed=None):
    startup_trace.mark("panel.target")
    if os.name == "nt":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Troyevv.Marvin.ControlCenter"
        )
    startup_trace.mark("qapplication.begin")
    app = QApplication([])
    startup_trace.mark("qapplication.end")
    app.setApplicationName("Marvin")
    app.setApplicationVersion(application_version())
    panel = RuntimePanel(channel, access, profile, focus, shutdown, panel_token, opened, media_dirty, flight_feed)
    if os.environ.get("MARVIN_UPDATE_PROBE"):
        from marvin.updates import transaction as tx
        state = tx.read(tx.JOURNAL)
        if state["nonce"] != os.environ["MARVIN_UPDATE_PROBE"]:
            raise ValueError("Неверный сеанс обновления")
        panel.window.contentItem().setEnabled(False)
        panel.timer.stop()
        # The panel is a separate process. Its children must never inherit the probe.
        os.environ.pop("MARVIN_UPDATE_PROBE")
        (tx.WORK / state["id"] / "panel-ready").touch()
        def await_commit():
            if not tx.JOURNAL.exists() and focus.is_set():
                # Consume the initial open without activating a background or
                # DND panel. All later explicit open requests use reveal().
                focus.clear()
                panel.window.contentItem().setEnabled(True)
                startup_trace.mark("panel.resume")
                panel.timer.start()
                panel.tick()
            elif (tx.WORK / state["id"] / "abort").exists() or not multiprocessing.parent_process().is_alive():
                app.quit()
            else:
                QTimer.singleShot(150, await_commit)
        QTimer.singleShot(150, await_commit)
    try:
        startup_trace.mark("panel.event_loop")
        app.exec()
    finally:
        startup_trace.mark("panel.loop_exit")
        panel.close()
