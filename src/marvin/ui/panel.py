"""Local management client. Network and disk work never runs on the Qt thread."""

import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QSystemTrayIcon,
    QWidget,
)

from marvin.core import ipc
from marvin.core.config import Settings, remember_key
from marvin.mcp.window import LocalPanel


class RuntimePanel(LocalPanel):
    def __init__(self, channel, access, profile, focus, shutdown, panel_token):
        super().__init__(channel, access)
        self.setWindowTitle("Marvin · Подключение и разрешения")
        self.panel_token = panel_token
        self.operation = None
        self.plan_dialog = None
        for grant, label in [
            ("edgpt_read", "Чтение состояния источника EDGPT"),
            ("operations", "Планы системных операций"),
        ]:
            box = QCheckBox(label)
            self.boxes[grant] = box
            box.toggled.connect(self.apply_grants)
            self.layout().addWidget(box)
        self.submitted_digest = None
        self.decision = None
        self.operation_progress = QLabel()
        self.operation_progress.setTextFormat(Qt.TextFormat.PlainText)
        self.operation_progress.setWordWrap(True)
        self.layout().addWidget(self.operation_progress)
        self.boxes["jobs"] = QCheckBox("Проверка хранилищ и чтение результата задачи")
        self.boxes["jobs"].toggled.connect(self.apply_grants)
        self.layout().addWidget(self.boxes["jobs"])
        self.profile = profile
        self.focus_event, self.shutdown_event = focus, shutdown
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.busy_action = False
        self.initial = True
        self.jobs = []
        self.tray = None
        self.config = QWidget()
        form = QFormLayout(self.config)
        self.alert = QLabel()
        self.alert.setTextFormat(Qt.TextFormat.PlainText)
        self.alert.setWordWrap(True)
        self.alert.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.alert.hide()
        self.layout().insertWidget(0, self.alert)
        self.form_error = ""
        self.client_notice = QLabel()
        self.client_notice.setWordWrap(True)
        self.client_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.client_notice.setStyleSheet(
            "padding: 6px; background: #735400; color: white"
        )
        self.client_notice.hide()
        self.binary = QLineEdit()
        self.binary.setPlaceholderText(
            "Автоматически · EDGPT или проверенный клиент Marvin"
        )
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.browse)
        row = QHBoxLayout()
        row.addWidget(self.binary)
        row.addWidget(browse)
        form.addRow("Официальный tunnel-client", row)
        form.addRow(self.client_notice)
        self.tunnel_id = QLineEdit()
        form.addRow("Tunnel ID", self.tunnel_id)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(
            "Оставьте пустым, чтобы использовать сохранённый ключ"
        )
        form.addRow("Ключ туннеля", self.key)
        self.mode = QComboBox()
        self.mode.addItems(["direct", "http", "socks5"])
        form.addRow("Маршрут", self.mode)
        self.host = QLineEdit()
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        form.addRow("Адрес прокси", self.host)
        form.addRow("Порт прокси", self.port)
        self.mode.currentTextChanged.connect(self.route_changed)
        self.route_changed(self.mode.currentText())
        buttons = QHBoxLayout()
        for label, fn in [
            ("Сохранить и подключить", self.connect_client),
            ("Отключить туннель", self.disconnect_client),
        ]:
            b = QPushButton(label)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        form.addRow(buttons)
        self.helper_info = QLabel()
        self.helper_info.setWordWrap(True)
        self.helper_retry = QPushButton("Повторить подготовку")
        self.helper_retry.clicked.connect(
            lambda: self.command("component_retry", panel_token=self.panel_token)
        )
        form.addRow(self.helper_info, self.helper_retry)
        self.info = QLabel("Соединение с runtime…")
        self.info.setWordWrap(True)
        form.addRow(self.info)
        actions = QHBoxLayout()
        for title, kind in [
            ("Проверить БД", "verify_storage"),
            ("Резервная копия", "backup"),
        ]:
            b = QPushButton(title)
            b.clicked.connect(
                lambda _, k=kind: self.command("job_start", kind=k, key=uuid4().hex)
            )
            actions.addWidget(b)
        form.addRow(actions)
        self.job_list = QComboBox()
        cancel = QPushButton("Отменить задачу")
        cancel.clicked.connect(self.cancel)
        form.addRow(self.job_list, cancel)
        self.job_id = QLineEdit()
        self.job_id.setReadOnly(True)
        self.job_list.currentIndexChanged.connect(
            lambda: self.job_id.setText(self.job_list.currentData() or "")
        )
        form.addRow("ID задачи / копии", self.job_id)
        stop = QPushButton("Завершить Marvin")
        stop.clicked.connect(lambda: self.command("shutdown"))
        form.addRow(stop)
        self.layout().insertWidget(1, self.config)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(
                self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self
            )
            menu = QMenu(self)
            menu.addAction("Открыть Marvin", self.reveal)
            menu.addAction("Завершить Marvin", lambda: self.command("shutdown"))
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(
                lambda why: (
                    self.reveal()
                    if why == QSystemTrayIcon.ActivationReason.DoubleClick
                    else None
                )
            )
            self.tray.show()
        self.config.setEnabled(False)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(300)
        self.refresh()

    def route_changed(self, mode):
        for widget in (self.host, self.port):
            widget.setEnabled(mode != "direct")

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите официальный tunnel-client"
        )
        if path:
            self.binary.setText(path)

    def command(self, op, **fields):
        if not self.busy_action:
            self.schedule(ipc.request, self.profile, op, **fields)

    def schedule(self, fn, *args, **fields):
        self.config.setEnabled(False)
        self.busy_action = True
        self.pending = self.executor.submit(fn, *args, **fields)

    def connect_client(self):
        if self.busy_action:
            return
        try:
            settings = Settings(
                client_path=self.binary.text().strip() or "tunnel-client",
                tunnel_id=self.tunnel_id.text().strip(),
                route={
                    "mode": self.mode.currentText(),
                    "host": self.host.text().strip(),
                    "port": self.port.value(),
                },
                connect_at_start=True,
            )
            if not settings.tunnel_id:
                raise ValueError()
        except ValueError:
            self.form_error = "Проверьте Tunnel ID, путь к клиенту, адрес и порт."
            self.banner(self.form_error)
            return

        def apply(key):
            remember_key(self.profile, settings.tunnel_id, key)
            return ipc.request(
                self.profile, "configure", settings=settings.model_dump()
            )

        self.form_error = ""
        self.banner("")
        self.disable()
        self.schedule(apply, self.key.text())
        self.key.clear()

    def disconnect_client(self):
        self.disable()
        self.form_error = ""
        self.command("disconnect")

    def cancel(self):
        id_ = self.job_list.currentData()
        if id_:
            self.command("job_cancel", id=id_)

    def show_plan(self, op):
        plan = op["plan"]
        machine = plan["elevation"]
        hive = "HKLM" if machine else "HKCU"

        def value(number):
            return "отсутствует" if number is None else str(number)

        changes = "\n".join(
            f"{hive}\\Software\\MarvinR13Probe{s['slot']}: {value(s['before'])} → {value(s['after'])}"
            for s in plan["steps"]
        )
        expected = ", ".join(
            f"{s['slot']} = {value(s['after'])}" for s in plan["steps"]
        )
        goal = (
            "Восстановить прежние значения"
            if plan["rollback_of"]
            else "Изменить тестовые значения реестра"
        )
        deadline = datetime.fromtimestamp(plan["expires"]).strftime("%H:%M:%S")
        dialog = QMessageBox(self)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setWindowTitle("Marvin · Подтверждение системной операции")
        dialog.setText(
            f"{goal}\n\n{changes}\n\n"
            f"Результат: {expected}. Marvin перечитает значения для проверки.\n"
            f"Риск: изменение настроек {'всего компьютера' if machine else 'текущего пользователя'}.\n"
            f"Повышение прав: {'потребуется UAC' if machine else 'не требуется'}.\n"
            "Откат: отдельным планом, если значения не были изменены позднее.\n"
            f"Одно решение на перечисленные изменения, до {deadline}."
        )
        approve = dialog.addButton("Разрешить", QMessageBox.ButtonRole.AcceptRole)
        deny = dialog.addButton("Отклонить", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(deny)
        dialog.setEscapeButton(deny)
        self.plan_dialog = dialog

        def finish(_):
            if self.plan_dialog is dialog:
                self.plan_dialog = None
                self.submitted_digest = op["digest"]
                allowed = dialog.clickedButton() == approve
                if allowed:
                    self.operation_progress.setText(
                        "Решение передаётся. Ожидание начала выполнения…"
                    )
                    self.operation_progress.show()
                self.decision = self.executor.submit(
                    ipc.request,
                    self.profile,
                    "operation_decide",
                    id=plan["operation_id"],
                    digest=op["digest"],
                    allow=allowed,
                    panel_token=self.panel_token,
                )
            dialog.deleteLater()

        dialog.finished.connect(finish)
        timer = QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(self.dismiss_plan)
        timer.start(max(1, int(1000 * (plan["expires"] - time.time()))))
        dialog.show()
        dialog.raise_()
        QApplication.alert(dialog)

    def dismiss_plan(self):
        if self.plan_dialog:
            dialog, self.plan_dialog = self.plan_dialog, None
            dialog.reject()

    def disable(self):
        self.dismiss_plan()
        super().disable()

    def ask_capture(self, request_id, epoch, deadline):
        if self.plan_dialog:
            self.reply(request_id, error="busy")
        else:
            super().ask_capture(request_id, epoch, deadline)

    def reveal(self):
        self.fixture.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.tray:
            self.disable()
            self.fixture.hide()
            self.hide()
            event.ignore()
        else:
            super().closeEvent(event)

    def refresh(self):
        if (
            self.shutdown_event.is_set()
            or not multiprocessing.parent_process().is_alive()
        ):
            QApplication.quit()
            return
        if self.focus_event.is_set():
            self.focus_event.clear()
            self.reveal()
        if self.decision and self.decision.done():
            try:
                self.decision.result()
            except (ValueError, OSError) as exc:
                self.submitted_digest = None
                self.form_error = f"Решение не подтверждено runtime · {exc}"
            self.decision = None
        if self.pending:
            if not self.pending.done():
                return
            try:
                data = self.pending.result()
                if "settings" in data:
                    self.display(data)
            except Exception as exc:  # noqa: BLE001 - surface native DPAPI and IPC diagnostics
                if self.busy_action:
                    self.form_error = str(exc)
                self.banner(f"Ошибка локального управления · {exc}")
                self.poll.setInterval(3500)
            self.pending = None
            self.busy_action = False
            self.config.setEnabled(not self.initial)
            return
        # Polls should leave all editable fields and buttons usable.
        self.pending = self.executor.submit(ipc.request, self.profile, "status")
        self.poll.setInterval(700)

    def banner(self, message):
        text = "Ошибка · " + message if message else ""
        if self.alert.text() == text:
            return
        self.alert.setText(text)
        self.alert.setVisible(bool(text))
        self.alert.setStyleSheet(
            "padding: 8px; font-weight: bold; color: white; background: #952929"
        )
        if text and self.tray and not self.isVisible():
            self.tray.showMessage(
                "Marvin · Подключение", text, QSystemTrayIcon.MessageIcon.Warning
            )

    def display_access(self, data):
        op = data.get("pending_operation")
        if op:
            try:
                self.access.require("operations")
            except ValueError:
                op = None
            if op and op["plan"]["expires"] <= time.time():
                op = None
        digest = op["digest"] if op else None
        if self.operation and self.operation["digest"] != digest:
            self.dismiss_plan()
            self.submitted_digest = None
        self.operation = op
        if (
            op
            and digest != self.submitted_digest
            and not (self.plan_dialog or self.prompt or self.decision)
        ):
            self.show_plan(op)
        states = {
            "awaiting_approval": "ожидает решения",
            "approved": "в очереди",
            "running": "выполняется",
            "succeeded": "результат проверен",
            "cancelled": "отменено",
            "expired": "срок истёк",
            "needs_review": "нужна сверка",
            "partially_succeeded": "выполнено частично",
            "failed": "ошибка",
        }
        lines = []
        for item in data["operation_activity"]:
            progress = (
                f" · проверено {item['verified']}/{item['total']}"
                if item["total"] is not None
                else ""
            )
            error = f" · {item['error']}" if item["error"] else ""
            lines.append(
                f"{item['title']} · {states.get(item['state'], item['state'])}{progress}{error}"
            )
        self.operation_progress.setText("\n".join(lines))
        self.operation_progress.setVisible(bool(lines))
        helper = data["helper"]
        self.helper_info.setText(helper["message"])
        self.helper_retry.setVisible(helper["retry"])
        for grant, module in (
            ("operations", "system"),
            ("image", "desktop"),
            ("edgpt_read", "edgpt"),
        ):
            box = self.boxes[grant]
            enabled = self.access.enabled(module)
            box.setEnabled(enabled)
            if box.isChecked():
                try:
                    self.access.require(grant)
                except ValueError:
                    box.blockSignals(True)
                    box.setChecked(False)
                    box.blockSignals(False)

    def display(self, data):
        self.display_access(data)
        settings = Settings.model_validate(data["settings"])
        if self.initial:
            self.binary.setText(
                "" if settings.client_path == "tunnel-client" else settings.client_path
            )
            self.tunnel_id.setText(settings.tunnel_id)
            self.mode.setCurrentText(settings.route.mode)
            self.host.setText(settings.route.host)
            self.port.setValue(settings.route.port)
            self.initial = False
        tunnel = data["tunnel"]
        lines = [
            f"Локальный MCP · {data['mcp']}   Прокси · {tunnel['proxy']}",
            f"tunnel-client · {tunnel['process']}   Готовность · {tunnel['client_readiness']}",
            f"MCP через клиент · {tunnel['mcp_probe']}   Связь с OpenAI · {tunnel['control_plane']}",
            "   ".join(f"{m['name']} · {m['state']}" for m in data["modules"]),
        ]
        if tunnel["stage"]:
            lines.insert(0, tunnel["stage"])
        if tunnel["client_version"]:
            lines.append(
                f"Клиент {tunnel['client_version']} · {tunnel['client_source']}"
            )
        errors = list(filter(None, [self.form_error, tunnel["error"]]))
        self.client_notice.setText("Выбор клиента · " + tunnel["notice"])
        self.client_notice.setVisible(bool(tunnel["notice"]))
        self.banner("\n".join(errors))
        self.info.setText("\n".join(lines))
        if data["jobs"] != self.jobs:
            self.jobs = data["jobs"]
            selected = self.job_list.currentData()
            self.job_list.clear()
            for job in self.jobs:
                self.job_list.addItem(
                    f"{job['kind']} · {job['state']} · {job['checkpoint']}/{job['total']} {job['error'] or ''}".rstrip(),
                    job["id"],
                )
            index = self.job_list.findData(selected)
            if index >= 0:
                self.job_list.setCurrentIndex(index)


def run_panel(channel, access, profile, focus, shutdown, panel_token):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, panel_token)
    try:
        app.exec()
    finally:
        panel.disable()
        panel.executor.shutdown(wait=False, cancel_futures=True)
        channel.close()
